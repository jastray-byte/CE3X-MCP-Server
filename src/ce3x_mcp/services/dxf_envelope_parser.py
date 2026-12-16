"""
Lector geométrico de planos arquitectónicos DXF para extracción real de Envolvente Térmica CE3X.

Opera en Python puro (sin dependencias binarias externas) sobre archivos DXF ASCII (AutoCAD R12–R2018)
y extrae con precisión milimétrica la geometría real dibujada por el técnico:
- Superficie útil habitable total, desglose de recintos (excluyendo terrazas/patios/escaleras),
  altura libre media `h` y número de dormitorios.
- Cerramientos opacos codificados (`FO*`, `FN*`, `FS*`, `FE*`, `FNE*`, `FNO*`, `FSE*`, `FSO*`,
  `C*` cubiertas, `S*` suelos, `PI*`/`M*` particiones/medianeras), vinculando cada etiqueta a su
  polilínea cerrada (área exacta Shoelace en m²) o cota `DIMENSION` más cercana (longitud real × altura).
- Huecos y carpinterías (`VO*`, `VN*`, `VS*`, `VE*`, `PO*`, `PN*`, `PS*`, `PE*`, `L*` lucernarios),
  asociando cada hueco a su cerramiento opaco padre por orientación y proximidad espacial, y leyendo
  su ancho real directamente de las entidades geométricas en capa de carpinterías (`LINE`/`LWPOLYLINE`).
- Deduplicación inteligente de vistas múltiples dentro del mismo DXF (ej. planta de distribución +
  planta de envolvente/carpinterías lado a lado) y lista explícita de datos pendientes de confirmar
  (alturas de huecos no acotadas en planta, composición/U conocida, vidrio/marco y equipo térmico).
"""

from __future__ import annotations

import math
import os
import re
from typing import Any

_MAP_ORIENTACION_CODIGO: dict[str, str] = {
    "N": "Norte",
    "S": "Sur",
    "E": "Este",
    "O": "Oeste",
    "W": "Oeste",
    "NE": "NE",
    "NO": "NO",
    "NW": "NO",
    "SE": "SE",
    "SO": "SO",
    "SW": "SO",
}

_ESTANCIAS_NO_HABITABLES = (
    "terraza",
    "balcón",
    "balcon",
    "tendedero",
    "patio",
    "galería abierta",
    "galeria abierta",
    "núcleo de escalera",
    "nucleo de escalera",
    "caja de escalera",
    "escalera",
    "portal",
    "garaje",
    "trastero",
    "soportal",
    "porche",
)

_RE_FACHADA = re.compile(r"^F(NE|NO|NW|SE|SO|SW|N|S|E|O|W)\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_CUBIERTA = re.compile(r"^(?:C|CUB)\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_SUELO = re.compile(r"^(?:S|SU)\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_PARTICION = re.compile(r"^(?:PI|PART|PH|PV)\s*[-_.]?\s*([A-Za-z]?\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_MEDIANERIA = re.compile(r"^(?:M|MED)(NE|NO|NW|SE|SO|SW|N|S|E|O|W)?\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_HUECO = re.compile(r"^([VPL])(NE|NO|NW|SE|SO|SW|N|S|E|O|W)?\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_SUP_TOTAL = re.compile(
    r"s\.?\s*[uú]til\s*(?:total)?\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m(?:2|²)?",
    re.IGNORECASE,
)
_RE_SUP_INDIV = re.compile(r"^s\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m(?:2|²)?$", re.IGNORECASE)
_RE_ALTURA = re.compile(r"^(?:h|h\.?\s*l\.?)\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m?$", re.IGNORECASE)
_RE_DIM_HUECO_INLINE = re.compile(r"(\d+(?:[.,]\d+)?)\s*[x×X]\s*(\d+(?:[.,]\d+)?)")

_DEFAULT_CAPAS: dict[str, tuple[str, ...]] = {
    "carpinterias": ("CARPINT", "HUECO", "VENTAN", "WINDOW", "OPENING", "PUERTA"),
    "cubiertas": ("CUBIERT", "TECHO", "ROOF"),
    "suelos": ("SUELO", "FORJADO", "FLOOR", "SOLERA"),
    "fachadas": ("FACHADA", "MURO", "WALL", "CERRAM", "ENVOLV"),
    "no_habitables": ("CUBIERT", "SUELO", "ROOF", "FLOOR", "E.N.H", "ENH", "NO_HAB", "NOHAB", "ZNC", "PARTIC", "MEDIAN"),
}


_CAPAS_MARCO_EDIFICIO: tuple[str, ...] = (
    "EDIFICIO",
    "BLOQUE",
    "FINCA",
    "PARCELA",
    "CONTORNO",
    "OUTLINE",
    "PERIMETRO",
    "SOLAR",
)


def _coordenadas_son_utm(xs: list[float], ys: list[float]) -> bool:
    """Detecta si las coordenadas del plano están georreferenciadas en UTM ETRS89 (España)."""
    return bool(
        xs
        and ys
        and all(150_000.0 <= x <= 1_100_000.0 for x in xs)
        and all(3_000_000.0 <= y <= 5_000_000.0 for y in ys)
    )


def _detectar_marco_edificio_auxiliar(
    lwpolylines: list[dict[str, Any]],
    pts_geo_fach: list[tuple[float, float]],
    sup_ref: float,
    norte_efec: float,
) -> tuple[float, float, float, float] | None:
    """Detecta una polilínea auxiliar de edificio completo / parcela que rodee a la vivienda."""
    if not lwpolylines or not pts_geo_fach:
        return None
    f_xmin = min(p[0] for p in pts_geo_fach)
    f_xmax = max(p[0] for p in pts_geo_fach)
    f_ymin = min(p[1] for p in pts_geo_fach)
    f_ymax = max(p[1] for p in pts_geo_fach)
    area_min = max(25.0, float(sup_ref) * 1.15)
    cands: list[tuple[float, tuple[float, float, float, float]]] = []
    for p in lwpolylines:
        if not p.get("closed") or float(p.get("area", 0.0)) < area_min:
            continue
        if not _match_layer_keywords(p.get("layer", ""), _CAPAS_MARCO_EDIFICIO):
            continue
        pts_g = [_rotar_a_geografico(pt[0], pt[1], norte_grados=norte_efec) for pt in p["pts"]]
        pxmin = min(pt[0] for pt in pts_g)
        pxmax = max(pt[0] for pt in pts_g)
        pymin = min(pt[1] for pt in pts_g)
        pymax = max(pt[1] for pt in pts_g)
        if pxmin <= f_xmin + 0.8 and pxmax >= f_xmax - 0.8 and pymin <= f_ymin + 0.8 and pymax >= f_ymax - 0.8:
            cands.append((float(p["area"]), (pxmin, pymin, pxmax, pymax)))
    if not cands:
        return None
    # Elegir el contorno envolvente más ajustado al edificio (menor área >= sup_ref*1.15)
    return min(cands, key=lambda item: item[0])[1]


def _clean_dxf_text(txt: str) -> str:
    """Limpia códigos de formato MTEXT de AutoCAD (\\f...;, \\pi...;, \\U+XXXX, llaves, \\P)."""
    if not txt:
        return ""
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), txt)
    s = re.sub(r"\\[fFpPhHwWqQaAcCtT][^;]*;", "", s)
    s = s.replace("\\P", " ").replace("^I", " ").replace("{", "").replace("}", "")
    s = re.sub(r"\\[~\\]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_dxf_entities(ruta_dxf: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Lee la sección ENTITIES de un archivo DXF ASCII en pares (group_code, value)."""
    with open(ruta_dxf, "rb") as f:
        raw_bytes = f.read()
    # Verificar si es DXF binario (cabecera 'AutoCAD Binary DXF')
    if raw_bytes.startswith(b"AutoCAD Binary DXF"):
        raise ValueError("El archivo DXF está en formato binario. Guárdelo en formato DXF ASCII desde AutoCAD/QCAD.")

    lines = raw_bytes.decode("latin1", errors="ignore").splitlines()
    entities: list[tuple[str, list[tuple[str, str]]]] = []
    in_entities = False
    cur_type: str | None = None
    cur_pairs: list[tuple[str, str]] = []
    i = 0
    n = len(lines)
    while i < n - 1:
        code = lines[i].strip()
        val = lines[i + 1].strip()
        if code == "2" and val == "ENTITIES":
            in_entities = True
        elif in_entities and code == "0":
            if cur_type:
                entities.append((cur_type, cur_pairs))
            if val == "ENDSEC":
                break
            cur_type = val
            cur_pairs = []
        elif in_entities and cur_type is not None:
            cur_pairs.append((code, val))
        i += 2
    return entities


def _polygon_area_perimeter(pts: list[tuple[float, float]], closed: bool) -> tuple[float, float]:
    n = len(pts)
    if n < 2:
        return 0.0, 0.0
    perim = 0.0
    limit = n if closed else n - 1
    for k in range(limit):
        x1, y1 = pts[k]
        x2, y2 = pts[(k + 1) % n]
        perim += math.hypot(x2 - x1, y2 - y1)
    area = 0.0
    if closed and n >= 3:
        for k in range(n):
            x1, y1 = pts[k]
            x2, y2 = pts[(k + 1) % n]
            area += x1 * y2 - x2 * y1
        area = abs(area) * 0.5
    return area, perim


def _point_in_bbox(px: float, py: float, pts: list[tuple[float, float]], pad: float = 0.5) -> bool:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs) - pad) <= px <= (max(xs) + pad) and (min(ys) - pad) <= py <= (max(ys) + pad)


def _point_in_polygon(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    n = len(pts)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _area_neta_con_islas(outer_poly: dict[str, Any], pool_polys: list[dict[str, Any]]) -> tuple[float, float, int]:
    """Descuenta polilíneas cerradas interiores (islas/patinillos/huecos) contenidas en `outer_poly`."""
    outer_area = float(outer_poly["area"])
    outer_pts = outer_poly["pts"]
    outer_layer = outer_poly["layer"].upper()
    vistas_islas: set[tuple[float, float, float]] = set()
    area_islas = 0.0
    num_islas = 0

    for cand in pool_polys:
        if cand is outer_poly or not cand.get("closed"):
            continue
        if cand["layer"].upper() != outer_layer:
            continue
        c_area = float(cand["area"])
        if c_area <= 1e-4 or c_area >= outer_area * 0.95:
            continue
        if not _point_in_bbox(cand["cx"], cand["cy"], outer_pts, pad=0.0):
            continue
        if _point_in_polygon(cand["cx"], cand["cy"], outer_pts):
            clave = (round(cand["cx"], 3), round(cand["cy"], 3), round(c_area, 4))
            if clave not in vistas_islas:
                vistas_islas.add(clave)
                area_islas += c_area
                num_islas += 1

    return max(0.0, outer_area - area_islas), area_islas, num_islas


def _dist_point_to_segment(
    px: float,
    py: float,
    p1: tuple[float, float],
    p2: tuple[float, float],
) -> float:
    vx, vy = p2[0] - p1[0], p2[1] - p1[1]
    l2 = vx * vx + vy * vy
    if l2 <= 1e-12:
        return math.hypot(px - p1[0], py - p1[1])
    t = max(0.0, min(1.0, ((px - p1[0]) * vx + (py - p1[1]) * vy) / l2))
    proj_x = p1[0] + t * vx
    proj_y = p1[1] + t * vy
    return math.hypot(px - proj_x, py - proj_y)


def _match_layer_keywords(layer_name: str, keywords: tuple[str, ...] | list[str]) -> bool:
    lu = (layer_name or "").upper()
    return any(k.upper() in lu for k in keywords)


def _orientacion_desde_normal(nx: float, ny: float, norte_grados: float = 0.0) -> str:
    """Convierte normal exterior `(nx, ny)` en orientación geográfica CE3X (Norte = +Y si `norte_grados=0`)."""
    # Ángulo horario desde el Norte (+Y): 0=N, 90=E, 180=S, 270=O
    ang = (math.degrees(math.atan2(nx, ny)) - float(norte_grados)) % 360.0
    sectores = [
        (22.5, "Norte"),
        (67.5, "NE"),
        (112.5, "Este"),
        (157.5, "SE"),
        (202.5, "Sur"),
        (247.5, "SO"),
        (292.5, "Oeste"),
        (337.5, "NO"),
    ]
    for lim, nombre in sectores:
        if ang < lim:
            return nombre
    return "Norte"


def _rotar_a_geografico(x: float, y: float, norte_grados: float = 0.0) -> tuple[float, float]:
    """Rota coordenadas del plano DXF para alinear el Norte geográfico con +Y."""
    rad = math.radians(float(norte_grados))
    return (
        x * math.cos(rad) - y * math.sin(rad),
        x * math.sin(rad) + y * math.cos(rad),
    )


def _dim_compatible_orientacion(
    dm: dict[str, Any],
    orientacion: str,
    norte_grados: float = 0.0,
) -> bool:
    """Comprueba si el vector de una cota DIMENSION es paralelo al paño de fachada esperado."""
    p1, p2 = dm["p1"], dm["p2"]
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    L = math.hypot(dx, dy)
    if L <= 1e-6:
        return True
    gx, gy = _rotar_a_geografico(dx, dy, norte_grados=norte_grados)
    ux, uy = gx / L, gy / L
    if orientacion in ("Norte", "Sur"):
        return abs(ux) >= 0.70
    if orientacion in ("Este", "Oeste"):
        return abs(uy) >= 0.70
    return True


def _autodetectar_rotacion_plano(fachadas_lbs: list[dict[str, Any]]) -> float:
    """Infiere la rotación ortogonal del plano (0, 90, 180, 270°) desde las etiquetas cardinales si el Norte no apunta a +Y."""
    if len(fachadas_lbs) < 2:
        return 0.0
    cx = sum(f["x"] for f in fachadas_lbs) / len(fachadas_lbs)
    cy = sum(f["y"] for f in fachadas_lbs) / len(fachadas_lbs)
    best_rot = 0.0
    best_score = -1
    for rot in (0.0, 90.0, 180.0, 270.0):
        score = 0
        for f in fachadas_lbs:
            dx, dy = f["x"] - cx, f["y"] - cy
            if math.hypot(dx, dy) < 0.2:
                continue
            if _orientacion_desde_normal(dx, dy, norte_grados=rot) == f["orientacion"]:
                score += 1
        if score > best_score:
            best_score = score
            best_rot = rot
    return best_rot


def _agrupar_cadenas_dimensiones(dimensions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detecta pares o cadenas de cotas DIMENSION colineales contiguas (p. ej. 4,10 + 2,71 = 6,81 m)."""
    cadenas: list[dict[str, Any]] = []
    n = len(dimensions)
    usadas_pares: set[tuple[int, int]] = set()
    for i in range(n):
        d1 = dimensions[i]
        p1a, p1b = d1["p1"], d1["p2"]
        l1 = math.hypot(p1b[0] - p1a[0], p1b[1] - p1a[1])
        if l1 <= 1e-4:
            continue
        u1 = ((p1b[0] - p1a[0]) / l1, (p1b[1] - p1a[1]) / l1)
        for j in range(i + 1, n):
            if (i, j) in usadas_pares:
                continue
            d2 = dimensions[j]
            p2a, p2b = d2["p1"], d2["p2"]
            l2 = math.hypot(p2b[0] - p2a[0], p2b[1] - p2a[1])
            if l2 <= 1e-4:
                continue
            u2 = ((p2b[0] - p2a[0]) / l2, (p2b[1] - p2a[1]) / l2)
            if abs(u1[0] * u2[0] + u1[1] * u2[1]) < 0.98:
                continue
            # Distancia mínima entre extremos
            gaps = [
                (math.hypot(pa[0] - pb[0], pa[1] - pb[1]), pa, pb, qa, qb)
                for pa, qa in ((p1a, p1b), (p1b, p1a))
                for pb, qb in ((p2a, p2b), (p2b, p2a))
            ]
            min_gap, _, _, ext_a, ext_b = min(gaps, key=lambda g: g[0])
            if min_gap <= 0.35:
                usadas_pares.add((i, j))
                cadenas.append({
                    "layer": d1["layer"],
                    "val": round(d1["val"] + d2["val"], 3),
                    "mx": (ext_a[0] + ext_b[0]) * 0.5,
                    "my": (ext_a[1] + ext_b[1]) * 0.5,
                    "p1": ext_a,
                    "p2": ext_b,
                    "es_cadena": True,
                })
    return cadenas


def _es_no_habitable(nombre: str) -> bool:
    low = (nombre or "").strip().lower()
    return any(tok in low for tok in _ESTANCIAS_NO_HABITABLES)


def _detectar_vistas_duplicadas(
    labels: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], tuple[float, float]]:
    """
    Si el DXF contiene 2+ plantas copiadas lado a lado (ej. distribución y envolvente),
    detecta el vector de desplazamiento entre vistas y selecciona la vista más rica en
    etiquetas de carpintería/envolvente, devolviendo `(etiquetas_vista_principal, shift_desde_secundaria)`.
    """
    # Agrupar etiquetas codificadas repetidas (FO 1, FN 1, C 1...)
    by_code: dict[str, list[dict[str, Any]]] = {}
    for lb in labels:
        t = lb["text"].upper()
        if _RE_FACHADA.match(t) or _RE_CUBIERTA.match(t) or _RE_SUELO.match(t):
            by_code.setdefault(t, []).append(lb)

    dups = [v for v in by_code.values() if len(v) >= 2]
    if not dups:
        return labels, (0.0, 0.0)

    # Estimar dos centroides de planta (izquierda vs derecha por X)
    xs_all = sorted(lb["x"] for v in dups for lb in v)
    mid_x = (xs_all[0] + xs_all[-1]) * 0.5

    # Elegir el grupo que contiene más etiquetas de carpinterías / suelos / huecos
    def score_side(side_right: bool) -> int:
        cnt = 0
        for lb in labels:
            if (lb["x"] >= mid_x) != side_right:
                continue
            lay_u = lb["layer"].upper()
            if _RE_HUECO.match(lb["text"]) or "CARPINT" in lay_u or "SUELO" in lay_u:
                cnt += 3
            elif _RE_FACHADA.match(lb["text"]) or _RE_CUBIERTA.match(lb["text"]):
                cnt += 1
        return cnt

    use_right = score_side(True) >= score_side(False)

    # Calcular vector de traslación (secundaria -> principal)
    shifts_x: list[float] = []
    shifts_y: list[float] = []
    for group in dups:
        g_sorted = sorted(group, key=lambda d: d["x"])
        left_lb, right_lb = g_sorted[0], g_sorted[-1]
        if use_right:
            shifts_x.append(right_lb["x"] - left_lb["x"])
            shifts_y.append(right_lb["y"] - left_lb["y"])
        else:
            shifts_x.append(left_lb["x"] - right_lb["x"])
            shifts_y.append(left_lb["y"] - right_lb["y"])
    dx_shift = sum(shifts_x) / len(shifts_x) if shifts_x else 0.0
    dy_shift = sum(shifts_y) / len(shifts_y) if shifts_y else 0.0

    # Filtrar etiquetas dentro de la ventana de la planta elegida (margen 15 m alrededor de sus códigos)
    primary_codes = [lb for v in dups for lb in v if (lb["x"] >= mid_x) == use_right]
    p_xmin = min(lb["x"] for lb in primary_codes) - 12.0
    p_xmax = max(lb["x"] for lb in primary_codes) + 12.0
    p_ymin = min(lb["y"] for lb in primary_codes) - 12.0
    p_ymax = max(lb["y"] for lb in primary_codes) + 12.0

    selected = [
        lb for lb in labels
        if p_xmin <= lb["x"] <= p_xmax and p_ymin <= lb["y"] <= p_ymax
    ]

    # Proyectar cotas de altura (`h = ...`), rótulo `S. útil total`, `S = ...` y nombres de estancias
    # desde la vista secundaria si faltan en la vista principal
    has_h_primary = any(_RE_ALTURA.match(lb["text"]) for lb in selected)
    has_s_primary = any(_RE_SUP_INDIV.match(lb["text"]) for lb in selected)
    has_tot_primary = any(_RE_SUP_TOTAL.search(lb["text"]) for lb in selected)
    has_rooms_primary = any(
        any(k in lb["text"].lower() for k in ("salón", "salon", "dormitorio", "cocina", "baño", "terraza"))
        for lb in selected
    )
    for lb in labels:
        if p_xmin <= lb["x"] <= p_xmax and p_ymin <= lb["y"] <= p_ymax:
            continue
        txt_l = lb["text"].lower()
        is_h = bool(_RE_ALTURA.match(lb["text"]))
        is_s = bool(_RE_SUP_INDIV.match(lb["text"]))
        is_tot = bool(_RE_SUP_TOTAL.search(lb["text"]))
        is_room = any(
            k in txt_l
            for k in (
                "salón", "salon", "cocina", "baño", "bano", "aseo", "dormitorio",
                "recibidor", "distribuidor", "terraza", "balcón", "balcon", "patio", "escalera",
            )
        )
        if (
            (is_h and not has_h_primary)
            or (is_s and not has_s_primary)
            or (is_tot and not has_tot_primary)
            or (is_room and not has_rooms_primary)
        ):
            nx, ny = lb["x"] + dx_shift, lb["y"] + dy_shift
            if p_xmin <= nx <= p_xmax and p_ymin <= ny <= p_ymax:
                selected.append({
                    **lb,
                    "x": nx,
                    "y": ny,
                    "proyectado_desde_vista_auxiliar": True,
                })

    return selected, (dx_shift, dy_shift)


def analizar_plano_dxf_envolvente(
    ruta_dxf: str,
    altura_libre_defecto_m: float = 2.60,
    alto_ventana_defecto_m: float = 1.20,
    alto_puerta_defecto_m: float = 2.00,
    tipo_vidrio_defecto: str = "Doble",
    tipo_marco_defecto: str = "Metálico con RPT",
    porc_marco_defecto: float = 25.0,
    mapeo_capas: dict[str, list[str]] | None = None,
    norte_grados: float = 0.0,
) -> dict[str, Any]:
    """
    Extrae la envolvente térmica geométrica real (cerramientos opacos, huecos/carpinterías,
    superficie útil habitable, alturas libres y número de dormitorios) de un plano DXF ASCII.

    Funciona con planos etiquetados (`FO/FS/VS/C1...` o capas personalizadas vía `mapeo_capas`)
    y con planos sin etiquetas estándar mediante extracción geométrica del contorno habitable
    orientado según `norte_grados`.
    """
    if not ruta_dxf or not os.path.exists(ruta_dxf):
        return {"valido": False, "error": f"Archivo DXF no encontrado: {ruta_dxf}"}

    capas_cfg: dict[str, tuple[str, ...]] = {
        k: tuple(dict.fromkeys([*v, *([x.upper() for x in (mapeo_capas or {}).get(k, [])])]))
        for k, v in _DEFAULT_CAPAS.items()
    }

    try:
        entities = _parse_dxf_entities(ruta_dxf)
    except Exception as e:
        return {"valido": False, "error": f"No se pudo leer el DXF: {e!s}"}

    labels_raw: list[dict[str, Any]] = []
    lwpolylines: list[dict[str, Any]] = []
    carp_segments: list[dict[str, Any]] = []
    wall_segments: list[dict[str, Any]] = []
    dimensions: list[dict[str, Any]] = []
    capas_set: set[str] = set()

    for etype, pairs in entities:
        layer = next((v for c, v in pairs if c == "8"), "0")
        capas_set.add(layer)
        lay_u = layer.upper()
        es_capa_carp = _match_layer_keywords(lay_u, capas_cfg["carpinterias"])
        es_capa_cota = "COTA" in lay_u or "TEXT" in lay_u or "DIM" in lay_u

        if etype in ("TEXT", "MTEXT"):
            txt = _clean_dxf_text("".join(v for c, v in pairs if c in ("3", "1")))
            x = next((float(v) for c, v in pairs if c == "10"), None)
            y = next((float(v) for c, v in pairs if c == "20"), None)
            if txt and x is not None and y is not None:
                labels_raw.append({"layer": layer, "x": x, "y": y, "text": txt})

        elif etype == "LWPOLYLINE":
            xs = [float(v) for c, v in pairs if c == "10"]
            ys = [float(v) for c, v in pairs if c == "20"]
            flags = int(next((v for c, v in pairs if c == "70"), "0"))
            if len(xs) >= 2 and len(xs) == len(ys):
                closed = bool(flags & 1)
                pts = list(zip(xs, ys))
                area, perim = _polygon_area_perimeter(pts, closed)
                cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
                lwpolylines.append({
                    "layer": layer,
                    "pts": pts,
                    "closed": closed,
                    "area": area,
                    "perim": perim,
                    "cx": cx,
                    "cy": cy,
                })
                limit = len(pts) if closed else len(pts) - 1
                for k in range(limit):
                    x1, y1 = pts[k]
                    x2, y2 = pts[(k + 1) % len(pts)]
                    L = math.hypot(x2 - x1, y2 - y1)
                    if es_capa_carp:
                        if 0.30 <= L <= 6.0:
                            carp_segments.append({
                                "layer": layer,
                                "len": L,
                                "mx": (x1 + x2) * 0.5,
                                "my": (y1 + y2) * 0.5,
                            })
                    elif not es_capa_cota and 0.25 <= L <= 35.0:
                        wall_segments.append({
                            "layer": layer,
                            "is_poly": True,
                            "val": L,
                            "mx": (x1 + x2) * 0.5,
                            "my": (y1 + y2) * 0.5,
                            "p1": (x1, y1),
                            "p2": (x2, y2),
                        })

        elif etype == "LINE":
            x1_o = next((float(v) for c, v in pairs if c == "10"), None)
            y1_o = next((float(v) for c, v in pairs if c == "20"), None)
            x2_o = next((float(v) for c, v in pairs if c == "11"), None)
            y2_o = next((float(v) for c, v in pairs if c == "21"), None)
            if x1_o is not None and y1_o is not None and x2_o is not None and y2_o is not None:
                L = math.hypot(x2_o - x1_o, y2_o - y1_o)
                if es_capa_carp:
                    if 0.30 <= L <= 6.0:
                        carp_segments.append({
                            "layer": layer,
                            "len": L,
                            "mx": (x1_o + x2_o) * 0.5,
                            "my": (y1_o + y2_o) * 0.5,
                        })
                elif not es_capa_cota and 0.25 <= L <= 35.0:
                    wall_segments.append({
                        "layer": layer,
                        "is_poly": False,
                        "val": L,
                        "mx": (x1_o + x2_o) * 0.5,
                        "my": (y1_o + y2_o) * 0.5,
                        "p1": (x1_o, y1_o),
                        "p2": (x2_o, y2_o),
                    })

        elif etype == "DIMENSION":
            val = next((float(v) for c, v in pairs if c == "42"), None)
            x13_o = next((float(v) for c, v in pairs if c == "13"), None)
            y23_o = next((float(v) for c, v in pairs if c == "23"), None)
            x14_o = next((float(v) for c, v in pairs if c == "14"), None)
            y24_o = next((float(v) for c, v in pairs if c == "24"), None)
            if val is not None and x13_o is not None and y23_o is not None and x14_o is not None and y24_o is not None and 0.15 <= val <= 35.0:
                dimensions.append({
                    "layer": layer,
                    "val": val,
                    "mx": (x13_o + x14_o) * 0.5,
                    "my": (y23_o + y24_o) * 0.5,
                    "p1": (x13_o, y23_o),
                    "p2": (x14_o, y24_o),
                })

    labels, _shift = _detectar_vistas_duplicadas(labels_raw)

    # 1. Superficie útil total, alturas libres (h = ...) y recintos/dormitorios
    sup_total_rotulo: float | None = None
    alturas_detectadas: list[dict[str, Any]] = []
    sup_recintos_pts: list[dict[str, Any]] = []
    nombres_recintos: list[dict[str, Any]] = []
    dormitorios_detectados: list[str] = []

    for lb in labels:
        t = lb["text"]
        m_tot = _RE_SUP_TOTAL.search(t)
        if m_tot:
            sup_total_rotulo = float(m_tot.group(1).replace(",", "."))
            continue
        m_h = _RE_ALTURA.match(t)
        if m_h:
            hv = float(m_h.group(1).replace(",", "."))
            if 1.6 <= hv <= 6.0:
                alturas_detectadas.append({"val": hv, "x": lb["x"], "y": lb["y"]})
            continue
        m_s = _RE_SUP_INDIV.match(t)
        if m_s:
            sv = float(m_s.group(1).replace(",", "."))
            sup_recintos_pts.append({"val": sv, "x": lb["x"], "y": lb["y"], "layer": lb["layer"]})
            continue
        if "dormitorio" in t.lower() or re.match(r"^hab(?:\.|itaci[oó]n)?\s*\d*", t, re.IGNORECASE):
            dormitorios_detectados.append(t)
            nombres_recintos.append(lb)
        elif any(
            k in t.lower()
            for k in (
                "salón", "salon", "cocina", "baño", "bano", "aseo", "recibidor",
                "distribuidor", "pasillo", "comedor", "vestidor", "despacho",
                "terraza", "balcón", "balcon", "patio", "escalera", "tendedero",
            )
        ):
            nombres_recintos.append(lb)

    # Altura libre general: media de las alturas principales (>= 2.30 m)
    alturas_principales = [a["val"] for a in alturas_detectadas if a["val"] >= 2.30]
    if alturas_principales:
        altura_general = round(sum(alturas_principales) / len(alturas_principales), 2)
    elif alturas_detectadas:
        altura_general = round(max(a["val"] for a in alturas_detectadas), 2)
    else:
        altura_general = round(float(altura_libre_defecto_m), 2)

    # Emparejar estancias con sus áreas individuales `S = XX m²` (excluyendo cubiertas, suelos, ENH y exteriores)
    estancias: list[dict[str, Any]] = []
    for sp in sup_recintos_pts:
        if _match_layer_keywords(sp["layer"], capas_cfg["no_habitables"]):
            continue
        if sup_total_rotulo and abs(sp["val"] - sup_total_rotulo) < 0.05:
            continue
        if nombres_recintos:
            near_name = min(nombres_recintos, key=lambda nr: math.hypot(nr["x"] - sp["x"], nr["y"] - sp["y"]))
            dist_n = math.hypot(near_name["x"] - sp["x"], near_name["y"] - sp["y"])
            nom_est = near_name["text"] if dist_n <= 3.0 else "Estancia"
        else:
            nom_est = "Estancia"
        estancias.append({
            "nombre": nom_est,
            "superficie_m2": round(sp["val"], 2),
            "habitable": not _es_no_habitable(nom_est),
        })

    sup_sumada_hab = round(sum(e["superficie_m2"] for e in estancias if e["habitable"]), 2)
    superficie_util_final = sup_total_rotulo if sup_total_rotulo else (sup_sumada_hab if sup_sumada_hab > 0 else 0.0)

    # 2. Clasificar etiquetas de envolvente opaca (Fachadas, Cubiertas, Suelos, Particiones, Medianerías) y Huecos
    fachadas_lbs: list[dict[str, Any]] = []
    cubiertas_lbs: list[dict[str, Any]] = []
    suelos_lbs: list[dict[str, Any]] = []
    particiones_lbs: list[dict[str, Any]] = []
    medianerias_lbs: list[dict[str, Any]] = []
    huecos_lbs: list[dict[str, Any]] = []

    for lb in labels:
        t = lb["text"]
        lay_u = lb["layer"].upper()
        m_f = _RE_FACHADA.match(t)
        if m_f:
            ori = _MAP_ORIENTACION_CODIGO[m_f.group(1).upper()]
            fachadas_lbs.append({**lb, "orientacion": ori, "codigo": t})
            continue
        m_c = _RE_CUBIERTA.match(t)
        if m_c and (_match_layer_keywords(lay_u, capas_cfg["cubiertas"]) or t.upper().startswith("C")):
            cubiertas_lbs.append({**lb, "codigo": t})
            continue
        m_s = _RE_SUELO.match(t)
        if m_s and (_match_layer_keywords(lay_u, capas_cfg["suelos"]) or t.upper().startswith("S")):
            suelos_lbs.append({**lb, "codigo": t})
            continue
        m_med = _RE_MEDIANERIA.match(t)
        if m_med:
            ori_m = _MAP_ORIENTACION_CODIGO.get((m_med.group(1) or "").upper(), "")
            medianerias_lbs.append({**lb, "codigo": t, "orientacion": ori_m})
            continue
        m_p = _RE_PARTICION.match(t)
        if m_p:
            particiones_lbs.append({**lb, "codigo": t})
            continue
        m_h = _RE_HUECO.match(t)
        if m_h and (_match_layer_keywords(lay_u, capas_cfg["carpinterias"]) or m_h.group(1).upper() in ("V", "P")):
            if "STANDARD" in lay_u:
                continue
            tipo_h_cod = m_h.group(1).upper()
            ori_h = _MAP_ORIENTACION_CODIGO.get((m_h.group(2) or "").upper(), "")
            huecos_lbs.append({**lb, "codigo": t, "tipo_hueco_cod": tipo_h_cod, "orientacion": ori_h})

    # 3. Construir HUECOS primero (para poder verificar coherencia de longitud con su fachada padre)
    huecos_ce3x: list[dict[str, Any]] = []
    pendientes_confirmar: list[str] = []
    huecos_sin_altura: list[str] = []

    for hl in sorted(huecos_lbs, key=lambda d: d["codigo"]):
        # Buscar fachada padre: misma orientación primero, luego más cercana
        misma_ori = [f for f in fachadas_lbs if hl["orientacion"] and f["orientacion"] == hl["orientacion"]]
        pool_padres = misma_ori if misma_ori else fachadas_lbs
        padre_lb = (
            min(pool_padres, key=lambda f: math.hypot(f["x"] - hl["x"], f["y"] - hl["y"]))
            if pool_padres
            else None
        )
        nombre_padre = f"Fachada {padre_lb['codigo']}" if padre_lb else "Fachada Principal"
        ori_final = padre_lb["orientacion"] if padre_lb else (hl["orientacion"] or "Sur")

        # Ancho real desde segmentos en capa de carpinterías (o cota inline / DIMENSION más cercana)
        ancho_m: float | None = None
        alto_m: float | None = None
        origen_ancho = "estimado"

        m_inline = _RE_DIM_HUECO_INLINE.search(hl["text"])
        if m_inline:
            ancho_m = float(m_inline.group(1).replace(",", "."))
            alto_m = float(m_inline.group(2).replace(",", "."))
            origen_ancho = "texto_dxf"
        else:
            # Segmentos de carpintería cercanos (radio 1.5 m)
            near_segs = sorted(
                [
                    (math.hypot(s["mx"] - hl["x"], s["my"] - hl["y"]), s["len"])
                    for s in carp_segments
                    if math.hypot(s["mx"] - hl["x"], s["my"] - hl["y"]) <= 1.6
                ],
                key=lambda item: item[0],
            )
            if near_segs:
                # Entre los segmentos prácticamente equidistantes al más próximo (<= min_d + 0.03 m),
                # elegir el mayor para captar el ancho de hoja/hueco sin saltar al hueco vecino.
                min_d = near_segs[0][0]
                cercanos_banda = [L for d, L in near_segs if d <= min_d + 0.03]
                razonables = [L for L in cercanos_banda if L <= 3.2] or cercanos_banda
                ancho_m = round(max(razonables), 2)
                origen_ancho = "geometria_dxf_carpinterias"
            else:
                # Respaldo: DIMENSION muy cercana (< 0.8 m) y <= 3.0 m
                near_dims = sorted(
                    [
                        (math.hypot(dm["mx"] - hl["x"], dm["my"] - hl["y"]), dm["val"])
                        for dm in dimensions
                        if dm["val"] <= 3.0 and math.hypot(dm["mx"] - hl["x"], dm["my"] - hl["y"]) <= 0.9
                    ],
                    key=lambda item: item[0],
                )
                if near_dims:
                    ancho_m = round(near_dims[0][1], 2)
                    origen_ancho = "cota_dxf"

        if ancho_m is None:
            ancho_m = 0.90 if hl["tipo_hueco_cod"] == "P" else 1.20
            pendientes_confirmar.append(f"Ancho del hueco {hl['codigo']} (no detectado en geometría DXF)")

        if alto_m is None:
            alto_m = alto_puerta_defecto_m if hl["tipo_hueco_cod"] == "P" else alto_ventana_defecto_m
            huecos_sin_altura.append(hl["codigo"])

        huecos_ce3x.append({
            "nombre": f"Hueco {hl['codigo']}",
            "codigo_dxf": hl["codigo"],
            "cerramiento_asociado": nombre_padre,
            "orientacion": ori_final,
            "ancho_m": round(float(ancho_m), 2),
            "alto_m": round(float(alto_m), 2),
            "multiplicador": 1,
            "porc_marco": float(porc_marco_defecto),
            "tipo_vidrio": tipo_vidrio_defecto,
            "tipo_marco": tipo_marco_defecto,
            "patron_sombra": "Sin patrón",
            "origen_medicion": origen_ancho,
            "altura_orientativa": True if hl["codigo"] in huecos_sin_altura else False,
        })

    # 4. Construir CERRAMIENTOS OPACOS (Fachadas, Cubiertas, Suelos, Particiones)
    opacos_ce3x: list[dict[str, Any]] = []
    cadenas_dims = _agrupar_cadenas_dimensiones(dimensions)
    all_dims = [{**d, "es_cadena": False} for d in dimensions] + cadenas_dims
    modo_extraccion = "etiquetas_dxf" if fachadas_lbs else "geometria_contorno_fallback"

    # 4a. Fachadas (etiquetadas o fallback geométrico sobre contorno cerrado)
    norte_efec_final = float(norte_grados)
    dim_ew_m = 0.0
    dim_ns_m = 0.0
    marco_referencia_dxf = "vivienda_individual"
    coords_utm_dxf = False

    if fachadas_lbs:
        norte_efec = float(norte_grados) if norte_grados != 0.0 else _autodetectar_rotacion_plano(fachadas_lbs)
        norte_efec_final = norte_efec
        coords_utm_dxf = _coordenadas_son_utm(
            [float(f["x"]) for f in fachadas_lbs],
            [float(f["y"]) for f in fachadas_lbs],
        )
        pts_geo_fach = [_rotar_a_geografico(f["x"], f["y"], norte_grados=norte_efec) for f in fachadas_lbs]
        gx_min = min(p[0] for p in pts_geo_fach)
        gx_max = max(p[0] for p in pts_geo_fach)
        gy_min = min(p[1] for p in pts_geo_fach)
        gy_max = max(p[1] for p in pts_geo_fach)
        dim_ew_m = round(max(0.0, gx_max - gx_min), 2)
        dim_ns_m = round(max(0.0, gy_max - gy_min), 2)

        marco_aux = _detectar_marco_edificio_auxiliar(
            lwpolylines=lwpolylines,
            pts_geo_fach=pts_geo_fach,
            sup_ref=superficie_util_final,
            norte_efec=norte_efec,
        )
        if marco_aux is not None:
            ref_xmin, ref_ymin, ref_xmax, ref_ymax = marco_aux
            marco_referencia_dxf = "contorno_edificio_auxiliar"
        else:
            ref_xmin, ref_ymin, ref_xmax, ref_ymax = gx_min, gy_min, gx_max, gy_max
            if coords_utm_dxf:
                marco_referencia_dxf = "utm_georreferenciado"
        span_gx = max(1.0, ref_xmax - ref_xmin)
        span_gy = max(1.0, ref_ymax - ref_ymin)
        for fl in sorted(fachadas_lbs, key=lambda d: d["codigo"]):
            gx_f, gy_f = _rotar_a_geografico(fl["x"], fl["y"], norte_grados=norte_efec)
            u_rel = max(0.0, min(1.0, (gx_f - ref_xmin) / span_gx))
            v_rel = max(0.0, min(1.0, (gy_f - ref_ymin) / span_gy))
            nom_fach = f"Fachada {fl['codigo']}"
            h_local = altura_general
            if alturas_detectadas:
                near_h = min(alturas_detectadas, key=lambda a: math.hypot(a["x"] - fl["x"], a["y"] - fl["y"]))
                if math.hypot(near_h["x"] - fl["x"], near_h["y"] - fl["y"]) <= 2.2:
                    h_local = near_h["val"]

            # Filtrar DIMENSION cercanas al segmento p1-p2 y preferir orientación paralela al paño
            cand_raw = []
            for dm in all_dims:
                if not (0.50 <= dm["val"] <= 35.0):
                    continue
                d_seg = _dist_point_to_segment(fl["x"], fl["y"], dm["p1"], dm["p2"])
                if d_seg <= 2.6:
                    compat = _dim_compatible_orientacion(dm, fl["orientacion"], norte_grados=norte_efec)
                    cand_raw.append((d_seg, compat, dm))

            cand_compat = [item for item in cand_raw if item[1]]
            pool_dims = cand_compat if cand_compat else cand_raw
            # Preferir menor distancia al segmento; a igualdad de distancia (<0.2 m), preferir cadena si
            # ninguna otra etiqueta de fachada reclama el segundo tramo
            pool_dims.sort(key=lambda it: (round(it[0], 1), -1 if it[2].get("es_cadena") else 0, -it[2]["val"]))

            huecos_hijos = [h for h in huecos_ce3x if h["cerramiento_asociado"] == nom_fach]
            min_len_por_huecos = round(sum(h["ancho_m"] for h in huecos_hijos), 2)

            seg_cands = []
            for ws in wall_segments:
                ds_w = _dist_point_to_segment(fl["x"], fl["y"], ws["p1"], ws["p2"])
                if ds_w <= 1.2 and _dim_compatible_orientacion(ws, fl["orientacion"], norte_grados=norte_efec):
                    dmid_w = math.hypot(fl["x"] - ws["mx"], fl["y"] - ws["my"])
                    seg_cands.append((ds_w, dmid_w, ws))
            # Criterio superficie útil CE3X: si hay línea exterior y cara interior paralela (polilínea interior
            # o cara más corta del mismo paño a <= 0.45 m), priorizar la cara interior.
            seg_cands.sort(key=lambda it: (0 if (it[2].get("is_poly") and it[0] <= 0.85) else 1, round(it[0], 1), it[1], it[2]["val"]))

            long_m: float | None = None
            origen_long = "estimada"
            if pool_dims:
                compatibles = [(d, c, dm) for d, c, dm in pool_dims if dm["val"] + 0.15 >= min_len_por_huecos]
                if compatibles:
                    ds_dim, _, elegida = compatibles[0]
                    # Evitar que una cadena invada otra fachada etiquetada explícitamente
                    if elegida.get("es_cadena") and len(fachadas_lbs) > 1:
                        otras = [o for o in fachadas_lbs if o is not fl]
                        dist_a_otra = min(
                            _dist_point_to_segment(o["x"], o["y"], elegida["p1"], elegida["p2"])
                            for o in otras
                        )
                        if dist_a_otra < 1.2:
                            singles = [it for it in compatibles if not it[2].get("es_cadena")]
                            if singles:
                                ds_dim, _, elegida = singles[0]
                    long_m = round(elegida["val"], 2)
                    origen_long = "cota_dxf_cadena" if elegida.get("es_cadena") else "cota_dxf"
                    dmid_dim = math.hypot(fl["x"] - elegida["mx"], fl["y"] - elegida["my"])
                    # Si la cota DIMENSION más cercana se desborda hacia otra estancia (dmid alto)
                    # y bajo la etiqueta existe un segmento geométrico de paño más corto y centrado,
                    # priorizar el segmento real del cerramiento (ej. retranqueos sin cota propia).
                    seg_mejor = next(
                        (
                            (ds_w, dmid_w, ws)
                            for ds_w, dmid_w, ws in seg_cands
                            if ws["val"] >= max(0.35, min_len_por_huecos - 0.05)
                            and ds_w <= ds_dim + 0.15
                            and dmid_w < dmid_dim * 0.65
                            and ws["val"] < elegida["val"] * 0.65
                        ),
                        None,
                    )
                    if seg_mejor is not None:
                        long_m = round(seg_mejor[2]["val"], 2)
                        origen_long = "geometria_segmento_dxf"
                    else:
                        # Avisar si una cota única no-cadena coexiste con un subtramo paralelo acotado
                        # dentro de la misma alineación (posible encuentro con partición o patio sin cota propia).
                        ex1, ey1 = elegida["p1"]
                        ex2, ey2 = elegida["p2"]
                        eL = max(1e-6, math.hypot(ex2 - ex1, ey2 - ey1))
                        ux, uy = (ex2 - ex1) / eL, (ey2 - ey1) / eL
                        for _, _, dm_o in pool_dims:
                            if dm_o is elegida or dm_o.get("es_cadena"):
                                continue
                            if dm_o["val"] >= elegida["val"] * 0.80:
                                continue
                            dx_o, dy_o = dm_o["p2"][0] - dm_o["p1"][0], dm_o["p2"][1] - dm_o["p1"][1]
                            oL = max(1e-6, math.hypot(dx_o, dy_o))
                            if abs(ux * (dx_o / oL) + uy * (dy_o / oL)) >= 0.92:
                                d_axis = _dist_point_to_segment(dm_o["mx"], dm_o["my"], elegida["p1"], elegida["p2"])
                                if d_axis <= 0.40 and not elegida.get("es_cadena"):
                                    pendientes_confirmar.append(
                                        f"Verificar longitud exacta de {nom_fach}: la cota {long_m:.2f} m coexiste con un subtramo paralelo de {dm_o['val']:.2f} m sin cota propia de encuentro."
                                    )
                                    break
                else:
                    v0 = pool_dims[0][2]["val"]
                    v1 = pool_dims[1][2]["val"] if len(pool_dims) > 1 else 0.0
                    suma_top2 = round(v0 + v1, 2)
                    long_m = max(round(v0, 2), min_len_por_huecos) if suma_top2 > min_len_por_huecos * 2.2 else max(suma_top2, min_len_por_huecos)
                    origen_long = "cota_dxf_ajustada_huecos"
            elif seg_cands and any(it[2]["val"] + 0.10 >= min_len_por_huecos for it in seg_cands):
                ws_ok = next(it[2] for it in seg_cands if it[2]["val"] + 0.10 >= min_len_por_huecos)
                long_m = round(ws_ok["val"], 2)
                origen_long = "geometria_segmento_dxf"
            elif min_len_por_huecos > 0:
                long_m = round(min_len_por_huecos + 0.40, 2)
                origen_long = "inferida_por_huecos"
                pendientes_confirmar.append(f"Longitud exacta de {nom_fach} (no había cota DIMENSION junto a la etiqueta)")
            else:
                long_m = 3.0
                pendientes_confirmar.append(f"Longitud exacta de {nom_fach} (sin cota DXF cercana)")

            sup_opaco = round(long_m * h_local, 2)
            op_entry: dict[str, Any] = {
                "nombre": nom_fach,
                "codigo_dxf": fl["codigo"],
                "tipo": "Fachada",
                "orientacion": fl["orientacion"],
                "longitud_m": long_m,
                "altura_m": round(h_local, 2),
                "superficie_m2": sup_opaco,
                "modo_obtencion": "Por defecto",
                "patron_sombra": "Sin patrón",
                "origen_medicion": origen_long,
                "posicion_relativa_dxf": [round(u_rel, 3), round(v_rel, 3)],
            }
            if coords_utm_dxf:
                op_entry["punto_medio_utm_dxf"] = [round(float(fl["x"]), 3), round(float(fl["y"]), 3)]
            opacos_ce3x.append(op_entry)
    else:
        # Fallback geométrico agnóstico: extraer contorno exterior habitable de polilíneas cerradas
        cand_contorno = [
            p for p in lwpolylines
            if p["closed"] and p["area"] >= 8.0 and _match_layer_keywords(p["layer"], capas_cfg["fachadas"])
        ]
        if not cand_contorno:
            cand_contorno = [
                p for p in lwpolylines
                if p["closed"] and p["area"] >= 8.0 and not _match_layer_keywords(p["layer"], capas_cfg["no_habitables"])
            ]
        if not cand_contorno:
            cand_contorno = [p for p in lwpolylines if p["closed"] and p["area"] >= 8.0]

        if cand_contorno:
            contorno = max(cand_contorno, key=lambda p: p["area"])
            pts_c = contorno["pts"]
            if len(pts_c) >= 3:
                # Sentido de giro (área con signo): >0 CCW (exterior a la derecha), <0 CW (exterior a la izquierda)
                signed_a = sum(
                    pts_c[i][0] * pts_c[(i + 1) % len(pts_c)][1] - pts_c[(i + 1) % len(pts_c)][0] * pts_c[i][1]
                    for i in range(len(pts_c))
                )
                ccw = signed_a >= 0
                coords_utm_dxf = _coordenadas_son_utm(
                    [float(pt[0]) for pt in pts_c],
                    [float(pt[1]) for pt in pts_c],
                )
                pts_geo_c = [_rotar_a_geografico(pt[0], pt[1], norte_grados=norte_grados) for pt in pts_c]
                c_gxmin = min(p[0] for p in pts_geo_c)
                c_gxmax = max(p[0] for p in pts_geo_c)
                c_gymin = min(p[1] for p in pts_geo_c)
                c_gymax = max(p[1] for p in pts_geo_c)
                dim_ew_m = round(max(0.0, c_gxmax - c_gxmin), 2)
                dim_ns_m = round(max(0.0, c_gymax - c_gymin), 2)
                marco_aux_c = _detectar_marco_edificio_auxiliar(
                    lwpolylines=lwpolylines,
                    pts_geo_fach=pts_geo_c,
                    sup_ref=superficie_util_final or float(contorno["area"]),
                    norte_efec=norte_grados,
                )
                if marco_aux_c is not None:
                    ref_cxmin, ref_cymin, ref_cxmax, ref_cymax = marco_aux_c
                    marco_referencia_dxf = "contorno_edificio_auxiliar"
                else:
                    ref_cxmin, ref_cymin, ref_cxmax, ref_cymax = c_gxmin, c_gymin, c_gxmax, c_gymax
                    if coords_utm_dxf:
                        marco_referencia_dxf = "utm_georreferenciado"
                c_spanx = max(1.0, ref_cxmax - ref_cxmin)
                c_spany = max(1.0, ref_cymax - ref_cymin)
                usados_carp: set[int] = set()
                idx_fach = 0
                for k in range(len(pts_c)):
                    p1 = pts_c[k]
                    p2 = pts_c[(k + 1) % len(pts_c)]
                    dx_e, dy_e = p2[0] - p1[0], p2[1] - p1[1]
                    L_e = math.hypot(dx_e, dy_e)
                    if L_e < 0.30:
                        continue
                    idx_fach += 1
                    nx, ny = (dy_e / L_e, -dx_e / L_e) if ccw else (-dy_e / L_e, dx_e / L_e)
                    ori_e = _orientacion_desde_normal(nx, ny, norte_grados=norte_grados)
                    mid_raw_x, mid_raw_y = (p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5
                    gx_m, gy_m = _rotar_a_geografico(mid_raw_x, mid_raw_y, norte_grados=norte_grados)
                    u_c = max(0.0, min(1.0, (gx_m - ref_cxmin) / c_spanx))
                    v_c = max(0.0, min(1.0, (gy_m - ref_cymin) / c_spany))
                    nom_f = f"Fachada {ori_e} {idx_fach}"
                    op_fb: dict[str, Any] = {
                        "nombre": nom_f,
                        "codigo_dxf": f"F{ori_e[:1]}{idx_fach}",
                        "tipo": "Fachada",
                        "orientacion": ori_e,
                        "longitud_m": round(L_e, 2),
                        "altura_m": round(altura_general, 2),
                        "superficie_m2": round(L_e * altura_general, 2),
                        "modo_obtencion": "Por defecto",
                        "patron_sombra": "Sin patrón",
                        "origen_medicion": "geometria_contorno_dxf",
                        "posicion_relativa_dxf": [round(u_c, 3), round(v_c, 3)],
                    }
                    if coords_utm_dxf:
                        op_fb["punto_medio_utm_dxf"] = [round(mid_raw_x, 3), round(mid_raw_y, 3)]
                    opacos_ce3x.append(op_fb)
                    for s_idx, seg in enumerate(carp_segments):
                        if s_idx in usados_carp:
                            continue
                        if _dist_point_to_segment(seg["mx"], seg["my"], p1, p2) <= 0.80:
                            usados_carp.add(s_idx)
                            huecos_ce3x.append({
                                "nombre": f"Hueco V{len(huecos_ce3x) + 1}",
                                "codigo_dxf": f"V{len(huecos_ce3x) + 1}",
                                "cerramiento_asociado": nom_f,
                                "orientacion": ori_e,
                                "ancho_m": round(seg["len"], 2),
                                "alto_m": round(alto_ventana_defecto_m, 2),
                                "multiplicador": 1,
                                "porc_marco": float(porc_marco_defecto),
                                "tipo_vidrio": tipo_vidrio_defecto,
                                "tipo_marco": tipo_marco_defecto,
                                "patron_sombra": "Sin patrón",
                                "origen_medicion": "geometria_contorno_carpinterias",
                                "altura_orientativa": True,
                            })
                            huecos_sin_altura.append(f"V{len(huecos_ce3x)}")
            if superficie_util_final <= 0:
                area_neta_c, _, _ = _area_neta_con_islas(contorno, lwpolylines)
                superficie_util_final = round(area_neta_c, 2)

    # 4b. Cubiertas (polilínea cerrada en capa CUBIERTA descontando islas/patinillos, o texto cercano)
    cub_polys = [p for p in lwpolylines if p["closed"] and p["area"] >= 0.5 and _match_layer_keywords(p["layer"], capas_cfg["cubiertas"])]
    for cl in sorted(cubiertas_lbs, key=lambda d: d["codigo"]):
        area_cub: float | None = None
        origen_cub = "estimada"
        if cub_polys:
            containing = [p for p in cub_polys if _point_in_bbox(cl["x"], cl["y"], p["pts"], pad=1.0)]
            best_p = (
                max(containing, key=lambda p: p["area"])
                if containing
                else min(cub_polys, key=lambda p: math.hypot(p["cx"] - cl["x"], p["cy"] - cl["y"]))
            )
            area_neta_c, area_islas_c, num_islas_c = _area_neta_con_islas(best_p, lwpolylines)
            area_cub = round(area_neta_c, 2)
            origen_cub = "polilinea_dxf_cubiertas_con_islas" if num_islas_c > 0 else "polilinea_dxf_cubiertas"
        else:
            near_s = [
                (math.hypot(sp["x"] - cl["x"], sp["y"] - cl["y"]), sp["val"])
                for sp in sup_recintos_pts
                if math.hypot(sp["x"] - cl["x"], sp["y"] - cl["y"]) <= 3.0
            ]
            if near_s:
                area_cub = round(min(near_s, key=lambda t: t[0])[1], 2)
                origen_cub = "texto_dxf"
            elif superficie_util_final > 0:
                area_cub = superficie_util_final
                origen_cub = "superficie_util_planta"

        if area_cub and area_cub > 0:
            opacos_ce3x.append({
                "nombre": f"Cubierta {cl['codigo']}",
                "codigo_dxf": cl["codigo"],
                "tipo": "Cubierta",
                "orientacion": "Horizontal",
                "superficie_m2": area_cub,
                "modo_obtencion": "Por defecto",
                "patron_sombra": "Sin patrón",
                "origen_medicion": origen_cub,
            })

    # 4c. Suelos (polilínea cerrada en capa SUELO descontando islas, o texto cercano)
    suelo_polys = [p for p in lwpolylines if p["closed"] and p["area"] >= 0.05 and _match_layer_keywords(p["layer"], capas_cfg["suelos"])]
    for sl in sorted(suelos_lbs, key=lambda d: d["codigo"]):
        area_suelo: float | None = None
        origen_suelo = "estimada"
        if suelo_polys:
            best_p = min(suelo_polys, key=lambda p: math.hypot(p["cx"] - sl["x"], p["cy"] - sl["y"]))
            if math.hypot(best_p["cx"] - sl["x"], best_p["cy"] - sl["y"]) <= 6.0:
                area_neta_s, _, num_islas_s = _area_neta_con_islas(best_p, lwpolylines)
                area_suelo = round(area_neta_s, 2)
                origen_suelo = "polilinea_dxf_suelos_con_islas" if num_islas_s > 0 else "polilinea_dxf_suelos"
        if area_suelo and area_suelo > 0:
            opacos_ce3x.append({
                "nombre": f"Suelo {sl['codigo']}",
                "codigo_dxf": sl["codigo"],
                "tipo": "SueloAire" if area_suelo < 15.0 else "SueloTerreno",
                "orientacion": "Horizontal",
                "superficie_m2": area_suelo,
                "modo_obtencion": "Por defecto",
                "patron_sombra": "Sin patrón",
                "origen_medicion": origen_suelo,
            })

    # 4d. Particiones interiores etiquetadas (omitir PH* si existe Cubierta C* cubriendo el techo)
    tiene_cubierta = any(o["tipo"] == "Cubierta" for o in opacos_ce3x)
    for pl in sorted(particiones_lbs, key=lambda d: d["codigo"]):
        if tiene_cubierta and pl["codigo"].upper().startswith("PH"):
            continue
        near_dims = sorted(
            [
                (_dist_point_to_segment(pl["x"], pl["y"], dm["p1"], dm["p2"]), dm["val"])
                for dm in dimensions
                if 0.60 <= dm["val"] <= 25.0 and _dist_point_to_segment(pl["x"], pl["y"], dm["p1"], dm["p2"]) <= 2.5
            ],
            key=lambda item: item[0],
        )
        long_p = round(near_dims[0][1], 2) if near_dims else 3.0
        opacos_ce3x.append({
            "nombre": f"Partición {pl['codigo']}",
            "codigo_dxf": pl["codigo"],
            "tipo": "ParticionVertical",
            "orientacion": "Norte",
            "longitud_m": long_p,
            "altura_m": altura_general,
            "superficie_m2": round(long_p * altura_general, 2),
            "modo_obtencion": "Por defecto",
            "patron_sombra": "Sin patrón",
            "origen_medicion": "cota_dxf" if near_dims else "estimada",
        })

    # 4e. Medianerías adiabáticas detectadas (independientes para OBJ 4 o solapadas con fachadas)
    medianerias_dxf: list[dict[str, Any]] = []
    for ml in sorted(medianerias_lbs, key=lambda d: d["codigo"]):
        cand_m = []
        for dm in all_dims:
            if not (0.40 <= dm["val"] <= 35.0):
                continue
            ds_m = _dist_point_to_segment(ml["x"], ml["y"], dm["p1"], dm["p2"])
            if ds_m <= 2.5:
                compat_m = (
                    _dim_compatible_orientacion(dm, ml["orientacion"], norte_grados=norte_efec_final)
                    if ml.get("orientacion")
                    else True
                )
                cand_m.append((ds_m, compat_m, dm))
        cand_m_compat = [it for it in cand_m if it[1]]
        pool_m = cand_m_compat if cand_m_compat else cand_m
        pool_m.sort(key=lambda it: (round(it[0], 1), -1 if it[2].get("es_cadena") else 0, -it[2]["val"]))
        long_med = round(pool_m[0][2]["val"], 2) if pool_m else None
        if long_med is None and wall_segments:
            ws_m = [
                (
                    _dist_point_to_segment(ml["x"], ml["y"], ws["p1"], ws["p2"]),
                    ws["val"],
                )
                for ws in wall_segments
                if _dist_point_to_segment(ml["x"], ml["y"], ws["p1"], ws["p2"]) <= 1.5
                and (not ml.get("orientacion") or _dim_compatible_orientacion(ws, ml["orientacion"], norte_grados=norte_efec_final))
            ]
            if ws_m:
                long_med = round(min(ws_m, key=lambda it: it[0])[1], 2)

        solapada_con: str | None = None
        if fachadas_lbs:
            cercana_f = min(fachadas_lbs, key=lambda f: math.hypot(f["x"] - ml["x"], f["y"] - ml["y"]))
            dist_f = math.hypot(cercana_f["x"] - ml["x"], cercana_f["y"] - ml["y"])
            if dist_f <= 1.8 and (not ml.get("orientacion") or cercana_f["orientacion"] == ml["orientacion"]):
                solapada_con = f"Fachada {cercana_f['codigo']}"
                pendientes_confirmar.append(
                    f"Medianería {ml['codigo']} ({ml['orientacion'] or 'Adiabática'}) solapa con {solapada_con}: "
                    f"confirmar m² parciales de medianería para descontar de {solapada_con} y añadir como Medianería en CE3X."
                )

        entry_med: dict[str, Any] = {
            "codigo_dxf": ml["codigo"],
            "orientacion": ml["orientacion"] or "Adiabático",
            "longitud_m": long_med,
            "superficie_estimada_m2": round(long_med * altura_general, 2) if long_med else None,
        }
        if solapada_con:
            entry_med["solapada_con_fachada"] = solapada_con
        medianerias_dxf.append(entry_med)

    if huecos_sin_altura:
        pendientes_confirmar.append(
            f"Alturas de huecos no acotadas en planta 2D ({', '.join(huecos_sin_altura)}): "
            f"asignado valor orientativo ({alto_ventana_defecto_m} m ventanas / {alto_puerta_defecto_m} m puertas)."
        )
    pendientes_confirmar.append(
        "Confirmar composición constructiva (U conocida vs por defecto del año), tipo real de vidrio/marco y equipo térmico instalado."
    )

    orientaciones_fachadas = sorted({o["orientacion"] for o in opacos_ce3x if o["tipo"] == "Fachada"})
    longitudes_por_orientacion: dict[str, float] = {}
    for o in opacos_ce3x:
        if o.get("tipo") == "Fachada":
            ori_o = str(o.get("orientacion") or "")
            longitudes_por_orientacion[ori_o] = round(
                longitudes_por_orientacion.get(ori_o, 0.0) + float(o.get("longitud_m") or 0.0),
                2,
            )
    return {
        "valido": True,
        "archivo_dxf": os.path.abspath(ruta_dxf),
        "modo_extraccion": modo_extraccion,
        "capas_detectadas": sorted(capas_set),
        "superficie_util_m2": round(superficie_util_final, 2),
        "origen_superficie_util": "rotulo_dxf" if sup_total_rotulo else ("suma_recintos_habitables" if sup_sumada_hab > 0 else "contorno_dxf"),
        "altura_libre_m": altura_general,
        "alturas_detectadas_m": sorted({round(a["val"], 2) for a in alturas_detectadas}),
        "numero_dormitorios": len(dormitorios_detectados),
        "dormitorios_detectados": dormitorios_detectados,
        "estancias": estancias,
        "orientaciones_fachadas": orientaciones_fachadas,
        "longitudes_por_orientacion": longitudes_por_orientacion,
        "dimensiones_dxf_m": [dim_ew_m, dim_ns_m],
        "marco_referencia_dxf": marco_referencia_dxf,
        "coordenadas_utm_dxf": coords_utm_dxf,
        "norte_grados_aplicado": round(norte_efec_final, 2),
        "resumen": {
            "num_opacos": len(opacos_ce3x),
            "num_fachadas": sum(1 for o in opacos_ce3x if o["tipo"] == "Fachada"),
            "num_cubiertas": sum(1 for o in opacos_ce3x if o["tipo"] == "Cubierta"),
            "num_suelos": sum(1 for o in opacos_ce3x if "Suelo" in o["tipo"]),
            "num_huecos": len(huecos_ce3x),
            "num_medianerias_dxf": len(medianerias_dxf),
            "superficie_opacos_total_m2": round(sum(o["superficie_m2"] for o in opacos_ce3x), 2),
            "superficie_huecos_total_m2": round(sum(h["ancho_m"] * h["alto_m"] * h["multiplicador"] for h in huecos_ce3x), 2),
        },
        "opacos_ce3x": opacos_ce3x,
        "huecos_ce3x": huecos_ce3x,
        "medianerias_dxf": medianerias_dxf,
        "datos_pendientes_confirmar": pendientes_confirmar,
    }

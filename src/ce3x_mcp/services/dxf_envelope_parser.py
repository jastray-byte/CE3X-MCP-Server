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
_RE_PARTICION = re.compile(r"^(?:PI|PART|M|MED)\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_HUECO = re.compile(r"^([VPL])(NE|NO|NW|SE|SO|SW|N|S|E|O|W)?\s*[-_.]?\s*(\d+[A-Za-z]?)$", re.IGNORECASE)
_RE_SUP_TOTAL = re.compile(
    r"s\.?\s*[uú]til\s*(?:total)?\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m(?:2|²)?",
    re.IGNORECASE,
)
_RE_SUP_INDIV = re.compile(r"^s\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m(?:2|²)?$", re.IGNORECASE)
_RE_ALTURA = re.compile(r"^h\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m?$", re.IGNORECASE)
_RE_DIM_HUECO_INLINE = re.compile(r"(\d+(?:[.,]\d+)?)\s*[x×X]\s*(\d+(?:[.,]\d+)?)")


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
) -> dict[str, Any]:
    """
    Extrae la envolvente térmica geométrica real (cerramientos opacos, huecos/carpinterías,
    superficie útil habitable, alturas libres y número de dormitorios) de un plano DXF ASCII.

    Devuelve listas `opacos_ce3x` y `huecos_ce3x` listas para pasar a `inyectar_envolvente_real_en_cex`,
    junto con `datos_pendientes_confirmar` para todo parámetro que no figura en un plano 2D.
    """
    if not ruta_dxf or not os.path.exists(ruta_dxf):
        return {"valido": False, "error": f"Archivo DXF no encontrado: {ruta_dxf}"}

    try:
        entities = _parse_dxf_entities(ruta_dxf)
    except Exception as e:
        return {"valido": False, "error": f"No se pudo leer el DXF: {e!s}"}

    labels_raw: list[dict[str, Any]] = []
    lwpolylines: list[dict[str, Any]] = []
    carp_segments: list[dict[str, Any]] = []
    dimensions: list[dict[str, Any]] = []
    capas_set: set[str] = set()

    for etype, pairs in entities:
        layer = next((v for c, v in pairs if c == "8"), "0")
        capas_set.add(layer)
        lay_u = layer.upper()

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
                if "CARPINT" in lay_u or "HUECO" in lay_u or "VENTAN" in lay_u:
                    limit = len(pts) if closed else len(pts) - 1
                    for k in range(limit):
                        x1, y1 = pts[k]
                        x2, y2 = pts[(k + 1) % len(pts)]
                        L = math.hypot(x2 - x1, y2 - y1)
                        if 0.30 <= L <= 6.0:
                            carp_segments.append({
                                "layer": layer,
                                "len": L,
                                "mx": (x1 + x2) * 0.5,
                                "my": (y1 + y2) * 0.5,
                            })

        elif etype == "LINE" and ("CARPINT" in lay_u or "HUECO" in lay_u or "VENTAN" in lay_u):
            x1 = next((float(v) for c, v in pairs if c == "10"), None)
            y1 = next((float(v) for c, v in pairs if c == "20"), None)
            x2 = next((float(v) for c, v in pairs if c == "11"), None)
            y2 = next((float(v) for c, v in pairs if c == "21"), None)
            if None not in (x1, y1, x2, y2):
                L = math.hypot(x2 - x1, y2 - y1)
                if 0.30 <= L <= 6.0:
                    carp_segments.append({
                        "layer": layer,
                        "len": L,
                        "mx": (x1 + x2) * 0.5,
                        "my": (y1 + y2) * 0.5,
                    })

        elif etype == "DIMENSION":
            val = next((float(v) for c, v in pairs if c == "42"), None)
            x13 = next((float(v) for c, v in pairs if c == "13"), None)
            y23 = next((float(v) for c, v in pairs if c == "23"), None)
            x14 = next((float(v) for c, v in pairs if c == "14"), None)
            y24 = next((float(v) for c, v in pairs if c == "24"), None)
            if val is not None and None not in (x13, y23, x14, y24) and 0.15 <= val <= 35.0:
                dimensions.append({
                    "layer": layer,
                    "val": val,
                    "mx": (x13 + x14) * 0.5,
                    "my": (y23 + y24) * 0.5,
                    "p1": (x13, y23),
                    "p2": (x14, y24),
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

    # Emparejar estancias con sus áreas individuales `S = XX m²` (excluyendo cubiertas y exteriores)
    estancias: list[dict[str, Any]] = []
    for sp in sup_recintos_pts:
        if "CUBIERTA" in sp["layer"].upper() or "SUELO" in sp["layer"].upper():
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

    # 2. Clasificar etiquetas de envolvente opaca (Fachadas, Cubiertas, Suelos, Particiones) y Huecos
    fachadas_lbs: list[dict[str, Any]] = []
    cubiertas_lbs: list[dict[str, Any]] = []
    suelos_lbs: list[dict[str, Any]] = []
    particiones_lbs: list[dict[str, Any]] = []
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
        if m_c and ("CUBIERTA" in lay_u or t.upper().startswith("C")):
            cubiertas_lbs.append({**lb, "codigo": t})
            continue
        m_s = _RE_SUELO.match(t)
        if m_s and ("SUELO" in lay_u or t.upper().startswith("S")):
            suelos_lbs.append({**lb, "codigo": t})
            continue
        m_p = _RE_PARTICION.match(t)
        if m_p:
            particiones_lbs.append({**lb, "codigo": t})
            continue
        m_h = _RE_HUECO.match(t)
        if m_h and ("CARPINT" in lay_u or "HUECO" in lay_u or "VENTAN" in lay_u or m_h.group(1).upper() in ("V", "P")):
            # Evitar falsos positivos de texto de plano tipo 'P1' en cajetín si está lejos de la planta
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

    # 4a. Fachadas
    for fl in sorted(fachadas_lbs, key=lambda d: d["codigo"]):
        nom_fach = f"Fachada {fl['codigo']}"
        # Altura local cercana (ej. galería h=2,16 m a < 2.2 m) o altura general
        h_local = altura_general
        if alturas_detectadas:
            near_h = min(alturas_detectadas, key=lambda a: math.hypot(a["x"] - fl["x"], a["y"] - fl["y"]))
            if math.hypot(near_h["x"] - fl["x"], near_h["y"] - fl["y"]) <= 2.2:
                h_local = near_h["val"]

        # Longitud desde la cota DIMENSION más cercana a la etiqueta de fachada
        near_dims = sorted(
            [
                (math.hypot(dm["mx"] - fl["x"], dm["my"] - fl["y"]), dm["val"])
                for dm in dimensions
                if 0.60 <= dm["val"] <= 25.0 and math.hypot(dm["mx"] - fl["x"], dm["my"] - fl["y"]) <= 2.6
            ],
            key=lambda item: item[0],
        )
        # Suma de anchos de huecos hijos para garantizar coherencia geométrica (una fachada >= sus huecos)
        huecos_hijos = [h for h in huecos_ce3x if h["cerramiento_asociado"] == nom_fach]
        min_len_por_huecos = round(sum(h["ancho_m"] for h in huecos_hijos), 2)

        long_m: float | None = None
        origen_long = "estimada"
        if near_dims:
            # Preferir la cota más cercana que cubra los huecos hijos (con 0.15 m de tolerancia de obra)
            compatibles = [(d, v) for d, v in near_dims if v + 0.15 >= min_len_por_huecos]
            if compatibles:
                long_m = round(compatibles[0][1], 2)
                origen_long = "cota_dxf"
            else:
                # Si la fachada suma 2 cotas adyacentes (ej. dormitorio I + dormitorio ppal.)
                suma_top2 = round(near_dims[0][1] + (near_dims[1][1] if len(near_dims) > 1 else 0.0), 2)
                long_m = max(round(near_dims[0][1], 2), min_len_por_huecos) if suma_top2 > min_len_por_huecos * 2.2 else max(suma_top2, min_len_por_huecos)
                origen_long = "cota_dxf_ajustada_huecos"
        elif min_len_por_huecos > 0:
            long_m = round(min_len_por_huecos + 0.40, 2)
            origen_long = "inferida_por_huecos"
            pendientes_confirmar.append(f"Longitud exacta de {nom_fach} (no había cota DIMENSION junto a la etiqueta)")
        else:
            long_m = 3.0
            pendientes_confirmar.append(f"Longitud exacta de {nom_fach} (sin cota DXF cercana)")

        sup_opaco = round(long_m * h_local, 2)
        opacos_ce3x.append({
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
        })

    # 4b. Cubiertas (polilínea cerrada en capa CUBIERTA o texto S = ... cercano)
    cub_polys = [p for p in lwpolylines if p["closed"] and p["area"] >= 0.5 and "CUBIERTA" in p["layer"].upper()]
    for cl in sorted(cubiertas_lbs, key=lambda d: d["codigo"]):
        area_cub: float | None = None
        origen_cub = "estimada"
        # Buscar polilínea en capa CUBIERTA que contenga o sea más cercana a la etiqueta
        if cub_polys:
            containing = [p for p in cub_polys if _point_in_bbox(cl["x"], cl["y"], p["pts"], pad=1.0)]
            best_p = (
                min(containing, key=lambda p: math.hypot(p["cx"] - cl["x"], p["cy"] - cl["y"]))
                if containing
                else min(cub_polys, key=lambda p: math.hypot(p["cx"] - cl["x"], p["cy"] - cl["y"]))
            )
            area_cub = round(best_p["area"], 2)
            origen_cub = "polilinea_dxf_cubiertas"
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

    # 4c. Suelos (polilínea cerrada en capa SUELO o texto cercano)
    suelo_polys = [p for p in lwpolylines if p["closed"] and p["area"] >= 0.05 and "SUELO" in p["layer"].upper()]
    for sl in sorted(suelos_lbs, key=lambda d: d["codigo"]):
        area_suelo: float | None = None
        origen_suelo = "estimada"
        if suelo_polys:
            best_p = min(suelo_polys, key=lambda p: math.hypot(p["cx"] - sl["x"], p["cy"] - sl["y"]))
            if math.hypot(best_p["cx"] - sl["x"], best_p["cy"] - sl["y"]) <= 6.0:
                area_suelo = round(best_p["area"], 2)
                origen_suelo = "polilinea_dxf_suelos"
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

    # 4d. Particiones interiores / Medianeras etiquetadas
    for pl in sorted(particiones_lbs, key=lambda d: d["codigo"]):
        near_dims = sorted(
            [
                (math.hypot(dm["mx"] - pl["x"], dm["my"] - pl["y"]), dm["val"])
                for dm in dimensions
                if 0.60 <= dm["val"] <= 25.0 and math.hypot(dm["mx"] - pl["x"], dm["my"] - pl["y"]) <= 2.5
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

    if huecos_sin_altura:
        pendientes_confirmar.append(
            f"Alturas de huecos no acotadas en planta 2D ({', '.join(huecos_sin_altura)}): "
            f"asignado valor orientativo ({alto_ventana_defecto_m} m ventanas / {alto_puerta_defecto_m} m puertas)."
        )
    pendientes_confirmar.append(
        "Confirmar composición constructiva (U conocida vs por defecto del año), tipo real de vidrio/marco y equipo térmico instalado."
    )

    orientaciones_fachadas = sorted({o["orientacion"] for o in opacos_ce3x if o["tipo"] == "Fachada"})
    return {
        "valido": True,
        "archivo_dxf": os.path.abspath(ruta_dxf),
        "capas_detectadas": sorted(capas_set),
        "superficie_util_m2": round(superficie_util_final, 2),
        "origen_superficie_util": "rotulo_dxf" if sup_total_rotulo else "suma_recintos_habitables",
        "altura_libre_m": altura_general,
        "alturas_detectadas_m": sorted({round(a["val"], 2) for a in alturas_detectadas}),
        "numero_dormitorios": len(dormitorios_detectados),
        "dormitorios_detectados": dormitorios_detectados,
        "estancias": estancias,
        "orientaciones_fachadas": orientaciones_fachadas,
        "resumen": {
            "num_opacos": len(opacos_ce3x),
            "num_fachadas": sum(1 for o in opacos_ce3x if o["tipo"] == "Fachada"),
            "num_cubiertas": sum(1 for o in opacos_ce3x if o["tipo"] == "Cubierta"),
            "num_suelos": sum(1 for o in opacos_ce3x if "Suelo" in o["tipo"]),
            "num_huecos": len(huecos_ce3x),
            "superficie_opacos_total_m2": round(sum(o["superficie_m2"] for o in opacos_ce3x), 2),
            "superficie_huecos_total_m2": round(sum(h["ancho_m"] * h["alto_m"] * h["multiplicador"] for h in huecos_ce3x), 2),
        },
        "opacos_ce3x": opacos_ce3x,
        "huecos_ce3x": huecos_ce3x,
        "datos_pendientes_confirmar": pendientes_confirmar,
    }

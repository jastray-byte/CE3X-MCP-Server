"""
Serializador y constructor exacto de los Objetos 2 (Datos Administrativos) y 3 (Datos Generales)
para archivos nativos .cex de CE3X v3.2 (Python 2.7 / wxPython / Cython, pickle protocolo 0).

Elimina por completo las mutaciones frágiles por número de línea (`lines[N]`) y resuelve:
- Orden exacto de campos en OBJ 2 (29 elementos): Localidad/Provincia de edificio, cliente y técnico
  sin mezclar domicilios, Nombre/Apellidos vs Razón social, NIF vs CIF, Titulación habilitante
  oficial (`Arquitectura técnica o aparejadores`), Grado de protección y Uso del edificio.
- Campos reales completos en OBJ 3 (26 elementos): normativa vigente, tipo de edificio, provincia,
  localidad, zona climática, superficie útil RD 390/2021, superficie CTE DB-HE, altura libre,
  nº viviendas, nº plantas habitables, nº plantas sobre/bajo rasante, demanda diaria de ACS (l/día),
  ventilación (ren/h), masa particiones internas, ensayo Blower Door e imágenes embebidas reales.
- Generación automática de `Plano situación` (OBJ 3[18]) desde el servicio WMS oficial gratuito
  IGN PNOA (`OI.OrthoimageCoverage`) con superposición de la huella catastral (`BU.BuildingPart`),
  y reescalado automático de fotografía real de fachada para `Imagen edificio` (OBJ 3[17]) sin heredar
  jamás las imágenes de Pamplona de la plantilla.
"""

from __future__ import annotations

import base64
import io
import os
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageOps

from ce3x_mcp.services.envelope_codec import AsciiStr

IGN_PNOA_WMS_URL = "https://www.ign.es/wms-inspire/pnoa-ma"
PNOA_HEADERS = {"User-Agent": "CE3X-MCP-Server/1.9 (Certificacion Energetica Oficial)"}

# Titulaciones oficiales admitidas por el desplegable wx.Choice de CE3X v3.2 (Calculos/listadosWeb.pyd)
_TITULACIONES_OFICIALES: list[tuple[tuple[str, ...], str]] = [
    (
        (
            "arquitectura técnica",
            "arquitectura tecnica",
            "arquitecto técnico",
            "arquitecto tecnico",
            "aparejador",
            "ingeniero de edificación",
            "ingeniero de edificacion",
            "ingeniería de edificación",
            "ingenieria de edificacion",
        ),
        "Arquitectura técnica o aparejadores",
    ),
    (("arquitecto", "arquitectura"), "Arquitectura"),
    (("ingeniero industrial", "ingeniería industrial", "ingenieria industrial"), "Ingeniería Industrial"),
    (
        (
            "ingeniero técnico industrial",
            "ingeniero tecnico industrial",
            "ingeniería técnica industrial",
            "ingenieria tecnica industrial",
        ),
        "Ingeniería Técnica Industrial",
    ),
    (("ingeniero de caminos", "caminos, canales y puertos"), "Ingeniería de Caminos, Canales y Puertos"),
    (("ingeniero agrónomo", "ingeniero agronomo"), "Ingeniería Agrónoma"),
    (("ingeniero de minas",), "Ingeniería de Minas"),
    (("ingeniero naval",), "Ingeniería Naval y Oceánica"),
    (("ingeniero aeronáutico", "ingeniero aeronautico"), "Ingeniería Aeronáutica"),
    (("ingeniero de telecomunicación", "ingeniero de telecomunicacion"), "Ingeniería de Telecomunicación"),
    (("ingeniero de montes",), "Ingeniería de Montes"),
]

_USOS_EDIFICIO_VALIDOS = {
    "residencialprivado": "ResidencialPrivado",
    "residencial privado": "ResidencialPrivado",
    "residencialpublico": "ResidencialPublico",
    "residencial público": "ResidencialPublico",
    "residencial publico": "ResidencialPublico",
    "administrativo": "Administrativo",
    "comercial": "Comercial",
    "docente": "Docente",
    "sanitario": "Sanitario",
    "deportivo": "Deportivo",
    "cultural": "Cultural",
    "hotelero": "Residencial",
    "residencial": "Residencial",
}

_GRADOS_PROTECCION_VALIDOS = {
    "ninguna": "Ninguna",
    "integral": "Integral",
    "estructural": "Estructural",
    "ambiental": "Ambiental",
}

_MASAS_PARTICIONES_VALIDAS = {
    "ligera": "Ligera",
    "media": "Media",
    "pesada": "Pesada",
}


def _fmt_num(val: float, decimales: int = 2) -> str:
    txt = f"{float(val):.{decimales}f}"
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
    return txt or "0"


def normalizar_titulacion_ce3x(titulacion: str | None) -> str:
    """Devuelve la cadena exacta del desplegable `Titulación habilitante` de CE3X v3.2."""
    raw = (titulacion or "").strip()
    if not raw:
        return "Arquitectura técnica o aparejadores"
    low = raw.lower()
    for claves, oficial in _TITULACIONES_OFICIALES:
        for clave in claves:
            if clave in low:
                return oficial
    return raw


def normalizar_uso_edificio_ce3x(uso: str | None, tipo_edificio: str = "Vivienda Individual") -> str:
    """Devuelve el código interno oficial de `Uso edificio` (OBJ 2[28])."""
    if uso:
        low = uso.strip().lower()
        if low in _USOS_EDIFICIO_VALIDOS:
            return _USOS_EDIFICIO_VALIDOS[low]
    if "terciario" in (tipo_edificio or "").lower():
        return "Administrativo"
    return "ResidencialPrivado"


def normalizar_grado_proteccion_ce3x(grado: str | None) -> str:
    """Devuelve uno de los 4 valores válidos de `Grado de protección` (OBJ 2[26])."""
    if not grado:
        return "Ninguna"
    return _GRADOS_PROTECCION_VALIDOS.get(grado.strip().lower(), "Ninguna")


def normalizar_masa_particiones_ce3x(masa: str | None) -> str:
    """Devuelve 'Ligera', 'Media' o 'Pesada' para `Masa de las particiones internas` (OBJ 3[10])."""
    if not masa:
        return "Media"
    return _MASAS_PARTICIONES_VALIDAS.get(masa.strip().lower(), "Media")


def normalizar_tipo_edificio_ce3x(tipo_edificio: str | None) -> str:
    """Normaliza el tipo de edificio a los valores oficiales de CE3X v3.2."""
    if not tipo_edificio:
        return "Vivienda Individual"
    t_low = tipo_edificio.strip().lower()
    if "bloque" in t_low and "vivienda dentro" not in t_low:
        return "Bloque de Viviendas"
    if "unifamiliar" in t_low:
        return "Unifamiliar"
    if "terciario" in t_low:
        return "Edificio Terciario"
    return "Vivienda Individual"


def normativa_por_ano_ce3x(ano_construccion: int) -> str:
    """Devuelve la clave interna oficial de CE3X v3.2 según el año de construcción."""
    if ano_construccion < 1980:
        return "Anterior"
    if ano_construccion < 1998:
        return "NBE-CT-79"
    if ano_construccion < 2007:
        return "NBE-CT-79_aPartir1998"
    if ano_construccion < 2014:
        return "CTE 2006"
    return "CTE 2013"


def estimar_demanda_acs_por_defecto_ce3x(
    superficie_util_m2: float,
    tipo_edificio: str = "Vivienda Individual",
    numero_viviendas: int = 1,
) -> float:
    """
    Estima la demanda diaria de ACS (l/día a 60 °C) según CTE DB-HE 4 cuando el usuario
    no aporta un valor explícito.
    - Vivienda <= 70 m²: ~3 personas x 28 l/día = 84 l/día
    - Vivienda 70–120 m²: ~4 personas x 28 l/día = 112 l/día
    - Vivienda > 120 m²: ~5 personas x 28 l/día = 140 l/día
    """
    n_viv = max(1, int(numero_viviendas))
    sup_por_viv = max(15.0, float(superficie_util_m2) / n_viv)
    if "terciario" in (tipo_edificio or "").lower():
        return round(max(10.0, float(superficie_util_m2) * 0.5), 1)
    if sup_por_viv <= 50.0:
        personas_por_viv = 2.0
    elif sup_por_viv <= 85.0:
        personas_por_viv = 3.0
    elif sup_por_viv <= 130.0:
        personas_por_viv = 4.0
    else:
        personas_por_viv = 5.0
    return round(personas_por_viv * 28.0 * n_viv, 1)


# ==============================================================================
# IMÁGENES EMBEBIDAS PARA OBJ 3[17] (EDIFICIO) Y OBJ 3[18] (PLANO SITUACIÓN)
# ==============================================================================
def _pil_image_a_b64_png(im: Image.Image, alto_px: int = 134, ancho_max_px: int = 260) -> str:
    """Redimensiona manteniendo proporción al tamaño nativo CE3X (alto 134 px) y codifica a PNG base64."""
    im_rgb = im.convert("RGB")
    w, h = im_rgb.size
    if h <= 0 or w <= 0:
        return crear_imagen_limpia_b64()
    new_h = alto_px
    new_w = max(40, int(round(w * (new_h / float(h)))))
    if new_w > ancho_max_px:
        # Recorte centrado suave para no deformar ni exceder el contenedor wxPython de CE3X
        scale = ancho_max_px / float(new_w)
        im_resized = im_rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)
        left = (new_w - ancho_max_px) // 2
        im_final = im_resized.crop((left, 0, left + ancho_max_px, new_h))
        _ = scale
    else:
        im_final = im_rgb.resize((new_w, new_h), Image.Resampling.LANCZOS)

    bio = io.BytesIO()
    im_final.save(bio, format="PNG", optimize=True)
    return base64.b64encode(bio.getvalue()).decode("ascii")


def imagen_archivo_a_b64_ce3x(
    ruta_imagen: str,
    alto_px: int = 134,
    ancho_max_px: int = 260,
) -> str:
    """Lee una imagen local (JPG/PNG/WEBP), corrige su orientación EXIF y la devuelve como PNG base64 lista para OBJ 3[17]/[18]."""
    if not ruta_imagen or not os.path.exists(ruta_imagen):
        raise FileNotFoundError(f"Imagen no encontrada: {ruta_imagen}")
    with Image.open(ruta_imagen) as im:
        im_upright = ImageOps.exif_transpose(im) or im
        return _pil_image_a_b64_png(im_upright, alto_px=alto_px, ancho_max_px=ancho_max_px)


def crear_imagen_limpia_b64(ancho_px: int = 200, alto_px: int = 134, etiqueta: str = "") -> str:
    """
    Genera una tarjeta PNG neutra limpia (sin imágenes heredadas de Pamplona) cuando no se aporta
    fotografía o plano de situación.
    """
    im = Image.new("RGB", (ancho_px, alto_px), (247, 247, 245))
    draw = ImageDraw.Draw(im)
    draw.rectangle([0, 0, ancho_px - 1, alto_px - 1], outline=(18, 77, 94), width=2)
    draw.rectangle([0, 0, ancho_px - 1, 6], fill=(116, 150, 80))
    if etiqueta:
        tw = draw.textlength(etiqueta)
        draw.text(((ancho_px - tw) / 2.0, alto_px / 2.0 - 6), etiqueta, fill=(100, 108, 114))
    bio = io.BytesIO()
    im.save(bio, format="PNG", optimize=True)
    return base64.b64encode(bio.getvalue()).decode("ascii")


def descargar_plano_situacion_pnoa_b64(
    referencia_catastral: str,
    radio_m: float = 65.0,
    ancho_px: int = 212,
    alto_px: int = 134,
    usar_cache: bool = True,
) -> str | None:
    """
    Genera automáticamente el `Plano situación` (OBJ 3[18]) a partir de la ortofoto oficial
    gratuita IGN PNOA (`OI.OrthoimageCoverage`) centrada en la parcela catastral, dibujando el
    contorno real del edificio desde Catastro INSPIRE (`BU.BuildingPart`) si está disponible.
    """
    rc14 = (referencia_catastral or "").strip().upper()[:14]
    if len(rc14) < 14:
        return None

    cache_key = f"{rc14}|r={int(round(radio_m))}|{ancho_px}x{alto_px}"
    if usar_cache:
        from ce3x_mcp.services.cache_manager import obtener_de_cache
        cached = obtener_de_cache("pnoa_situacion", cache_key)
        if isinstance(cached, dict) and cached.get("png_b64"):
            return str(cached["png_b64"])

    from ce3x_mcp.services.shadow_engine import (
        descargar_edificios_catastro_wfs,
        refcat_a_coordenadas_oficiales,
    )

    try:
        coords = refcat_a_coordenadas_oficiales(rc14, usar_cache=usar_cache)
    except Exception:
        return None

    x_c, y_c = float(coords["x_utm"]), float(coords["y_utm"])
    epsg_utm = int(coords["epsg_utm"])
    aspect = ancho_px / float(alto_px)
    half_y = float(radio_m)
    half_x = half_y * aspect
    xmin, ymin, xmax, ymax = x_c - half_x, y_c - half_y, x_c + half_x, y_c + half_y

    # Descarga a 2x para supermuestreo nítido de la huella catastral
    w2, h2 = ancho_px * 2, alto_px * 2
    try:
        resp = requests.get(
            IGN_PNOA_WMS_URL,
            params={
                "SERVICE": "WMS",
                "VERSION": "1.3.0",
                "REQUEST": "GetMap",
                "LAYERS": "OI.OrthoimageCoverage",
                "STYLES": "",
                "CRS": f"EPSG:{epsg_utm}",
                "BBOX": f"{xmin:.2f},{ymin:.2f},{xmax:.2f},{ymax:.2f}",
                "WIDTH": str(w2),
                "HEIGHT": str(h2),
                "FORMAT": "image/jpeg",
            },
            headers=PNOA_HEADERS,
            timeout=25,
        )
        resp.raise_for_status()
        if "image" not in resp.headers.get("Content-Type", "").lower():
            return None
        im = Image.open(io.BytesIO(resp.content)).convert("RGBA")
    except Exception:
        return None

    # Superponer huella real de la parcela desde Catastro INSPIRE BU
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def to_px(px_utm: float, py_utm: float) -> tuple[float, float]:
        u = (px_utm - xmin) / max(1e-6, xmax - xmin) * w2
        v = (ymax - py_utm) / max(1e-6, ymax - ymin) * h2
        return (u, v)

    drew_footprint = False
    try:
        parts = descargar_edificios_catastro_wfs(
            x_c - 45.0, y_c - 45.0, x_c + 45.0, y_c + 45.0, epsg_utm=epsg_utm
        )
        own_parts = [p for p in parts if p.get("refcat") == rc14]
        for bp in own_parts:
            pts = [to_px(px, py) for px, py in bp.get("ring", [])]
            if len(pts) >= 3:
                draw.polygon(pts, fill=(116, 150, 80, 95), outline=(255, 255, 255, 235))
                draw.line(pts + [pts[0]], fill=(18, 77, 94, 255), width=4)
                draw.line(pts + [pts[0]], fill=(140, 220, 90, 255), width=2)
                drew_footprint = True
    except Exception:
        pass

    # Marcador central y flecha Norte discreta
    cx_px, cy_px = to_px(x_c, y_c)
    if not drew_footprint:
        r_mark = 10
        draw.ellipse(
            [cx_px - r_mark, cy_px - r_mark, cx_px + r_mark, cy_px + r_mark],
            fill=(116, 150, 80, 210),
            outline=(255, 255, 255, 255),
            width=3,
        )
    # Brújula Norte en esquina superior derecha
    nx, ny = w2 - 26, 26
    draw.ellipse([nx - 16, ny - 16, nx + 16, ny + 16], fill=(18, 77, 94, 200), outline=(255, 255, 255, 230), width=2)
    draw.polygon([(nx, ny - 10), (nx - 5, ny + 6), (nx, ny + 2), (nx + 5, ny + 6)], fill=(255, 255, 255, 245))

    combined = Image.alpha_composite(im, overlay).convert("RGB")
    final_im = combined.resize((ancho_px, alto_px), Image.Resampling.LANCZOS)
    bio = io.BytesIO()
    final_im.save(bio, format="PNG", optimize=True)
    b64 = base64.b64encode(bio.getvalue()).decode("ascii")

    if usar_cache:
        from ce3x_mcp.services.cache_manager import guardar_en_cache
        guardar_en_cache("pnoa_situacion", cache_key, {"png_b64": b64}, ttl_segundos=2592000.0)
    return b64


# ==============================================================================
# CONSTRUCTORES EXACTOS DE OBJ 2 (29 ITEMS) Y OBJ 3 (26 ITEMS)
# ==============================================================================
def construir_obj2_datos_administrativos(
    nombre_edificio: str,
    direccion: str,
    municipio: str,
    provincia: str,
    codigo_postal: str,
    referencia_catastral: str | list[str],
    nombre_tecnico: str,
    nif_tecnico: str,
    titulacion: str,
    domicilio_tecnico: str,
    municipio_tecnico: str,
    provincia_tecnico: str,
    codigo_postal_tecnico: str,
    telefono_tecnico: str,
    email_tecnico: str,
    razon_social: str | None = None,
    cif_empresa: str | None = None,
    nombre_cliente: str | None = None,
    contacto_cliente: str = "",
    direccion_cliente: str | None = None,
    municipio_cliente: str | None = None,
    provincia_cliente: str | None = None,
    codigo_postal_cliente: str | None = None,
    telefono_cliente: str | None = None,
    email_cliente: str | None = None,
    grado_proteccion: str = "Ninguna",
    uso_edificio: str | None = None,
    tipo_edificio: str = "Vivienda Individual",
    normalizar_provincia_fn: Any = None,
    normalizar_localidad_fn: Any = None,
) -> list[Any]:
    """
    Construye la lista exacta de 29 elementos de OBJ 2 (Datos Administrativos) de CE3X v3.2.
    """
    prov_edif = normalizar_provincia_fn(provincia) if normalizar_provincia_fn else (provincia or "A Coruña").strip()
    mun_edif_raw = (municipio or prov_edif).strip()
    loc_edif = (
        normalizar_localidad_fn(mun_edif_raw, prov_edif) if normalizar_localidad_fn else mun_edif_raw
    )
    loc_edif_otro = mun_edif_raw if loc_edif == "Otro" else ""

    # Lista de referencias catastrales
    if isinstance(referencia_catastral, list):
        rcs = [str(r).strip().upper() for r in referencia_catastral if str(r).strip()]
    else:
        rc_s = str(referencia_catastral or "").strip().upper()
        rcs = [rc_s] if rc_s else [""]

    # Datos cliente (por defecto hereda localización del EDIFICIO, nunca la del técnico)
    cli_nom = (nombre_cliente or "").strip()
    cli_dir = (direccion_cliente or direccion or "").strip()
    cli_mun = (municipio_cliente or mun_edif_raw).strip()
    cli_prov = (
        normalizar_provincia_fn(provincia_cliente)
        if (provincia_cliente and normalizar_provincia_fn)
        else (provincia_cliente.strip() if provincia_cliente else prov_edif)
    )
    cli_cp = (codigo_postal_cliente or codigo_postal or "").strip()
    cli_tel = (telefono_cliente or "").strip()
    cli_mail = (email_cliente or "").strip()

    # Datos técnico
    tec_nom = (nombre_tecnico or "").strip()
    tec_razon = (razon_social or tec_nom).strip()
    tec_nif = (nif_tecnico or "").strip()
    tec_cif = (cif_empresa or tec_nif).strip()
    tec_prov = (
        normalizar_provincia_fn(provincia_tecnico)
        if (provincia_tecnico and normalizar_provincia_fn)
        else (provincia_tecnico or prov_edif).strip()
    )
    tec_mun = (municipio_tecnico or "").strip()
    tec_cp = (codigo_postal_tecnico or "").strip()
    tec_tit = normalizar_titulacion_ce3x(titulacion)

    return [
        str(nombre_edificio or "").strip(),             # [0] Nombre edificio
        str(direccion or "").strip(),                   # [1] Dirección edificio
        loc_edif,                                       # [2] Localidad edificio (wx.Choice)
        prov_edif,                                      # [3] Provincia edificio (wx.Choice)
        loc_edif_otro,                                  # [4] Localidad edificio 'Otro' texto libre
        cli_nom,                                        # [5] Nombre o razón social cliente
        str(contacto_cliente or "").strip(),            # [6] Persona de contacto cliente
        cli_dir,                                        # [7] Dirección cliente
        cli_tel,                                        # [8] Teléfono cliente
        cli_mail,                                       # [9] Email cliente
        tec_nom,                                        # [10] Nombre y Apellidos técnico
        tec_razon,                                      # [11] Razón social empresa
        str(telefono_tecnico or "").strip(),            # [12] Teléfono técnico
        str(email_tecnico or "").strip(),               # [13] Email técnico
        str(codigo_postal or "").strip(),               # [14] CP edificio
        rcs,                                            # [15] Referencias Catastrales
        cli_mun,                                        # [16] Localidad cliente
        cli_prov,                                       # [17] Provincia cliente
        cli_cp,                                         # [18] CP cliente
        tec_nif,                                        # [19] NIF / NIE técnico
        tec_cif,                                        # [20] CIF empresa
        str(domicilio_tecnico or "").strip(),           # [21] Dirección técnico
        tec_prov,                                       # [22] Provincia técnico
        tec_mun,                                        # [23] Localidad técnico
        tec_cp,                                         # [24] CP técnico
        tec_tit,                                        # [25] Titulación habilitante
        normalizar_grado_proteccion_ce3x(grado_proteccion),  # [26] Grado protección
        [],                                             # [27] Lista auxiliar CE3X
        normalizar_uso_edificio_ce3x(uso_edificio, tipo_edificio),  # [28] Uso edificio
    ]


def construir_obj3_datos_generales(
    ano_construccion: int,
    tipo_edificio: str,
    provincia: str,
    municipio: str,
    zona_climatica: str,
    superficie_util: float,
    altura_libre: float = 2.6,
    numero_plantas_habitables: int = 1,
    plantas_sobre_rasante: int = 1,
    plantas_bajo_rasante: int = 0,
    numero_viviendas: int = 1,
    demanda_acs_l_dia: float | None = None,
    masa_particiones: str = "Media",
    ventilacion_ren_h: float = 0.63,
    ensayo_estanqueidad: bool = False,
    n50_ren_h: float | None = None,
    superficie_calculo_cte: float | None = None,
    imagen_edificio_b64: str | None = None,
    plano_situacion_b64: str | None = None,
    normativa_forzada: str | None = None,
    normalizar_provincia_fn: Any = None,
    normalizar_localidad_fn: Any = None,
) -> list[Any]:
    """
    Construye la lista exacta de 26 elementos de OBJ 3 (Datos Generales) de CE3X v3.2.
    """
    tipo_norm = normalizar_tipo_edificio_ce3x(tipo_edificio)
    norm_str = (normativa_forzada or normativa_por_ano_ce3x(int(ano_construccion))).strip()
    prov_norm = normalizar_provincia_fn(provincia) if normalizar_provincia_fn else (provincia or "A Coruña").strip()
    mun_raw = (municipio or prov_norm).strip()
    loc_norm = normalizar_localidad_fn(mun_raw, prov_norm) if normalizar_localidad_fn else mun_raw
    zc_norm = (zona_climatica or "C1").strip().upper()

    sup_u = max(1.0, float(superficie_util))
    sup_cte = max(1.0, float(superficie_calculo_cte)) if superficie_calculo_cte else sup_u
    alt_str = _fmt_num(max(1.5, float(altura_libre)), 2)
    n_hab = max(1, int(numero_plantas_habitables))
    n_sobre = max(1, int(plantas_sobre_rasante))
    n_bajo = max(0, int(plantas_bajo_rasante))
    n_viv = max(1, int(numero_viviendas))

    acs_val = (
        float(demanda_acs_l_dia)
        if demanda_acs_l_dia is not None and float(demanda_acs_l_dia) >= 0.0
        else estimar_demanda_acs_por_defecto_ce3x(sup_u, tipo_norm, n_viv)
    )
    vent_val = max(0.0, float(ventilacion_ren_h))

    img_edif = imagen_edificio_b64 or crear_imagen_limpia_b64(200, 134, "Sin imagen edificio")
    img_sit = plano_situacion_b64 or crear_imagen_limpia_b64(212, 134, "Sin plano situacion")

    n50_str = _fmt_num(float(n50_ren_h), 2) if (ensayo_estanqueidad and n50_ren_h is not None) else ""
    extra_terciario = "Edificio completo" if tipo_norm == "Edificio Terciario" else ""

    return [
        norm_str,                                       # [0] Normativa vigente
        tipo_norm,                                      # [1] Tipo de edificio
        prov_norm,                                      # [2] Provincia
        loc_norm,                                       # [3] Localidad
        zc_norm,                                        # [4] Zona climática
        "II",                                           # [5] Subclasificación interna CE3X
        _fmt_num(sup_u, 2),                             # [6] Superficie Útil (RD 390/2021)
        alt_str,                                        # [7] Altura libre de planta (m)
        str(n_hab),                                     # [8] Número de plantas habitables
        _fmt_num(acs_val, 1),                           # [9] Demanda diaria de ACS (l/día)
        normalizar_masa_particiones_ce3x(masa_particiones),  # [10] Masa particiones internas
        bool(ensayo_estanqueidad),                      # [11] Se ha ensayado estanqueidad
        n50_str,                                        # [12] Valor n50 si ensayado
        [False, "", ""],                                # [13] Parámetros auxiliares ensayo
        False,                                          # [14] Flag auxiliar CE3X
        AsciiStr("W"),                                  # [15] Unidad interna CE3X ('W')
        _fmt_num(vent_val, 2),                          # [16] Ventilación del inmueble (ren/h)
        AsciiStr(img_edif),                             # [17] Imagen edificio (PNG base64)
        AsciiStr(img_sit),                              # [18] Plano situación (PNG base64)
        str(int(ano_construccion)),                     # [19] Año construcción
        extra_terciario,                                # [20] Uso terciario / vacío en residencial
        mun_raw if loc_norm == "Otro" else "",          # [21] Localidad 'Otro' texto libre
        _fmt_num(sup_cte, 2),                           # [22] Superficie cálculo CTE DB-HE
        str(n_viv),                                     # [23] Nº viviendas / unidades de uso
        str(n_bajo),                                    # [24] Número de plantas bajo rasante
        str(n_sobre),                                   # [25] Número de plantas sobre rasante
    ]

"""
Motor de Patrones de Sombras Reales para CE3X v3.2 (Nivel 2).

Calcula perfiles reales de obstáculos remotos 360° a partir de fuentes oficiales
y gratuitas de la Administración:
- Sede Electrónica del Catastro (OVC Consulta_CPMRC): coordenadas oficiales EPSG:4326 y EPSG:258xx.
- Catastro INSPIRE WFS (BU.BuildingPart): huellas edificatorias exactas y plantas sobre rasante (toda España territorio común).
- IDEG Xunta de Galicia (Mdt2_PNOA09_10 ImageServer): malla real de elevación del terreno a 2 m (Galicia).

Genera:
1. Polígonos cuadriláteros nativos CE3X en convenio exacto (Acimut -180..+180 con 0=Sur, -90=Este, +90=Oeste; Elevación 0..90).
2. Matriz oficial de 48 sectores de sombreamiento (0..100%) mediante intersección geométrica exacta con Shapely
   sobre la carta solar de 4 bandas estacionales (10 + 12 + 12 + 14 = 48 celdas, Península lat 39.5° / Canarias lat 28.0°).
3. Lámina gráfica de Carta Solar CE3X en PNG (auditable ante el registro autonómico / INEGA).
"""

from __future__ import annotations

import base64
import io
import math
import os
import re
import zlib
from typing import Any, Sequence

import defusedxml.ElementTree as ET
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

_NORMALES_FACHADA: dict[str, tuple[float, float]] = {
    "N": (0.0, 1.0),
    "NORTE": (0.0, 1.0),
    "S": (0.0, -1.0),
    "SUR": (0.0, -1.0),
    "E": (1.0, 0.0),
    "ESTE": (1.0, 0.0),
    "O": (-1.0, 0.0),
    "W": (-1.0, 0.0),
    "OESTE": (-1.0, 0.0),
    "NE": (0.70710678, 0.70710678),
    "NORESTE": (0.70710678, 0.70710678),
    "NO": (-0.70710678, 0.70710678),
    "NW": (-0.70710678, 0.70710678),
    "NOROESTE": (-0.70710678, 0.70710678),
    "SE": (0.70710678, -0.70710678),
    "SURESTE": (0.70710678, -0.70710678),
    "SO": (-0.70710678, -0.70710678),
    "SW": (-0.70710678, -0.70710678),
    "SUROESTE": (-0.70710678, -0.70710678),
}

_NOMBRE_FACHADA_CANONICO: dict[str, str] = {
    "N": "Norte",
    "NORTE": "Norte",
    "S": "Sur",
    "SUR": "Sur",
    "E": "Este",
    "ESTE": "Este",
    "O": "Oeste",
    "W": "Oeste",
    "OESTE": "Oeste",
    "NE": "NE",
    "NORESTE": "NE",
    "NO": "NO",
    "NW": "NO",
    "NOROESTE": "NO",
    "SE": "SE",
    "SURESTE": "SE",
    "SO": "SO",
    "SW": "SO",
    "SUROESTE": "SO",
    "CENTRO": "Centro",
}

IDEG_MDT2_URL = "https://ideg.xunta.gal/servizos/rest/services/Elevacions/Mdt2_PNOA09_10/ImageServer/exportImage"
IGN_WCS_MDT_URL = "https://servicios.idee.es/wcs-inspire/mdt"
IGN_MDSN_WCS_URL = "https://wcs-mds.idee.es/mds"
CATASTRO_WFS_BU = "https://ovc.catastro.meh.es/INSPIRE/wfsBU.aspx"
CATASTRO_COORD_URL = "https://ovc.catastro.meh.es/ovcservweb/ovcswlocalizacionrc/ovccoordenadas.asmx/Consulta_CPMRC"
HEADERS = {"User-Agent": "CE3X-MCP-Server/1.6 (Certificacion Energetica Oficial)"}

# Estructura oficial de las 48 celdas de la Carta Solar CE3X v3.2:
# 4 bandas de declinación (21 Dic -> Feb/Oct -> Mar/Sep -> Abr/Ago -> 21 Jun)
# con 10 + 12 + 12 + 14 = 48 celdas (pares mañana/tarde simétricos desde las 12:00).
_DECL_EDGES = (-23.45, -11.725, 0.0, 11.725, 23.45)
_BAND_HOURS = (
    ((11, 12), (10, 11), (9, 10), (8, 9), (7, 8)),                         # Banda 0: 10 celdas (0..9)
    ((11, 12), (10, 11), (9, 10), (8, 9), (7, 8), (6, 7)),                 # Banda 1: 12 celdas (10..21)
    ((11, 12), (10, 11), (9, 10), (8, 9), (7, 8), (6, 7)),                 # Banda 2: 12 celdas (22..33)
    ((11, 12), (10, 11), (9, 10), (8, 9), (7, 8), (6, 7), (5, 6)),         # Banda 3: 14 celdas (34..47)
)

_CACHED_CELL_POLYS: dict[bool, list[Polygon]] = {}


# ==============================================================================
# 1. COORDENADAS CATASTRALES OFICIALES Y DETECCIÓN DE HUSO UTM (TODA ESPAÑA)
# ==============================================================================
def _consultar_ovc_coordenadas(rc14: str, srs: str) -> tuple[float, float, str]:
    resp = requests.get(
        CATASTRO_COORD_URL,
        params={"Provincia": "", "Municipio": "", "SRS": srs, "RC": rc14},
        headers=HEADERS,
        timeout=20,
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.content)  # nosec B314
    xcen: float | None = None
    ycen: float | None = None
    ldt = ""
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "xcen" and el.text:
            xcen = float(el.text.strip())
        elif tag == "ycen" and el.text:
            ycen = float(el.text.strip())
        elif tag == "ldt" and el.text:
            ldt = el.text.strip()
    if xcen is None or ycen is None:
        raise ValueError(f"Catastro OVC no devolvió coordenadas {srs} para la referencia '{rc14}'.")
    return xcen, ycen, ldt


def refcat_a_coordenadas_oficiales(referencia_catastral: str, usar_cache: bool = True) -> dict[str, Any]:
    """Obtiene lat/lon (EPSG:4326) y UTM proyectado (EPSG:25828/29/30/31) desde Catastro OVC (con caché SQLite 30 días)."""
    rc14 = referencia_catastral.strip().upper()[:14]
    if len(rc14) < 14:
        raise ValueError(f"Referencia catastral inválida (se requieren al menos 14 caracteres): '{referencia_catastral}'")

    if usar_cache:
        from ce3x_mcp.services.cache_manager import obtener_de_cache
        cached = obtener_de_cache("catastro_coords", rc14)
        if cached:
            return cached

    lon, lat, direccion = _consultar_ovc_coordenadas(rc14, "EPSG:4326")
    es_canarias = lat < 31.0
    if es_canarias:
        epsg_utm = 25828
    elif lon < -6.0:
        epsg_utm = 25829
    elif lon < 0.0:
        epsg_utm = 25830
    else:
        epsg_utm = 25831

    x_utm, y_utm, dir_utm = _consultar_ovc_coordenadas(rc14, f"EPSG:{epsg_utm}")
    en_galicia = (41.75 <= lat <= 43.85) and (-9.35 <= lon <= -6.70)
    res = {
        "refcat_14": rc14,
        "direccion": direccion or dir_utm or rc14,
        "latitud": round(lat, 6),
        "longitud": round(lon, 6),
        "epsg_utm": epsg_utm,
        "x_utm": x_utm,
        "y_utm": y_utm,
        "es_canarias": es_canarias,
        "en_galicia": en_galicia,
    }
    if usar_cache:
        from ce3x_mcp.services.cache_manager import guardar_en_cache
        guardar_en_cache("catastro_coords", rc14, res, ttl_segundos=2592000.0)
    return res


def _empaquetar_mdt_para_cache(mdt: dict[str, Any]) -> dict[str, Any]:
    arr = np.asarray(mdt["grid"], dtype=np.float32)
    comp = zlib.compress(arr.tobytes(), level=6)
    return {
        "grid_b64": base64.b64encode(comp).decode("ascii"),
        "shape": [int(arr.shape[0]), int(arr.shape[1])],
        "xmin": mdt["xmin"],
        "ymin": mdt["ymin"],
        "xmax": mdt["xmax"],
        "ymax": mdt["ymax"],
        "rows": mdt["rows"],
        "cols": mdt["cols"],
        "z_min": mdt["z_min"],
        "z_max": mdt["z_max"],
        "fuente": mdt["fuente"],
    }


def _desempaquetar_mdt_de_cache(data: dict[str, Any]) -> dict[str, Any]:
    raw_bytes = zlib.decompress(base64.b64decode(data["grid_b64"]))
    arr = np.frombuffer(raw_bytes, dtype=np.float32).reshape(tuple(data["shape"])).copy()
    return {
        "grid": arr,
        "xmin": data["xmin"],
        "ymin": data["ymin"],
        "xmax": data["xmax"],
        "ymax": data["ymax"],
        "rows": data["rows"],
        "cols": data["cols"],
        "z_min": data["z_min"],
        "z_max": data["z_max"],
        "fuente": data["fuente"],
    }


def obtener_altitud_terreno_rc(referencia_catastral: str, usar_cache: bool = True) -> dict[str, Any]:
    """Obtiene la cota oficial del terreno (MDT2 IDEG en Galicia o MDT05 IGN/CNIG en toda España, incluidas Canarias)."""
    coords = refcat_a_coordenadas_oficiales(referencia_catastral, usar_cache=usar_cache)
    x_c, y_c = coords["x_utm"], coords["y_utm"]
    if coords["en_galicia"] and coords["epsg_utm"] == 25829:
        try:
            mdt = descargar_mdt2_galicia(x_c - 20.0, y_c - 20.0, x_c + 20.0, y_c + 20.0, step_m=2.0)
            z = round(sample_mdt(mdt, x_c, y_c), 1)
            return {"valido": True, "altitud_m": z, "fuente": mdt["fuente"], "coords": coords}
        except Exception as e_ideg:
            _ = e_ideg
    try:
        mdt = descargar_mdt_ign_espana(coords, x_c - 40.0, y_c - 40.0, x_c + 40.0, y_c + 40.0)
        z = round(sample_mdt(mdt, x_c, y_c), 1)
        return {"valido": True, "altitud_m": z, "fuente": mdt["fuente"], "coords": coords}
    except Exception as e:
        return {"valido": False, "altitud_m": None, "fuente": f"MDT IGN no disponible ({e})", "coords": coords}


# ==============================================================================
# 2. DESCARGA DE MDT2 (IDEG GALICIA) Y EDIFICIOS 3D (CATASTRO INSPIRE WFS BU)
# ==============================================================================
def descargar_mdt2_galicia(
    xmin: float, ymin: float, xmax: float, ymax: float, step_m: float = 2.0
) -> dict[str, Any]:
    """Descarga malla de elevaciones MDT2 (2 m) del IDEG de la Xunta de Galicia (EPSG:25829)."""
    cols = max(16, min(200, int(round((xmax - xmin) / step_m)) + 1))
    rows = max(16, min(200, int(round((ymax - ymin) / step_m)) + 1))
    params_mdt: dict[str, str | int | float] = {
        "bbox": f"{xmin:.2f},{ymin:.2f},{xmax:.2f},{ymax:.2f}",
        "bboxSR": 25829,
        "imageSR": 25829,
        "size": f"{cols},{rows}",
        "format": "tiff",
        "pixelType": "F32",
        "interpolation": "RSP_BilinearInterpolation",
        "f": "image",
    }
    resp = requests.get(
        IDEG_MDT2_URL,
        params=params_mdt,
        headers=HEADERS,
        timeout=30,
    )
    resp.raise_for_status()
    im = Image.open(io.BytesIO(resp.content))
    arr = np.array(im, dtype=np.float32)
    valid = (arr > -50.0) & (arr < 2500.0) & np.isfinite(arr)
    med = float(np.median(arr[valid])) if np.any(valid) else 0.0
    arr = np.where(valid, arr, med)
    return {
        "grid": arr,
        "xmin": xmin,
        "ymin": ymin,
        "xmax": xmax,
        "ymax": ymax,
        "rows": int(arr.shape[0]),
        "cols": int(arr.shape[1]),
        "z_min": float(np.min(arr)),
        "z_max": float(np.max(arr)),
        "fuente": "IDEG Xunta de Galicia (MDT2 PNOA 2 m)",
    }


def descargar_mdt_ign_espana(
    coords: dict[str, Any],
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
) -> dict[str, Any]:
    """Descarga malla de elevaciones MDT05 (5 m) oficial del IGN/CNIG (Península, Baleares y Canarias)."""
    if coords.get("es_canarias"):
        wcs_params: list[tuple[str, str]] = [
            ("service", "WCS"),
            ("version", "2.0.1"),
            ("request", "GetCoverage"),
            ("coverageId", "Elevacion4083_5"),
            ("format", "image/tiff"),
            ("subset", f"x({xmin:.2f},{xmax:.2f})"),
            ("subset", f"y({ymin:.2f},{ymax:.2f})"),
        ]
        fuente_ign = "IGN / CNIG WCS INSPIRE (MDT05 5 m Canarias)"
    else:
        lat0 = float(coords["latitud"])
        lon0 = float(coords["longitud"])
        x0 = float(coords["x_utm"])
        y0 = float(coords["y_utm"])

        m_per_lat = 111320.0
        m_per_lon = max(1000.0, 111320.0 * math.cos(math.radians(lat0)))
        lon_min = lon0 + (xmin - x0) / m_per_lon
        lon_max = lon0 + (xmax - x0) / m_per_lon
        lat_min = lat0 + (ymin - y0) / m_per_lat
        lat_max = lat0 + (ymax - y0) / m_per_lat

        wcs_params = [
            ("service", "WCS"),
            ("version", "2.0.1"),
            ("request", "GetCoverage"),
            ("coverageId", "Elevacion4258_5"),
            ("format", "image/tiff"),
            ("subset", f"Long({lon_min:.6f},{lon_max:.6f})"),
            ("subset", f"Lat({lat_min:.6f},{lat_max:.6f})"),
        ]
        fuente_ign = "IGN / CNIG WCS INSPIRE (MDT05 5 m España)"

    resp = requests.get(
        IGN_WCS_MDT_URL,
        params=wcs_params,
        headers=HEADERS,
        timeout=25,
    )
    resp.raise_for_status()
    im = Image.open(io.BytesIO(resp.content))
    arr = np.array(im, dtype=np.float32)
    valid = (arr > -50.0) & (arr < 3800.0) & np.isfinite(arr)
    med = float(np.median(arr[valid])) if np.any(valid) else 0.0
    arr = np.where(valid, arr, med)
    return {
        "grid": arr,
        "xmin": xmin,
        "ymin": ymin,
        "xmax": xmax,
        "ymax": ymax,
        "rows": int(arr.shape[0]),
        "cols": int(arr.shape[1]),
        "z_min": float(np.min(arr)),
        "z_max": float(np.max(arr)),
        "fuente": fuente_ign,
    }


def _utm_a_lonlat(x: float, y: float, epsg_utm: int) -> tuple[float, float]:
    """Conversión inversa UTM ETRS89 (EPSG 25828..25831) a (lon, lat) grados."""
    zone = int(epsg_utm) % 100
    if zone < 28 or zone > 31:
        zone = 30
    a = 6378137.0
    f = 1.0 / 298.257222101
    e2 = f * (2.0 - f)
    ep2 = e2 / (1.0 - e2)
    k0 = 0.9996
    lon0 = math.radians((zone - 1) * 6 - 180 + 3)
    m = y / k0
    mu = m / (a * (1.0 - e2 / 4.0 - 3.0 * e2**2 / 64.0 - 5.0 * e2**3 / 256.0))
    e1 = (1.0 - math.sqrt(1.0 - e2)) / (1.0 + math.sqrt(1.0 - e2))
    phi1 = (
        mu
        + (3.0 * e1 / 2.0 - 27.0 * e1**3 / 32.0) * math.sin(2.0 * mu)
        + (21.0 * e1**2 / 16.0 - 55.0 * e1**4 / 32.0) * math.sin(4.0 * mu)
        + (151.0 * e1**3 / 96.0) * math.sin(6.0 * mu)
        + (1097.0 * e1**4 / 512.0) * math.sin(8.0 * mu)
    )
    sin_p = math.sin(phi1)
    cos_p = math.cos(phi1)
    tan_p = math.tan(phi1)
    n1 = a / math.sqrt(1.0 - e2 * sin_p**2)
    t1 = tan_p**2
    c1 = ep2 * cos_p**2
    r1 = a * (1.0 - e2) / ((1.0 - e2 * sin_p**2) ** 1.5)
    d = (x - 500000.0) / (n1 * k0)
    lat = phi1 - (n1 * tan_p / r1) * (
        d**2 / 2.0
        - (5.0 + 3.0 * t1 + 10.0 * c1 - 4.0 * c1**2 - 9.0 * ep2) * d**4 / 24.0
        + (61.0 + 90.0 * t1 + 298.0 * c1 + 45.0 * t1**2 - 252.0 * ep2 - 3.0 * c1**2) * d**6 / 720.0
    )
    lon = lon0 + (
        d
        - (1.0 + 2.0 * t1 + c1) * d**3 / 6.0
        + (5.0 - 2.0 * c1 + 28.0 * t1 - 3.0 * c1**2 + 8.0 * ep2 + 24.0 * t1**2) * d**5 / 120.0
    ) / cos_p
    return math.degrees(lon), math.degrees(lat)


def _lonlat_a_utm30(lon_deg: float, lat_deg: float) -> tuple[float, float]:
    """Proyecta (lon, lat) grados a ETRS89 UTM Huso 30N (EPSG:3042 / 25830)."""
    a = 6378137.0
    f = 1.0 / 298.257222101
    e2 = f * (2.0 - f)
    ep2 = e2 / (1.0 - e2)
    k0 = 0.9996
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    lon0 = math.radians(-3.0)
    n1 = a / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    t1 = math.tan(lat) ** 2
    c1 = ep2 * math.cos(lat) ** 2
    a_term = math.cos(lat) * (lon - lon0)
    m = a * (
        (1.0 - e2 / 4.0 - 3.0 * e2**2 / 64.0 - 5.0 * e2**3 / 256.0) * lat
        - (3.0 * e2 / 8.0 + 3.0 * e2**2 / 32.0 + 45.0 * e2**3 / 1024.0) * math.sin(2.0 * lat)
        + (15.0 * e2**2 / 256.0 + 45.0 * e2**3 / 1024.0) * math.sin(4.0 * lat)
        - (35.0 * e2**3 / 3072.0) * math.sin(6.0 * lat)
    )
    x = 500000.0 + k0 * n1 * (
        a_term
        + (1.0 - t1 + c1) * a_term**3 / 6.0
        + (5.0 - 18.0 * t1 + t1**2 + 72.0 * c1 - 58.0 * ep2) * a_term**5 / 120.0
    )
    y = k0 * (
        m
        + n1
        * math.tan(lat)
        * (
            a_term**2 / 2.0
            + (5.0 - t1 + 9.0 * c1 + 4.0 * c1**2) * a_term**4 / 24.0
            + (61.0 - 58.0 * t1 + t1**2 + 600.0 * c1 - 330.0 * ep2) * a_term**6 / 720.0
        )
    )
    return x, y


def _utm_a_utm30(x: float, y: float, epsg_utm: int) -> tuple[float, float]:
    if int(epsg_utm) in (25830, 3042):
        return x, y
    lon, lat = _utm_a_lonlat(x, y, epsg_utm)
    return _lonlat_a_utm30(lon, lat)


def descargar_mdsn_edificacion_ign(
    coords: dict[str, Any],
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
) -> dict[str, Any]:
    """Descarga el Modelo Digital de Superficies Normalizado de Edificación (`mdsn_e025`, 2,5 m) PNOA-LiDAR."""
    epsg_src = int(coords.get("epsg_utm") or 25830)
    corners = [
        _utm_a_utm30(xmin, ymin, epsg_src),
        _utm_a_utm30(xmin, ymax, epsg_src),
        _utm_a_utm30(xmax, ymin, epsg_src),
        _utm_a_utm30(xmax, ymax, epsg_src),
    ]
    x30_min = min(p[0] for p in corners) - 10.0
    x30_max = max(p[0] for p in corners) + 10.0
    y30_min = min(p[1] for p in corners) - 10.0
    y30_max = max(p[1] for p in corners) + 10.0

    resp = requests.get(
        IGN_MDSN_WCS_URL,
        params=[
            ("service", "WCS"),
            ("version", "2.0.1"),
            ("request", "GetCoverage"),
            ("coverageId", "mdsn_e025"),
            ("format", "image/tiff"),
            ("subset", f"x({x30_min:.2f},{x30_max:.2f})"),
            ("subset", f"y({y30_min:.2f},{y30_max:.2f})"),
        ],
        headers=HEADERS,
        timeout=25,
    )
    resp.raise_for_status()
    im = Image.open(io.BytesIO(resp.content))
    arr = np.array(im, dtype=np.float32)
    return {
        "grid": arr,
        "xmin30": x30_min,
        "ymin30": y30_min,
        "xmax30": x30_max,
        "ymax30": y30_max,
        "rows": int(arr.shape[0]),
        "cols": int(arr.shape[1]),
        "epsg_src": epsg_src,
        "fuente": "IGN / CNIG PNOA-LiDAR (mdsn_e025 2,5 m)",
    }


def enriquecer_edificios_con_lidar_pnoa(
    building_parts: list[dict[str, Any]],
    coords: dict[str, Any],
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    mdsn: dict[str, Any] | None = None,
) -> int:
    """
    Actualiza `height_m` de cada `BuildingPart` usando alturas reales de cubierta PNOA-LiDAR (`mdsn_e025`),
    con salvaguarda ante diferencias temporales (no reduce edificios de >=2 plantas muy por debajo de Catastro)
    ni desborde de borde sobre anexos diminutos de 1 planta. Devuelve el nº de cuerpos actualizados.
    """
    if coords.get("es_canarias") or not building_parts:
        return 0

    grid_info = mdsn if mdsn is not None else descargar_mdsn_edificacion_ign(coords, xmin, ymin, xmax, ymax)
    arr = grid_info["grid"]
    rows, cols = int(grid_info["rows"]), int(grid_info["cols"])
    if rows < 2 or cols < 2:
        return 0
    x30_min, x30_max = float(grid_info["xmin30"]), float(grid_info["xmax30"])
    y30_min, y30_max = float(grid_info["ymin30"]), float(grid_info["ymax30"])
    epsg_src = int(coords.get("epsg_utm") or grid_info.get("epsg_src") or 25830)

    def _sample_h30(fx: float, fy: float) -> float | None:
        gx, gy = _utm_a_utm30(fx, fy, epsg_src)
        ci = int(round((gx - x30_min) / max(1e-6, x30_max - x30_min) * (cols - 1)))
        ri = int(round((y30_max - gy) / max(1e-6, y30_max - y30_min) * (rows - 1)))
        if 0 <= ri < rows and 0 <= ci < cols:
            v = float(arr[ri, ci])
            if 1.5 <= v <= 150.0 and math.isfinite(v):
                return v
        return None

    actualizados = 0
    for bp in building_parts:
        ring = bp.get("ring") or []
        if len(ring) < 3:
            continue
        poly = Polygon(ring, bp.get("holes") or [])
        if not poly.is_valid:
            poly = poly.buffer(0)
        area = float(poly.area)
        bxmin, bymin, bxmax, bymax = poly.bounds

        vals: list[float] = []
        n_steps = 5 if area < 150.0 else 7
        for fx in np.linspace(bxmin, bxmax, n_steps):
            for fy in np.linspace(bymin, bymax, n_steps):
                if poly.contains(Point(float(fx), float(fy))):
                    v = _sample_h30(float(fx), float(fy))
                    if v is not None:
                        vals.append(v)
        if not vals:
            cx_b, cy_b = bp["centroid"]
            vc = _sample_h30(float(cx_b), float(cy_b))
            if vc is not None:
                vals.append(vc)
        if not vals:
            continue

        pct = 50.0 if area < 35.0 else 80.0
        h_lidar = round(float(np.percentile(vals, pct)), 2)
        floors = int(bp.get("floors", 1))
        h_cat = float(bp.get("height_m", 4.0))

        # Salvaguarda 1: si PNOA-LiDAR es muy inferior al mínimo esperable por plantas Catastro (vuelo anterior a obra), mantener Catastro
        if floors >= 2 and h_lidar < floors * 2.4:
            bp["height_source"] = "Catastro (plantas)"
            continue
        # Salvaguarda 2: anexo pequeño de 1 planta en patio colindante a edificio alto (sangrado de píxel 2.5 m)
        if floors == 1 and area < 25.0 and h_lidar > h_cat * 2.5:
            bp["height_source"] = "Catastro (anexo 1 planta)"
            continue

        bp["height_m"] = h_lidar
        bp["height_source"] = "PNOA-LiDAR (mdsn_e025)"
        actualizados += 1
    return actualizados


def _crear_mdt_plano(xmin: float, ymin: float, xmax: float, ymax: float, z_const: float = 0.0) -> dict[str, Any]:
    arr = np.full((16, 16), z_const, dtype=np.float32)
    return {
        "grid": arr,
        "xmin": xmin,
        "ymin": ymin,
        "xmax": xmax,
        "ymax": ymax,
        "rows": 16,
        "cols": 16,
        "z_min": z_const,
        "z_max": z_const,
        "fuente": "Terreno plano de referencia (fuera de cobertura IDEG MDT2 Galicia)",
    }


def sample_mdt(mdt: dict[str, Any], x: float, y: float) -> float:
    arr = mdt["grid"]
    rows, cols = arr.shape
    fx = (x - mdt["xmin"]) / max(1e-6, mdt["xmax"] - mdt["xmin"]) * (cols - 1)
    fy = (mdt["ymax"] - y) / max(1e-6, mdt["ymax"] - mdt["ymin"]) * (rows - 1)
    c0 = max(0, min(cols - 2, int(math.floor(fx))))
    r0 = max(0, min(rows - 2, int(math.floor(fy))))
    tx = max(0.0, min(1.0, fx - c0))
    ty = max(0.0, min(1.0, fy - r0))
    z00 = float(arr[r0, c0])
    z10 = float(arr[r0, c0 + 1])
    z01 = float(arr[r0 + 1, c0])
    z11 = float(arr[r0 + 1, c0 + 1])
    return (z00 * (1.0 - tx) + z10 * tx) * (1.0 - ty) + (z01 * (1.0 - tx) + z11 * tx) * ty


def descargar_edificios_catastro_wfs(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    epsg_utm: int = 25829,
    altura_planta_m: float = 3.0,
    altura_peto_m: float = 1.0,
) -> list[dict[str, Any]]:
    """Descarga todos los cuerpos edificatorios (BU.BuildingPart) con sus plantas sobre rasante."""
    resp = requests.get(
        CATASTRO_WFS_BU,
        params={
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "Typenames": "BU.BuildingPart",
            "BBOX": f"{xmin:.2f},{ymin:.2f},{xmax:.2f},{ymax:.2f}",
            "SRSName": f"EPSG::{epsg_utm}",
        },
        headers=HEADERS,
        timeout=30,
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.content)  # nosec B314
    parts: list[dict[str, Any]] = []
    for bp in root.iter():
        if not bp.tag.endswith("BuildingPart"):
            continue
        gid = bp.attrib.get("{http://www.opengis.net/gml/3.2}id", "")
        m_rc = re.search(r"BU\.([0-9A-Za-z]{14})", gid)
        rc = m_rc.group(1).upper() if m_rc else ""
        floors = 1
        for el in bp.iter():
            t = el.tag.split("}")[-1]
            if t == "numberOfFloorsAboveGround" and el.text:
                try:
                    floors = max(0, int(el.text.strip()))
                except ValueError:
                    floors = 1
        if floors <= 0:
            continue
        rings = []
        holes = []
        for ext in bp.iter():
            tag_local = ext.tag.split("}")[-1]
            if tag_local in ("exterior", "interior"):
                for pl in ext.iter():
                    if pl.tag.split("}")[-1] == "posList" and pl.text:
                        nums = [float(v) for v in pl.text.strip().split()]
                        pts = [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
                        if len(pts) >= 3:
                            if tag_local == "exterior":
                                rings.append(pts)
                            else:
                                holes.append(pts)
        if not rings:
            continue
        ring = rings[0]
        cx = sum(p[0] for p in ring) / len(ring)
        cy = sum(p[1] for p in ring) / len(ring)
        h_m = round(floors * altura_planta_m + altura_peto_m, 2)
        parts.append({
            "id": gid,
            "refcat": rc,
            "floors": floors,
            "height_m": h_m,
            "centroid": (cx, cy),
            "ring": ring,
            "holes": holes,
        })
    return parts


# ==============================================================================
# 3. POSICIONAMIENTO POR FACHADA, SOMBRAS PROPIAS Y RAY-CASTING 360°
# ==============================================================================
def _parsear_fachada_observador(fachada_observador: str | None) -> tuple[str, tuple[float, float] | None, bool]:
    """
    Normaliza el descriptor de fachada del observador.
    Admite 'Centro', 'Horizontal'/'Cubierta'/'Techo' (360° sin normal),
    'Norte', 'Sur', 'Este', 'Oeste', 'NE', 'NO', 'SE', 'SO'
    y variantes de patio interior ('Patio_Sur', 'Patio Norte', etc.).
    Devuelve `(etiqueta_canonica, vector_normal_objetivo_o_None, es_patio)`.
    """
    raw = (fachada_observador or "Centro").strip()
    if not raw or raw.upper() in ("CENTRO", "HORIZONTAL", "CUBIERTA", "TECHO", "CENIT", "CENITAL"):
        return "Centro", None, False
    es_patio = "PATIO" in raw.upper()
    limpio = re.sub(r"(?i)patio[\s_\-]*", "", raw).strip().upper()
    if limpio in _NORMALES_FACHADA:
        canon = _NOMBRE_FACHADA_CANONICO[limpio]
        etiqueta = f"Patio {canon}" if es_patio else canon
        return etiqueta, _NORMALES_FACHADA[limpio], es_patio
    return "Centro", None, False


def _calcular_subcaja_topologica_en_huella(
    bounds: tuple[float, float, float, float],
    dimensiones_dxf_m: Sequence[float] | None,
    longitudes_por_orientacion: dict[str, float] | None,
    marco_completo: bool,
) -> tuple[float, float, float, float, bool]:
    """
    Cuando el DXF corresponde a una fracción de la planta (vivienda en bloque sin contorno exterior completo),
    ancla sus dimensiones `(ancho_ew, fondo_ns)` dentro de la huella catastral usando sus orientaciones reales
    (p. ej. vivienda con fachada Oeste + Sur anclada al extremo Oeste y Sur del edificio).
    """
    minx_o, miny_o, maxx_o, maxy_o = bounds
    if marco_completo or not dimensiones_dxf_m or len(dimensiones_dxf_m) < 2:
        return minx_o, miny_o, maxx_o, maxy_o, False

    w_dxf = float(dimensiones_dxf_m[0])
    h_dxf = float(dimensiones_dxf_m[1])
    w_cat = max(1.0, maxx_o - minx_o)
    h_cat = max(1.0, maxy_o - miny_o)
    oris = {str(k).strip(): float(v) for k, v in (longitudes_por_orientacion or {}).items() if float(v) > 0}

    sub_minx, sub_maxx = minx_o, maxx_o
    sub_miny, sub_maxy = miny_o, maxy_o
    aplicada = False

    if 2.0 <= w_dxf < w_cat * 0.82 and oris:
        len_o = oris.get("Oeste", 0.0) + 0.5 * (oris.get("NO", 0.0) + oris.get("SO", 0.0))
        len_e = oris.get("Este", 0.0) + 0.5 * (oris.get("NE", 0.0) + oris.get("SE", 0.0))
        if len_o > 0.0 and len_o >= max(0.1, len_e * 1.4):
            sub_maxx = min(maxx_o, minx_o + w_dxf)
            aplicada = True
        elif len_e > 0.0 and len_e >= max(0.1, len_o * 1.4):
            sub_minx = max(minx_o, maxx_o - w_dxf)
            aplicada = True
        elif len_o == 0.0 and len_e == 0.0:
            cx_o = (minx_o + maxx_o) * 0.5
            sub_minx = max(minx_o, cx_o - w_dxf * 0.5)
            sub_maxx = min(maxx_o, cx_o + w_dxf * 0.5)
            aplicada = True

    if 2.0 <= h_dxf < h_cat * 0.82 and oris:
        len_s = oris.get("Sur", 0.0) + 0.5 * (oris.get("SO", 0.0) + oris.get("SE", 0.0))
        len_n = oris.get("Norte", 0.0) + 0.5 * (oris.get("NO", 0.0) + oris.get("NE", 0.0))
        if len_s > 0.0 and len_s >= max(0.1, len_n * 1.4):
            sub_maxy = min(maxy_o, miny_o + h_dxf)
            aplicada = True
        elif len_n > 0.0 and len_n >= max(0.1, len_s * 1.4):
            sub_miny = max(miny_o, maxy_o - h_dxf)
            aplicada = True
        elif len_s == 0.0 and len_n == 0.0:
            cy_o = (miny_o + maxy_o) * 0.5
            sub_miny = max(miny_o, cy_o - h_dxf * 0.5)
            sub_maxy = min(maxy_o, cy_o + h_dxf * 0.5)
            aplicada = True

    return sub_minx, sub_miny, sub_maxx, sub_maxy, aplicada


def resolver_punto_observador_fachada(
    x_centro: float,
    y_centro: float,
    building_parts: list[dict[str, Any]],
    refcat_14: str,
    fachada_observador: str = "Centro",
    planta_observador: int = 1,
    offset_exterior_m: float = 0.35,
    posicion_relativa: Sequence[float] | None = None,
    altura_planta_m: float = 3.0,
    dimensiones_dxf_m: Sequence[float] | None = None,
    longitudes_por_orientacion: dict[str, float] | None = None,
    marco_completo: bool = False,
    punto_dxf_utm: Sequence[float] | None = None,
) -> dict[str, Any]:
    """
    Calcula el punto exacto del observador `(obs_x, obs_y)` y la normal exterior real `(fnx, fny)`
    sobre la fachada solicitada de la huella catastral (`BU.BuildingPart`) del edificio objeto.
    Prioriza:
    1) `punto_dxf_utm` si el plano DXF ya viene georreferenciado sobre Catastro en UTM;
    2) `posicion_relativa=(u, v)` sobre marco completo auxiliar o sub-huella anclada topológicamente;
    3) Punto medio de la fachada exterior principal en `BU.BuildingPart`.
    """
    etiqueta, target_n, es_patio = _parsear_fachada_observador(fachada_observador)
    if target_n is None:
        return {
            "fachada": "Centro",
            "obs_x": float(x_centro),
            "obs_y": float(y_centro),
            "facade_normal": None,
            "longitud_fachada_m": None,
            "es_patio": False,
            "resuelto_en_huella": False,
        }

    rc_up = (refcat_14 or "").strip().upper()[:14]
    own_all = [bp for bp in building_parts if bp.get("refcat", "").upper() == rc_up]
    min_fl = max(1, int(planta_observador))
    own_level = [bp for bp in own_all if int(bp.get("floors", 1)) >= min_fl] or own_all

    polys: list[Polygon] = []
    for bp in own_level:
        ring = bp.get("ring") or []
        holes = bp.get("holes") or []
        if len(ring) >= 3:
            p = Polygon(ring, holes)
            if not p.is_valid:
                p = p.buffer(0)
            if not p.is_empty and p.area > 0.5:
                polys.append(p)

    if not polys:
        return {
            "fachada": etiqueta,
            "obs_x": float(x_centro + target_n[0] * offset_exterior_m),
            "obs_y": float(y_centro + target_n[1] * offset_exterior_m),
            "facade_normal": target_n,
            "longitud_fachada_m": None,
            "es_patio": es_patio,
            "resuelto_en_huella": False,
        }

    own_union = unary_union(polys)
    geoms = list(own_union.geoms) if hasattr(own_union, "geoms") else [own_union]
    cx_u, cy_u = own_union.centroid.x, own_union.centroid.y
    tnx, tny = target_n

    # Prioridad 1: DXF ya georreferenciado en UTM cerca de la parcela catastral
    if punto_dxf_utm is not None and len(punto_dxf_utm) >= 2:
        px_utm, py_utm = float(punto_dxf_utm[0]), float(punto_dxf_utm[1])
        if math.hypot(px_utm - cx_u, py_utm - cy_u) <= 150.0:
            return {
                "fachada": etiqueta,
                "obs_x": round(px_utm + tnx * offset_exterior_m, 3),
                "obs_y": round(py_utm + tny * offset_exterior_m, 3),
                "facade_normal": target_n,
                "longitud_fachada_m": None,
                "es_patio": es_patio,
                "resuelto_en_huella": True,
                "ubicacion_origen": "dxf_utm_exacto",
            }

    # Detectar edificios colindantes que superen la planta observada (medianera cerrada real)
    altura_obs_m = max(1.5, (max(0, planta_observador) + 0.5) * altura_planta_m)
    neigh_polys: list[Polygon] = []
    minx_o, miny_o, maxx_o, maxy_o = own_union.bounds
    for bp in building_parts:
        bp_rc = bp.get("refcat", "").upper()
        bp_fl = int(bp.get("floors", 1))
        h_vec = float(bp.get("height_m", bp_fl * altura_planta_m + 1.0))
        if bp_rc == rc_up or bp_fl <= planta_observador or h_vec <= altura_obs_m + 1.5:
            continue
        b_ring = bp.get("ring") or []
        if len(b_ring) < 3:
            continue
        bx = [p[0] for p in b_ring]
        by = [p[1] for p in b_ring]
        if max(bx) < minx_o - 2.0 or min(bx) > maxx_o + 2.0 or max(by) < miny_o - 2.0 or min(by) > maxy_o + 2.0:
            continue
        np_poly = Polygon(b_ring, bp.get("holes") or [])
        if not np_poly.is_valid:
            np_poly = np_poly.buffer(0)
        if not np_poly.is_empty:
            neigh_polys.append(np_poly)

    tx_rel: float | None = None
    ty_rel: float | None = None
    subcaja_usada = False
    if posicion_relativa is not None and len(posicion_relativa) >= 2:
        u_rel = max(0.0, min(1.0, float(posicion_relativa[0])))
        v_rel = max(0.0, min(1.0, float(posicion_relativa[1])))
        s_minx, s_miny, s_maxx, s_maxy, subcaja_usada = _calcular_subcaja_topologica_en_huella(
            bounds=(minx_o, miny_o, maxx_o, maxy_o),
            dimensiones_dxf_m=dimensiones_dxf_m,
            longitudes_por_orientacion=longitudes_por_orientacion,
            marco_completo=marco_completo,
        )
        tx_rel = s_minx + u_rel * max(0.5, s_maxx - s_minx)
        ty_rel = s_miny + v_rel * max(0.5, s_maxy - s_miny)

    min_dot = 0.35 if tx_rel is not None else 0.45
    min_seg = 0.50 if tx_rel is not None else 1.20

    candidatos: list[dict[str, Any]] = []
    for g in geoms:
        if not isinstance(g, Polygon):
            continue
        anillos: list[tuple[list[tuple[float, float]], bool]] = [(list(g.exterior.coords), False)]
        for intr in g.interiors:
            anillos.append((list(intr.coords), True))
        for coords_ring, es_anillo_interior in anillos:
            for (x1, y1), (x2, y2) in zip(coords_ring[:-1], coords_ring[1:]):
                seg_len = math.hypot(x2 - x1, y2 - y1)
                if seg_len < min_seg:
                    continue
                mx, my = (x1 + x2) * 0.5, (y1 + y2) * 0.5
                nx, ny = (y2 - y1) / seg_len, -(x2 - x1) / seg_len
                if own_union.contains(Point(mx + nx * 0.08, my + ny * 0.08)):
                    nx, ny = -nx, -ny
                dot = nx * tnx + ny * tny
                if dot < min_dot:
                    continue

                if tx_rel is not None and ty_rel is not None:
                    vx, vy = x2 - x1, y2 - y1
                    t_proj = ((tx_rel - x1) * vx + (ty_rel - y1) * vy) / max(1e-9, seg_len * seg_len)
                    margin = 0.15 if seg_len >= 1.5 else 0.5
                    t_clamped = max(margin, min(1.0 - margin, t_proj))
                    ax = x1 + t_clamped * vx
                    ay = y1 + t_clamped * vy
                    dist_target = math.hypot(ax - tx_rel, ay - ty_rel)
                else:
                    ax, ay = mx, my
                    dist_target = 0.0

                probe_pt = Point(ax + nx * 0.45, ay + ny * 0.45)
                bloqueada = any(np_poly.contains(probe_pt) for np_poly in neigh_polys)
                proj_ext = (ax - cx_u) * tnx + (ay - cy_u) * tny
                candidatos.append({
                    "mx": ax,
                    "my": ay,
                    "nx": nx,
                    "ny": ny,
                    "len": seg_len,
                    "dot": dot,
                    "proj_ext": proj_ext,
                    "dist_target": dist_target,
                    "bloqueada": bloqueada,
                    "es_interior": es_anillo_interior,
                })

    if not candidatos:
        rad_approx = max(1.0, 0.5 * math.hypot(maxx_o - minx_o, maxy_o - miny_o))
        return {
            "fachada": etiqueta,
            "obs_x": float(cx_u + tnx * (rad_approx * 0.5 + offset_exterior_m)),
            "obs_y": float(cy_u + tny * (rad_approx * 0.5 + offset_exterior_m)),
            "facade_normal": target_n,
            "longitud_fachada_m": None,
            "es_patio": es_patio,
            "resuelto_en_huella": False,
        }

    if tx_rel is not None and ty_rel is not None:
        abiertos = [c for c in candidatos if not c["bloqueada"]]
        abiertos_alin = [c for c in abiertos if c["dot"] >= 0.55]
        pool_rel = abiertos_alin or [c for c in candidatos if c["dot"] >= 0.70] or abiertos or candidatos
        elegido = min(
            pool_rel,
            key=lambda c: c["dist_target"] - 2.0 * c["dot"] - (0.3 if not c["es_interior"] else 0.0),
        )
    elif es_patio:
        interiores = [c for c in candidatos if c["es_interior"]]
        pool = interiores if interiores else sorted(candidatos, key=lambda c: c["proj_ext"])[: max(1, len(candidatos) // 2)]
        elegido = max(pool, key=lambda c: c["len"] * (c["dot"] ** 2))
    else:
        exteriores = [c for c in candidatos if not c["es_interior"]] or candidatos
        abiertos_ext = [c for c in exteriores if not c["bloqueada"]] or exteriores
        max_proj = max(c["proj_ext"] for c in abiertos_ext)
        min_proj = min(c["proj_ext"] for c in abiertos_ext)
        span = max(1.0, max_proj - min_proj)
        elegido = max(
            abiertos_ext,
            key=lambda c: (c["dot"] ** 2) * math.sqrt(c["len"]) * (0.65 + 0.35 * (c["proj_ext"] - min_proj) / span),
        )

    ox = elegido["mx"] + elegido["nx"] * offset_exterior_m
    oy = elegido["my"] + elegido["ny"] * offset_exterior_m
    return {
        "fachada": etiqueta,
        "obs_x": round(float(ox), 3),
        "obs_y": round(float(oy), 3),
        "facade_normal": (round(float(elegido["nx"]), 5), round(float(elegido["ny"]), 5)),
        "longitud_fachada_m": round(float(elegido["len"]), 2),
        "es_patio": es_patio or bool(elegido["es_interior"]),
        "resuelto_en_huella": True,
        "ubicacion_origen": (
            "marco_auxiliar_dxf"
            if (tx_rel is not None and marco_completo)
            else ("subhuella_topologica_dxf" if subcaja_usada else ("relativa_dxf" if tx_rel is not None else "huella_catastro"))
        ),
    }


def _ray_segment_dist(
    ox: float, oy: float, dx: float, dy: float, x1: float, y1: float, x2: float, y2: float, t_min: float = 0.25
) -> float | None:
    sx, sy = x2 - x1, y2 - y1
    denom = dx * sy - dy * sx
    if abs(denom) < 1e-10:
        return None
    qpx, qpy = x1 - ox, y1 - oy
    t = (qpx * sy - qpy * sx) / denom
    u = (qpx * dy - qpy * dx) / denom
    if t > t_min and -1e-6 <= u <= 1.0 + 1e-6:
        return t
    return None


def _simplify_horizon_rdp(
    azs: list[int], elevs: list[float], az_min: int = -135, az_max: int = 135, tol_deg: float = 2.5
) -> list[tuple[int, float]]:
    pts = [(a, e) for a, e in zip(azs, elevs) if az_min <= a <= az_max]

    def rdp(seq: list[tuple[int, float]]) -> list[tuple[int, float]]:
        if len(seq) <= 2:
            return seq
        x1, y1 = seq[0]
        x2, y2 = seq[-1]
        dx = x2 - x1
        best_d, idx = -1.0, 0
        for i in range(1, len(seq) - 1):
            px, py = seq[i]
            t = (px - x1) / (dx or 1e-9)
            y_interp = y1 + t * (y2 - y1)
            d = abs(py - y_interp)
            if d > best_d:
                best_d, idx = d, i
        if best_d > tol_deg:
            return rdp(seq[: idx + 1])[:-1] + rdp(seq[idx:])
        return [seq[0], seq[-1]]

    simp = rdp(pts)
    return [(int(a), round(float(e), 1)) for a, e in simp]


def construir_poligonos_ce3x(
    vertices: list[tuple[float, float]], elev_min_umbral: float = 2.0
) -> list[list[float]]:
    """
    Convierte una poligonal simplificada [(az1, el1), (az2, el2), ...] en cuadriláteros
    nativos de CE3X v3.2: [az1, el1, az2, el2, az2, 0.0, az1, 0.0].
    """
    poligonos: list[list[float]] = []
    for (a1, e1), (a2, e2) in zip(vertices[:-1], vertices[1:]):
        if abs(a2 - a1) < 0.5:
            continue
        e1_c = max(0.0, min(89.0, round(float(e1), 1)))
        e2_c = max(0.0, min(89.0, round(float(e2), 1)))
        if max(e1_c, e2_c) < elev_min_umbral:
            continue
        a1_c = max(-180.0, min(180.0, round(float(a1), 1)))
        a2_c = max(-180.0, min(180.0, round(float(a2), 1)))
        poligonos.append([a1_c, e1_c, a2_c, e2_c, a2_c, 0.0, a1_c, 0.0])
    return poligonos


def calcular_horizonte_sombras_360(
    obs_x: float,
    obs_y: float,
    obs_z: float,
    mdt: dict[str, Any],
    building_parts: list[dict[str, Any]],
    exclude_refcat: str = "",
    max_dist_m: float = 150.0,
    tol_simplificacion_deg: float = 2.5,
    incluir_sombras_propias: bool = True,
    facade_normal: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """
    Calcula horizonte 360° en convenio CE3X (0°=Sur, -90°=Este, +90°=Oeste, ±180°=Norte).
    - Si `facade_normal=(fnx, fny)` está definida, restringe el trazado al hemisferio frontal
      de esa fachada (`dot(ray, facade_normal) > 0.03`) evitando obstrucciones ficticias por detrás
      del propio cerramiento.
    - Si `incluir_sombras_propias=True`, incluye los cuerpos del propio edificio (`refcat == exclude_refcat`),
      capturando alas en L/U, retranqueos, patios interiores y cuerpos más altos de la misma parcela.
    """
    az_degs = list(range(-180, 181, 1))
    elev_terrain: list[float] = []
    elev_buildings: list[float] = []
    elev_self: list[float] = []
    elev_total: list[float] = []
    hit_details: list[dict[str, Any] | None] = []

    rc_exc = (exclude_refcat or "").strip().upper()
    obs_pt = Point(obs_x, obs_y)

    b_data = []
    num_own_parts = 0
    num_neighbor_parts = 0
    for bp in building_parts:
        bp_rc = str(bp.get("refcat", "")).strip().upper()
        es_propio = bool(rc_exc and bp_rc == rc_exc)
        if es_propio and not incluir_sombras_propias:
            continue
        cx, cy = bp["centroid"]
        if math.hypot(cx - obs_x, cy - obs_y) > max_dist_m + 45.0:
            continue
        z_base = sample_mdt(mdt, cx, cy)
        z_top = z_base + bp["height_m"]
        ring = bp["ring"]
        holes = bp.get("holes") or []

        # En modo Centro sin facade_normal, excluir únicamente el cuerpo exacto que contiene al observador
        if es_propio and facade_normal is None:
            try:
                poly_bp = Polygon(ring, holes)
                if poly_bp.contains(obs_pt):
                    continue
            except Exception:
                pass

        segs = [(ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))]
        for h_ring in holes:
            if len(h_ring) >= 3:
                segs.extend([(h_ring[i], h_ring[(i + 1) % len(h_ring)]) for i in range(len(h_ring))])

        b_data.append((bp, z_top, segs, es_propio))
        if es_propio:
            num_own_parts += 1
        else:
            num_neighbor_parts += 1

    fnx, fny = facade_normal if facade_normal is not None else (0.0, 0.0)

    for az in az_degs:
        rad = math.radians(az)
        dx = -math.sin(rad)
        dy = -math.cos(rad)

        # Hemisferio trasero de una fachada específica: no recibe radiación directa por detrás
        if facade_normal is not None and (dx * fnx + dy * fny) <= 0.03:
            elev_terrain.append(0.0)
            elev_buildings.append(0.0)
            elev_self.append(0.0)
            elev_total.append(0.0)
            hit_details.append(None)
            continue

        max_et = 0.0
        for dist in range(6, int(max_dist_m) + 1, 3):
            px = obs_x + dx * dist
            py = obs_y + dy * dist
            if not (mdt["xmin"] <= px <= mdt["xmax"] and mdt["ymin"] <= py <= mdt["ymax"]):
                break
            zt = sample_mdt(mdt, px, py)
            ang = math.degrees(math.atan2(zt - obs_z, dist))
            max_et = max(max_et, ang)

        max_eb = 0.0
        max_eself = 0.0
        best_hit = None
        for bp, z_top, segs, es_propio in b_data:
            if z_top <= obs_z:
                continue
            t_min_seg = 0.50 if es_propio else 0.25
            min_t = None
            for (x1, y1), (x2, y2) in segs:
                t = _ray_segment_dist(obs_x, obs_y, dx, dy, x1, y1, x2, y2, t_min=t_min_seg)
                if t is not None and t <= max_dist_m:
                    if min_t is None or t < min_t:
                        min_t = t
            if min_t is not None:
                ang = math.degrees(math.atan2(z_top - obs_z, min_t))
                if es_propio:
                    max_eself = max(max_eself, ang)
                if ang > max_eb:
                    max_eb = ang
                    best_hit = {
                        "az": az,
                        "dist_m": round(min_t, 1),
                        "rel_h_m": round(z_top - obs_z, 1),
                        "floors": bp["floors"],
                        "refcat": bp["refcat"],
                        "elev_deg": round(ang, 1),
                        "es_sombra_propia": es_propio,
                    }

        elev_terrain.append(round(max_et, 2))
        elev_buildings.append(round(max_eb, 2))
        elev_self.append(round(max_eself, 2))
        elev_total.append(round(max(max_et, max_eb), 2))
        hit_details.append(best_hit)

    verts = _simplify_horizon_rdp(az_degs, elev_total, az_min=-135, az_max=135, tol_deg=tol_simplificacion_deg)
    poligonos_ce3x = construir_poligonos_ce3x([(float(az), float(el)) for az, el in verts])

    sectors = {}
    for sname, a0, a1 in [
        ("Este (-112° a -68°)", -112, -68),
        ("Sureste (-68° a -22°)", -68, -22),
        ("Sur (-22° a +22°)", -22, 22),
        ("Suroeste (+22° a +68°)", 22, 68),
        ("Oeste (+68° a +112°)", 68, 112),
    ]:
        idxs = [i for i, a in enumerate(az_degs) if a0 <= a <= a1]
        vals = [elev_total[i] for i in idxs]
        hits: list[dict[str, Any]] = [h for h in (hit_details[i] for i in idxs) if h is not None]
        dom = max(hits, key=lambda h: h["elev_deg"]) if hits else None
        sectors[sname] = {
            "elev_media_deg": round(sum(vals) / len(vals), 1),
            "elev_max_deg": round(max(vals), 1),
            "obstaculo_dominante": dom,
        }

    max_self_deg = round(max(elev_self), 1) if elev_self else 0.0
    return {
        "az_degs": az_degs,
        "elev_terrain": elev_terrain,
        "elev_buildings": elev_buildings,
        "elev_self": elev_self,
        "elev_total": elev_total,
        "ce3x_vertices": verts,
        "poligonos_ce3x": poligonos_ce3x,
        "sectors": sectors,
        "num_neighbor_parts": num_neighbor_parts,
        "num_own_parts": num_own_parts,
        "sombras_propias_detectadas": max_self_deg >= 2.0,
        "max_elev_sombra_propia_deg": max_self_deg,
    }


# ==============================================================================
# 4. MATRIZ EXACTA DE 48 SECTORES SOLARES CE3X v3.2 (INTERSECCIÓN SHAPELY)
# ==============================================================================
def _sun_az_el_ce3x(lat_deg: float, decl_deg: float, hour_sol: float) -> tuple[float, float]:
    """Devuelve (acimut_ce3x, elevacion_deg) con 0°=Sur, -90°=Este, +90°=Oeste."""
    phi = math.radians(lat_deg)
    d = math.radians(decl_deg)
    ha = math.radians((hour_sol - 12.0) * 15.0)
    sin_el = max(-1.0, min(1.0, math.sin(phi) * math.sin(d) + math.cos(phi) * math.cos(d) * math.cos(ha)))
    el = math.degrees(math.asin(sin_el))
    cos_el = max(1e-9, math.cos(math.radians(el)))
    sin_az = math.cos(d) * math.sin(ha) / cos_el
    cos_az = (math.sin(phi) * math.cos(d) * math.cos(ha) - math.cos(phi) * math.sin(d)) / cos_el
    return math.degrees(math.atan2(sin_az, cos_az)), el


def _get_ce3x_48_cell_polygons(es_canarias: bool = False) -> list[Polygon]:
    """Construye y cachea los 48 polígonos exactos de la Carta Solar CE3X v3.2."""
    if es_canarias in _CACHED_CELL_POLYS:
        return _CACHED_CELL_POLYS[es_canarias]

    lat_deg = 28.0 if es_canarias else 39.5
    cells: list[Polygon] = []
    for b_idx, (d0, d1) in enumerate(zip(_DECL_EDGES[:-1], _DECL_EDGES[1:])):
        for h0, h1 in _BAND_HOURS[b_idx]:
            for ha, hb in ((h0, h1), (24.0 - h1, 24.0 - h0)):
                ring: list[tuple[float, float]] = []
                for k in range(7):
                    az, el = _sun_az_el_ce3x(lat_deg, d0, ha + (hb - ha) * k / 6.0)
                    ring.append((az, max(0.0, el)))
                for k in range(1, 7):
                    az, el = _sun_az_el_ce3x(lat_deg, d0 + (d1 - d0) * k / 6.0, hb)
                    ring.append((az, max(0.0, el)))
                for k in range(1, 7):
                    az, el = _sun_az_el_ce3x(lat_deg, d1, hb - (hb - ha) * k / 6.0)
                    ring.append((az, max(0.0, el)))
                for k in range(1, 6):
                    az, el = _sun_az_el_ce3x(lat_deg, d1 - (d1 - d0) * k / 6.0, ha)
                    ring.append((az, max(0.0, el)))
                poly = Polygon(ring)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                cells.append(poly)

    _CACHED_CELL_POLYS[es_canarias] = cells
    return cells


def calcular_matriz_48_sectores_ce3x(
    poligonos_ce3x: list[list[float]], es_canarias: bool = False
) -> list[int]:
    """
    Calcula el vector oficial de 48 enteros (0..100%) que CE3X v3.2 almacena en OBJ 10
    para la simulación de sombreamiento solar directo.

    Cada polígono de entrada sigue el formato nativo CE3X:
    [az1, el1, az2, el2, az3, el3, az4, el4] (o cualquier lista de pares (az, el)).
    """
    if not poligonos_ce3x:
        return [0] * 48

    obs_polys = []
    for raw_p in poligonos_ce3x:
        if len(raw_p) < 6 or len(raw_p) % 2 != 0:
            continue
        pts = [(float(raw_p[i]), float(raw_p[i + 1])) for i in range(0, len(raw_p), 2)]
        p = Polygon(pts)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty and p.area > 0.0:
            obs_polys.append(p)

    if not obs_polys:
        return [0] * 48

    obs_union = unary_union(obs_polys)
    cells = _get_ce3x_48_cell_polygons(es_canarias=es_canarias)
    matriz: list[int] = []
    for cell in cells:
        if cell.is_empty or cell.area <= 1e-9:
            matriz.append(0)
            continue
        inter = cell.intersection(obs_union)
        pct = int(round(100.0 * inter.area / cell.area))
        matriz.append(max(0, min(100, pct)))
    return matriz


# ==============================================================================
# 5. LÁMINA GRÁFICA DE CARTA SOLAR CE3X (PNG AUDITABLE)
# ==============================================================================
def renderizar_carta_solar_ce3x_png(
    profile: dict[str, Any],
    lat_deg: float,
    titulo_ubicacion: str,
    desc_observador: str,
    ruta_png: str,
) -> str:
    """Genera lámina profesional de Carta Solar CE3X v3.2 (1920x1120 px) con tabla de vértices."""
    W, H = 1920, 1120
    C_BLUE = (18, 77, 94)
    C_GREEN = (116, 150, 80)
    C_RED = (186, 52, 46)
    C_DARK = (28, 36, 42)
    C_MUTED = (100, 108, 114)
    C_BG = (248, 247, 244)

    def get_f(sz: int, bold: bool = False):
        paths = (
            [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
            if bold
            else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
        )
        for p in paths:
            try:
                return ImageFont.truetype(p, sz)
            except Exception:
                pass
        return ImageFont.load_default()

    FT, FS, FH, FB, FN, FSm = get_f(28, True), get_f(16), get_f(16, True), get_f(14), get_f(13, True), get_f(12)

    img = Image.new("RGB", (W, H), C_BG)
    d = ImageDraw.Draw(img, "RGBA")

    d.rectangle([0, 0, W, 88], fill=C_BLUE)
    d.rectangle([0, 88, W, 94], fill=C_GREEN)
    d.text((36, 14), f"CARTA SOLAR Y PATRÓN DE SOMBRAS REAL (CE3X v3.2) — {titulo_ubicacion}", fill=(255, 255, 255), font=FT)
    d.text(
        (36, 52),
        f"{desc_observador}  |  Latitud {lat_deg:.2f}° N · Fuentes oficiales: Catastro INSPIRE (BU.BuildingPart) + MDT2 PNOA",
        fill=(215, 232, 236),
        font=FS,
    )

    cx0, cy0, cx1, cy1 = 36, 116, 1320, 1060
    d.rounded_rectangle([cx0, cy0, cx1, cy1], radius=10, fill=(255, 255, 255), outline=(212, 208, 200), width=2)
    d.text((cx0 + 20, cy0 + 14), "PERFIL REAL DE OBSTÁCULOS REMOTOS SOBRE TRAYECTORIAS SOLARES (0° = SUR)", fill=C_BLUE, font=FH)

    gx0, gy0, gx1, gy1 = cx0 + 78, cy0 + 56, cx1 - 36, cy1 - 74
    AZ_MIN, AZ_MAX, EL_MAX = -150.0, 150.0, 80.0

    def px_az(az: float) -> float:
        return gx0 + (az - AZ_MIN) / (AZ_MAX - AZ_MIN) * (gx1 - gx0)

    def py_el(el: float) -> float:
        return gy1 - (min(EL_MAX, max(0.0, el)) / EL_MAX) * (gy1 - gy0)

    for el in range(0, 81, 10):
        yy = py_el(el)
        d.line([(gx0, yy), (gx1, yy)], fill=(228, 226, 220), width=1)
        lbl = f"{el}°"
        d.text((gx0 - d.textlength(lbl, font=FSm) - 10, yy - 7), lbl, fill=C_MUTED, font=FSm)
    for az in range(-150, 151, 30):
        xx = px_az(az)
        d.line([(xx, gy0), (xx, gy1)], fill=(228, 226, 220), width=2 if az == 0 else 1)
        card = {0: "SUR (0°)", -90: "ESTE (-90°)", 90: "OESTE (+90°)", -150: "-150°", 150: "+150°"}.get(az, f"{az:+d}°")
        tw = d.textlength(card, font=FN if az in (-90, 0, 90) else FSm)
        d.text((xx - tw / 2, gy1 + 10), card, fill=C_BLUE if az in (-90, 0, 90) else C_MUTED, font=FN if az in (-90, 0, 90) else FSm)

    sun_curves = [
        (23.44, "21 Junio (Solsticio verano)", (225, 145, 30), 3),
        (11.725, "", (235, 185, 95), 1),
        (0.0, "21 Marzo / 21 Sept. (Equinoccio)", (210, 110, 35), 2),
        (-11.725, "", (220, 165, 115), 1),
        (-23.44, "21 Diciembre (Solsticio invierno)", (195, 75, 45), 3),
    ]
    for decl_deg, slbl, scol, sw in sun_curves:
        pts = []
        for h_sol in np.linspace(4.0, 20.0, 240):
            az_c, el_c = _sun_az_el_ce3x(lat_deg, decl_deg, float(h_sol))
            if el_c >= 0.0 and AZ_MIN <= az_c <= AZ_MAX:
                pts.append((px_az(az_c), py_el(el_c)))
        if len(pts) >= 2:
            d.line(pts, fill=scol, width=sw)
            if slbl:
                mid = pts[len(pts) // 2]
                d.text((mid[0] - d.textlength(slbl, font=FSm) / 2, mid[1] - 16), slbl, fill=scol, font=FSm)

    azs = profile["az_degs"]
    t_pts = [(px_az(a), py_el(e)) for a, e in zip(azs, profile["elev_terrain"]) if AZ_MIN <= a <= AZ_MAX]
    if t_pts:
        d.polygon([(px_az(AZ_MIN), gy1)] + t_pts + [(px_az(AZ_MAX), gy1)], fill=(*C_GREEN, 65))
        d.line(t_pts, fill=C_GREEN, width=2)

    b_pts = [(px_az(a), py_el(e)) for a, e in zip(azs, profile["elev_total"]) if AZ_MIN <= a <= AZ_MAX]
    if b_pts:
        d.polygon([(px_az(AZ_MIN), gy1)] + b_pts + [(px_az(AZ_MAX), gy1)], fill=(*C_BLUE, 75))
        d.line(b_pts, fill=C_BLUE, width=2)

    if profile.get("elev_self") and max(profile["elev_self"]) >= 2.0:
        C_SELF = (196, 120, 32)
        s_pts = [(px_az(a), py_el(e)) for a, e in zip(azs, profile["elev_self"]) if AZ_MIN <= a <= AZ_MAX]
        if s_pts:
            d.polygon([(px_az(AZ_MIN), gy1)] + s_pts + [(px_az(AZ_MAX), gy1)], fill=(*C_SELF, 95))
            d.line(s_pts, fill=C_SELF, width=2)

    verts = profile["ce3x_vertices"]
    v_pts = [(px_az(a), py_el(e)) for a, e in verts]
    if len(v_pts) >= 2:
        d.line(v_pts, fill=C_RED, width=3)
        for idx, (vx, vy) in enumerate(v_pts):
            d.ellipse([vx - 5, vy - 5, vx + 5, vy + 5], fill=(255, 255, 255), outline=C_RED, width=2)
            if idx % 2 == 0 or verts[idx][1] >= 12.0:
                d.text((vx - 6, vy - 18), str(idx + 1), fill=C_RED, font=FN)

    d.rectangle([gx0, gy0, gx1, gy1], outline=C_DARK, width=2)
    ly, lx = cy1 - 32, gx0
    leyenda = [
        (C_BLUE, "Edificios colindantes (Catastro BU)"),
        ((196, 120, 32), "Sombras propias edificio"),
        (C_GREEN, "Relieve (MDT2 PNOA)"),
        (C_RED, "Poligonal CE3X (.cex)"),
    ]
    for sw_c, ltxt in leyenda:
        d.rectangle([lx, ly + 2, lx + 18, ly + 14], fill=sw_c)
        d.text((lx + 24, ly), ltxt, fill=C_DARK, font=FSm)
        lx = int(lx + d.textlength(ltxt, font=FSm) + 34)

    rx0, ry0, rx1, ry1 = 1348, 116, 1884, 1060
    d.rounded_rectangle([rx0, ry0, rx1, ry1], radius=10, fill=(255, 255, 255), outline=(212, 208, 200), width=2)
    d.text((rx0 + 18, ry0 + 14), "VÉRTICES DEL PATRÓN DE SOMBRAS (CE3X)", fill=C_BLUE, font=FH)
    d.line([(rx0 + 18, ry0 + 40), (rx1 - 18, ry0 + 40)], fill=(224, 222, 216), width=1)

    ty = ry0 + 50
    for col_off in (0, 252):
        d.rectangle([rx0 + 16 + col_off, ty, rx0 + 252 + col_off, ty + 24], fill=(235, 241, 243))
        d.text((rx0 + 24 + col_off, ty + 4), "Nº", fill=C_BLUE, font=FN)
        d.text((rx0 + 68 + col_off, ty + 4), "Acimut (°)", fill=C_BLUE, font=FN)
        d.text((rx0 + 154 + col_off, ty + 4), "Elev. (°)", fill=C_BLUE, font=FN)

    half = (min(len(verts), 30) + 1) // 2
    for i, (va, ve) in enumerate(verts[:30]):
        col_off = 0 if i < half else 252
        row_i = i if i < half else (i - half)
        yy = ty + 30 + row_i * 25
        if row_i % 2 == 1:
            d.rectangle([rx0 + 16 + col_off, yy - 2, rx0 + 252 + col_off, yy + 20], fill=(248, 249, 249))
        d.text((rx0 + 24 + col_off, yy), f"P{i+1:02d}", fill=C_RED, font=FN)
        d.text((rx0 + 74 + col_off, yy), f"{va:+d}°", fill=C_DARK, font=FB)
        d.text((rx0 + 162 + col_off, yy), f"{ve:.1f}°", fill=C_DARK, font=FB)

    sy = ry0 + 500
    d.line([(rx0 + 18, sy - 10), (rx1 - 18, sy - 10)], fill=(224, 222, 216), width=1)
    d.text((rx0 + 18, sy), "RESUMEN POR ORIENTACIÓN (OBSTÁCULOS)", fill=C_BLUE, font=FH)
    sy += 34
    for sname, sdata in profile["sectors"].items():
        d.rounded_rectangle([rx0 + 16, sy, rx1 - 16, sy + 64], radius=7, fill=(247, 248, 248), outline=(224, 226, 228), width=1)
        d.text((rx0 + 26, sy + 7), sname, fill=C_DARK, font=FN)
        et_txt = f"Media: {sdata['elev_media_deg']:.1f}°  |  Máx: {sdata['elev_max_deg']:.1f}°"
        d.text((rx1 - d.textlength(et_txt, font=FN) - 26, sy + 7), et_txt, fill=C_RED if sdata["elev_max_deg"] >= 20 else C_GREEN, font=FN)
        dom = sdata["obstaculo_dominante"]
        if dom:
            etq_prop = " [PROPIA]" if dom.get("es_sombra_propia") else ""
            sub = f"Obstáculo dominante{etq_prop}: {dom['floors']} plantas · D={dom['dist_m']} m · ΔH={dom['rel_h_m']} m (α={dom['elev_deg']}°)"
        else:
            sub = "Horizonte despejado (sin obstáculo cercano significativo)"
        d.text((rx0 + 26, sy + 32), sub, fill=C_MUTED, font=FSm)
        sy += 74

    d.text((rx0 + 18, ry1 - 36), f"Cuerpos edificatorios analizados: {profile['num_neighbor_parts']} (Catastro BU)", fill=C_MUTED, font=FSm)
    d.text((36, H - 30), "CE3X-MCP-Server · Perfil real Catastro INSPIRE + MDT2 PNOA · Inyección directa en .cex (protocolo 0)", fill=C_MUTED, font=FSm)

    os.makedirs(os.path.dirname(os.path.abspath(ruta_png)), exist_ok=True)
    img.save(ruta_png, optimize=True)
    return os.path.abspath(ruta_png)


# ==============================================================================
# 6. ORQUESTADOR DE ALTO NIVEL DESDE REFERENCIA CATASTRAL
# ==============================================================================
def _cargar_entorno_3d_rc(
    referencia_catastral: str,
    altura_planta_m: float = 3.0,
    altura_peto_m: float = 1.0,
    radio_m: float = 150.0,
    usar_cache: bool = True,
    usar_lidar_pnoa: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[str], bool]:
    """Carga (con caché SQLite 30 días) coordenadas, MDT, LiDAR PNOA y cuerpos edificatorios WFS BU."""
    coords = refcat_a_coordenadas_oficiales(referencia_catastral, usar_cache=usar_cache)
    x_c, y_c = coords["x_utm"], coords["y_utm"]
    xmin, ymin, xmax, ymax = x_c - radio_m, y_c - radio_m, x_c + radio_m, y_c + radio_m

    lidar_tag = "lidar1" if usar_lidar_pnoa else "lidar0"
    cache_key = f"{coords['refcat_14']}|r={int(round(radio_m))}|hp={altura_planta_m:.2f}|pt={altura_peto_m:.2f}|{lidar_tag}|v3"
    cache_hit = False
    cached_env = None
    if usar_cache:
        from ce3x_mcp.services.cache_manager import obtener_de_cache
        cached_env = obtener_de_cache("sombras_entorno", cache_key)

    if cached_env:
        cache_hit = True
        mdt = _desempaquetar_mdt_de_cache(cached_env["mdt"])
        parts = cached_env["parts"]
        fuentes = list(cached_env["fuentes"])
    else:
        fuentes = [f"Catastro OVC (EPSG:{coords['epsg_utm']})", "Catastro INSPIRE WFS (BU.BuildingPart)"]
        mdt_loaded: dict[str, Any] | None = None
        if coords["en_galicia"] and coords["epsg_utm"] == 25829:
            try:
                mdt_loaded = descargar_mdt2_galicia(xmin, ymin, xmax, ymax, step_m=2.0)
            except Exception as e_ideg:
                _ = e_ideg
                mdt_loaded = None
        if mdt_loaded is None:
            try:
                mdt = descargar_mdt_ign_espana(coords, xmin, ymin, xmax, ymax)
            except Exception:
                mdt = _crear_mdt_plano(xmin, ymin, xmax, ymax, z_const=0.0)
        else:
            mdt = mdt_loaded
        fuentes.append(mdt["fuente"])

        parts = descargar_edificios_catastro_wfs(
            xmin, ymin, xmax, ymax,
            epsg_utm=coords["epsg_utm"],
            altura_planta_m=altura_planta_m,
            altura_peto_m=altura_peto_m,
        )
        if usar_lidar_pnoa and parts and not coords.get("es_canarias"):
            try:
                n_lidar = enriquecer_edificios_con_lidar_pnoa(parts, coords, xmin, ymin, xmax, ymax)
                if n_lidar > 0:
                    fuentes.append("IGN / CNIG PNOA-LiDAR (mdsn_e025 2,5 m)")
            except Exception:
                pass
        if usar_cache:
            from ce3x_mcp.services.cache_manager import guardar_en_cache
            guardar_en_cache(
                "sombras_entorno",
                cache_key,
                {"mdt": _empaquetar_mdt_para_cache(mdt), "parts": parts, "fuentes": fuentes},
                ttl_segundos=2592000.0,
            )
    return coords, mdt, parts, fuentes, cache_hit


def calcular_patron_sombras_real_desde_rc(
    referencia_catastral: str,
    planta_observador: int = 1,
    altura_planta_m: float = 3.0,
    altura_peto_m: float = 1.0,
    radio_m: float = 150.0,
    nombre_patron: str | None = None,
    ruta_carta_solar_png: str | None = None,
    tol_simplificacion_deg: float = 2.5,
    usar_cache: bool = True,
    fachada_observador: str = "Centro",
    incluir_sombras_propias: bool = True,
    punto_observador_utm: tuple[float, float] | None = None,
    posicion_relativa: Sequence[float] | None = None,
    usar_lidar_pnoa: bool = True,
    dimensiones_dxf_m: Sequence[float] | None = None,
    longitudes_por_orientacion: dict[str, float] | None = None,
    marco_completo: bool = False,
    punto_dxf_utm: Sequence[float] | None = None,
) -> dict[str, Any]:
    """
    Calcula el patrón de sombras real completo (polígonos CE3X + matriz de 48 sectores
    + carta solar PNG opcional) para cualquier referencia catastral en España.
    - Posiciona el observador en la fachada real solicitada (`fachada_observador`:
      'Centro', 'Norte', 'Sur', 'Este', 'Oeste', 'NE', 'NO', 'SE', 'SO', 'Patio_Norte', etc.)
      a partir de la huella catastral `BU.BuildingPart` y, si se facilita, `posicion_relativa` del DXF.
    - Cuando `incluir_sombras_propias=True` (por defecto), contempla las sombras propias
      arrojadas por alas en L/U, patios interiores, retranqueos y cuerpos más altos del mismo edificio.
    - Cuando `usar_lidar_pnoa=True` (Península y Baleares), refina las alturas de cubierta mediante `mdsn_e025`.
    """
    coords, mdt, parts, fuentes, cache_hit = _cargar_entorno_3d_rc(
        referencia_catastral=referencia_catastral,
        altura_planta_m=altura_planta_m,
        altura_peto_m=altura_peto_m,
        radio_m=radio_m,
        usar_cache=usar_cache,
        usar_lidar_pnoa=usar_lidar_pnoa,
    )
    x_c, y_c = coords["x_utm"], coords["y_utm"]

    obs_info = resolver_punto_observador_fachada(
        x_centro=x_c,
        y_centro=y_c,
        building_parts=parts,
        refcat_14=coords["refcat_14"],
        fachada_observador=fachada_observador,
        planta_observador=planta_observador,
        posicion_relativa=posicion_relativa,
        altura_planta_m=altura_planta_m,
        dimensiones_dxf_m=dimensiones_dxf_m,
        longitudes_por_orientacion=longitudes_por_orientacion,
        marco_completo=marco_completo,
        punto_dxf_utm=punto_dxf_utm,
    )
    if punto_observador_utm is not None:
        obs_x, obs_y = float(punto_observador_utm[0]), float(punto_observador_utm[1])
    else:
        obs_x, obs_y = obs_info["obs_x"], obs_info["obs_y"]

    z_terreno = sample_mdt(mdt, obs_x, obs_y)
    altura_obs_sobre_rasante = max(1.5, (max(0, planta_observador) + 0.5) * altura_planta_m)
    obs_z = z_terreno + altura_obs_sobre_rasante

    profile = calcular_horizonte_sombras_360(
        obs_x=obs_x,
        obs_y=obs_y,
        obs_z=obs_z,
        mdt=mdt,
        building_parts=parts,
        exclude_refcat=coords["refcat_14"],
        max_dist_m=radio_m,
        tol_simplificacion_deg=tol_simplificacion_deg,
        incluir_sombras_propias=incluir_sombras_propias,
        facade_normal=obs_info["facade_normal"],
    )

    poligonos = profile["poligonos_ce3x"]
    matriz_48 = calcular_matriz_48_sectores_ce3x(poligonos, es_canarias=coords["es_canarias"])
    suf_fach = "" if obs_info["fachada"] == "Centro" else f" {obs_info['fachada']}"
    nom_pat = (nombre_patron or f"Sombras {coords['refcat_14'][:7]} P{planta_observador}{suf_fach}").strip()

    png_generado = None
    if ruta_carta_solar_png:
        prop_txt = "con sombras propias" if incluir_sombras_propias else "sin sombras propias"
        desc_obs = (
            f"Fachada {obs_info['fachada']} · Planta {planta_observador} "
            f"(+{altura_obs_sobre_rasante:.1f} m s/rasante, Z={obs_z:.1f} m) · Radio {int(radio_m)} m · {prop_txt}"
        )
        png_generado = renderizar_carta_solar_ce3x_png(
            profile=profile,
            lat_deg=coords["latitud"],
            titulo_ubicacion=f"{coords['refcat_14']} — {obs_info['fachada']} ({coords['direccion']})",
            desc_observador=desc_obs,
            ruta_png=ruta_carta_solar_png,
        )

    return {
        "valido": True,
        "cache_hit": cache_hit,
        "referencia_catastral": coords["refcat_14"],
        "direccion": coords["direccion"],
        "latitud": coords["latitud"],
        "longitud": coords["longitud"],
        "epsg_utm": coords["epsg_utm"],
        "es_canarias": coords["es_canarias"],
        "fachada_observador": obs_info["fachada"],
        "observador_utm": [round(obs_x, 2), round(obs_y, 2)],
        "normal_fachada": list(obs_info["facade_normal"]) if obs_info["facade_normal"] else None,
        "resuelto_en_huella_catastral": obs_info["resuelto_en_huella"],
        "ubicacion_origen": obs_info.get("ubicacion_origen", "huella_catastro"),
        "ubicacion_dxf_aplicada": bool((posicion_relativa is not None or punto_dxf_utm is not None) and obs_info.get("resuelto_en_huella")),
        "num_edificios_lidar_pnoa": sum(1 for bp in parts if bp.get("height_source") == "PNOA-LiDAR (mdsn_e025)"),
        "incluye_sombras_propias": incluir_sombras_propias,
        "sombras_propias_detectadas": profile["sombras_propias_detectadas"],
        "max_elev_sombra_propia_deg": profile["max_elev_sombra_propia_deg"],
        "cota_terreno_m": round(z_terreno, 2),
        "altura_observador_sobre_rasante_m": round(altura_obs_sobre_rasante, 2),
        "cota_observador_m": round(obs_z, 2),
        "num_edificios_vecinos": profile["num_neighbor_parts"],
        "num_cuerpos_propios": profile["num_own_parts"],
        "fuentes_utilizadas": fuentes,
        "patron_ce3x": {
            "nombre": nom_pat,
            "poligonos": poligonos,
            "matriz_48_sectores": matriz_48,
            "es_canarias": coords["es_canarias"],
            "num_poligonos": len(poligonos),
            "sombra_media_48_pct": round(sum(matriz_48) / 48.0, 1),
            "sombra_max_sector_pct": max(matriz_48) if matriz_48 else 0,
            "vertices_simplificados": profile["ce3x_vertices"],
        },
        "resumen_sectores": profile["sectors"],
        "carta_solar_png": png_generado,
    }


def calcular_patrones_sombras_por_fachadas_desde_rc(
    referencia_catastral: str,
    fachadas: Sequence[str | dict[str, Any]],
    planta_observador: int = 1,
    altura_planta_m: float = 3.0,
    altura_peto_m: float = 1.0,
    radio_m: float = 150.0,
    prefijo_nombre: str | None = None,
    directorio_cartas_png: str | None = None,
    tol_simplificacion_deg: float = 2.5,
    incluir_sombras_propias: bool = True,
    usar_cache: bool = True,
    usar_lidar_pnoa: bool = True,
    dimensiones_dxf_m: Sequence[float] | None = None,
    longitudes_por_orientacion: dict[str, float] | None = None,
    marco_completo: bool = False,
) -> dict[str, Any]:
    """
    Calcula en una sola pasada (reutilizando la descarga 3D Catastro + MDT2/MDT05 + PNOA-LiDAR) un patrón
    de sombras específico con sombras propias para cada fachada o elemento indicado.
    Admite cadenas simples (ej. ['Oeste', 'Norte', 'Patio_Sur']) o descriptores dict
    `{'nombre': 'Muro de fachada FS 1', 'orientacion': 'Sur', 'planta_observador': 3, 'posicion_relativa': [0.87, 0.0]}`.
    """
    resultados: list[dict[str, Any]] = []
    patrones_para_cex: list[dict[str, Any]] = []
    rc_clean = referencia_catastral.strip().upper()[:14]

    for fach in fachadas:
        pos_rel: Sequence[float] | None = None
        pt_utm: Sequence[float] | None = None
        if isinstance(fach, dict):
            nombre_base = str(
                fach.get("nombre") or fach.get("fachada") or fach.get("orientacion") or ""
            ).strip()
            orientacion_obs = str(
                fach.get("orientacion") or fach.get("fachada_observador") or nombre_base
            ).strip()
            planta_fach = int(fach.get("planta_observador", planta_observador))
            raw_pos = fach.get("posicion_relativa") or fach.get("posicion_relativa_dxf")
            if isinstance(raw_pos, (list, tuple)) and len(raw_pos) >= 2:
                pos_rel = raw_pos
            raw_utm = fach.get("punto_medio_utm_dxf") or fach.get("punto_dxf_utm")
            if isinstance(raw_utm, (list, tuple)) and len(raw_utm) >= 2:
                pt_utm = raw_utm
        else:
            nombre_base = str(fach).strip()
            orientacion_obs = nombre_base
            planta_fach = planta_observador

        if not nombre_base:
            continue

        if prefijo_nombre:
            nom: str | None = f"{prefijo_nombre} {nombre_base}".strip()
        elif isinstance(fach, dict) and str(fach.get("nombre") or "").strip():
            nom = nombre_base
        else:
            nom = None

        ruta_png = None
        if directorio_cartas_png:
            slug = re.sub(r"[^A-Za-z0-9_\-]+", "_", nombre_base).strip("_") or "fachada"
            ruta_png = os.path.join(
                directorio_cartas_png,
                f"Carta_Solar_{rc_clean}_P{planta_fach}_{slug}.png",
            )
        res = calcular_patron_sombras_real_desde_rc(
            referencia_catastral=referencia_catastral,
            planta_observador=planta_fach,
            altura_planta_m=altura_planta_m,
            altura_peto_m=altura_peto_m,
            radio_m=radio_m,
            nombre_patron=nom,
            ruta_carta_solar_png=ruta_png,
            tol_simplificacion_deg=tol_simplificacion_deg,
            usar_cache=usar_cache,
            fachada_observador=orientacion_obs or "Centro",
            incluir_sombras_propias=incluir_sombras_propias,
            posicion_relativa=pos_rel,
            usar_lidar_pnoa=usar_lidar_pnoa,
            dimensiones_dxf_m=dimensiones_dxf_m,
            longitudes_por_orientacion=longitudes_por_orientacion,
            marco_completo=marco_completo or (orientacion_obs == "Centro"),
            punto_dxf_utm=pt_utm,
        )
        res["nombre_elemento"] = nombre_base
        resultados.append(res)
        patrones_para_cex.append(res["patron_ce3x"])

    return {
        "valido": True,
        "referencia_catastral": rc_clean,
        "planta_observador": planta_observador,
        "incluir_sombras_propias": incluir_sombras_propias,
        "num_fachadas_calculadas": len(resultados),
        "fachadas": resultados,
        "patrones_ce3x": patrones_para_cex,
    }

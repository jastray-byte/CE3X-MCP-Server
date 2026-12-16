"""
Lector ligero en Python puro (sin openpyxl) de hojas Excel (.xlsx / .xlsm) de cálculo
CTE DB-HE 4 (Demanda diaria de ACS en litros/día) y CTE DB-HS 3 (Ventilación en ren/h).

Funciona sobre cualquier libro Excel estándar de cálculo HE4/HS3 utilizado en estudios de
arquitectura técnica (por ejemplo `HE4_2019_HS3_2017.xlsm`), leyendo únicamente los valores
cacheados XML dentro del ZIP sin ejecutar macros.
"""

from __future__ import annotations

import os
import re
import zipfile
from typing import Any

import defusedxml.ElementTree as ET

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_RE_CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")


def _col_to_idx(col: str) -> int:
    idx = 0
    for ch in col:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _idx_to_col(idx: int) -> str:
    out = []
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def _leer_hoja_celdas(zf: zipfile.ZipFile, sheet_path: str, sst: list[str]) -> dict[tuple[int, int], Any]:
    """Devuelve dict `(row, col_idx) -> valor (str | float)` de una hoja XML."""
    root = ET.fromstring(zf.read(sheet_path))  # nosec B314
    cells: dict[tuple[int, int], Any] = {}
    for c in root.findall(".//m:c", _NS):
        ref = c.attrib.get("r", "")
        m = _RE_CELL_REF.match(ref)
        if not m:
            continue
        col_i = _col_to_idx(m.group(1))
        row_i = int(m.group(2))
        t = c.attrib.get("t", "")
        v_el = c.find("m:v", _NS)
        if v_el is None or v_el.text is None:
            continue
        if t == "s":
            if v_el.text.isdigit() and int(v_el.text) < len(sst):
                cells[(row_i, col_i)] = sst[int(v_el.text)].strip()
        elif t in ("str", "inlineStr"):
            cells[(row_i, col_i)] = v_el.text.strip()
        else:
            try:
                cells[(row_i, col_i)] = float(v_el.text)
            except ValueError:
                cells[(row_i, col_i)] = v_el.text.strip()
    return cells


def leer_he4_hs3_excel(ruta_excel: str) -> dict[str, Any]:
    """
    Extrae automáticamente `demanda_acs_l_dia` (CTE DB-HE 4) y `ventilacion_ren_h` (CTE DB-HS 3)
    de un libro Excel (.xlsx / .xlsm) sin necesidad de dependencias externas ni ejecución de macros.
    """
    if not ruta_excel or not os.path.exists(ruta_excel):
        return {"valido": False, "error": f"Archivo Excel no encontrado: {ruta_excel}"}

    try:
        with zipfile.ZipFile(ruta_excel, "r") as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                return {"valido": False, "error": "Archivo no reconocido como libro Excel OpenXML (.xlsx/.xlsm)."}

            # Shared strings
            sst: list[str] = []
            if "xl/sharedStrings.xml" in names:
                sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))  # nosec B314
                for si in sst_root.findall("m:si", _NS):
                    sst.append("".join(t.text or "" for t in si.findall(".//m:t", _NS)))

            # Map sheet filenames in order
            sheet_files = sorted(
                [n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)],
                key=lambda s: int(re.search(r"sheet(\d+)\.xml$", s).group(1)),  # type: ignore[union-attr]
            )

            acs_candidatos: list[tuple[int, float, str]] = []
            vent_candidatos: list[tuple[int, float, str]] = []

            for sf in sheet_files:
                cells = _leer_hoja_celdas(zf, sf, sst)
                if not cells:
                    continue
                texto_hoja = " ".join(str(v).lower() for v in cells.values() if isinstance(v, str))
                es_hoja_hs3 = ("hs3" in texto_hoja or "hs 3" in texto_hoja) and "ventilaci" in texto_hoja

                for (r, c), val in cells.items():
                    if not isinstance(val, str):
                        continue
                    low = val.lower().strip()

                    # 1. Demanda diaria de ACS (litros/día)
                    if any(
                        pat in low
                        for pat in (
                            "consumo acs (l/d)",
                            "demanda [l/día]",
                            "demanda [l/dia]",
                            "demanda total l/dia",
                            "demanda total l/día",
                            "demanda diaria de acs",
                            "demanda diaria acs",
                            "litros/día a 60",
                            "litros/dia a 60",
                        )
                    ):
                        # Buscar número en celdas derecha (+1, +2) o abajo (+1)
                        for dr, dc, prio in ((0, 1, 1), (1, 0, 2), (0, 2, 3), (2, 0, 4)):
                            nv = cells.get((r + dr, c + dc))
                            if isinstance(nv, float) and 10.0 <= nv <= 50000.0:
                                ref = f"{os.path.basename(sf)}!{_idx_to_col(c + dc)}{r + dr}"
                                acs_candidatos.append((prio, round(nv, 1), ref))
                                break

                    # 2. Tasa de ventilación (ren/h)
                    if low in ("ren/hora", "ren/h", "renovaciones/hora", "tasa ventilación (ren/h)"):
                        for dr, dc, prio_base in ((1, 0, 1), (0, 1, 2), (2, 0, 3)):
                            nv = cells.get((r + dr, c + dc))
                            if isinstance(nv, float) and 0.05 <= nv <= 5.0:
                                prio = prio_base if es_hoja_hs3 else prio_base + 5
                                ref = f"{os.path.basename(sf)}!{_idx_to_col(c + dc)}{r + dr}"
                                vent_candidatos.append((prio, round(nv, 2), ref))
                                break

            acs_val, acs_ref = (None, None)
            if acs_candidatos:
                acs_candidatos.sort(key=lambda t: t[0])
                _, acs_val, acs_ref = acs_candidatos[0]

            vent_val, vent_ref = (None, None)
            if vent_candidatos:
                vent_candidatos.sort(key=lambda t: t[0])
                _, vent_val, vent_ref = vent_candidatos[0]

            return {
                "valido": True,
                "archivo_excel": os.path.abspath(ruta_excel),
                "demanda_acs_l_dia": acs_val,
                "origen_acs": acs_ref,
                "ventilacion_ren_h": vent_val,
                "origen_ventilacion": vent_ref,
            }
    except Exception as e:
        return {"valido": False, "error": f"Error leyendo Excel HE4/HS3: {e!s}"}


_RE_RC_CAT = re.compile(r"^[0-9]{7}[A-Z]{2}[0-9]{4}[A-Z][0-9]{4}[A-Z]{2}$")
_RE_ES = re.compile(r"\bEs\s*[:.]\s*([A-Z0-9]+)", re.IGNORECASE)
_RE_PL = re.compile(r"\bPl\s*[:.]\s*([A-Z0-9]+)", re.IGNORECASE)
_RE_PT = re.compile(r"\bPt\s*[:.]\s*([A-Z0-9]+)", re.IGNORECASE)


def _normalizar_token_planta(tok: str) -> str:
    t = tok.strip().upper().replace("º", "").replace("ª", "")
    if t in ("PB", "BJ", "BAJO", "B", "0", "00"):
        return "00"
    if t in ("EN", "ENT", "ENTRESUELO"):
        return "EN"
    if t.isdigit():
        return f"{int(t):02d}"
    return t


def _normalizar_token_puerta(tok: str) -> str:
    t = tok.strip().upper()
    if t in ("D", "DR", "DCH", "DCHA", "DER", "DERECHA", "DRCHA"):
        return "DR"
    if t in ("I", "IZ", "IZQ", "IZDA", "IZQUIERDA", "IZQDA"):
        return "IZ"
    if t in ("C", "CT", "CTR", "CENTRO"):
        return "CN"
    if t.isdigit():
        return f"{int(t):02d}"
    return t


def leer_listado_inmuebles_catastro_excel(ruta_excel: str) -> list[dict[str, Any]]:
    """
    Extrae la tabla oficial de inmuebles (`Listado_inmuebles.xlsx` de la Sede Electrónica del Catastro)
    devolviendo referencia catastral, dirección, uso, superficie construida, año y planta/puerta.
    """
    if not ruta_excel or not os.path.exists(ruta_excel):
        return []
    inmuebles: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(ruta_excel, "r") as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                return []
            sst: list[str] = []
            if "xl/sharedStrings.xml" in names:
                sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))  # nosec B314
                for si in sst_root.findall("m:si", _NS):
                    sst.append("".join(t.text or "" for t in si.findall(".//m:t", _NS)))
            sheet_files = sorted(
                [n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)],
                key=lambda s: int(re.search(r"sheet(\d+)\.xml$", s).group(1)),  # type: ignore[union-attr]
            )
            for sf in sheet_files:
                cells = _leer_hoja_celdas(zf, sf, sst)
                if not cells:
                    continue
                rows_by_num: dict[int, dict[int, Any]] = {}
                for (r, c), val in cells.items():
                    rows_by_num.setdefault(r, {})[c] = val
                for r_idx in sorted(rows_by_num):
                    row_map = rows_by_num[r_idx]
                    rc_val = None
                    rc_col = None
                    for c_idx in sorted(row_map):
                        cand = str(row_map[c_idx]).strip().upper()
                        if _RE_RC_CAT.match(cand):
                            rc_val = cand
                            rc_col = c_idx
                            break
                    if not rc_val or rc_col is None:
                        continue
                    dir_str = str(row_map.get(rc_col + 1, "")).strip()
                    uso_str = str(row_map.get(rc_col + 2, "")).strip()
                    sup_raw = row_map.get(rc_col + 3)
                    ano_raw = row_map.get(rc_col + 4)
                    sup_val = float(sup_raw) if isinstance(sup_raw, (int, float)) else None
                    ano_val = int(float(ano_raw)) if isinstance(ano_raw, (int, float)) else None

                    m_es = _RE_ES.search(dir_str)
                    m_pl = _RE_PL.search(dir_str)
                    m_pt = _RE_PT.search(dir_str)
                    esc = m_es.group(1) if m_es else ""
                    pl = _normalizar_token_planta(m_pl.group(1)) if m_pl else ""
                    pt = _normalizar_token_puerta(m_pt.group(1)) if m_pt else ""
                    inmuebles.append({
                        "referencia_catastral": rc_val,
                        "direccion": dir_str,
                        "uso": uso_str,
                        "superficie_construida_m2": sup_val,
                        "ano_construccion": ano_val,
                        "escalera": esc,
                        "planta": pl,
                        "puerta": pt,
                    })
    except Exception:
        return []
    return inmuebles


def emparejar_inmueble_catastro(
    inmuebles: list[dict[str, Any]],
    planta_puerta: str | None,
) -> dict[str, Any] | None:
    """Busca un inmueble concreto en la tabla catastral a partir de expresiones tipo '3ºD', 'Pl:03 Pt:DR', 'Bajo A'."""
    if not inmuebles or not planta_puerta:
        return None
    q = planta_puerta.strip().upper()

    # Formato explícito Pl:XX Pt:YY
    m_pl = re.search(r"Pl\s*[:.]\s*([A-Z0-9]+)", q, re.IGNORECASE)
    m_pt = re.search(r"Pt\s*[:.]\s*([A-Z0-9]+)", q, re.IGNORECASE)
    if m_pl:
        pl_q = _normalizar_token_planta(m_pl.group(1))
        pt_q = _normalizar_token_puerta(m_pt.group(1)) if m_pt else ""
    else:
        # Formatos libres: '3ºD', '3D', '3º Dcha', '1º Izq', 'Bajo A', 'PB B'
        m_free = re.match(
            r"^\s*(?:planta\s*)?(bajo|pb|bj|entresuelo|en|\d+)\s*[ºª.\-\s]*([a-z0-9]+)?\s*$",
            q,
            re.IGNORECASE,
        )
        if not m_free:
            return None
        pl_q = _normalizar_token_planta(m_free.group(1))
        pt_q = _normalizar_token_puerta(m_free.group(2) or "")

    cands = [
        inm for inm in inmuebles
        if inm.get("planta") == pl_q and (not pt_q or inm.get("puerta") == pt_q)
    ]
    if len(cands) == 1:
        return cands[0]
    return None

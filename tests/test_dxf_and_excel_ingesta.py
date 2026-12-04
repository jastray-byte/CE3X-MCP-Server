"""Pruebas unitarias v2.0.0: lector DXF de envolvente térmica, lector Excel HE4/HS3 y auditor de carpeta de estudio."""

from __future__ import annotations

import zipfile
from pathlib import Path

import ce3x_mcp.server as mcp_server
from ce3x_mcp.services.dxf_envelope_parser import analizar_plano_dxf_envolvente
from ce3x_mcp.services.he4_hs3_excel_parser import leer_he4_hs3_excel
from ce3x_mcp.services.smart_folder_auditor import auditar_carpeta_inmueble


def _crear_dxf_sintetico(path: Path) -> Path:
    """Genera un DXF ASCII sintético con 2 vistas, capas de envolvente, carpinterías, cotas y cubiertas."""
    lines = ["0", "SECTION", "2", "ENTITIES"]

    def add_mtext(layer: str, x: float, y: float, text: str) -> None:
        lines.extend(["0", "MTEXT", "8", layer, "10", f"{x:.2f}", "20", f"{y:.2f}", "1", text])

    def add_lwpoly(layer: str, pts: list[tuple[float, float]], closed: bool = True) -> None:
        lines.extend(["0", "LWPOLYLINE", "8", layer, "90", str(len(pts)), "70", "1" if closed else "0"])
        for px, py in pts:
            lines.extend(["10", f"{px:.2f}", "20", f"{py:.2f}"])

    def add_line(layer: str, x1: float, y1: float, x2: float, y2: float) -> None:
        lines.extend([
            "0", "LINE", "8", layer,
            "10", f"{x1:.2f}", "20", f"{y1:.2f}",
            "11", f"{x2:.2f}", "21", f"{y2:.2f}",
        ])

    def add_dim(layer: str, x1: float, y1: float, x2: float, y2: float, val: float) -> None:
        lines.extend([
            "0", "DIMENSION", "8", layer,
            "13", f"{x1:.2f}", "23", f"{y1:.2f}",
            "14", f"{x2:.2f}", "24", f"{y2:.2f}",
            "42", f"{val:.2f}",
        ])

    # Vista 1 (izquierda, x ~ 0..10): distribución + alturas + superficie útil
    add_mtext("0", 2.0, 5.0, r"{\fVerdana;Sal\U+00F3n}")
    add_mtext("0", 2.0, 4.7, "S = 24,20 m\\U+00B2")
    add_mtext("0", 2.0, 4.4, "h = 2,55 m")
    add_mtext("0", 6.0, 5.0, "Dormitorio 1")
    add_mtext("0", 6.0, 4.7, "S = 14,00 m\\U+00B2")
    add_mtext("0", 8.5, 5.0, "Dormitorio 2")
    add_mtext("0", 8.5, 4.7, "S = 12,00 m\\U+00B2")
    add_mtext("0", 1.0, 8.5, "Terraza")
    add_mtext("0", 1.0, 8.2, "S = 8,50 m\\U+00B2")
    add_mtext("0", 4.0, 1.0, "S. \\U+00FAtil total = 64,20 m\\U+00B2")
    add_mtext("COTAS", 0.2, 4.0, "FO 1")
    add_mtext("COTAS", 5.0, 8.0, "FN 1")
    add_mtext("04.CUBIERTAS", 5.0, 4.0, "C 1")

    # Vista 2 (derecha, +30 m en X): envolvente completa + carpinterías + suelos + cubiertas
    dx = 30.0
    add_mtext("COTAS", dx + 0.2, 4.0, "FO 1")
    add_dim("_Cotas", dx + 0.0, 1.0, dx + 0.0, 7.0, 6.00)
    add_mtext("COTAS", dx + 5.0, 8.0, "FN 1")
    add_dim("_Cotas", dx + 0.0, 8.0, dx + 10.0, 8.0, 10.00)

    # Cubierta cerrada 64.20 m² (10.0 x 6.42)
    add_lwpoly("04.CUBIERTAS", [(dx, 1.0), (dx + 10.0, 1.0), (dx + 10.0, 7.42), (dx, 7.42)], closed=True)
    add_mtext("04.CUBIERTAS", dx + 5.0, 4.0, "C 1")

    # Suelo en voladizo 1.50 m² (1.5 x 1.0)
    add_lwpoly("01-SUELOS", [(dx, 1.0), (dx + 1.5, 1.0), (dx + 1.5, 2.0), (dx, 2.0)], closed=True)
    add_mtext("01-SUELOS", dx + 0.7, 1.5, "S 1")

    # Carpinterías reales
    add_line("02-CARPINTERIAS", dx + 0.0, 2.5, dx + 0.0, 4.1)  # 1.60 m -> VO 1
    add_mtext("02-CARPINTERIAS", dx + 0.3, 3.3, "VO 1")
    add_line("02-CARPINTERIAS", dx + 0.0, 5.0, dx + 0.0, 5.95)  # 0.95 m -> PO 1
    add_mtext("02-CARPINTERIAS", dx + 0.3, 5.5, "PO 1")
    add_line("02-CARPINTERIAS", dx + 4.0, 8.0, dx + 6.2, 8.0)  # 2.20 m -> VN 1
    add_mtext("02-CARPINTERIAS", dx + 5.1, 7.7, "VN 1")

    lines.extend(["0", "ENDSEC", "0", "EOF"])
    path.write_text("\n".join(lines), encoding="latin1")
    return path


def _crear_excel_he4_hs3_sintetico(path: Path) -> Path:
    """Genera un archivo .xlsm OpenXML mínimo con valores cacheados de ACS (84 l/día) y HS3 (0.5938 ren/h)."""
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheets><sheet name="HS3" sheetId="1"/><sheet name="HE4" sheetId="2"/></sheets>'
        '</workbook>'
    )
    shared_strings = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<si><t>CÁLCULO VENTILACIÓN DB HS3</t></si>'
        '<si><t>Ren/hora</t></si>'
        '<si><t>Consumo ACS (l/d):</t></si>'
        '</sst>'
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="B1" t="s"><v>0</v></c></row>'
        '<row r="2"><c r="I2" t="s"><v>1</v></c></row>'
        '<row r="3"><c r="I3"><v>0.5938</v></c></row>'
        '</sheetData></worksheet>'
    )
    sheet2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="21"><c r="F21" t="s"><v>2</v></c><c r="G21"><v>84</v></c></row>'
        '</sheetData></worksheet>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/sharedStrings.xml", shared_strings)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)
        zf.writestr("xl/worksheets/sheet2.xml", sheet2)
    return path


def test_dxf_envelope_parser_completo(tmp_path: Path):
    dxf_file = _crear_dxf_sintetico(tmp_path / "planta_envolvente.dxf")
    res = analizar_plano_dxf_envolvente(str(dxf_file))

    assert res["valido"] is True
    assert res["superficie_util_m2"] == 64.2
    assert res["altura_libre_m"] == 2.55
    assert res["numero_dormitorios"] == 2
    assert res["orientaciones_fachadas"] == ["Norte", "Oeste"]

    opacos = {o["codigo_dxf"]: o for o in res["opacos_ce3x"]}
    assert set(opacos.keys()) == {"FO 1", "FN 1", "C 1", "S 1"}
    assert opacos["FO 1"]["longitud_m"] == 6.0
    assert opacos["FO 1"]["superficie_m2"] == 15.3
    assert opacos["FN 1"]["longitud_m"] == 10.0
    assert opacos["C 1"]["superficie_m2"] == 64.2
    assert opacos["S 1"]["superficie_m2"] == 1.5

    huecos = {h["codigo_dxf"]: h for h in res["huecos_ce3x"]}
    assert set(huecos.keys()) == {"VO 1", "PO 1", "VN 1"}
    assert huecos["VO 1"]["cerramiento_asociado"] == "Fachada FO 1"
    assert huecos["VO 1"]["ancho_m"] == 1.6
    assert huecos["PO 1"]["cerramiento_asociado"] == "Fachada FO 1"
    assert huecos["PO 1"]["ancho_m"] == 0.95
    assert huecos["PO 1"]["alto_m"] == 2.0
    assert huecos["VN 1"]["cerramiento_asociado"] == "Fachada FN 1"
    assert huecos["VN 1"]["ancho_m"] == 2.2


def test_he4_hs3_excel_parser(tmp_path: Path):
    xl = _crear_excel_he4_hs3_sintetico(tmp_path / "HE4_2019_HS3_2017.xlsm")
    res = leer_he4_hs3_excel(str(xl))
    assert res["valido"] is True
    assert res["demanda_acs_l_dia"] == 84.0
    assert res["ventilacion_ren_h"] == 0.59


def test_auditor_carpeta_estudio_real_dxf_y_excel(tmp_path: Path):
    (tmp_path / "Planimetria").mkdir()
    (tmp_path / "Datos").mkdir()
    (tmp_path / "Fotografias").mkdir()
    _crear_dxf_sintetico(tmp_path / "Planimetria" / "Proyecto_Planta_V2.dxf")
    _crear_excel_he4_hs3_sintetico(tmp_path / "HE4_2019_HS3_2017.xlsm")

    aud = auditar_carpeta_inmueble(str(tmp_path))
    assert aud["estado"] == "auditado"
    d = aud["datos_listos_para_ce3x"]
    assert d["superficie_util"] == 64.2
    assert d["altura_libre"] == 2.55
    assert d["demanda_acs_l_dia"] == 84.0
    # Primacía normativa CTE DB-HS 3: para 64.20 m² × 2.55 m y 2 dorm. -> 86.4 / 163.71 = 0.53 ren/h
    # (prevalece frente al Excel auxiliar desactualizado de 0.59 ren/h y registra la discrepancia)
    assert d["ventilacion_ren_h"] == 0.53
    assert aud["calculo_normativo_cte"]["db_hs3_ventilacion"]["contraste_excel"]["conforme_cte"] is False
    assert len(d["opacos_dxf"]) == 4
    assert len(d["huecos_dxf"]) == 3

    # Verificar wrappers MCP directos en server.py
    r_dxf = mcp_server.analizar_plano_dxf_envolvente(str(tmp_path / "Planimetria" / "Proyecto_Planta_V2.dxf"))
    assert r_dxf["valido"] is True and r_dxf["superficie_util_m2"] == 64.2
    r_xl = mcp_server.leer_calculo_he4_hs3_excel(str(tmp_path / "HE4_2019_HS3_2017.xlsm"))
    assert r_xl["valido"] is True and r_xl["demanda_acs_l_dia"] == 84.0

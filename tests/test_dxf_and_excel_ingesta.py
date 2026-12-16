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


def test_dxf_generico_islas_cadenas_y_fallback_sin_etiquetas(tmp_path: Path):
    """Verifica mejoras universales DXF: islas en cubierta, cadenas de cotas, exclusión ENH y plano sin etiquetas."""
    # Caso A: cubierta con 2 patinillos interiores, capa 11-E.N.H., cadena de cotas colineales y medianería MO 1
    p_a = tmp_path / "dxf_islas_y_cadenas.dxf"
    lines_a = ["0", "SECTION", "2", "ENTITIES"]
    lines_a.extend(["0", "MTEXT", "8", "0", "10", "5.0", "20", "5.0", "1", "Salón"])
    lines_a.extend(["0", "MTEXT", "8", "0", "10", "5.0", "20", "4.7", "1", "S = 25,00 m²"])
    lines_a.extend(["0", "MTEXT", "8", "11-E.N.H.", "10", "5.0", "20", "4.5", "1", "S = 52,85 m²"])
    lines_a.extend(["0", "MTEXT", "8", "11-E.N.H.", "10", "5.0", "20", "4.3", "1", "PHs1"])
    lines_a.extend(["0", "MTEXT", "8", "COTAS", "10", "2.0", "20", "8.2", "1", "FO 2"])
    lines_a.extend(["0", "MTEXT", "8", "COTAS", "10", "7.0", "20", "8.2", "1", "MO 1"])
    # Dos cotas colineales contiguas para FO 2: 4.10 + 2.71 = 6.81
    lines_a.extend(["0", "DIMENSION", "8", "_Cotas", "13", "0.0", "23", "8.0", "14", "0.0", "24", "3.9", "42", "4.10"])
    lines_a.extend(["0", "DIMENSION", "8", "_Cotas", "13", "0.0", "23", "3.9", "14", "0.0", "24", "1.19", "42", "2.71"])
    # Cubierta 10x6 = 60 m² con dos huecos interiores de 1.0 y 0.5 m² -> neto 58.5 m²
    lines_a.extend(["0", "LWPOLYLINE", "8", "MI_TECHO", "90", "4", "70", "1", "10", "0", "20", "0", "10", "10", "20", "0", "10", "10", "20", "6", "10", "0", "20", "6"])
    lines_a.extend(["0", "LWPOLYLINE", "8", "MI_TECHO", "90", "4", "70", "1", "10", "2", "20", "2", "10", "3", "20", "2", "10", "3", "20", "3", "10", "2", "20", "3"])
    lines_a.extend(["0", "LWPOLYLINE", "8", "MI_TECHO", "90", "4", "70", "1", "10", "6", "20", "2", "10", "7", "20", "2", "10", "7", "20", "2.5", "10", "6", "20", "2.5"])
    lines_a.extend(["0", "MTEXT", "8", "MI_TECHO", "10", "5.0", "20", "3.0", "1", "C 1"])
    lines_a.extend(["0", "ENDSEC", "0", "EOF"])
    p_a.write_text("\n".join(lines_a), encoding="latin1")

    res_a = analizar_plano_dxf_envolvente(
        str(p_a),
        altura_libre_defecto_m=2.5,
        mapeo_capas={"cubiertas": ["MI_TECHO"]},
    )
    assert res_a["modo_extraccion"] == "etiquetas_dxf"
    assert all(e["superficie_m2"] != 52.85 for e in res_a["estancias"])
    op_a = {o["codigo_dxf"]: o for o in res_a["opacos_ce3x"]}
    assert op_a["C 1"]["superficie_m2"] == 58.5
    assert op_a["FO 2"]["longitud_m"] == 6.81
    assert res_a["resumen"]["num_medianerias_dxf"] == 1
    assert res_a["medianerias_dxf"][0]["codigo_dxf"] == "MO 1"

    # Caso B: plano genérico de otro estudio SIN etiquetas FO/FS/VS, solo contorno + carpinterías + capas propias
    p_b = tmp_path / "dxf_sin_etiquetas.dxf"
    lines_b = [
        "0", "SECTION", "2", "ENTITIES",
        "0", "MTEXT", "8", "TEXTOS", "10", "4.0", "20", "3.0", "1", "h = 2,70 m",
        "0", "MTEXT", "8", "TEXTOS", "10", "4.0", "20", "2.0", "1", "Dormitorio Principal",
        # Contorno rectangular 8.0 x 5.0 = 40.0 m² en capa personalizada ARQ-PERIMETRO
        "0", "LWPOLYLINE", "8", "ARQ-PERIMETRO", "90", "4", "70", "1",
        "10", "0", "20", "0", "10", "8", "20", "0", "10", "8", "20", "5", "10", "0", "20", "5",
        # Ventana de 1.50 m en fachada Sur (y=0) sobre capa personalizada ARQ-WIN
        "0", "LINE", "8", "ARQ-WIN", "10", "3.0", "20", "0.0", "11", "4.5", "21", "0.0",
        "0", "ENDSEC", "0", "EOF",
    ]
    p_b.write_text("\n".join(lines_b), encoding="latin1")

    res_b = analizar_plano_dxf_envolvente(
        str(p_b),
        mapeo_capas={"fachadas": ["ARQ-PERIMETRO"], "carpinterias": ["ARQ-WIN"]},
        norte_grados=0.0,
    )
    assert res_b["modo_extraccion"] == "geometria_contorno_fallback"
    assert res_b["superficie_util_m2"] == 40.0
    assert res_b["altura_libre_m"] == 2.7
    assert res_b["numero_dormitorios"] == 1
    assert res_b["resumen"]["num_fachadas"] == 4
    assert sorted(res_b["orientaciones_fachadas"]) == ["Este", "Norte", "Oeste", "Sur"]
    assert res_b["resumen"]["num_huecos"] == 1
    assert res_b["huecos_ce3x"][0]["orientacion"] == "Sur"
    assert res_b["huecos_ce3x"][0]["ancho_m"] == 1.5


def test_listado_catastro_multiunidad_y_alturas_pdf_confianza(tmp_path: Path):
    """Verifica ingesta universal de Listado_inmuebles.xlsx, alturas en PDF y niveles de confianza."""
    import pymupdf

    from ce3x_mcp.services.he4_hs3_excel_parser import (
        emparejar_inmueble_catastro,
        leer_listado_inmuebles_catastro_excel,
    )
    from ce3x_mcp.services.plan_parser import analizar_plano_distribucion_pdf

    # 1. Crear Listado_inmuebles.xlsx sintético formato Sede Electrónica del Catastro
    xl_cat = tmp_path / "Listado_inmuebles.xlsx"
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheets><sheet name="URBANO" sheetId="1"/></sheets></workbook>'
    )
    sst_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<si><t>8731012NJ4083S0000OX</t></si>'
        '<si><t>AV HERCULES 34 Es:1 Pl:00 Pt:A</t></si>'
        '<si><t>Comercial</t></si>'
        '<si><t>8731012NJ4083S0003SW</t></si>'
        '<si><t>AV HERCULES 34 Es:1 Pl:01 Pt:DR</t></si>'
        '<si><t>Residencial</t></si>'
        '<si><t>8731012NJ4083S0007HY</t></si>'
        '<si><t>AV HERCULES 34 Es:1 Pl:03 Pt:DR</t></si>'
        '</sst>'
    )
    sh_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c><c r="D1"><v>57</v></c><c r="E1"><v>1937</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>3</v></c><c r="B2" t="s"><v>4</v></c><c r="C2" t="s"><v>5</v></c><c r="D2"><v>63</v></c><c r="E2"><v>1937</v></c></row>'
        '<row r="3"><c r="A3" t="s"><v>6</v></c><c r="B3" t="s"><v>7</v></c><c r="C3" t="s"><v>5</v></c><c r="D3"><v>63</v></c><c r="E3"><v>1937</v></c></row>'
        '</sheetData></worksheet>'
    )
    with zipfile.ZipFile(xl_cat, "w") as zf:
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/sharedStrings.xml", sst_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sh_xml)

    inms = leer_listado_inmuebles_catastro_excel(str(xl_cat))
    assert len(inms) == 3
    assert emparejar_inmueble_catastro(inms, "3ºD")["referencia_catastral"] == "8731012NJ4083S0007HY"
    assert emparejar_inmueble_catastro(inms, "Pl:01 Pt:DR")["referencia_catastral"] == "8731012NJ4083S0003SW"
    assert emparejar_inmueble_catastro(inms, "Bajo A")["referencia_catastral"] == "8731012NJ4083S0000OX"

    # 2. PDF con altura libre acotada, dormitorios y escalera excluida
    pdf_path = tmp_path / "planta_pdf.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((50, 100), "Salón 22.00 m²\nDormitorio 1 13.50 m²\nCocina 8.00 m²\nEscalera 9.00 m²\nAltura libre: 2.50 m")
    doc.save(str(pdf_path))
    doc.close()

    r_pdf = analizar_plano_distribucion_pdf(str(pdf_path))
    assert r_pdf["valido"] is True
    assert r_pdf["altura_libre_m"] == 2.5
    assert r_pdf["numero_dormitorios"] == 1
    assert r_pdf["superficie_util_total_detectada_m2"] == 43.5

    # 3. Auditoría de carpeta con listado multi-unidad (sin vs con planta_puerta)
    aud_sin = auditar_carpeta_inmueble(str(tmp_path))
    assert len(aud_sin["inmuebles_catastro_detectados"]) == 3
    assert any("LISTADO CATASTRAL MULTI-UNIDAD" in q for q in aud_sin["preguntas_quirurgicas_al_tecnico"])

    aud_con = mcp_server.auditar_carpeta_visita(str(tmp_path), planta_puerta="3ºD")
    assert aud_con["referencia_catastral_encontrada"] == "8731012NJ4083S0007HY"
    assert aud_con["datos_listos_para_ce3x"]["altura_libre"] == 2.5
    assert "confirmado_fuente" in aud_con["extraccion_por_confianza"]
    campos_conf = {c["campo"] for c in aud_con["extraccion_por_confianza"]["confirmado_fuente"]}
    assert {"referencia_catastral", "superficie_util_m2", "altura_libre_m"}.issubset(campos_conf)


def test_gating_datos_faltantes_y_modo_borrador_vs_final(tmp_path):
    """Verifica que certificar_desde_carpeta_visita solicita datos faltantes por defecto y permite borrador o completado con overrides."""
    from ce3x_mcp import server as mcp_server
    from ce3x_mcp.services.cex_codec import leer_instalaciones_de_cex

    # Carpeta mínima incompleta: solo dirección básica en nota (sin RC, sin plano medido, sin altura, sin instalaciones)
    notas = tmp_path / "NOTAS_VISITA.txt"
    notas.write_text("Visita rápida a vivienda en Calle Real 10, A Coruña.\n", encoding="utf-8")

    # 1. Por defecto (ejecutar_como_borrador=False) debe detenerse y solicitar todos los datos faltantes sin generar .cex
    res_pend = mcp_server.certificar_desde_carpeta_visita(str(tmp_path))
    assert res_pend["estado"] == "pendiente_datos"
    assert res_pend["requiere_confirmacion"] is True
    campos_falt = {d["campo"] for d in res_pend["datos_faltantes"]}
    assert {"referencia_catastral", "superficie_util", "altura_libre", "tipo_calefaccion", "tipo_acs"}.issubset(campos_falt)
    assert not (tmp_path / "CERTIFICADO" / "Proyecto_CE3X.cex").exists()

    # 2. En modo borrador (ejecutar_como_borrador=True) genera entregables marcados como provisionales sin calderas 92%+8%
    res_borr = mcp_server.certificar_desde_carpeta_visita(str(tmp_path), ejecutar_como_borrador=True)
    assert res_borr["estado"] == "borrador_pendiente_datos"
    assert res_borr["es_borrador"] is True
    assert len(res_borr["datos_pendientes_completar"]) >= 4
    cex_borr = res_borr["entregables"]["proyecto_ce3x"]
    assert Path(cex_borr).exists()
    resumen_txt = Path(res_borr["entregables"]["resumen_entrega_txt"]).read_text(encoding="utf-8")
    assert "BORRADOR PROVISIONAL PENDIENTE DE APORTAR DATOS" in resumen_txt
    inst_borr = leer_instalaciones_de_cex(cex_borr)
    assert inst_borr["tiene_caldera_heredada_plantilla"] is False
    assert res_borr["auditoria_cex"]["valido"] is True

    # 3. Completando los datos solicitados en llamada final -> estado completado_exitoso y auditoría limpia
    res_fin = mcp_server.certificar_desde_carpeta_visita(
        str(tmp_path),
        referencia_catastral="8731012NJ4083S0007HY",
        superficie_util=68.5,
        altura_libre=2.55,
        tipo_calefaccion="EfectoJoule",
        tipo_acs="EfectoJoule",
        numero_dormitorios=2,
    )
    assert res_fin["estado"] == "completado_exitoso"
    assert res_fin["es_borrador"] is False
    assert res_fin["datos_pendientes_completar"] == []
    assert res_fin["auditoria_cex"]["valido"] is True
    assert abs(res_fin["auditoria_cex"]["resumen_datos"]["altura_libre_m"] - 2.55) < 0.01
    assert abs(res_fin["auditoria_cex"]["resumen_datos"]["superficie_util_m2"] - 68.5) < 0.01


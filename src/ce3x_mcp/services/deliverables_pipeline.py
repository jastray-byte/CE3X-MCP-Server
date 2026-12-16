"""Pipeline de compilación y empaquetado de entregables CE3X (.xml, .pdf, NextGen y RESUMEN_ENTREGA.txt)."""

from __future__ import annotations

import os
import re
import shutil
from typing import Any

import pymupdf as fitz

from ce3x_mcp.core.models import (
    ProyectoCertificacion,
    ResultadoCalificacion,
)
from ce3x_mcp.services.improvement_engine import calcular_paquetes_medidas_mejora
from ce3x_mcp.services.nextgen_report import generar_informe_justificativo_nextgen
from ce3x_mcp.services.pdf_compiler import compilar_pdf_desde_xml
from ce3x_mcp.services.xml_builder import generar_xml_oficial_30


def compilar_informe_mejoras_pdf(
    texto_md: str,
    ruta_pdf: str,
    titulo: str = "DICTAMEN OFICIAL DE MEDIDAS DE MEJORA Y SUBVENCIONES NEXTGEN",
) -> bool:
    """Compila el informe técnico de mejoras a PDF maquetado profesionalmente."""
    try:
        doc = fitz.open()
        lines = texto_md.split("\n")
        page = doc.new_page(width=595, height=842)

        rect_decor = fitz.Rect(0, 0, 595, 14)
        page.draw_rect(rect_decor, color=(0.08, 0.38, 0.74), fill=(0.08, 0.38, 0.74))

        rect_header = fitz.Rect(45, 35, 550, 75)
        page.draw_rect(rect_header, color=(0.85, 0.90, 0.95), fill=(0.95, 0.97, 1.0), width=1.0)
        page.insert_textbox(rect_header, f"\n   {titulo}", fontsize=11, fontname="helv", color=(0.08, 0.38, 0.74))

        y = 95
        for line in lines:
            if y > 790:
                page = doc.new_page(width=595, height=842)
                page.draw_rect(fitz.Rect(0, 0, 595, 8), color=(0.08, 0.38, 0.74), fill=(0.08, 0.38, 0.74))
                y = 45

            line_s = line.strip()
            if not line_s:
                y += 6
                continue

            if line_s.startswith("# "):
                r = fitz.Rect(45, y, 550, y + 24)
                page.insert_textbox(r, line_s.lstrip("# ").strip(), fontsize=12, fontname="helv", color=(0.08, 0.38, 0.74))
                y += 24
            elif line_s.startswith("## "):
                r = fitz.Rect(45, y, 550, y + 18)
                page.insert_textbox(r, line_s.lstrip("# ").strip(), fontsize=10, fontname="helv", color=(0.15, 0.25, 0.35))
                y += 19
            elif line_s.startswith("### "):
                r = fitz.Rect(45, y, 550, y + 16)
                page.insert_textbox(r, line_s.lstrip("# ").strip(), fontsize=9, fontname="helv", color=(0.25, 0.35, 0.45))
                y += 16
            elif line_s.startswith("- ") or line_s.startswith("* "):
                clean_item = re.sub(r"\*\*([^\*]+)\*\*", r"\1", line_s[2:].strip())
                r = fitz.Rect(55, y, 550, y + 14)
                page.insert_textbox(r, "• " + clean_item, fontsize=8.5, fontname="helv", color=(0.15, 0.15, 0.15))
                y += 14
            elif line_s.startswith("|"):
                cells = [c.strip() for c in line_s.split("|") if c.strip()]
                if cells and not all(set(c) <= set("-: ") for c in cells):
                    row_txt = "   |   ".join(cells)
                    r = fitz.Rect(45, y, 550, y + 13)
                    page.draw_rect(r, color=(0.92, 0.92, 0.92), fill=(0.97, 0.97, 0.98), width=0.5)
                    page.insert_textbox(r, " " + row_txt, fontsize=8, fontname="helv", color=(0.1, 0.1, 0.1))
                    y += 14
            else:
                clean_text = re.sub(r"\*\*([^\*]+)\*\*", r"\1", line_s)
                r = fitz.Rect(45, y, 550, y + 14)
                page.insert_textbox(r, clean_text, fontsize=8.5, fontname="helv", color=(0.15, 0.15, 0.15))
                y += 14

        for idx in range(len(doc)):
            p = doc[idx]
            p_rect = fitz.Rect(45, 815, 550, 830)
            p.insert_textbox(
                p_rect,
                f"Página {idx+1} de {len(doc)}  |  Dictamen Técnico RD 390/2021 y Plan de Recuperación NextGen",
                fontsize=7.5,
                fontname="helv",
                color=(0.5, 0.5, 0.5),
            )

        doc.save(ruta_pdf)
        doc.close()
        return True
    except Exception as e:
        print(f"Error generando PDF de mejoras: {e}")
        return False


def emitir_entregables_oficiales_ce3x(
    *,
    out_dir: str,
    cex_path: str,
    auditoria_cex: dict[str, Any],
    proyecto: ProyectoCertificacion,
    calc: dict[str, Any],
    nombre_emision: str,
    direccion: str,
    municipio: str,
    provincia: str,
    rc: str,
    sup: float,
    altura_final: float,
    ano: int,
    zona: str,
    es_borrador: bool,
    datos_faltantes_restantes: list[dict[str, str]],
    comp_restantes: list[dict[str, str]],
    carta_solar_path: str | None,
    resumen_sombras_reales: dict[str, Any] | None,
) -> dict[str, Any]:
    """Genera XML v3.0, compila PDFs oficiales/NextGen, depura temporales y construye el dict de respuesta."""
    res_cal = ResultadoCalificacion(
        demanda_calefaccion=calc["demanda_calefaccion_kwh_m2"],
        demanda_refrigeracion=calc["demanda_refrigeracion_kwh_m2"],
        demanda_acs=calc["demanda_acs_kwh_m2"],
        consumo_energia_primaria_nr=calc["consumo_epnr_totales_kwh_m2"],
        emisiones_co2=calc["emisiones_totales_kgco2_m2"],
        letra_global_emisiones=calc["calificacion_global_emisiones"],
        letra_global_energia_primaria=calc["calificacion_global_consumo"],
        letra_calefaccion=calc["calificacion_global_emisiones"],
        letra_refrigeracion="A",
        letra_acs=calc["calificacion_global_emisiones"],
    )

    mejoras = calcular_paquetes_medidas_mejora(proyecto, res_cal)
    proyecto.medidas_mejora = mejoras

    xml_path = os.path.join(out_dir, "Certificado_Oficial_Registro.xml")
    xml_content = generar_xml_oficial_30(proyecto, res_cal)
    with open(xml_path, "w", encoding="utf-8") as fp:
        fp.write(xml_content)

    _pdf_ok, pdf_msg = compilar_pdf_desde_xml(xml_path, out_dir)
    pdf_oficial_generado = os.path.join(out_dir, "Certificado_Oficial_Registro.pdf")
    pdf_informe_final = os.path.join(out_dir, "Informe_Certificacion_Energetica.pdf")
    if os.path.exists(pdf_oficial_generado) and os.path.abspath(pdf_oficial_generado) != os.path.abspath(pdf_informe_final):
        if os.path.exists(pdf_informe_final):
            os.remove(pdf_informe_final)
        shutil.move(pdf_oficial_generado, pdf_informe_final)

    for arch in os.listdir(out_dir):
        p_arch = os.path.join(out_dir, arch)
        if arch.endswith(".log"):
            try:
                if os.path.getsize(p_arch) == 0:
                    os.remove(p_arch)
            except OSError:
                pass
        if arch.startswith("Certificado_") and arch != "Certificado_Oficial_Registro.xml" and arch.endswith((".xml", ".cex", ".pdf")):
            try:
                os.remove(p_arch)
            except OSError:
                pass
        if arch.startswith("Proyecto_") and arch != "Proyecto_CE3X.cex":
            try:
                os.remove(p_arch)
            except OSError:
                pass

    medida_destacada = mejoras[2] if len(mejoras) >= 3 else mejoras[0]
    dictamen = generar_informe_justificativo_nextgen(
        proyecto=proyecto,
        calificacion_inicial=res_cal,
        medida_seleccionada=medida_destacada,
        todas_las_medidas=mejoras,
    )

    informe_mejoras_md = os.path.join(out_dir, "Informe_Medidas_Mejora_NextGen.md")
    with open(informe_mejoras_md, "w", encoding="utf-8") as fp:
        fp.write(dictamen["dictamen_markdown"])

    informe_mejoras_pdf = os.path.join(out_dir, "Informe_Medidas_Mejora_NextGen.pdf")
    mejoras_pdf_ok = compilar_informe_mejoras_pdf(dictamen["dictamen_markdown"], informe_mejoras_pdf)

    bloque_borrador_txt = ""
    if es_borrador:
        lineas_pend = "\n".join(f" - [{item['campo']}] {item['motivo']}" for item in datos_faltantes_restantes)
        bloque_borrador_txt = (
            "*** ATENCION: BORRADOR PROVISIONAL PENDIENTE DE APORTAR DATOS ***\n"
            "Este paquete NO es definitivo para registro hasta completar los siguientes datos:\n"
            f"{lineas_pend}\n"
            "================================================================================\n"
        )

    resumen_path = os.path.join(out_dir, "RESUMEN_ENTREGA.txt")
    with open(resumen_path, "w", encoding="utf-8") as fp:
        fp.write(
            f"================================================================================\n"
            f"{bloque_borrador_txt}"
            f"PAQUETE OFICIAL DE CERTIFICACION ENERGETICA CE3X\n"
            f"Subcarpeta de Entrega: {out_dir}\n"
            f"Inmueble: {nombre_emision}\n"
            f"Direccion: {direccion}, {municipio} ({provincia})\n"
            f"Referencia Catastral: {rc}\n"
            f"Superficie Util: {sup} m2 | Altura Libre: {altura_final} m | Ano: {ano} | Zona Climatica: {zona}\n"
            f"Pre-calificacion Orientativa: Letra {calc['calificacion_global_emisiones']} "
            f"({calc['emisiones_totales_kgco2_m2']} kgCO2/m2·ano | {calc['consumo_epnr_totales_kwh_m2']} kWh/m2·ano)\n"
            f"NOTA TECNICA IMPORTANTE (PRE-CALCULO):\n"
            f"  El archivo Proyecto_CE3X.cex contiene la envolvente, instalaciones y sombras\n"
            f"  inyectadas. El XML/PDF adjunto refleja un pre-calculo simplificado; para\n"
            f"  registro oficial definitivo, abre Proyecto_CE3X.cex en CE3X v3.2, pulsa\n"
            f"  'Calificar' y exporta el XML/PDF definitivo desde CE3X.\n"
            f"================================================================================\n"
            f"DOCUMENTOS GENERADOS:\n"
            f"1. Proyecto_CE3X.cex                   -> Proyecto nativo editable para CE3X v3.2\n"
            f"2. Certificado_Oficial_Registro.xml    -> XML v3.0 (pre-calculo simplificado)\n"
            f"3. Informe_Certificacion_Energetica.pdf -> PDF 15 pags (pre-calculo xml2cert)\n"
            f"4. Informe_Medidas_Mejora_NextGen.pdf  -> Dictamen de medidas de mejora y ayudas (PDF)\n"
            f"5. Informe_Medidas_Mejora_NextGen.md   -> Dictamen tecnico en formato Markdown editable\n"
            f"================================================================================\n"
        )

    aviso_calculo = (
        "Proyecto_CE3X.cex incluye la envolvente térmica, instalaciones y sombras reales, "
        "pero la calificación de Certificado_Oficial_Registro.xml e Informe_Certificacion_Energetica.pdf "
        "se ha pre-calculado mediante el modelo simplificado de Localidades.xml. "
        "Para emisión oficial definitiva de registro, abre Proyecto_CE3X.cex en CE3X v3.2, ejecuta el cálculo y exporta desde CE3X."
    )

    return {
        "estado": "borrador_pendiente_datos" if es_borrador else "completado_exitoso",
        "es_borrador": es_borrador,
        "calculo_oficial_ce3x_pendiente": True,
        "aviso_calculo_oficial_ce3x": aviso_calculo,
        "mensaje": (
            "Borrador provisional generado en CERTIFICADO/ (marcado como pendiente de aportar datos)."
            if es_borrador
            else "Paquete de certificación generado en CERTIFICADO/ (pre-cálculo simplificado; abrir Proyecto_CE3X.cex en CE3X v3.2 para cálculo definitivo)."
        ),
        "datos_pendientes_completar": datos_faltantes_restantes,
        "datos_complementarios_recomendados": comp_restantes,
        "carpeta_entrega": out_dir,
        "calificacion_obtenida": calc["calificacion_global_emisiones"],
        "entregables": {
            "directorio_certificado": out_dir,
            "proyecto_ce3x": cex_path,
            "xml_oficial_registro": xml_path,
            "pdf_informe_oficial": pdf_informe_final if os.path.exists(pdf_informe_final) else (pdf_oficial_generado if os.path.exists(pdf_oficial_generado) else f"xml2cert info: {pdf_msg}"),
            "pdf_medidas_mejora": informe_mejoras_pdf if mejoras_pdf_ok else None,
            "informe_medidas_mejora_md": informe_mejoras_md,
            "resumen_entrega_txt": resumen_path,
            "carta_solar_sombras_png": carta_solar_path if (carta_solar_path and os.path.exists(carta_solar_path)) else None,
        },
        "auditoria_cex": auditoria_cex,
        "sombras_reales_inyectadas": resumen_sombras_reales,
        "resumen_energetico": {
            "letra_emisiones": calc["calificacion_global_emisiones"],
            "emisiones_kgco2_m2": calc["emisiones_totales_kgco2_m2"],
            "consumo_epnr_kwh_m2": calc["consumo_epnr_totales_kwh_m2"],
            "mejor_paquete_rehabilitacion": medida_destacada.nombre,
            "ahorro_energia_primaria_pct": medida_destacada.ahorro_energia_primaria_pct,
            "subvencion_nextgen_estimada_eur": dictamen["subvencion_rd853_eur"],
        },
    }

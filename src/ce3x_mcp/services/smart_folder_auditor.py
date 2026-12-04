"""
Módulo de Auditoría Inteligente, Organización y Certificación desde Carpeta de Visita para CE3X
Implementa la arquitectura estándar de 5 carpetas (INFORMACION, PLANOS, FOTOS, INSTALACIONES, CERTIFICADO),
clasificación autónoma de documentos desordenados, extracción técnica multiformato y generación
completa de entregables oficiales.
"""

import os
import re
import shutil
from typing import Any

import pymupdf as fitz

from ce3x_mcp.core.models import (
    DatosAdministrativos,
    DatosGenerales,
    ProyectoCertificacion,
    ResultadoCalificacion,
)
from ce3x_mcp.services.catastro import consultar_catastro_por_rc
from ce3x_mcp.services.cex_codec import guardar_fichero_cex_completo
from ce3x_mcp.services.cte_climate import (
    calcular_calificacion_energetica_simplificada,
    obtener_zona_climatica,
)
from ce3x_mcp.services.cte_normative_engine import (
    calcular_acs_cte_db_he4,
    calcular_ventilacion_cte_db_hs3,
)
from ce3x_mcp.services.dxf_envelope_parser import analizar_plano_dxf_envolvente
from ce3x_mcp.services.equipment_parser import analizar_datos_equipo_climatizacion
from ce3x_mcp.services.he4_hs3_excel_parser import leer_he4_hs3_excel
from ce3x_mcp.services.improvement_engine import calcular_paquetes_medidas_mejora
from ce3x_mcp.services.libraries import inferir_solucion_envolvente_por_ano
from ce3x_mcp.services.nextgen_report import generar_informe_justificativo_nextgen
from ce3x_mcp.services.pdf_compiler import compilar_pdf_desde_xml
from ce3x_mcp.services.plan_parser import analizar_plano_distribucion_pdf
from ce3x_mcp.services.technician_profile import (
    extraer_perfil_tecnico_de_texto,
    guardar_perfil_tecnico,
    obtener_perfil_tecnico,
    verificar_perfil_tecnico,
)
from ce3x_mcp.services.xml_builder import generar_xml_oficial_30

REGEX_RC_20 = re.compile(r"(?<![0-9A-Z])([0-9]{7}[A-Z]{2}[0-9]{4}[A-Z]{1}[0-9]{4}[A-Z]{2})(?![0-9A-Z])")
REGEX_CP = re.compile(r"\b(0[1-9]|[1-4][0-9]|5[0-2])[0-9]{3}\b")

# Palabras clave para la clasificación automática
PALABRAS_CLAVE_INSTALACIONES = [
    "caldera", "termo", "aerotermia", "bomba", "clima", "instalacion", "calefaccion",
    "acs", "radiador", "split", "daikin", "vaillant", "junkers", "saunier", "baxi",
    "mitsubishi", "panasonic", "placa", "contador", "acumulador", "deposito",
    "inversor", "solar", "fotovoltaica", "ficha_tecnica", "equipo", "maquina", "fleck"
]
PALABRAS_CLAVE_PLANOS = [
    "plano", "distribucion", "croquis", "planta", "alzado", "seccion", "arquitectura",
    "acotado", "mediciones", "superficies"
]
PALABRAS_CLAVE_INFORMACION = [
    "nota", "visita", "catastro", "datos", "escritura", "recibo", "ibi", "encargo",
    "cliente", "apuntes"
]

ARCHIVOS_EXCLUIDOS_ORGANIZACION = [
    "LEEME_ESTRUCTURA_VISITA.txt",
    "RESUMEN_ENTREGA.txt",
    ".gitignore",
    ".gitattributes",
]

CARPETAS_EXCLUIDAS_ORGANIZACION = [
    "NOTAS",
    ".GIT",
    ".SYSTEM_GENERATED",
    ".AGENTS",
    ".GEMINI",
    ".VSCODE",
    "CERTIFICADO_MCP",
]

CANONICAL_SUBFOLDERS = ["INFORMACION", "PLANOS", "FOTOS", "INSTALACIONES", "CERTIFICADO"]

def clasificar_archivo_visita(nombre_archivo: str) -> str:
    """Determina a qué subcarpeta estándar corresponde un archivo."""
    nombre_low = nombre_archivo.lower()
    ext = os.path.splitext(nombre_low)[1]

    # 1. Certificados y entregables previos
    if ext == ".cex" or "certificado" in nombre_low or "informe_certificacion" in nombre_low:
        return "CERTIFICADO"

    # 2. Instalaciones y climatización (fotos de placas, fichas técnicas, etc.)
    if any(p in nombre_low for p in PALABRAS_CLAVE_INSTALACIONES):
        return "INSTALACIONES"

    # 3. Documentos de Catastro (PDFs con RC o mención a Catastro) -> INFORMACION
    if REGEX_RC_20.search(nombre_archivo) or any(p in nombre_low for p in ["catastro", "ovc", "sec", "referencia", "parcela", "descriptiva"]):
        return "INFORMACION"

    # 4. Modelos BIM y Planos arquitectónicos
    if ext in [".ifc", ".dwg", ".dxf", ".rvt"]:
        return "PLANOS"
    if ext == ".pdf":
        if any(p in nombre_low for p in PALABRAS_CLAVE_PLANOS):
            return "PLANOS"
        if any(p in nombre_low for p in PALABRAS_CLAVE_INFORMACION):
            return "INFORMACION"
        return "PLANOS"

    # 4. Textos y notas de información
    if ext in [".txt", ".md", ".json", ".csv", ".doc", ".docx", ".odt", ".rtf"]:
        return "INFORMACION"

    # 5. Fotos generales (fachadas, huecos, ventanas, sombras, interiores)
    if ext in [".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".tiff"]:
        return "FOTOS"

    return "INFORMACION"

def mover_archivo_seguro(src: str, dst_dir: str) -> str:
    """Mueve un archivo evitando sobrescribir ficheros existentes."""
    nombre = os.path.basename(src)
    base, ext = os.path.splitext(nombre)
    dest = os.path.join(dst_dir, nombre)
    contador = 1
    while os.path.exists(dest) and os.path.abspath(src) != os.path.abspath(dest):
        dest = os.path.join(dst_dir, f"{base}_{contador}{ext}")
        contador += 1
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.move(src, dest)
    return dest

def extraer_huecos_de_texto(texto: str) -> list[dict[str, Any]]:
    """Extrae las dimensiones de ventanas y balconeras acotadas en notas técnicas."""
    huecos = []
    if not texto:
        return huecos
    pat = re.compile(
        r'(\d+)\s*(?:ventanas?|balconeras?|puertas?|huecos?)\s*(?:de\s*)?(\d+[.,]\d+)\s*[xX*]\s*(\d+[.,]\d+)',
        re.IGNORECASE
    )
    for line in texto.splitlines():
        m = pat.search(line)
        if m:
            cant = int(m.group(1))
            w = float(m.group(2).replace(',', '.'))
            h = float(m.group(3).replace(',', '.'))
            line_low = line.lower()
            orien = "Sureste" if "sureste" in line_low or "(se)" in line_low else (
                "Noroeste" if "noroeste" in line_low or "(no)" in line_low else (
                    "Sur" if "sur" in line_low else (
                        "Norte" if "norte" in line_low else "Fachada"
                    )
                )
            )
            area_tot = round(cant * w * h, 2)
            huecos.append({
                "cantidad": cant,
                "ancho_m": w,
                "alto_m": h,
                "area_total_m2": area_tot,
                "orientacion": orien,
                "descripcion": line.strip("- *")
            })
    return huecos

def organizar_carpeta_visita(ruta_carpeta: str) -> dict[str, Any]:
    """
    Crea la estructura estándar de 5 carpetas y clasifica automáticamente los archivos:
    - INFORMACION/   -> Notas de visita, Referencia Catastral, apuntes y datos.
    - PLANOS/        -> Planos de distribución (PDF), croquis acotados, modelos BIM (IFC/DWG).
    - FOTOS/         -> Fotografías del inmueble (fachada exterior, huecos y carpinterías).
    - INSTALACIONES/ -> Fotos de placas de calderas, termos, bombas de calor y fichas técnicas.
    - CERTIFICADO/   -> Carpeta oficial de salida para .cex, .xml, .pdf y mejoras NextGen.

    Si la carpeta del inmueble contiene archivos sueltos en su raíz o en carpetas no estándar,
    los mueve de forma segura a su subcarpeta correspondiente y crea la ficha 'LEEME_ESTRUCTURA_VISITA.txt'.
    """
    if not os.path.exists(ruta_carpeta) or not os.path.isdir(ruta_carpeta):
        raise FileNotFoundError(f"La ruta de carpeta especificada no existe: {ruta_carpeta}")

    carpetas = {sub: os.path.join(ruta_carpeta, sub) for sub in CANONICAL_SUBFOLDERS}
    for p in carpetas.values():
        os.makedirs(p, exist_ok=True)

    movidos = []

    # Escanear archivos sueltos en la raíz y subdirectorios no canónicos
    for root, dirs, files in os.walk(ruta_carpeta):
        rel_root = os.path.relpath(root, ruta_carpeta)
        partes = rel_root.split(os.sep) if rel_root != "." else []

        # Si ya está dentro de una subcarpeta canónica, respetarlo
        if partes and partes[0].upper() in CANONICAL_SUBFOLDERS:
            continue

        # Proteger estrictamente carpetas de notas o configuración (ej. NOTAS/, .git/)
        if any(p.upper() in CARPETAS_EXCLUIDAS_ORGANIZACION for p in partes):
            continue

        for f in files:
            # Proteger archivos de configuración, notas e informes de sistema
            if f.startswith(".") or f in ARCHIVOS_EXCLUIDOS_ORGANIZACION or f in ["NOTAS_1_JMCG.md", "NOTAS_2_GEMINI.md"] or "INFORME_TECNICO" in f:
                continue
            src_file = os.path.join(root, f)
            sub_destino = clasificar_archivo_visita(f)
            dst_dir = carpetas[sub_destino]

            dest_final = mover_archivo_seguro(src_file, dst_dir)
            movidos.append({
                "archivo": f,
                "origen": os.path.relpath(src_file, ruta_carpeta),
                "subcarpeta_destino": sub_destino,
                "ruta_destino": os.path.relpath(dest_final, ruta_carpeta)
            })

    # Generar ficha LEEME explicativa para el técnico
    leeme_path = os.path.join(ruta_carpeta, "LEEME_ESTRUCTURA_VISITA.txt")
    with open(leeme_path, "w", encoding="utf-8") as fp:
        fp.write(
            "================================================================================\n"
            "ESTRUCTURA ESTANDAR DE CARPETA DE VISITA Y CERTIFICACION ENERGETICA\n"
            "================================================================================\n"
            "Esta carpeta ha sido organizada conforme al estandar profesional:\n\n"
            "📁 1. INFORMACION/   -> Notas de visita, Referencia Catastral, apuntes, datos del cliente.\n"
            "📁 2. PLANOS/        -> Planos de distribucion en PDF, croquis acotados, modelos BIM (IFC/DWG).\n"
            "📁 3. FOTOS/         -> Fotografias del inmueble (fachada exterior, huecos y carpinterias, vistas).\n"
            "📁 4. INSTALACIONES/ -> Fotos de placas de calderas, termos, bombas de calor y fichas tecnicas.\n"
            "📁 5. CERTIFICADO/   -> Entregables oficiales finales (.cex, .xml, .pdf y mejoras NextGen).\n"
            "================================================================================\n"
        )

    inventario = {sub: os.listdir(carpetas[sub]) for sub in CANONICAL_SUBFOLDERS}

    return {
        "estado": "organizado_exitoso",
        "mensaje": f"Carpeta estructurada con éxito en las 5 subcarpetas estándar. Se han clasificado {len(movidos)} archivos.",
        "directorio_raiz": ruta_carpeta,
        "subcarpetas": carpetas,
        "total_archivos_movidos": len(movidos),
        "detalle_movimientos": movidos,
        "inventario_actual": inventario
    }

def compilar_informe_mejoras_pdf(
    texto_md: str,
    ruta_pdf: str,
    titulo: str = "DICTAMEN OFICIAL DE MEDIDAS DE MEJORA Y SUBVENCIONES NEXTGEN"
) -> bool:
    """Compila el informe técnico de mejoras a PDF maquetado profesionalmente."""
    try:
        doc = fitz.open()
        lines = texto_md.split("\n")
        page = doc.new_page(width=595, height=842) # A4 estándar
        
        # Franja decorativa
        rect_decor = fitz.Rect(0, 0, 595, 14)
        page.draw_rect(rect_decor, color=(0.08, 0.38, 0.74), fill=(0.08, 0.38, 0.74))
        
        # Encabezado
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
                
        for idx, p in enumerate(doc):
            p_rect = fitz.Rect(45, 815, 550, 830)
            p.insert_textbox(
                p_rect,
                f"Página {idx+1} de {len(doc)}  |  Dictamen Técnico RD 390/2021 y Plan de Recuperación NextGen",
                fontsize=7.5,
                fontname="helv",
                color=(0.5, 0.5, 0.5)
            )
            
        doc.save(ruta_pdf)
        doc.close()
        return True
    except Exception as e:
        print(f"Error generando PDF de mejoras: {e}")
        return False

def auditar_carpeta_inmueble(ruta_carpeta: str) -> dict[str, Any]:
    """
    Escanea exhaustivamente la carpeta del inmueble, clasifica los archivos disponibles en
    las 5 categorías estándar (INFORMACION, PLANOS, FOTOS, INSTALACIONES, CERTIFICADO),
    extrae datos catastrales, arquitectónicos e instalaciones, y define la subcarpeta CERTIFICADO/
    donde se guardará el conjunto de entregables oficiales.
    """
    if not os.path.exists(ruta_carpeta) or not os.path.isdir(ruta_carpeta):
        raise FileNotFoundError(f"La ruta de carpeta especificada no existe: {ruta_carpeta}")

    directorio_certificado = os.path.join(ruta_carpeta, "CERTIFICADO")

    # 1. Inventario y clasificación exhaustiva
    archivos_por_categoria = {
        "informacion": [],
        "planos": [],
        "fotos": [],
        "instalaciones": [],
        "certificado": []
    }
    archivos_sueltos_en_raiz = []

    for root, dirs, files in os.walk(ruta_carpeta):
        rel_root = os.path.relpath(root, ruta_carpeta)
        partes = rel_root.split(os.sep) if rel_root != "." else []

        # Ignorar carpetas de salida o pruebas MCP al auditar la toma de datos
        if partes and (
            partes[0].upper() in ("CERTIFICADO", "CERTIFICADO_MCP")
            or partes[0].upper().startswith("PRUEBA_MCP")
        ):
            for f in files:
                archivos_por_categoria["certificado"].append(os.path.join(rel_root, f))
            continue

        # Proteger estrictamente carpetas de notas o configuración del sistema (ej. NOTAS/, .git/)
        if any(p.upper() in CARPETAS_EXCLUIDAS_ORGANIZACION for p in partes):
            continue

        for f in files:
            # No considerar como 'archivos sueltos' ficheros de sistema, configuración, notas o resúmenes
            if f.startswith(".") or f in ARCHIVOS_EXCLUIDOS_ORGANIZACION or f in ["NOTAS_1_JMCG.md", "NOTAS_2_GEMINI.md"] or "INFORME_TECNICO" in f:
                continue
            ruta_f = os.path.join(root, f)
            rel_f = os.path.relpath(ruta_f, ruta_carpeta)

            if rel_root == ".":
                archivos_sueltos_en_raiz.append(f)

            cat = clasificar_archivo_visita(f)
            archivos_por_categoria[cat.lower()].append(rel_f)

    carpeta_organizada = len(archivos_sueltos_en_raiz) == 0

    # 2. Búsqueda exhaustiva de Referencia Catastral (Nombres de archivo y documentos)
    texto_acumulado = ""
    rc_detectada = None
    cp_detectado = None

    # 2.1. Buscar en todos los nombres de archivo
    for cat_list in archivos_por_categoria.values():
        for f_rel in cat_list:
            m_fn = REGEX_RC_20.search(os.path.basename(f_rel))
            if m_fn:
                rc_detectada = m_fn.group(1)
                break
        if rc_detectada:
            break

    # 2.2. Extraer texto de documentos en INFORMACION (TXT, MD, JSON, CSV y PDFs de Catastro)
    for rel_doc in archivos_por_categoria["informacion"]:
        doc_path = os.path.join(ruta_carpeta, rel_doc)
        ext = os.path.splitext(rel_doc)[1].lower()
        if ext in [".txt", ".md", ".json", ".csv"]:
            try:
                with open(doc_path, "r", encoding="utf-8", errors="ignore") as fp:
                    t = fp.read()
                    texto_acumulado += "\n" + t
                    if not rc_detectada:
                        m_rc = REGEX_RC_20.search(t)
                        if m_rc: rc_detectada = m_rc.group(1)
                    if not cp_detectado:
                        m_cp = REGEX_CP.search(t)
                        if m_cp: cp_detectado = m_cp.group(0)
            except Exception:
                pass
        elif ext == ".pdf":
            try:
                doc_pdf = fitz.open(doc_path)
                for page in doc_pdf:
                    t_page = page.get_text()
                    texto_acumulado += "\n" + t_page
                    if not rc_detectada:
                        m_rc = REGEX_RC_20.search(t_page)
                        if m_rc: rc_detectada = m_rc.group(1)
                    if not cp_detectado:
                        m_cp = REGEX_CP.search(t_page)
                        if m_cp: cp_detectado = m_cp.group(0)
            except Exception:
                pass

    # 3. Consulta Catastral Automática si se halló RC
    datos_catastro = {}
    ano_construccion = 1982
    superficie_catastro = 100.0
    municipio = "A Coruña"
    provincia = "A Coruña"

    if rc_detectada:
        try:
            datos_catastro = consultar_catastro_por_rc(rc_detectada)
            if datos_catastro.get("ano_construccion"):
                ano_construccion = int(datos_catastro["ano_construccion"])
            if datos_catastro.get("superficie_construida_m2"):
                superficie_catastro = float(datos_catastro["superficie_construida_m2"])
            if datos_catastro.get("municipio"):
                municipio = datos_catastro["municipio"]
            if datos_catastro.get("provincia"):
                provincia = datos_catastro["provincia"]
        except Exception:
            pass

    # 4. Análisis inteligente de planos (DXF prioritario, PDF y modelos BIM IFC)
    datos_dxf: dict[str, Any] = {}
    datos_excel_he4_hs3: dict[str, Any] = {}
    datos_planos = {}
    datos_bim = {}

    # 4.0. Detección y análisis de planos DXF arquitectónicos (excluyendo descargas masivas de Catastro)
    planos_dxf = [p for p in archivos_por_categoria["planos"] if p.lower().endswith(".dxf")]
    for p_rel in planos_dxf:
        bn_low = os.path.basename(p_rel).lower()
        if "consultamasiva" in bn_low or "parcela" in bn_low:
            continue
        full_dxf = os.path.join(ruta_carpeta, p_rel)
        try:
            res_dxf = analizar_plano_dxf_envolvente(full_dxf)
            if res_dxf.get("valido"):
                score_new = res_dxf["resumen"]["num_opacos"] + res_dxf["resumen"]["num_huecos"]
                score_old = datos_dxf.get("resumen", {}).get("num_opacos", 0) + datos_dxf.get("resumen", {}).get("num_huecos", 0)
                if not datos_dxf or score_new > score_old:
                    datos_dxf = res_dxf
                    datos_dxf["fichero_dxf"] = p_rel
        except Exception:
            pass

    # 4.0b. Detección y lectura de hojas Excel HE4 (ACS) / HS3 (Ventilación)
    archivos_excel = [
        rel_f
        for cat_l in archivos_por_categoria.values()
        for rel_f in cat_l
        if rel_f.lower().endswith((".xlsx", ".xlsm")) and not os.path.basename(rel_f).startswith("~$")
    ]
    # Priorizar archivos cuyo nombre contenga HE4 / HS3 / ACS / VENT
    archivos_excel.sort(
        key=lambda r: (
            0 if any(k in os.path.basename(r).lower() for k in ("he4", "hs3", "acs", "vent")) else 1,
            r,
        )
    )
    for rel_xl in archivos_excel:
        try:
            res_xl = leer_he4_hs3_excel(os.path.join(ruta_carpeta, rel_xl))
            if res_xl.get("valido") and (
                res_xl.get("demanda_acs_l_dia") is not None or res_xl.get("ventilacion_ren_h") is not None
            ):
                datos_excel_he4_hs3 = res_xl
                datos_excel_he4_hs3["fichero_excel"] = rel_xl
                break
        except Exception:
            pass

    # Buscar el mejor plano PDF (que contenga recintos detectados)
    planos_pdf = [p for p in archivos_por_categoria["planos"] if p.lower().endswith(".pdf")]
    # También revisar PDFs en la raíz si no estuvieran clasificados aún
    for root_f in archivos_sueltos_en_raiz:
        if root_f.lower().endswith(".pdf") and root_f not in planos_pdf:
            planos_pdf.append(root_f)

    for p_rel in planos_pdf:
        # Evitar analizar PDFs que son exclusivamente catastrales
        if REGEX_RC_20.search(p_rel) or "catastro" in p_rel.lower():
            continue
        full_pdf = os.path.join(ruta_carpeta, p_rel)
        try:
            res_plano = analizar_plano_distribucion_pdf(full_pdf)
            if res_plano.get("valido") and res_plano.get("num_estancias_detectadas", 0) > 0:
                if not datos_planos or res_plano["superficie_util_total_detectada_m2"] > datos_planos.get("superficie_util_total_detectada_m2", 0):
                    datos_planos = res_plano
                    datos_planos["fichero_plano"] = p_rel
        except Exception:
            pass

    # Analizar modelos BIM IFC si existen en PLANOS o en cualquier subcarpeta
    from ce3x_mcp.services.bim_parser import extraer_envolvente_desde_ifc
    for root_dir, _, files in os.walk(ruta_carpeta):
        for f in files:
            if f.lower().endswith(".ifc"):
                ifc_full = os.path.join(root_dir, f)
                try:
                    res_bim = extraer_envolvente_desde_ifc(ifc_full)
                    if res_bim.get("valido"):
                        rel_ifc = os.path.relpath(ifc_full, ruta_carpeta)
                        datos_bim[rel_ifc] = res_bim
                except Exception:
                    pass

    # 5. Detección de instalaciones en archivos de INSTALACIONES y notas
    clima_inferido = {
        "calefaccion": "Desconocido",
        "acs": "Desconocido",
        "refrigeracion": "Sin sistema"
    }
    
    # 5.1. Detección por nombres de archivo en INSTALACIONES (fotos de placas, fichas)
    for inst_rel in archivos_por_categoria["instalaciones"]:
        base_inst = os.path.splitext(os.path.basename(inst_rel))[0].replace("_", " ")
        parsed = analizar_datos_equipo_climatizacion(base_inst)
        if parsed.get("valido"):
            tec = parsed.get("tecnologia_detectada")
            srv = parsed.get("servicio_detectado")
            if srv in ["Calefaccion", "Mixto2", "Mixto3"]:
                clima_inferido["calefaccion"] = tec
            if srv in ["ACS", "Mixto2", "Mixto3"]:
                clima_inferido["acs"] = tec

    # 5.2. Detección por texto acumulado en notas de INFORMACION
    if texto_acumulado:
        t_low = texto_acumulado.lower()
        if "aerotermia" in t_low or "bomba de calor" in t_low:
            clima_inferido["calefaccion"] = "BombaCalorAerotermia"
            clima_inferido["acs"] = "BombaCalorAerotermia"
        elif "gas natural" in t_low or "caldera de gas" in t_low:
            clima_inferido["calefaccion"] = "CalderaCondensacion"
            clima_inferido["acs"] = "CalderaCondensacion"
        elif "gasoleo" in t_low or "gasoil" in t_low:
            clima_inferido["calefaccion"] = "CalderaEstandar"
            clima_inferido["acs"] = "CalderaEstandar"
        elif "termo" in t_low or "electrico" in t_low or "calefactor" in t_low or "acumulador" in t_low:
            if clima_inferido["acs"] == "Desconocido":
                clima_inferido["acs"] = "EfectoJoule"
            if clima_inferido["calefaccion"] == "Desconocido":
                clima_inferido["calefaccion"] = "EfectoJoule"

        # 6.0. Detección y verificación de perfil del técnico certificador
    perfil_tecnico = obtener_perfil_tecnico()
    datos_tec_notas = extraer_perfil_tecnico_de_texto(texto_acumulado)
    if datos_tec_notas:
        perfil_tecnico.update(datos_tec_notas)
        if datos_tec_notas.get("nombre_tecnico") and datos_tec_notas.get("nif_tecnico") and datos_tec_notas["nif_tecnico"] not in ["00000000T", "00000000Z"]:
            guardar_perfil_tecnico(**perfil_tecnico)

    tec_valido, tec_faltantes = verificar_perfil_tecnico(perfil_tecnico)

    # 6.1. Detección de Altura Libre de Planta (prioridad: DXF medido > NOTAS_VISITA > defecto 2.60 m)
    altura_detectada = None
    origen_altura = "Estimada por defecto CE3X: 2.60 m"
    if datos_dxf.get("valido") and datos_dxf.get("alturas_detectadas_m"):
        altura_detectada = float(datos_dxf["altura_libre_m"])
        origen_altura = f"Medida en plano DXF ({datos_dxf.get('fichero_dxf', 'DXF')})"
    else:
        m_alt = re.search(r'altura[\w\s]*?[:=]\s*(\d+(?:[.,]\d+)?)', texto_acumulado, re.IGNORECASE)
        if m_alt:
            try:
                altura_detectada = float(m_alt.group(1).replace(",", "."))
                origen_altura = "Medida en NOTAS_VISITA.txt"
            except Exception:
                pass
    altura_final = altura_detectada or 2.60

    # 6.1b. Demanda diaria de ACS (CTE DB-HE 4) y Ventilación (CTE DB-HS 3) con PRIMACÍA NORMATIVA CTE
    # Siempre prevalece el cálculo oficial del CTE; el Excel auxiliar (si existe) se usa solo como contraste.
    acs_excel_ref = datos_excel_he4_hs3.get("demanda_acs_l_dia")
    vent_excel_ref = datos_excel_he4_hs3.get("ventilacion_ren_h")
    calculo_cte_he4: dict[str, Any] = {}
    calculo_cte_hs3: dict[str, Any] = {}

    sup_para_hs3 = (
        float(datos_dxf["superficie_util_m2"])
        if datos_dxf.get("valido") and datos_dxf.get("superficie_util_m2", 0) > 0
        else (
            float(datos_planos["superficie_util_total_detectada_m2"])
            if datos_planos and datos_planos.get("superficie_util_total_detectada_m2", 0) > 0
            else round(superficie_catastro * 0.85, 2)
        )
    )
    n_dorm_dxf = int(datos_dxf.get("numero_dormitorios", 0)) if datos_dxf.get("valido") else 0

    if n_dorm_dxf > 0:
        calculo_cte_he4 = calcular_acs_cte_db_he4(
            numero_dormitorios=n_dorm_dxf,
            provincia=provincia,
            valor_excel_referencia_l_dia=acs_excel_ref,
        )
        demanda_acs_detectada = calculo_cte_he4["demanda_diaria_litros_60c"]
        contraste_a = calculo_cte_he4.get("contraste_excel")
        if contraste_a:
            est_a = "coincide con Excel" if contraste_a["conforme_cte"] else f"prevalece CTE frente a Excel ({contraste_a['valor_excel_l_dia']} l/día)"
            origen_acs = f"CTE DB-HE 4 ({n_dorm_dxf} dorm., {est_a})"
        else:
            origen_acs = f"CTE DB-HE 4 oficial ({n_dorm_dxf} dormitorios detectados en DXF)"

        calculo_cte_hs3 = calcular_ventilacion_cte_db_hs3(
            superficie_util_m2=sup_para_hs3,
            altura_libre_m=altura_final,
            numero_dormitorios=n_dorm_dxf,
            valor_excel_referencia_ren_h=vent_excel_ref,
        )
        ventilacion_detectada = calculo_cte_hs3["ventilacion_ce3x_ren_h"]
        contraste_v = calculo_cte_hs3.get("contraste_excel")
        if contraste_v:
            est_v = "coincide con Excel" if contraste_v["conforme_cte"] else f"prevalece CTE frente a Excel ({contraste_v['valor_excel_ren_h']} ren/h)"
            origen_vent = f"CTE DB-HS 3 Tabla 2.1 ({n_dorm_dxf} dorm., {est_v})"
        else:
            origen_vent = f"CTE DB-HS 3 Tabla 2.1 oficial ({n_dorm_dxf} dorm., {sup_para_hs3} m² × {altura_final} m)"
    else:
        demanda_acs_detectada = acs_excel_ref
        ventilacion_detectada = vent_excel_ref
        origen_acs = (
            f"Excel auxiliar {datos_excel_he4_hs3.get('fichero_excel')} (pendiente confirmar dormitorios CTE DB-HE 4)"
            if acs_excel_ref is not None
            else None
        )
        origen_vent = (
            f"Excel auxiliar {datos_excel_he4_hs3.get('fichero_excel')} (pendiente confirmar dormitorios CTE DB-HS 3)"
            if vent_excel_ref is not None
            else None
        )

    # 6.2. Detección de Orientaciones y Tipología (Fachadas vs Medianeras)
    t_low = texto_acumulado.lower()
    es_entre_medianeras = "medianera" in t_low or "entre medianeras" in t_low
    fachada_principal_or = "Sureste" if "sureste" in t_low or " se " in t_low or "(se)" in t_low else ("Sur" if "sur" in t_low else "Fachada Principal")
    fachada_posterior_or = "Noroeste" if "noroeste" in t_low or " no " in t_low or "(no)" in t_low else ("Norte" if "norte" in t_low else "Fachada Posterior")

    # 6.3. Solución de Ventanas y Huecos
    solucion_ventanas = "Aluminio lacado con RPT y doble vidrio Climalit (4/12/4)" if ("climalit" in t_low or "rpt" in t_low) else "Solución constructiva según antigüedad"
    huecos_desde_notas = extraer_huecos_de_texto(texto_acumulado)
    if huecos_desde_notas and (not datos_planos or datos_planos.get("num_ventanas_detectadas", 0) == 0):
        if not datos_planos:
            datos_planos = {}
        datos_planos["ventanas"] = huecos_desde_notas
        datos_planos["num_ventanas_detectadas"] = sum(h.get("cantidad", 1) for h in huecos_desde_notas)
        datos_planos["superficie_huecos_total_m2"] = round(sum(h.get("area_total_m2", 0) for h in huecos_desde_notas), 2)
        datos_planos["fuente_huecos"] = "Acotaciones de huecos en NOTAS_VISITA.txt"

    # 6.4. Fotos del Inmueble y Plano de Situación
    fotos_inmueble = [f for f in archivos_por_categoria["fotos"] if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) and not any(ign in f.upper() for ign in ["FALLO", "ERROR", "CAPTURA", "SCREENSHOT"])]
    foto_fachada = fotos_inmueble[0] if fotos_inmueble else None

    # 6.5. Solución de envolvente recomendada según antigüedad
    arquetipo_envolvente = inferir_solucion_envolvente_por_ano(ano_construccion, provincia)
    zona_climatica = obtener_zona_climatica(provincia, municipio)

    # 7. Generación de Preguntas Quirúrgicas para el Técnico
    preguntas_para_el_tecnico = []

    if not tec_valido:
        preguntas_para_el_tecnico.append(
            f"⚠️ DATOS PRECEPTIVOS DEL TÉCNICO CERTIFICADOR PENDIENTES (RD 390/2021): Faltan campos colegiales obligatorios: {', '.join(tec_faltantes)}. "
            "Por favor, facilítamelos (Nombre, NIF, Titulación, Colegio Oficial y Nº Colegiado, Domicilio profesional, CP, Teléfono y Email) o inclúyelos en NOTAS_VISITA.txt."
        )

    if not altura_detectada:
        preguntas_para_el_tecnico.append(
            "📐 ALTURA LIBRE DE PLANTA: No se acota la altura libre de techos en el plano 2D ni en notas. Se adopta provisionalmente 2.60 m (estándar por defecto CE3X). ¿Deseas confirmar esta altura o indicar la medida exacta tomada en visita?"
        )

    if not rc_detectada:
        preguntas_para_el_tecnico.append(
            "No se ha encontrado Referencia Catastral en INFORMACION/. ¿Podrías confirmarla o indicar dirección completa exacta y año aproximado de construcción?"
        )
    if not planos_pdf and not datos_planos and not datos_dxf:
        preguntas_para_el_tecnico.append(
            f"Superficie adoptada de Catastro: {superficie_catastro} m2 construidos (aprox. {round(superficie_catastro*0.85, 1)} m2 útiles). ¿Es correcta o se ajusta a otra cifra?"
        )
    if clima_inferido["calefaccion"] == "Desconocido":
        preguntas_para_el_tecnico.append(
            "¿Qué sistema de calefacción principal tiene el inmueble (caldera individual de gas, radiadores eléctricos, aerotermia o sin calefacción)?"
        )
    if clima_inferido["acs"] == "Desconocido":
        preguntas_para_el_tecnico.append(
            "¿Cómo se produce el Agua Caliente Sanitaria (ACS)? (Ej: termo eléctrico de 80L, caldera mural de gas o butano)."
        )

    if datos_dxf.get("valido"):
        for pend in datos_dxf.get("datos_pendientes_confirmar", []):
            preguntas_para_el_tecnico.append(f"📐 DXF: {pend}")
    elif datos_planos and datos_planos.get("num_ventanas_detectadas", 0) == 0:
        preguntas_para_el_tecnico.append(
            f"🪟 CARPINTERÍAS Y HUECOS: Se identificó la solución constructiva en notas ({solucion_ventanas}), pero el plano no acota dimensiones de los huecos. ¿Cuáles son las medidas o superficies de ventanas en fachada principal {fachada_principal_or} y en fachada posterior {fachada_posterior_or}?"
        )

    preguntas_para_el_tecnico.append(
        "¿Existen sombras acusadas por edificios colindantes o patio de luces estrecho en los huecos principales?"
    )

    # 8. Determinación rigurosa de superficie útil contrastada (DXF > PDF > Catastro)
    origen_superficie = "Catastro construida ponderada (85%)"
    if datos_dxf.get("valido") and datos_dxf.get("superficie_util_m2", 0) > 0:
        superficie_util_contrastada = float(datos_dxf["superficie_util_m2"])
        origen_superficie = (
            f"Plano DXF medido ({datos_dxf.get('fichero_dxf', 'DXF')}): "
            f"{datos_dxf['resumen']['num_opacos']} opacos, {datos_dxf['resumen']['num_huecos']} huecos"
        )
    elif datos_planos and datos_planos.get("superficie_util_total_detectada_m2", 0) > 0:
        superficie_util_contrastada = datos_planos["superficie_util_total_detectada_m2"]
        origen_superficie = f"Plano arquitectónico medido ({datos_planos.get('fichero_plano', 'PDF')}): {len(datos_planos.get('estancias', []))} estancias"
    elif datos_catastro.get("unidades_constructivas"):
        vivienda_ucs = [u for u in datos_catastro["unidades_constructivas"] if "vivienda" in u.get("uso", "").lower()]
        if vivienda_ucs:
            superficie_util_contrastada = round(vivienda_ucs[0]["superficie_m2"] * 0.85, 2)
            origen_superficie = f"Catastro unidad constructiva Vivienda ({vivienda_ucs[0]['superficie_m2']} m2 x 0.85)"
        else:
            superficie_util_contrastada = round(superficie_catastro * 0.85, 2)
    else:
        superficie_util_contrastada = round(superficie_catastro * 0.85, 2)

    # 9. Matriz Ejecutiva de Datos Listos para Certificar con Origen Contrastado
    datos_listos = {
        "nombre_edificio": f"Vivienda {municipio} ({ano_construccion})",
        "direccion": datos_catastro.get("direccion", "Dirección pendiente"),
        "municipio": municipio,
        "provincia": provincia,
        "codigo_postal": datos_catastro.get("codigo_postal") or cp_detectado or "15001",
        "ano_construccion": ano_construccion,
        "superficie_util": superficie_util_contrastada,
        "altura_libre": altura_final,
        "demanda_acs_l_dia": demanda_acs_detectada,
        "ventilacion_ren_h": ventilacion_detectada,
        "numero_dormitorios": datos_dxf.get("numero_dormitorios", 0),
        "orientaciones_fachadas": datos_dxf.get("orientaciones_fachadas", []),
        "opacos_dxf": datos_dxf.get("opacos_ce3x", []),
        "huecos_dxf": datos_dxf.get("huecos_ce3x", []),
        "zona_climatica": zona_climatica,
        "referencia_catastral": rc_detectada or "00000000000000000000",
        "tipo_calefaccion": clima_inferido["calefaccion"] if clima_inferido["calefaccion"] != "Desconocido" else "Pendiente_Confirmacion",
        "tipo_acs": clima_inferido["acs"] if clima_inferido["acs"] != "Desconocido" else "Pendiente_Confirmacion",
        "instalaciones_confirmadas": clima_inferido["calefaccion"] != "Desconocido" and clima_inferido["acs"] != "Desconocido",
        "solucion_constructiva_estimada": arquetipo_envolvente,
        "directorio_salida": directorio_certificado,
        "tecnico_certificador": perfil_tecnico,
        "datos_tecnico_completos": tec_valido,
        "trazabilidad_origen_datos": {
            "referencia_catastral": f"{rc_detectada} (Localizada en documentos de la visita)" if rc_detectada else "No identificada",
            "direccion_oficial": datos_catastro.get("direccion", "Pendiente de Catastro"),
            "ano_edificacion": f"{ano_construccion} (Catastro OVC)" if datos_catastro.get("ano_construccion") else f"{ano_construccion} (Estimado)",
            "superficie_util": f"{superficie_util_contrastada} m2 ({origen_superficie})",
            "altura_libre_planta": f"{altura_final} m ({origen_altura})",
            "demanda_acs_l_dia": f"{demanda_acs_detectada} l/día ({origen_acs})" if demanda_acs_detectada is not None else "Pendiente / estimación por superficie",
            "ventilacion_ren_h": f"{ventilacion_detectada} ren/h ({origen_vent})" if ventilacion_detectada is not None else "Estándar CE3X (0.63 ren/h)",
            "envolvente_y_orientaciones": {
                "tipologia": "Vivienda plurifamiliar entre medianeras" if es_entre_medianeras else "Vivienda plurifamiliar",
                "fachada_principal": f"{fachada_principal_or} ({datos_catastro.get('direccion', 'Fachada principal')} - Envolvente exterior en contacto con aire)",
                "fachada_posterior": f"{fachada_posterior_or} (Patio de manzana o fachada posterior - Envolvente exterior en contacto con aire)",
                "medianeras_laterales": "Cerramientos adiabáticos en contacto con edificios colindantes (sin pérdidas térmicas hacia el exterior según CTE DB-HE)",
                "forjados_piso_y_techo": "Particiones horizontales a verificar según planta real (sobre local/terreno, intermedia adiabática o bajo cubierta)"
            },
            "huecos_y_ventanas": {
                "solucion_termica": solucion_ventanas,
                "dimensiones_medidas": "Pendiente de acotación exacta por el técnico (no figuran medidas en plano 2D)"
            },
            "documentacion_grafica": {
                "foto_edificio": foto_fachada or "No se ha depositado fotografía en FOTOS/ (opcional para portada)",
                "plano_situacion": f"Croquis oficial de parcela catastral ({rc_detectada}.pdf)" if rc_detectada else "Pendiente de consulta catastral"
            },
            "zona_climatica": f"{zona_climatica} (CTE DB-HE Apéndice B para {municipio}, {provincia})",
            "tecnico_certificador": {
                "nombre": perfil_tecnico.get("nombre_tecnico"),
                "nif": perfil_tecnico.get("nif_tecnico"),
                "titulacion": perfil_tecnico.get("titulacion"),
                "colegio": perfil_tecnico.get("colegio_profesional"),
                "datos_completos": tec_valido
            }
        }
    }

    sugerencia_organizacion = None
    if not carpeta_organizada:
        sugerencia_organizacion = (
            f"La carpeta contiene {len(archivos_sueltos_en_raiz)} archivo(s) suelto(s) en su raíz. "
            f"Se recomienda ejecutar 'organizar_carpeta_visita' para agruparlos en INFORMACION/, PLANOS/, FOTOS/, INSTALACIONES/ y CERTIFICADO/."
        )

    return {
        "estado": "auditado",
        "directorio_carpeta_inmueble": ruta_carpeta,
        "directorio_entrega_certificado": directorio_certificado,
        "carpeta_organizada": carpeta_organizada,
        "archivos_sueltos_en_raiz": archivos_sueltos_en_raiz,
        "sugerencia_organizacion": sugerencia_organizacion,
        "archivos_detectados_por_categoria": archivos_por_categoria,
        "referencia_catastral_encontrada": rc_detectada,
        "datos_catastro_ovs": datos_catastro,
        "datos_dxf_extraidos": datos_dxf,
        "calculo_normativo_cte": {
            "primacia_normativa": "CTE oficial vigente (DB-HE 4 / DB-HS 3 / DA DB-HE/3)",
            "db_he4_acs": calculo_cte_he4,
            "db_hs3_ventilacion": calculo_cte_hs3,
        },
        "datos_excel_he4_hs3": datos_excel_he4_hs3,
        "datos_planos_extraidos": datos_planos,
        "modelos_bim_extraidos": datos_bim,
        "climatizacion_detectada": clima_inferido,
        "arquetipo_constructivo_propuesto": arquetipo_envolvente,
        "datos_listos_para_ce3x": datos_listos,
        "preguntas_quirurgicas_al_tecnico": preguntas_para_el_tecnico,
        "instruccion_para_la_ia": (
            f"1. Si 'carpeta_organizada' es False, ejecuta primero 'organizar_carpeta_visita' para ordenar los archivos.\n"
            f"2. Presenta al usuario un resumen sintético de lo detectado.\n"
            f"3. Hazle EXCLUSIVAMENTE las preguntas quirúrgicas listadas si falta información.\n"
            f"4. Llama a 'certificar_desde_carpeta' para generar el paquete oficial dentro de: {directorio_certificado}"
        )
    }

def certificar_inmueble_desde_carpeta(
    ruta_carpeta: str,
    orientacion_principal: str = "Sur",
    tipo_calefaccion: str | None = None,
    tipo_acs: str | None = None,
    nombre_edificio: str | None = None,
    progress_callback: Any | None = None,
    incluir_sombras_reales: bool = False,
    planta_observador: int = 1,
    incluir_sombras_propias: bool = True,
    plantas_sobre_rasante: int | None = None,
    directorio_salida_override: str | None = None,
) -> dict[str, Any]:
    """
    Ejecuta el ciclo integral de certificación automática a partir de la carpeta de visita:
    Crea automáticamente la subcarpeta 'CERTIFICADO/' dentro de la carpeta del proyecto y genera:
    1. Proyecto nativo editable para CE3X (.cex) con envolvente DXF real, ACS/HS3 Excel y sombras por fachada.
    2. Archivo XML oficial v3.0 para registro telemático (.xml).
    3. Informe oficial de 15 páginas compilado con Typst (.pdf).
    4. Informe oficial de Medidas de Mejora RD 390/2021 y Dictamen NextGen (.pdf y .md).
    5. Ficha resumen ejecutivo de la entrega (RESUMEN_ENTREGA.txt).
    """
    if progress_callback: progress_callback(10, 100, "Auditando carpeta y extrayendo documentos...")
    auditoria = auditar_carpeta_inmueble(ruta_carpeta)
    d = auditoria["datos_listos_para_ce3x"]

    out_dir = directorio_salida_override or auditoria["directorio_entrega_certificado"]
    os.makedirs(out_dir, exist_ok=True)

    # Consolidar parámetros
    nombre_final = nombre_edificio or d["nombre_edificio"]
    direccion = d["direccion"]
    municipio = d["municipio"]
    provincia = d["provincia"]
    codigo_postal = d["codigo_postal"]
    ano = d["ano_construccion"]
    sup = d["superficie_util"]
    zona = d["zona_climatica"]
    rc = d["referencia_catastral"]
    calef = tipo_calefaccion or d["tipo_calefaccion"]
    acs = tipo_acs or d["tipo_acs"]

    # 1. Cálculo de calificación simplificada
    if progress_callback: progress_callback(40, 100, "Calculando demandas térmicas y calificación oficial...")
    calc = calcular_calificacion_energetica_simplificada(
        superficie_util=sup,
        ano_construccion=ano,
        zona_climatica=zona,
        tipo_calefaccion=calef,
        tipo_acs=acs
    )

    perfil = obtener_perfil_tecnico()

    # 2. Generar Archivo CEX Nativo para CE3X (envolvente DXF real + sombras por fachada si se solicitan)
    opacos_cex = [dict(o) for o in d.get("opacos_dxf", [])] or None
    huecos_cex = [dict(h) for h in d.get("huecos_dxf", [])] or None

    patrones_sombra_lista = None
    resumen_sombras_reales = None
    carta_solar_path = None
    if incluir_sombras_reales and rc and rc != "00000000000000000000":
        try:
            from ce3x_mcp.services.shadow_engine import (
                calcular_patron_sombras_real_desde_rc,
                calcular_patrones_sombras_por_fachadas_desde_rc,
            )
            oris_dxf = d.get("orientaciones_fachadas") or []
            if oris_dxf:
                resumen_sombras_reales = calcular_patrones_sombras_por_fachadas_desde_rc(
                    referencia_catastral=rc,
                    fachadas=oris_dxf,
                    planta_observador=planta_observador,
                    directorio_cartas_png=out_dir,
                    incluir_sombras_propias=incluir_sombras_propias,
                )
                if resumen_sombras_reales.get("valido") and resumen_sombras_reales.get("patrones_ce3x"):
                    patrones_sombra_lista = resumen_sombras_reales["patrones_ce3x"]
                    if resumen_sombras_reales["fachadas"]:
                        carta_solar_path = resumen_sombras_reales["fachadas"][0].get("carta_solar_png")
                    # Enlazar automáticamente cada fachada y hueco DXF con el patrón de su orientación
                    mapa_ori_pat = {
                        f["fachada_observador"]: f["patron_ce3x"]["nombre"]
                        for f in resumen_sombras_reales["fachadas"]
                    }
                    if opacos_cex:
                        for op in opacos_cex:
                            if op.get("tipo") == "Fachada" and op.get("orientacion") in mapa_ori_pat:
                                op["patron_sombra"] = mapa_ori_pat[op["orientacion"]]
                    if huecos_cex:
                        for hu in huecos_cex:
                            if hu.get("orientacion") in mapa_ori_pat:
                                hu["patron_sombra"] = mapa_ori_pat[hu["orientacion"]]
            else:
                carta_solar_path = os.path.join(out_dir, "Carta_Solar_Sombras_CE3X.png")
                resumen_sombras_reales = calcular_patron_sombras_real_desde_rc(
                    referencia_catastral=rc,
                    planta_observador=planta_observador,
                    ruta_carta_solar_png=carta_solar_path,
                    incluir_sombras_propias=incluir_sombras_propias,
                )
                if resumen_sombras_reales.get("valido") and resumen_sombras_reales.get("patron_ce3x"):
                    patrones_sombra_lista = [resumen_sombras_reales["patron_ce3x"]]
        except Exception as e:
            resumen_sombras_reales = {"valido": False, "aviso": f"No se pudieron calcular sombras reales: {e}"}

    # Construir instalaciones reales para OBJ 5 si se conocen calefacción o ACS
    instalaciones_cex = None
    calef_ok = calef and calef not in ("Pendiente_Confirmacion", "Desconocido")
    acs_ok = acs and acs not in ("Pendiente_Confirmacion", "Desconocido")
    if calef_ok or acs_ok:
        instalaciones_cex = []
        if calef_ok and acs_ok and str(calef).lower() == str(acs).lower() and "aeroterm" not in str(calef).lower() and "bomba" not in str(calef).lower():
            instalaciones_cex.append({
                "nombre": f"Sistema Mixto {calef}",
                "tipo_servicio": "MixtoCalACS",
                "tecnologia": str(calef),
                "cobertura_pct": 100.0,
            })
        else:
            if calef_ok:
                instalaciones_cex.append({
                    "nombre": f"Sistema Calefacción {calef}",
                    "tipo_servicio": "Calefaccion",
                    "tecnologia": str(calef),
                    "cobertura_pct": 100.0,
                })
            if acs_ok:
                instalaciones_cex.append({
                    "nombre": f"Sistema ACS {acs}",
                    "tipo_servicio": "ACS",
                    "tecnologia": str(acs),
                    "cobertura_pct": 100.0,
                })

    cex_path = os.path.join(out_dir, "Proyecto_CE3X.cex")
    guardar_fichero_cex_completo(
        ruta_salida=cex_path,
        nombre_edificio=nombre_final,
        direccion=direccion,
        municipio=municipio,
        provincia=provincia,
        codigo_postal=codigo_postal,
        ano_construccion=ano,
        superficie_util=sup,
        altura_libre=d.get("altura_libre", 2.6),
        zona_climatica=zona,
        referencia_catastral=rc,
        nombre_tecnico=perfil["nombre_tecnico"],
        nif_tecnico=perfil["nif_tecnico"],
        cif_empresa=perfil.get("cif_empresa") or None,
        titulacion=perfil["titulacion"],
        colegio_profesional=perfil.get("colegio_profesional"),
        numero_colegiado=perfil.get("numero_colegiado"),
        domicilio_tecnico=perfil.get("domicilio"),
        municipio_tecnico=perfil.get("municipio"),
        provincia_tecnico=perfil.get("provincia"),
        codigo_postal_tecnico=perfil.get("codigo_postal"),
        telefono_tecnico=perfil.get("telefono"),
        email_tecnico=perfil.get("email"),
        razon_social=perfil["razon_social"],
        tipo_edificio="Vivienda dentro de un bloque",
        plantas_sobre_rasante=plantas_sobre_rasante or max(1, int(planta_observador) + 1),
        demanda_acs_l_dia=d.get("demanda_acs_l_dia"),
        ventilacion_ren_h=d.get("ventilacion_ren_h") or 0.63,
        generar_plano_pnoa=bool(rc and rc != "00000000000000000000"),
        patrones_sombra=patrones_sombra_lista,
        opacos=opacos_cex,
        huecos=huecos_cex,
        generar_pt_automaticos=True,
        instalaciones=instalaciones_cex,
    )

    # 3. Generar Archivo XML Oficial 3.0
    perfil = d.get("tecnico_certificador") or obtener_perfil_tecnico()
    adm = DatosAdministrativos(
        nombre_edificio=nombre_final,
        direccion=direccion,
        municipio=municipio,
        provincia=provincia,
        codigo_postal=codigo_postal,
        referencia_catastral=rc,
        nombre_tecnico=perfil.get("nombre_tecnico", "Técnico Certificador"),
        nif_tecnico=perfil.get("nif_tecnico", "00000000T"),
        titulacion_tecnico=perfil.get("titulacion", "Arquitecto Técnico"),
        razon_social=perfil.get("razon_social", perfil.get("nombre_tecnico")),
        domicilio_tecnico=perfil.get("domicilio"),
        municipio_tecnico=perfil.get("municipio"),
        provincia_tecnico=perfil.get("provincia"),
        codigo_postal_tecnico=perfil.get("codigo_postal"),
        email_tecnico=perfil.get("email"),
        telefono_tecnico=perfil.get("telefono"),
        comunidad_autonoma=perfil.get("comunidad_autonoma", "Galicia")
    )
    gen = DatosGenerales(
        ano_construccion=ano,
        zona_climatica=zona,
        superficie_util=sup
    )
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
        letra_acs=calc["calificacion_global_emisiones"]
    )
    proyecto = ProyectoCertificacion(
        administrativos=adm,
        generales=gen
    )

    # 3. Paquetes Oficiales de Medidas de Mejora (RD 390/2021)
    mejoras = calcular_paquetes_medidas_mejora(proyecto, res_cal)
    proyecto.medidas_mejora = mejoras

    # 3.1. Generar Archivo XML Oficial 3.0 con Medidas de Mejora
    xml_path = os.path.join(out_dir, "Certificado_Oficial_Registro.xml")
    xml_content = generar_xml_oficial_30(proyecto, res_cal)
    with open(xml_path, "w", encoding="utf-8") as fp:
        fp.write(xml_content)

    # 4. Compilar PDF Oficial del Certificado (15 páginas oficiales xml2cert)
    pdf_ok, pdf_msg = compilar_pdf_desde_xml(xml_path, out_dir)
    pdf_oficial_generado = os.path.join(out_dir, "Certificado_Oficial_Registro.pdf")
    pdf_informe_final = os.path.join(out_dir, "Informe_Certificacion_Energetica.pdf")
    if os.path.exists(pdf_oficial_generado):
        if os.path.abspath(pdf_oficial_generado) != os.path.abspath(pdf_informe_final):
            if os.path.exists(pdf_informe_final):
                os.remove(pdf_informe_final)
            shutil.move(pdf_oficial_generado, pdf_informe_final)

    # 4.1. Limpieza automática de duplicados nominativos y logs de 0 bytes en CERTIFICADO/
    for arch in os.listdir(out_dir):
        p_arch = os.path.join(out_dir, arch)
        if arch.endswith(".log"):
            try:
                if os.path.getsize(p_arch) == 0:
                    os.remove(p_arch)
            except Exception:
                pass
        if arch.startswith("Certificado_") and arch not in ["Certificado_Oficial_Registro.xml"]:
            if arch.endswith((".xml", ".cex", ".pdf")):
                try:
                    os.remove(p_arch)
                except Exception:
                    pass
        if arch.startswith("Proyecto_") and arch != "Proyecto_CE3X.cex":
            try:
                os.remove(p_arch)
            except Exception:
                pass

    # 5. Generar Documento Técnico de Medidas de Mejora y Dictamen NextGen (PDF y Markdown)
    medida_destacada = mejoras[2] if len(mejoras) >= 3 else mejoras[0]
    dictamen = generar_informe_justificativo_nextgen(
        proyecto=proyecto,
        calificacion_inicial=res_cal,
        medida_seleccionada=medida_destacada,
        todas_las_medidas=mejoras
    )

    informe_mejoras_md = os.path.join(out_dir, "Informe_Medidas_Mejora_NextGen.md")
    with open(informe_mejoras_md, "w", encoding="utf-8") as fp:
        fp.write(dictamen["dictamen_markdown"])

    informe_mejoras_pdf = os.path.join(out_dir, "Informe_Medidas_Mejora_NextGen.pdf")
    mejoras_pdf_ok = compilar_informe_mejoras_pdf(dictamen["dictamen_markdown"], informe_mejoras_pdf)

    # 6. Ficha Resumen Ejecutivo de la Entrega
    resumen_path = os.path.join(out_dir, "RESUMEN_ENTREGA.txt")
    with open(resumen_path, "w", encoding="utf-8") as fp:
        fp.write(
            f"================================================================================\n"
            f"PAQUETE OFICIAL DE CERTIFICACION ENERGETICA CE3X\n"
            f"Subcarpeta de Entrega: {out_dir}\n"
            f"Inmueble: {nombre_final}\n"
            f"Direccion: {direccion}, {municipio} ({provincia})\n"
            f"Referencia Catastral: {rc}\n"
            f"Superficie Util: {sup} m2 | Ano: {ano} | Zona Climatica: {zona}\n"
            f"Calificacion Obtenida: Letra {calc['calificacion_global_emisiones']} "
            f"({calc['emisiones_totales_kgco2_m2']} kgCO2/m2·ano | {calc['consumo_epnr_totales_kwh_m2']} kWh/m2·ano)\n"
            f"================================================================================\n"
            f"DOCUMENTOS GENERADOS LISTOS PARA TRAMITACION:\n"
            f"1. Proyecto_CE3X.cex                   -> Proyecto nativo editable para CE3X v3.2\n"
            f"2. Certificado_Oficial_Registro.xml    -> XML oficial v3.0 para registro autonomico\n"
            f"3. Informe_Certificacion_Energetica.pdf -> Certificado oficial de 15 paginas (xml2cert)\n"
            f"4. Informe_Medidas_Mejora_NextGen.pdf  -> Dictamen oficial de medidas de mejora y ayudas (PDF)\n"
            f"5. Informe_Medidas_Mejora_NextGen.md   -> Dictamen tecnico en formato Markdown editable\n"
            f"================================================================================\n"
        )

    return {
        "estado": "completado_exitoso",
        "mensaje": "Paquete oficial de certificación generado exitosamente en la subcarpeta CERTIFICADO/",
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
        "sombras_reales_inyectadas": resumen_sombras_reales,
        "resumen_energetico": {
            "letra_emisiones": calc["calificacion_global_emisiones"],
            "emisiones_kgco2_m2": calc["emisiones_totales_kgco2_m2"],
            "consumo_epnr_kwh_m2": calc["consumo_epnr_totales_kwh_m2"],
            "mejor_paquete_rehabilitacion": medida_destacada.nombre,
            "ahorro_energia_primaria_pct": medida_destacada.ahorro_energia_primaria_pct,
            "subvencion_nextgen_estimada_eur": dictamen["subvencion_rd853_eur"]
        }
    }

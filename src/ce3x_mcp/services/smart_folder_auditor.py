"""
Módulo de Auditoría Inteligente, Organización y Certificación desde Carpeta de Visita para CE3X
Implementa la arquitectura estándar de 5 carpetas (INFORMACION, PLANOS, FOTOS, INSTALACIONES, CERTIFICADO),
clasificación autónoma de documentos desordenados, extracción técnica multiformato y generación
completa de entregables oficiales.
"""

import os
import re
from typing import Any, Literal, cast

import pymupdf as fitz

from ce3x_mcp.core.models import (
    DatosAdministrativos,
    DatosGenerales,
    ProyectoCertificacion,
)
from ce3x_mcp.services.catastro import consultar_catastro_por_rc
from ce3x_mcp.services.cex_auditor import auditar_coherencia_de_cex
from ce3x_mcp.services.cex_codec import guardar_fichero_cex_completo
from ce3x_mcp.services.cte_climate import (
    calcular_calificacion_energetica_simplificada,
    obtener_zona_climatica,
)
from ce3x_mcp.services.cte_normative_engine import (
    calcular_acs_cte_db_he4,
    calcular_ventilacion_cte_db_hs3,
)
from ce3x_mcp.services.deliverables_pipeline import (
    compilar_informe_mejoras_pdf,
    emitir_entregables_oficiales_ce3x,
)
from ce3x_mcp.services.dxf_envelope_parser import analizar_plano_dxf_envolvente
from ce3x_mcp.services.equipment_parser import analizar_datos_equipo_climatizacion
from ce3x_mcp.services.folder_organizer import (
    ARCHIVOS_EXCLUIDOS_ORGANIZACION,
    CANONICAL_SUBFOLDERS,
    CARPETAS_EXCLUIDAS_ORGANIZACION,
    PALABRAS_CLAVE_INFORMACION,
    PALABRAS_CLAVE_INSTALACIONES,
    PALABRAS_CLAVE_PLANOS,
    clasificar_archivo_visita,
    mover_archivo_seguro,
    organizar_carpeta_visita,
)
from ce3x_mcp.services.he4_hs3_excel_parser import (
    emparejar_inmueble_catastro,
    leer_he4_hs3_excel,
    leer_listado_inmuebles_catastro_excel,
)
from ce3x_mcp.services.libraries import inferir_solucion_envolvente_por_ano
from ce3x_mcp.services.plan_parser import analizar_plano_distribucion_pdf
from ce3x_mcp.services.technician_profile import (
    extraer_perfil_tecnico_de_texto,
    guardar_perfil_tecnico,
    obtener_perfil_tecnico,
    verificar_perfil_tecnico,
)

__all__ = [
    "ARCHIVOS_EXCLUIDOS_ORGANIZACION",
    "CANONICAL_SUBFOLDERS",
    "CARPETAS_EXCLUIDAS_ORGANIZACION",
    "PALABRAS_CLAVE_INFORMACION",
    "PALABRAS_CLAVE_INSTALACIONES",
    "PALABRAS_CLAVE_PLANOS",
    "auditar_carpeta_inmueble",
    "certificar_inmueble_desde_carpeta",
    "clasificar_archivo_visita",
    "compilar_informe_mejoras_pdf",
    "extraer_huecos_de_texto",
    "inferir_o_normalizar_tipologia",
    "mover_archivo_seguro",
    "organizar_carpeta_visita",
]

REGEX_RC_20 = re.compile(r"(?<![0-9A-Z])([0-9]{7}[A-Z]{2}[0-9]{4}[A-Z]{1}[0-9]{4}[A-Z]{2})(?![0-9A-Z])")
REGEX_CP = re.compile(r"\b(0[1-9]|[1-4][0-9]|5[0-2])[0-9]{3}\b")

TipologiaLiteral = Literal["Unifamiliar", "Bloque", "ViviendaBloque", "PequenoTerciario", "GranTerciario"]


def inferir_o_normalizar_tipologia(
    tipologia_arg: str | None = None,
    texto_notas: str = "",
    usos_catastro: list[str] | None = None,
) -> tuple[TipologiaLiteral, str, str]:
    """Determina la tipología normalizada del inmueble (modelo Pydantic y texto CE3X)."""
    raw = (tipologia_arg or "").strip()
    fuente = "Parámetro explícito" if raw else "Por defecto residencial (ViviendaBloque)"

    if not raw:
        txt_low = (texto_notas or "").lower()
        usos_low = " ".join(usos_catastro or []).lower()
        if any(k in txt_low for k in ["gran terciario", "hotel", "hospital", "centro comercial"]):
            raw = "GranTerciario"
            fuente = "Autodetectado en notas de visita"
        elif any(k in txt_low or k in usos_low for k in ["pequeno terciario", "pequeño terciario", "local comercial", "oficina", "comercio", "terciario"]):
            raw = "PequenoTerciario"
            fuente = "Autodetectado en notas/Catastro"
        elif any(k in txt_low for k in ["unifamiliar", "chalet", "vivienda aislada", "casa pareada", "casa adosada"]):
            raw = "Unifamiliar"
            fuente = "Autodetectado en notas de visita"
        elif "bloque completo" in txt_low or "edificio completo" in txt_low:
            raw = "Bloque"
            fuente = "Autodetectado en notas de visita"
        else:
            raw = "ViviendaBloque"

    low = raw.lower()
    if "unifamiliar" in low or "chalet" in low:
        return "Unifamiliar", "Vivienda Unifamiliar", fuente
    if "gran" in low and "terciario" in low:
        return "GranTerciario", "Gran Terciario", fuente
    if "terciario" in low or "local" in low or "oficina" in low or "comercio" in low:
        return "PequenoTerciario", "Pequeño Terciario", fuente
    if "bloque" in low and "vivienda" not in low and "piso" not in low:
        return "Bloque", "Bloque completo", fuente
    return "ViviendaBloque", "Vivienda dentro de un bloque", fuente

def extraer_huecos_de_texto(texto: str) -> list[dict[str, Any]]:
    """Extrae las dimensiones de ventanas y balconeras acotadas en notas técnicas."""
    huecos: list[dict[str, Any]] = []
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

def auditar_carpeta_inmueble(
    ruta_carpeta: str,
    planta_puerta: str | None = None,
    tipologia: str | None = None,
) -> dict[str, Any]:
    """
    Escanea exhaustivamente la carpeta del inmueble, clasifica los archivos disponibles en
    las 5 categorías estándar (INFORMACION, PLANOS, FOTOS, INSTALACIONES, CERTIFICADO),
    extrae datos catastrales (incluyendo listados multi-unidad), arquitectónicos e instalaciones,
    clasificando cada dato por nivel de confianza (`confirmado_fuente`, `inferido`, `pendiente_tecnico`).
    """
    if not os.path.exists(ruta_carpeta) or not os.path.isdir(ruta_carpeta):
        raise FileNotFoundError(f"La ruta de carpeta especificada no existe: {ruta_carpeta}")

    directorio_certificado = os.path.join(ruta_carpeta, "CERTIFICADO")

    # 1. Inventario y clasificación exhaustiva
    archivos_por_categoria: dict[str, list[str]] = {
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

    # 2. Búsqueda exhaustiva de Referencia Catastral (Listado_inmuebles Excel, nombres de archivo y PDFs)
    texto_acumulado = ""
    rc_detectada = None
    origen_rc = "no_detectada"
    cp_detectado = None
    inmuebles_catastro_detectados: list[dict[str, Any]] = []

    archivos_excel_all = [
        rel_f
        for cat_l in archivos_por_categoria.values()
        for rel_f in cat_l
        if rel_f.lower().endswith((".xlsx", ".xlsm")) and not os.path.basename(rel_f).startswith("~$")
    ]
    for rel_xl in archivos_excel_all:
        filas_cat = leer_listado_inmuebles_catastro_excel(os.path.join(ruta_carpeta, rel_xl))
        if filas_cat:
            for fc in filas_cat:
                inmuebles_catastro_detectados.append({**fc, "archivo": rel_xl})

    if inmuebles_catastro_detectados:
        if len(inmuebles_catastro_detectados) == 1:
            rc_detectada = inmuebles_catastro_detectados[0]["referencia_catastral"]
            origen_rc = f"listado_catastro ({inmuebles_catastro_detectados[0]['archivo']})"
        elif planta_puerta:
            match_inm = emparejar_inmueble_catastro(inmuebles_catastro_detectados, planta_puerta)
            if match_inm:
                rc_detectada = match_inm["referencia_catastral"]
                origen_rc = f"listado_catastro_planta_puerta ({planta_puerta} -> {match_inm['archivo']})"

    # 2.1. Buscar en todos los nombres de archivo si aún no hay RC
    if not rc_detectada:
        for cat_list in archivos_por_categoria.values():
            for f_rel in cat_list:
                m_fn = REGEX_RC_20.search(os.path.basename(f_rel))
                if m_fn:
                    rc_detectada = m_fn.group(1)
                    origen_rc = f"nombre_archivo ({f_rel})"
                    break
            if rc_detectada:
                break

    avisos_ingesta: list[str] = []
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
                        if m_rc:
                            rc_detectada = m_rc.group(1)
                            origen_rc = f"documento ({rel_doc})"
                    if not cp_detectado:
                        m_cp = REGEX_CP.search(t)
                        if m_cp: cp_detectado = m_cp.group(0)
            except Exception as e:
                avisos_ingesta.append(f"No se pudo leer texto de {rel_doc}: {e}")
        elif ext == ".pdf":
            try:
                doc_pdf = fitz.open(doc_path)
                for idx_p in range(len(doc_pdf)):
                    page = doc_pdf[idx_p]
                    t_page = page.get_text()
                    texto_acumulado += "\n" + t_page
                    if not rc_detectada:
                        m_rc = REGEX_RC_20.search(t_page)
                        if m_rc:
                            rc_detectada = m_rc.group(1)
                            origen_rc = f"pdf_catastro ({rel_doc})"
                    if not cp_detectado:
                        m_cp = REGEX_CP.search(t_page)
                        if m_cp: cp_detectado = m_cp.group(0)
            except Exception as e:
                avisos_ingesta.append(f"No se pudo leer PDF {rel_doc}: {e}")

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
        except Exception as e:
            avisos_ingesta.append(f"Consulta Catastro OVC fallida para {rc_detectada}: {e}")

    # 4. Análisis inteligente de planos (DXF prioritario, PDF y modelos BIM IFC)
    datos_dxf: dict[str, Any] = {}
    datos_excel_he4_hs3: dict[str, Any] = {}
    datos_planos: dict[str, Any] = {}
    datos_bim: dict[str, Any] = {}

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
        except Exception as e:
            avisos_ingesta.append(f"Consulta Catastro OVC fallida para {rc_detectada}: {e}")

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
        except Exception as e:
            avisos_ingesta.append(f"Consulta Catastro OVC fallida para {rc_detectada}: {e}")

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
        except Exception as e:
            avisos_ingesta.append(f"No se pudo leer plano PDF {p_rel}: {e}")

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
                except Exception as e:
                    avisos_ingesta.append(f"No se pudo analizar IFC {f}: {e}")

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
            if srv in ["Calefaccion", "Mixto2", "Mixto3"] and tec:
                clima_inferido["calefaccion"] = str(tec)
            if srv in ["ACS", "Mixto2", "Mixto3"] and tec:
                clima_inferido["acs"] = str(tec)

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

    # 6.1. Detección de Altura Libre de Planta (prioridad: DXF medido > PDF acotado > NOTAS_VISITA > defecto 2.60 m)
    altura_detectada = None
    origen_altura = "Estimada por defecto CE3X: 2.60 m"
    if datos_dxf.get("valido") and datos_dxf.get("alturas_detectadas_m"):
        altura_detectada = float(datos_dxf["altura_libre_m"])
        origen_altura = f"Medida en plano DXF ({datos_dxf.get('fichero_dxf', 'DXF')})"
    elif datos_planos and datos_planos.get("altura_libre_m"):
        altura_detectada = float(datos_planos["altura_libre_m"])
        origen_altura = f"Acotada en plano PDF ({datos_planos.get('fichero_plano', 'PDF')})"
    else:
        m_alt = re.search(
            r'(?:altura(?:\s+libre)?\s*[:=]\s*(\d+(?:[.,]\d+)?)|\bh\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*m\b)',
            texto_acumulado,
            re.IGNORECASE,
        )
        if m_alt:
            try:
                val_str = m_alt.group(1) or m_alt.group(2)
                val_alt = float(val_str.replace(",", "."))
                if 1.8 <= val_alt <= 6.0:
                    altura_detectada = val_alt
                    origen_altura = "Medida en NOTAS_VISITA.txt"
            except ValueError as e:
                avisos_ingesta.append(f"Valor de altura no válido en notas: {e}")
    altura_final = altura_detectada or 2.60

    superficie_notas: float | None = None
    m_sup = re.search(
        r'superficie(?:\s+[uú]til)?\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(?:m2|m²)?\b',
        texto_acumulado,
        re.IGNORECASE,
    )
    if m_sup:
        try:
            val_sup = float(m_sup.group(1).replace(",", "."))
            if 10.0 <= val_sup <= 5000.0:
                superficie_notas = round(val_sup, 2)
        except Exception as e:
            avisos_ingesta.append(f"Consulta Catastro OVC fallida para {rc_detectada}: {e}")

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
    n_dorm_dxf = (
        int(datos_dxf.get("numero_dormitorios", 0))
        if datos_dxf.get("valido") and datos_dxf.get("numero_dormitorios", 0) > 0
        else int((datos_planos or {}).get("numero_dormitorios", 0))
    )

    origen_acs: str | None = None
    origen_vent: str | None = None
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

    if len(inmuebles_catastro_detectados) > 1 and "listado_catastro_planta_puerta" not in origen_rc:
        resumen_unids = ", ".join(
            f"{i['direccion']} -> {i['referencia_catastral']}"
            for i in inmuebles_catastro_detectados[:6]
        )
        preguntas_para_el_tecnico.append(
            f"🏢 LISTADO CATASTRAL MULTI-UNIDAD: Se detectaron {len(inmuebles_catastro_detectados)} fincas en Excel ({resumen_unids}). "
            "Indica `planta_puerta` (ej. '3ºD') para seleccionar la Referencia Catastral exacta del inmueble."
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

    # 8. Determinación rigurosa de superficie útil contrastada (DXF > PDF > Notas > Catastro)
    origen_superficie = "Catastro construida ponderada (85%)"
    superficie_confirmada = False
    if datos_dxf.get("valido") and datos_dxf.get("superficie_util_m2", 0) > 0:
        superficie_util_contrastada = float(datos_dxf["superficie_util_m2"])
        superficie_confirmada = True
        origen_superficie = (
            f"Plano DXF medido ({datos_dxf.get('fichero_dxf', 'DXF')}): "
            f"{datos_dxf['resumen']['num_opacos']} opacos, {datos_dxf['resumen']['num_huecos']} huecos"
        )
    elif datos_planos and datos_planos.get("superficie_util_total_detectada_m2", 0) > 0:
        superficie_util_contrastada = datos_planos["superficie_util_total_detectada_m2"]
        superficie_confirmada = True
        origen_superficie = f"Plano arquitectónico medido ({datos_planos.get('fichero_plano', 'PDF')}): {len(datos_planos.get('estancias', []))} estancias"
    elif superficie_notas is not None:
        superficie_util_contrastada = superficie_notas
        superficie_confirmada = True
        origen_superficie = "Superficie útil declarada en NOTAS_VISITA.txt"
    elif datos_catastro.get("unidades_constructivas"):
        vivienda_ucs = [u for u in datos_catastro["unidades_constructivas"] if "vivienda" in u.get("uso", "").lower()]
        if vivienda_ucs:
            superficie_util_contrastada = round(vivienda_ucs[0]["superficie_m2"] * 0.85, 2)
            superficie_confirmada = True
            origen_superficie = f"Catastro unidad constructiva Vivienda ({vivienda_ucs[0]['superficie_m2']} m2 x 0.85)"
        else:
            superficie_util_contrastada = round(superficie_catastro * 0.85, 2)
            superficie_confirmada = bool(datos_catastro.get("valido") and superficie_catastro > 0 and "listado_catastro_planta_puerta" in origen_rc)
    else:
        superficie_util_contrastada = round(superficie_catastro * 0.85, 2)
        if datos_catastro.get("valido") and superficie_catastro > 0 and len(inmuebles_catastro_detectados) <= 1 and rc_detectada and not rc_detectada.endswith("0001"):
            # RC individual (20 chars no acabada en parcela única) con superficie real en OVC
            superficie_confirmada = True

    # 8.1. Clasificación de datos faltantes críticos vs complementarios para emisión fiable del CEE
    datos_faltantes_criticos: list[dict[str, str]] = []
    if len(inmuebles_catastro_detectados) > 1 and "listado_catastro_planta_puerta" not in origen_rc:
        datos_faltantes_criticos.append({
            "campo": "planta_puerta",
            "motivo": f"Listado catastral multi-unidad ({len(inmuebles_catastro_detectados)} inmuebles) sin selección exacta de planta/puerta.",
            "pregunta": "Indica `planta_puerta` (ej. '3ºD') para identificar la Referencia Catastral y superficie exactas de la unidad.",
        })
    elif not rc_detectada:
        datos_faltantes_criticos.append({
            "campo": "referencia_catastral",
            "motivo": "No se detectó Referencia Catastral válida (20 caracteres) en la documentación.",
            "pregunta": "Facilita la Referencia Catastral exacta del inmueble.",
        })

    if not superficie_confirmada:
        datos_faltantes_criticos.append({
            "campo": "superficie_util",
            "motivo": f"No consta medición en plano DXF/PDF ni superficie útil confirmada del inmueble (solo estimación orientativa {superficie_util_contrastada} m²).",
            "pregunta": "Aporta un plano DXF/PDF medible o confirma la superficie útil habitable exacta (m²).",
        })

    if not altura_detectada:
        datos_faltantes_criticos.append({
            "campo": "altura_libre",
            "motivo": "No se detectó la altura libre de planta en DXF, PDF ni notas (solo valor orientativo 2.60 m).",
            "pregunta": "Indica la altura libre interior medida en visita (en metros, ej. 2.50).",
        })

    if clima_inferido["calefaccion"] == "Desconocido":
        datos_faltantes_criticos.append({
            "campo": "tipo_calefaccion",
            "motivo": "No se ha identificado el sistema o vector energético de calefacción.",
            "pregunta": "¿Qué sistema de calefacción principal tiene el inmueble (caldera condensación gas, efecto Joule, aerotermia, etc.)?",
        })

    if clima_inferido["acs"] == "Desconocido":
        datos_faltantes_criticos.append({
            "campo": "tipo_acs",
            "motivo": "No se ha identificado el sistema generador de Agua Caliente Sanitaria (ACS).",
            "pregunta": "¿Qué sistema produce el ACS (termo eléctrico, caldera mixta, calentador gas/butano, aerotermia)?",
        })

    datos_faltantes_complementarios: list[dict[str, str]] = []
    if not tec_valido:
        datos_faltantes_complementarios.append({
            "campo": "tecnico_certificador",
            "motivo": f"Faltan datos del perfil colegiado del técnico ({', '.join(tec_faltantes)}).",
        })
    if n_dorm_dxf == 0:
        datos_faltantes_complementarios.append({
            "campo": "numero_dormitorios",
            "motivo": "No se detectó el número de dormitorios para calcular demanda ACS (CTE DB-HE 4) y ventilación (CTE DB-HS 3) exactas.",
        })
    if not datos_dxf.get("valido") and (not datos_planos or datos_planos.get("num_ventanas_detectadas", 0) == 0):
        datos_faltantes_complementarios.append({
            "campo": "huecos_y_envolvente",
            "motivo": "No hay plano DXF/PDF con medidas de fachadas y huecos; CE3X empleará geometría simplificada si se emite borrador.",
        })

    usos_cat = [str(u.get("uso", "")) for u in datos_catastro.get("unidades_constructivas", [])]
    tipologia_modelo, tipo_edificio_cex, origen_tipologia = inferir_o_normalizar_tipologia(
        tipologia_arg=tipologia,
        texto_notas=texto_acumulado,
        usos_catastro=usos_cat,
    )

    # 9. Matriz Ejecutiva de Datos Listos para Certificar con Origen Contrastado
    datos_listos = {
        "nombre_edificio": f"{tipo_edificio_cex.split()[0]} {municipio} ({ano_construccion})",
        "tipologia": tipologia_modelo,
        "tipo_edificio_cex": tipo_edificio_cex,
        "origen_tipologia": origen_tipologia,
        "direccion": datos_catastro.get("direccion", "Dirección pendiente"),
        "municipio": municipio,
        "provincia": provincia,
        "codigo_postal": datos_catastro.get("codigo_postal") or cp_detectado or "15001",
        "ano_construccion": ano_construccion,
        "superficie_util": superficie_util_contrastada,
        "superficie_util_confirmada": superficie_confirmada,
        "altura_libre": altura_final,
        "altura_libre_confirmada": bool(altura_detectada),
        "demanda_acs_l_dia": demanda_acs_detectada,
        "ventilacion_ren_h": ventilacion_detectada,
        "numero_dormitorios": n_dorm_dxf,
        "orientaciones_fachadas": datos_dxf.get("orientaciones_fachadas", []),
        "longitudes_por_orientacion_dxf": datos_dxf.get("longitudes_por_orientacion", {}),
        "dimensiones_dxf_m": datos_dxf.get("dimensiones_dxf_m"),
        "marco_referencia_dxf": datos_dxf.get("marco_referencia_dxf", "vivienda_individual"),
        "opacos_dxf": datos_dxf.get("opacos_ce3x", []),
        "medianerias_dxf": datos_dxf.get("medianerias_dxf", []),
        "huecos_dxf": datos_dxf.get("huecos_ce3x", []),
        "zona_climatica": zona_climatica,
        "referencia_catastral": rc_detectada or "00000000000000000000",
        "multiunidad_sin_seleccion": bool(len(inmuebles_catastro_detectados) > 1 and "listado_catastro_planta_puerta" not in origen_rc),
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

    # 10. Clasificación explícita por nivel de confianza (universal, agnóstica de estudio)
    confirmado_fuente: list[dict[str, Any]] = []
    inferido: list[dict[str, Any]] = []
    pendiente_tecnico: list[str] = list(preguntas_para_el_tecnico)

    if rc_detectada:
        confirmado_fuente.append({"campo": "referencia_catastral", "valor": rc_detectada, "fuente": origen_rc})
    if datos_catastro.get("ano_construccion"):
        confirmado_fuente.append({"campo": "ano_construccion", "valor": ano_construccion, "fuente": "Catastro OVC"})
    else:
        inferido.append({"campo": "ano_construccion", "valor": ano_construccion, "criterio": "Por defecto al faltar Catastro"})

    if (datos_dxf.get("valido") and datos_dxf.get("superficie_util_m2", 0) > 0) or (datos_planos and datos_planos.get("superficie_util_total_detectada_m2", 0) > 0):
        confirmado_fuente.append({"campo": "superficie_util_m2", "valor": superficie_util_contrastada, "fuente": origen_superficie})
    else:
        inferido.append({"campo": "superficie_util_m2", "valor": superficie_util_contrastada, "criterio": origen_superficie})

    if altura_detectada:
        confirmado_fuente.append({"campo": "altura_libre_m", "valor": altura_final, "fuente": origen_altura})
    else:
        inferido.append({"campo": "altura_libre_m", "valor": altura_final, "criterio": origen_altura})

    if demanda_acs_detectada is not None:
        confirmado_fuente.append({"campo": "demanda_acs_l_dia", "valor": demanda_acs_detectada, "fuente": origen_acs})
    if ventilacion_detectada is not None:
        confirmado_fuente.append({"campo": "ventilacion_ren_h", "valor": ventilacion_detectada, "fuente": origen_vent})
    if datos_dxf.get("valido") and datos_dxf.get("opacos_ce3x"):
        confirmado_fuente.append({"campo": "envolvente_opacos", "valor": len(datos_dxf["opacos_ce3x"]), "fuente": datos_dxf.get("fichero_dxf", "DXF")})
    if clima_inferido["calefaccion"] != "Desconocido":
        inferido.append({"campo": "tipo_calefaccion", "valor": clima_inferido["calefaccion"], "criterio": "Detección en fichas/notas"})
    if clima_inferido["acs"] != "Desconocido":
        inferido.append({"campo": "tipo_acs", "valor": clima_inferido["acs"], "criterio": "Detección en fichas/notas"})

    return {
        "estado": "auditado",
        "directorio_carpeta_inmueble": ruta_carpeta,
        "directorio_entrega_certificado": directorio_certificado,
        "carpeta_organizada": carpeta_organizada,
        "archivos_sueltos_en_raiz": archivos_sueltos_en_raiz,
        "sugerencia_organizacion": sugerencia_organizacion,
        "archivos_detectados_por_categoria": archivos_por_categoria,
        "referencia_catastral_encontrada": rc_detectada,
        "origen_referencia_catastral": origen_rc,
        "inmuebles_catastro_detectados": inmuebles_catastro_detectados,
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
        "extraccion_por_confianza": {
            "confirmado_fuente": confirmado_fuente,
            "inferido": inferido,
            "pendiente_tecnico": pendiente_tecnico,
        },
        "listo_para_emision_final": len(datos_faltantes_criticos) == 0,
        "datos_faltantes_criticos": datos_faltantes_criticos,
        "datos_faltantes_complementarios": datos_faltantes_complementarios,
        "avisos_ingesta": avisos_ingesta,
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
    planta_puerta: str | None = None,
    referencia_catastral: str | None = None,
    superficie_util: float | None = None,
    altura_libre: float | None = None,
    numero_dormitorios: int | None = None,
    tipologia: str | None = None,
    ejecutar_como_borrador: bool = False,
) -> dict[str, Any]:
    """
    Ejecuta el ciclo integral de certificación automática a partir de la carpeta de visita:
    - Si faltan datos técnicos mínimos y `ejecutar_como_borrador=False`, devuelve `estado='pendiente_datos'`
      solicitando los campos ausentes (para completar en ejecución final o emitir borrador).
    - Si todos los datos están disponibles (o `ejecutar_como_borrador=True`), genera en `CERTIFICADO/`:
      1. Proyecto nativo editable para CE3X (.cex) con envolvente DXF real, ACS/HS3 y sombras.
      2. Archivo XML oficial v3.0 para registro telemático (.xml).
      3. Informe oficial de 15 páginas compilado con Typst (.pdf).
      4. Informe oficial de Medidas de Mejora RD 390/2021 y Dictamen NextGen (.pdf y .md).
      5. Ficha resumen ejecutivo de la entrega (RESUMEN_ENTREGA.txt) y auditoría del `.cex`.
    """
    if progress_callback: progress_callback(10, 100, "Auditando carpeta y validando completitud de datos...")
    auditoria = auditar_carpeta_inmueble(ruta_carpeta, planta_puerta=planta_puerta, tipologia=tipologia)
    d = auditoria["datos_listos_para_ce3x"]
    tipologia_modelo: TipologiaLiteral = cast(TipologiaLiteral, d.get("tipologia") or "ViviendaBloque")
    tipo_edificio_cex = str(d.get("tipo_edificio_cex") or "Vivienda dentro de un bloque")

    out_dir = directorio_salida_override or auditoria["directorio_entrega_certificado"]

    # Consolidar parámetros aplicando posibles respuestas/overrides del técnico
    rc = (referencia_catastral.strip().upper() if referencia_catastral else d["referencia_catastral"])
    direccion = d["direccion"]
    municipio = d["municipio"]
    provincia = d["provincia"]
    codigo_postal = d["codigo_postal"]
    ano = d["ano_construccion"]
    zona = d["zona_climatica"]

    if referencia_catastral and rc != d["referencia_catastral"] and len(rc) in (14, 20):
        try:
            cat_override = consultar_catastro_por_rc(rc)
            if cat_override.get("valido"):
                direccion = cat_override.get("direccion") or direccion
                municipio = cat_override.get("municipio") or municipio
                provincia = cat_override.get("provincia") or provincia
                codigo_postal = cat_override.get("codigo_postal") or codigo_postal
                ano = cat_override.get("ano_construccion") or ano
                zona = obtener_zona_climatica(provincia, municipio)
        except Exception:
            pass

    nombre_final = nombre_edificio or d["nombre_edificio"]
    sup = float(superficie_util) if (superficie_util and superficie_util > 0) else d["superficie_util"]
    altura_final = float(altura_libre) if (altura_libre and altura_libre > 0) else d.get("altura_libre", 2.60)
    n_dorm_final = int(numero_dormitorios) if (numero_dormitorios is not None and numero_dormitorios >= 0) else int(d.get("numero_dormitorios") or 0)
    calef = tipo_calefaccion or d["tipo_calefaccion"]
    acs = tipo_acs or d["tipo_acs"]

    # Recalcular qué datos críticos siguen faltando tras aplicar los parámetros aportados
    rc_ok = bool(rc and rc != "00000000000000000000" and not (d.get("multiunidad_sin_seleccion") and not referencia_catastral))
    sup_ok = bool((superficie_util and superficie_util > 0) or d.get("superficie_util_confirmada"))
    alt_ok = bool((altura_libre and altura_libre > 0) or d.get("altura_libre_confirmada"))
    calef_ok = bool(calef and calef not in ("Pendiente_Confirmacion", "Desconocido"))
    acs_ok = bool(acs and acs not in ("Pendiente_Confirmacion", "Desconocido"))

    faltantes_map = {item["campo"]: item for item in auditoria.get("datos_faltantes_criticos", [])}
    datos_faltantes_restantes: list[dict[str, str]] = []
    if not rc_ok:
        datos_faltantes_restantes.append(
            faltantes_map.get("planta_puerta")
            or faltantes_map.get("referencia_catastral")
            or {
                "campo": "referencia_catastral",
                "motivo": "No consta Referencia Catastral inequívoca del inmueble.",
                "pregunta": "Indica `referencia_catastral` o `planta_puerta` exacta.",
            }
        )
    if not sup_ok:
        datos_faltantes_restantes.append(
            faltantes_map.get("superficie_util")
            or {
                "campo": "superficie_util",
                "motivo": "No consta superficie útil medida en plano ni confirmada.",
                "pregunta": "Aporta plano DXF/PDF o indica `superficie_util` (m²).",
            }
        )
    if not alt_ok:
        datos_faltantes_restantes.append(
            faltantes_map.get("altura_libre")
            or {
                "campo": "altura_libre",
                "motivo": "No consta altura libre interior medida.",
                "pregunta": "Indica `altura_libre` exacta en metros (ej. 2.50).",
            }
        )
    if not calef_ok:
        datos_faltantes_restantes.append(
            faltantes_map.get("tipo_calefaccion")
            or {
                "campo": "tipo_calefaccion",
                "motivo": "Falta definir el sistema o vector de calefacción.",
                "pregunta": "Indica `tipo_calefaccion` (ej. 'CalderaCondensacion', 'EfectoJoule', 'BombaCalorAerotermia').",
            }
        )
    if not acs_ok:
        datos_faltantes_restantes.append(
            faltantes_map.get("tipo_acs")
            or {
                "campo": "tipo_acs",
                "motivo": "Falta definir el sistema de Agua Caliente Sanitaria (ACS).",
                "pregunta": "Indica `tipo_acs` (ej. 'EfectoJoule', 'CalderaCondensacion', 'CalentadorGas').",
            }
        )

    comp_restantes = [
        item for item in auditoria.get("datos_faltantes_complementarios", [])
        if not (item["campo"] == "numero_dormitorios" and n_dorm_final > 0)
    ]

    if datos_faltantes_restantes and not ejecutar_como_borrador:
        return {
            "estado": "pendiente_datos",
            "requiere_confirmacion": True,
            "mensaje": (
                "No se detectan todos los datos técnicos mínimos para emitir un Certificado de Eficiencia Energética final fiable. "
                "Aporta los campos indicados en 'datos_faltantes' para la emisión final o reintenta con `ejecutar_como_borrador=True` "
                "para generar una versión provisional marcada como borrador."
            ),
            "carpeta_entrega_prevista": out_dir,
            "datos_faltantes": datos_faltantes_restantes,
            "datos_complementarios_recomendados": comp_restantes,
            "preguntas_quirurgicas_al_tecnico": [f["pregunta"] for f in datos_faltantes_restantes] or auditoria.get("preguntas_quirurgicas_al_tecnico", []),
            "extraccion_por_confianza": auditoria.get("extraccion_por_confianza", {}),
            "datos_detectados_parciales": {
                "referencia_catastral": rc if rc != "00000000000000000000" else None,
                "direccion": direccion,
                "municipio": municipio,
                "provincia": provincia,
                "codigo_postal": codigo_postal,
                "ano_construccion": ano,
                "zona_climatica": zona,
                "superficie_util_m2": sup if sup_ok else None,
                "superficie_util_orientativa_m2": sup if not sup_ok else None,
                "altura_libre_m": altura_final if alt_ok else None,
                "tipo_calefaccion": calef if calef_ok else None,
                "tipo_acs": acs if acs_ok else None,
                "inmuebles_catastro_detectados": auditoria.get("inmuebles_catastro_detectados", []),
            },
            "opciones_ejecucion": [
                "1. Emisión final fiable: aporta los campos pendientes en NOTAS_VISITA.txt / plano DXF o pásalos directamente a `certificar_desde_carpeta_visita`.",
                "2. Versión provisional: vuelve a ejecutar `certificar_desde_carpeta_visita(..., ejecutar_como_borrador=True)` para emitir un borrador marcado como pendiente de datos.",
            ],
        }

    es_borrador = bool(datos_faltantes_restantes and ejecutar_como_borrador)
    nombre_emision = f"{nombre_final} [BORRADOR PENDIENTE DE DATOS]" if es_borrador and "[BORRADOR" not in nombre_final.upper() else nombre_final
    os.makedirs(out_dir, exist_ok=True)

    # Recalcular CTE DB-HE 4 / DB-HS 3 si el técnico aportó dormitorios, superficie o altura nueva
    demanda_acs_final = d.get("demanda_acs_l_dia")
    ventilacion_final = d.get("ventilacion_ren_h") or 0.63
    if n_dorm_final > 0 and (
        numero_dormitorios is not None
        or (superficie_util and superficie_util > 0)
        or (altura_libre and altura_libre > 0)
        or demanda_acs_final is None
    ):
        acs_cte_rec = calcular_acs_cte_db_he4(numero_dormitorios=n_dorm_final, provincia=provincia)
        hs3_cte_rec = calcular_ventilacion_cte_db_hs3(
            superficie_util_m2=sup,
            altura_libre_m=altura_final,
            numero_dormitorios=n_dorm_final,
        )
        demanda_acs_final = acs_cte_rec["demanda_diaria_litros_60c"]
        ventilacion_final = hs3_cte_rec["ventilacion_ce3x_ren_h"]

    # 1. Cálculo de calificación simplificada
    if progress_callback: progress_callback(40, 100, "Calculando demandas térmicas y calificación oficial...")
    calc = calcular_calificacion_energetica_simplificada(
        superficie_util=sup,
        ano_construccion=ano,
        zona_climatica=zona,
        tipo_calefaccion=calef,
        tipo_acs=acs,
        tipologia=tipologia_modelo,
    )

    perfil = obtener_perfil_tecnico()

    # 2. Generar Archivo CEX Nativo para CE3X (envolvente DXF real + medianerías independientes + sombras por fachada)
    opacos_cex = [dict(o) for o in d.get("opacos_dxf", [])] or None
    huecos_cex = [dict(h) for h in d.get("huecos_dxf", [])] or None
    if opacos_cex is not None:
        cods_exist = {str(o.get("codigo_dxf") or o.get("nombre") or "").strip().upper() for o in opacos_cex}
        for med in d.get("medianerias_dxf", []):
            cod_m = str(med.get("codigo_dxf") or "").strip()
            lon_m = med.get("longitud_m")
            if cod_m and lon_m and float(lon_m) > 0 and not med.get("solapada_con_fachada"):
                if cod_m.upper() not in cods_exist and f"MEDIANERÍA {cod_m}".upper() not in cods_exist:
                    opacos_cex.append({
                        "nombre": f"Medianería {cod_m}",
                        "codigo_dxf": cod_m,
                        "tipo": "Medianera",
                        "orientacion": "Adiabática",
                        "longitud_m": round(float(lon_m), 2),
                        "altura_m": round(altura_final, 2),
                        "superficie_m2": round(float(lon_m) * altura_final, 2),
                        "modo_obtencion": "Por defecto",
                        "patron_sombra": "Sin patrón",
                    })
                    cods_exist.add(cod_m.upper())
    if opacos_cex and altura_final > 0:
        for op in opacos_cex:
            if op.get("tipo") in ("Fachada", "ParticionVertical", "Medianera") and op.get("longitud_m"):
                if abs(float(op.get("altura_m") or 0.0) - altura_final) > 1e-4:
                    op["altura_m"] = round(altura_final, 2)
                    op["superficie_m2"] = round(float(op["longitud_m"]) * altura_final, 2)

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
            oris_no_norte = [
                o for o in oris_dxf if str(o).strip().upper() not in ("N", "NORTE")
            ]
            elems_sombras: list[str | dict[str, Any]] = []
            if opacos_cex:
                for op in opacos_cex:
                    tipo_op = op.get("tipo")
                    if tipo_op not in ("Fachada", "Cubierta"):
                        continue
                    nom_op = str(op.get("nombre") or "").strip()
                    if not nom_op:
                        continue
                    ori_raw = str(op.get("orientacion") or "").strip()
                    # Criterio CE3X: las fachadas estrictamente Norte quedan 'Sin patrón'
                    if tipo_op == "Fachada" and ori_raw.upper() in ("N", "NORTE"):
                        op["patron_sombra"] = "Sin patrón"
                        continue
                    planta_op = (
                        max(planta_observador + 1, int(plantas_sobre_rasante or (planta_observador + 1)))
                        if tipo_op == "Cubierta"
                        else planta_observador
                    )
                    ori_op = "Centro" if tipo_op == "Cubierta" else (ori_raw or "Centro")
                    elem_cfg: dict[str, Any] = {
                        "nombre": nom_op,
                        "orientacion": ori_op,
                        "planta_observador": planta_op,
                    }
                    if tipo_op == "Fachada" and op.get("posicion_relativa_dxf"):
                        elem_cfg["posicion_relativa"] = op.get("posicion_relativa_dxf")
                    if tipo_op == "Fachada" and op.get("punto_medio_utm_dxf"):
                        elem_cfg["punto_medio_utm_dxf"] = op.get("punto_medio_utm_dxf")
                    elems_sombras.append(elem_cfg)

            tiene_geom_dxf = bool(opacos_cex or oris_dxf)
            if elems_sombras or oris_no_norte:
                longs_ori = d.get("longitudes_por_orientacion_dxf") or None
                if not longs_ori and opacos_cex:
                    longs_ori = {}
                    for op in opacos_cex:
                        if op.get("tipo") == "Fachada":
                            o_k = str(op.get("orientacion") or "")
                            longs_ori[o_k] = round(longs_ori.get(o_k, 0.0) + float(op.get("longitud_m") or 0.0), 2)
                marco_ref_dxf = str(d.get("marco_referencia_dxf") or "")
                resumen_sombras_reales = calcular_patrones_sombras_por_fachadas_desde_rc(
                    referencia_catastral=rc,
                    fachadas=elems_sombras or oris_no_norte,
                    planta_observador=planta_observador,
                    prefijo_nombre="PSS sobre" if elems_sombras else None,
                    directorio_cartas_png=out_dir,
                    incluir_sombras_propias=incluir_sombras_propias,
                    dimensiones_dxf_m=d.get("dimensiones_dxf_m"),
                    longitudes_por_orientacion=longs_ori,
                    marco_completo=marco_ref_dxf in ("contorno_edificio_auxiliar", "utm_georreferenciado"),
                )
                if resumen_sombras_reales.get("valido") and resumen_sombras_reales.get("patrones_ce3x"):
                    patrones_sombra_lista = resumen_sombras_reales["patrones_ce3x"]
                    if resumen_sombras_reales["fachadas"]:
                        carta_solar_path = resumen_sombras_reales["fachadas"][0].get("carta_solar_png")
                    mapa_nom_pat = {
                        str(f.get("nombre_elemento") or ""): f["patron_ce3x"]["nombre"]
                        for f in resumen_sombras_reales["fachadas"]
                        if f.get("nombre_elemento")
                    }
                    mapa_ori_pat = {
                        f["fachada_observador"]: f["patron_ce3x"]["nombre"]
                        for f in resumen_sombras_reales["fachadas"]
                    }
                    if opacos_cex:
                        for op in opacos_cex:
                            if op.get("tipo") in ("Fachada", "Cubierta"):
                                ori_op = str(op.get("orientacion") or "").strip().upper()
                                if op.get("tipo") == "Fachada" and ori_op in ("N", "NORTE"):
                                    op["patron_sombra"] = "Sin patrón"
                                    continue
                                nom_op = str(op.get("nombre") or "")
                                if nom_op in mapa_nom_pat:
                                    op["patron_sombra"] = mapa_nom_pat[nom_op]
                                elif op.get("orientacion") in mapa_ori_pat:
                                    op["patron_sombra"] = mapa_ori_pat[op["orientacion"]]
                    if huecos_cex:
                        for hu in huecos_cex:
                            ori_hu = str(hu.get("orientacion") or "").strip().upper()
                            if ori_hu in ("N", "NORTE"):
                                hu["patron_sombra"] = "Sin patrón"
                                continue
                            padre = str(hu.get("cerramiento_asociado") or "")
                            if padre in mapa_nom_pat:
                                hu["patron_sombra"] = mapa_nom_pat[padre]
                            elif hu.get("orientacion") in mapa_ori_pat:
                                hu["patron_sombra"] = mapa_ori_pat[hu["orientacion"]]
            elif not tiene_geom_dxf:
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

    # Construir instalaciones reales para OBJ 5 (en borrador sin definir, marcar provisional explícito sin heredar plantilla 92%+8%)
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
        elif es_borrador:
            instalaciones_cex.append({
                "nombre": "ACS Provisional [PENDIENTE CONFIRMAR]",
                "tipo_servicio": "ACS",
                "tecnologia": "EfectoJoule",
                "cobertura_pct": 100.0,
            })
    if not instalaciones_cex and es_borrador:
        instalaciones_cex.append({
            "nombre": "Mixto Cal/ACS Provisional [PENDIENTE CONFIRMAR]",
            "tipo_servicio": "MixtoCalACS",
            "tecnologia": "EfectoJoule",
            "cobertura_pct": 100.0,
        })

    cex_path = os.path.join(out_dir, "Proyecto_CE3X.cex")
    guardar_fichero_cex_completo(
        ruta_salida=cex_path,
        nombre_edificio=nombre_emision,
        direccion=direccion,
        municipio=municipio,
        provincia=provincia,
        codigo_postal=codigo_postal,
        ano_construccion=ano,
        superficie_util=sup,
        altura_libre=altura_final,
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
        tipo_edificio=tipo_edificio_cex,
        tipologia=tipologia_modelo,
        plantas_sobre_rasante=plantas_sobre_rasante or max(1, int(planta_observador) + 1),
        demanda_acs_l_dia=demanda_acs_final,
        ventilacion_ren_h=ventilacion_final,
        generar_plano_pnoa=bool(rc and rc != "00000000000000000000"),
        patrones_sombra=patrones_sombra_lista,
        opacos=opacos_cex,
        huecos=huecos_cex,
        generar_pt_automaticos=True,
        instalaciones=instalaciones_cex or None,
    )

    auditoria_cex = auditar_coherencia_de_cex(
        cex_path,
        numero_dormitorios=n_dorm_final if n_dorm_final > 0 else None,
    )

    # 3. Generar Archivo XML Oficial 3.0
    perfil = d.get("tecnico_certificador") or obtener_perfil_tecnico()
    adm = DatosAdministrativos(
        nombre_edificio=nombre_emision,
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
        superficie_util=sup,
        tipologia=tipologia_modelo,
    )
    proyecto = ProyectoCertificacion(
        administrativos=adm,
        generales=gen,
    )
    return emitir_entregables_oficiales_ce3x(
        out_dir=out_dir,
        cex_path=cex_path,
        auditoria_cex=auditoria_cex,
        proyecto=proyecto,
        calc=calc,
        nombre_emision=nombre_emision,
        direccion=direccion,
        municipio=municipio,
        provincia=provincia,
        rc=rc,
        sup=sup,
        altura_final=altura_final,
        ano=ano,
        zona=zona,
        es_borrador=es_borrador,
        datos_faltantes_restantes=datos_faltantes_restantes,
        comp_restantes=comp_restantes,
        carta_solar_path=carta_solar_path,
        resumen_sombras_reales=resumen_sombras_reales,
    )

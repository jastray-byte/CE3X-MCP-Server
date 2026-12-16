"""Organización y clasificación autónoma de carpetas de visita técnica para CE3X."""

from __future__ import annotations

import os
import re
import shutil
from typing import Any

REGEX_RC_20 = re.compile(r"(?<![0-9A-Z])([0-9]{7}[A-Z]{2}[0-9]{4}[A-Z]{1}[0-9]{4}[A-Z]{2})(?![0-9A-Z])")

PALABRAS_CLAVE_INSTALACIONES = [
    "caldera", "termo", "aerotermia", "bomba", "clima", "instalacion", "calefaccion",
    "acs", "radiador", "split", "daikin", "vaillant", "junkers", "saunier", "baxi",
    "mitsubishi", "panasonic", "placa", "contador", "acumulador", "deposito",
    "inversor", "solar", "fotovoltaica", "ficha_tecnica", "equipo", "maquina", "fleck",
]
PALABRAS_CLAVE_PLANOS = [
    "plano", "distribucion", "croquis", "planta", "alzado", "seccion", "arquitectura",
    "acotado", "mediciones", "superficies",
]
PALABRAS_CLAVE_INFORMACION = [
    "nota", "visita", "catastro", "datos", "escritura", "recibo", "ibi", "encargo",
    "cliente", "apuntes",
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

    if ext == ".cex" or "certificado" in nombre_low or "informe_certificacion" in nombre_low:
        return "CERTIFICADO"

    if any(p in nombre_low for p in PALABRAS_CLAVE_INSTALACIONES):
        return "INSTALACIONES"

    if REGEX_RC_20.search(nombre_archivo) or any(p in nombre_low for p in ["catastro", "ovc", "sec", "referencia", "parcela", "descriptiva"]):
        return "INFORMACION"

    if ext in [".ifc", ".dwg", ".dxf", ".rvt"]:
        return "PLANOS"
    if ext == ".pdf":
        if any(p in nombre_low for p in PALABRAS_CLAVE_PLANOS):
            return "PLANOS"
        if any(p in nombre_low for p in PALABRAS_CLAVE_INFORMACION):
            return "INFORMACION"
        return "PLANOS"

    if ext in [".txt", ".md", ".json", ".csv", ".doc", ".docx", ".odt", ".rtf"]:
        return "INFORMACION"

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


def organizar_carpeta_visita(ruta_carpeta: str) -> dict[str, Any]:
    """
    Crea la estructura estándar de 5 carpetas y clasifica automáticamente los archivos:
    INFORMACION/, PLANOS/, FOTOS/, INSTALACIONES/ y CERTIFICADO/.
    """
    if not os.path.exists(ruta_carpeta) or not os.path.isdir(ruta_carpeta):
        raise FileNotFoundError(f"La ruta de carpeta especificada no existe: {ruta_carpeta}")

    carpetas = {sub: os.path.join(ruta_carpeta, sub) for sub in CANONICAL_SUBFOLDERS}
    for p in carpetas.values():
        os.makedirs(p, exist_ok=True)

    movidos: list[dict[str, str]] = []

    for root, _dirs, files in os.walk(ruta_carpeta):
        rel_root = os.path.relpath(root, ruta_carpeta)
        partes = rel_root.split(os.sep) if rel_root != "." else []

        if partes and partes[0].upper() in CANONICAL_SUBFOLDERS:
            continue

        if any(p.upper() in CARPETAS_EXCLUIDAS_ORGANIZACION for p in partes):
            continue

        for f in files:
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
                "ruta_destino": os.path.relpath(dest_final, ruta_carpeta),
            })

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
        "inventario_actual": inventario,
    }

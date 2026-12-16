"""Recursos y prompts MCP para CE3X-MCP-Server."""

from __future__ import annotations

import json
import os
from typing import Any

from ce3x_mcp.services.cte_climate import FACTORES_PASO


def obtener_factores_paso_normativos() -> str:
    """Factores de paso oficiales del IDAE a energía primaria no renovable y emisiones de CO2."""
    return json.dumps(FACTORES_PASO, indent=2, ensure_ascii=False)


def certificar_vivienda_rapido() -> str:
    """Flujo guiado interactivo para certificar una vivienda con datos mínimos."""
    return (
        "Por favor, facilítame los siguientes datos básicos de la vivienda:\n"
        "1. Dirección o Referencia Catastral (20 caracteres).\n"
        "2. Año aproximado de construcción.\n"
        "3. Superficie útil aproximada en m².\n"
        "4. Tipo de calefacción y producción de agua caliente sanitaria (ej. caldera de gas natural, radiadores eléctricos, aerotermia, termo eléctrico)."
    )


def obtener_u_valores_historicos() -> str:
    """Valores de transmitancia térmica U límite e histórica por defecto según la normativa vigente en el año de construcción."""
    datos = {
        "anterior_1979": {"normativa": "Sin aislamiento reglamentario", "u_fachada": 1.80, "u_cubierta": 1.40, "u_hueco": 5.7},
        "1980_2006": {"normativa": "NBE-CT-79", "u_fachada": 1.40, "u_cubierta": 0.90, "u_hueco": 2.80},
        "2007_2013": {"normativa": "CTE DB-HE 2006", "u_fachada": 0.73, "u_cubierta": 0.50, "u_hueco": 2.20},
        "2014_2019": {"normativa": "CTE DB-HE 2013", "u_fachada": 0.52, "u_cubierta": 0.40, "u_hueco": 2.00},
        "2020_actual": {"normativa": "CTE DB-HE 2019 (nZEB)", "u_fachada": 0.29, "u_cubierta": 0.23, "u_hueco": 1.60},
    }
    return json.dumps(datos, indent=2, ensure_ascii=False)


def obtener_plantilla_toma_datos() -> str:
    """Plantilla de toma de datos optimizada para que el técnico o usuario recopile datos del inmueble en visita."""
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    doc_path = os.path.join(repo_root, "docs", "PLANTILLA_TOMA_DATOS_CEE.md")
    try:
        with open(doc_path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return "Plantilla no disponible."


def asistente_toma_datos_inmueble() -> str:
    """Asistente conversacional interactivo para guiar la toma de datos del certificado energético paso a paso."""
    return (
        "Actúa como un Arquitecto Técnico especialista en eficiencia energética.\n"
        "Guíame paso a paso en la toma de datos de un inmueble:\n"
        "1. Solicita primero la Referencia Catastral (20 dígitos) o dirección para consultar Catastro automáticamente.\n"
        "2. Pregunta si se dispone de plano (PDF/imagen) o croquis para extraer las superficies y huecos.\n"
        "3. Pregunta por los sistemas de calefacción y ACS (solicitando foto de la placa de características de la caldera si está disponible).\n"
        "4. Si no se conoce la composición de muros, estima las transmitancias por defecto según la época de edificación.\n"
        "5. Concluye resumiendo los datos recopilados antes de generar los entregables (.cex, XML oficial v3.0 y PDF de 15 páginas)."
    )


def auditoria_subvenciones_nextgen() -> str:
    """Guía paso a paso para auditar la elegibilidad de subvenciones Next Generation EU (RD 853/2021) y deducciones IRPF."""
    return (
        "Actúa como consultor de ayudas públicas a la rehabilitación energética.\n"
        "Para la vivienda o edificio analizado, realiza los siguientes cálculos:\n"
        "1. Comprueba si el ahorro en energía primaria no renovable alcanza al menos el umbral legal del 30%.\n"
        "2. Identifica el tramo de ayuda según el porcentaje de ahorro conseguido: 40%, 65% u 80% (o hasta 100% en vulnerabilidad).\n"
        "3. Calcula la deducción en el IRPF correspondiente (40% o 60% en rehabilitación integral).\n"
        "4. Emite el dictamen técnico justificativo oficial listo para registrar ante la administración autonómica."
    )


def registrar_recursos_y_prompts(mcp: Any) -> None:
    """Registra en FastMCP los recursos y prompts del servidor."""
    mcp.resource("ce3x://normativa/factores_paso")(obtener_factores_paso_normativos)
    mcp.resource("ce3x://normativa/u_valores_historicos")(obtener_u_valores_historicos)
    mcp.resource("ce3x://plantillas/toma_datos_campo")(obtener_plantilla_toma_datos)
    mcp.prompt()(certificar_vivienda_rapido)
    mcp.prompt()(asistente_toma_datos_inmueble)
    mcp.prompt()(auditoria_subvenciones_nextgen)

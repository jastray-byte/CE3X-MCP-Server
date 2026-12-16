"""Utilidades auxiliares internas (no expuestas como @mcp.tool) preservadas por compatibilidad."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ce3x_mcp.services.cache_manager import (
    obtener_estadisticas_cache,
    purgar_cache_expirada,
    vaciar_cache_completa,
)
from ce3x_mcp.services.trials_and_tests import (
    calcular_patron_sombras_edificio_colindante,
    calcular_puentes_termicos_cte,
    calcular_sombras_estacionales_hueco,
    contrastar_facturas_reales,
    estimar_parametros_terciario_comercial,
    registrar_ensayo_blower_door,
    registrar_ensayo_flujometria_termica_iso9869,
    registrar_visita_e_inspeccion,
)
from ce3x_mcp.services.trials_and_tests import (
    calcular_transmitancia_ventana_iso10077 as calcular_transmitancia_ventana_iso10077_impl,
)


def registrar_visita_presencial(
    fecha_visita: Annotated[str, Field(description="Fecha de la visita presencial en formato YYYY-MM-DD.")],
    pruebas_realizadas: Annotated[str | list[str], Field(description="Pruebas realizadas in situ.")],
    observaciones_tecnicas: Annotated[str, Field(description="Observaciones adicionales.")] = "",
) -> dict[str, Any]:
    """Registro oficial de visita presencial conforme al Real Decreto 390/2021."""
    if isinstance(pruebas_realizadas, str):
        lista_pruebas = [p.strip() for p in pruebas_realizadas.replace(";", ",").split(",") if p.strip()]
    else:
        lista_pruebas = [str(p).strip() for p in pruebas_realizadas if str(p).strip()]
    return registrar_visita_e_inspeccion(fecha_visita, lista_pruebas, observaciones_tecnicas)


def registrar_ensayo_estanqueidad_blower_door(
    volumen_neto_m3: Annotated[float, Field(gt=0.0)],
    superficie_envolvente_m2: Annotated[float, Field(gt=0.0)],
    caudal_50pa_m3h: Annotated[float, Field(gt=0.0)],
) -> dict[str, Any]:
    """Procesamiento y cálculo normativo de ensayo Blower Door (ISO 9972)."""
    return registrar_ensayo_blower_door(volumen_neto_m3, superficie_envolvente_m2, caudal_50pa_m3h)


def calcular_puentes_termicos(
    ano_construccion: Annotated[int, Field(ge=1800, le=2050)],
    perimetro_forjado_m: Annotated[float, Field(ge=0.0)] = 0.0,
    perimetro_huecos_m: Annotated[float, Field(ge=0.0)] = 0.0,
    longitud_pilares_m: Annotated[float, Field(ge=0.0)] = 0.0,
) -> dict[str, Any]:
    """Cálculo normativo de puentes térmicos lineales integrados según CTE DA DB-HE/3."""
    return calcular_puentes_termicos_cte(ano_construccion, perimetro_forjado_m, perimetro_huecos_m, longitud_pilares_m)


def calcular_sombras_hueco(
    orientacion: str,
    ancho_hueco_m: float,
    alto_hueco_m: float,
    retranqueo_m: float = 0.0,
    vuelo_voladizo_m: float = 0.0,
    tiene_toldo: bool = False,
) -> dict[str, Any]:
    """Cálculo normativo de factores de sombra propios para ventanas y huecos (CTE DB-HE)."""
    return calcular_sombras_estacionales_hueco(orientacion, ancho_hueco_m, alto_hueco_m, retranqueo_m, vuelo_voladizo_m, tiene_toldo)


def contrastar_consumo_facturas_reales(
    consumo_teorico_kwh_ano: float,
    electricidad_real_kwh: float = 0.0,
    gas_natural_real_kwh: float = 0.0,
    gasoleo_real_litros: float = 0.0,
) -> dict[str, Any]:
    """Contraste y validación de consumo teórico vs facturas energéticas reales (RD 390/2021)."""
    return contrastar_facturas_reales(consumo_teorico_kwh_ano, electricidad_real_kwh, gas_natural_real_kwh, gasoleo_real_litros)


def calcular_sombras_obstaculo_edificio_enfrente(
    distancia_edificio_m: float,
    altura_edificio_m: float,
    orientacion_fachada: str,
    descripcion_obstaculo: str = "Edificio colindante",
) -> dict[str, Any]:
    """Cálculo geométrico solar de patrones de sombra de obstáculos remotos (CTE DB-HE Anejo E)."""
    return calcular_patron_sombras_edificio_colindante(distancia_edificio_m, altura_edificio_m, orientacion_fachada, descripcion_obstaculo)


def calcular_parametros_terciario_local_comercial(
    tipo_actividad: str,
    superficie_util_m2: float,
    tipo_luminaria: str = "LED",
    nivel_iluminacion_lux: float = 500.0,
) -> dict[str, Any]:
    """Estimación normativa de parámetros de iluminación, VEEI y ventilación en edificios terciarios."""
    return estimar_parametros_terciario_comercial(tipo_actividad, superficie_util_m2, tipo_luminaria, nivel_iluminacion_lux)


def registrar_ensayo_flujometria_termica_in_situ(
    flujo_medio_w_m2: float,
    temp_interior_media_c: float,
    temp_exterior_media_c: float,
    duracion_ensayo_horas: float = 72.0,
    elemento_analizado: str = "Muro de fachada exterior",
) -> dict[str, Any]:
    """Cálculo y acreditación oficial de ensayo de flujometría térmica in situ (ISO 9869-1)."""
    return registrar_ensayo_flujometria_termica_iso9869(
        flujo_medio_w_m2, temp_interior_media_c, temp_exterior_media_c, duracion_ensayo_horas, elemento_analizado
    )


def calcular_transmitancia_ventana_iso10077(
    ancho_m: float,
    alto_m: float,
    u_vidrio_w_m2k: float,
    u_marco_w_m2k: float,
    fraccion_marco: float = 0.20,
    tipo_intercalario: str = "aluminio",
) -> dict[str, Any]:
    """Cálculo analítico de transmitancia térmica de ventana Uw según UNE-EN ISO 10077-1."""
    return calcular_transmitancia_ventana_iso10077_impl(
        ancho_m, alto_m, u_vidrio_w_m2k, u_marco_w_m2k, fraccion_marco, tipo_intercalario
    )


def gestionar_cache_ce3x(
    accion: str = "estadisticas",
    categoria: str | None = None,
) -> dict[str, Any]:
    """Gestión y mantenimiento del subsistema de caché SQLite persistente."""
    act = accion.strip().lower()
    if act == "estadisticas":
        stats = obtener_estadisticas_cache()
        stats["accion_ejecutada"] = "estadisticas"
        return stats
    if act == "purgar_expiradas":
        purgadas = purgar_cache_expirada()
        stats = obtener_estadisticas_cache()
        stats["accion_ejecutada"] = "purgar_expiradas"
        stats["entradas_eliminadas"] = purgadas
        return stats
    if act == "vaciar_todo":
        vaciadas = vaciar_cache_completa(categoria)
        stats = obtener_estadisticas_cache()
        stats["accion_ejecutada"] = "vaciar_todo"
        stats["entradas_eliminadas"] = vaciadas
        return stats
    return {
        "error": f"Acción desconocida '{accion}'. Use 'estadisticas', 'purgar_expiradas' o 'vaciar_todo'.",
        "acciones_validas": ["estadisticas", "purgar_expiradas", "vaciar_todo"],
    }

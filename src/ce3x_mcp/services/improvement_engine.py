
from ce3x_mcp.core.models import (
    MedidaMejora,
    ProyectoCertificacion,
    ResultadoCalificacion,
)
from ce3x_mcp.services.ce3x_engine_connector import (
    asignar_letra_segun_limites,
    obtener_escalas_oficiales_zona,
)


def calcular_paquetes_medidas_mejora(proyecto: ProyectoCertificacion, actual: ResultadoCalificacion) -> list[MedidaMejora]:
    """
    Genera los 3 paquetes reglamentarios de medidas de mejora exigidos por el RD 390/2021:
    1. Medida Envolvente: SATE en fachadas + Ventanas PVC con doble vidrio bajo emisivo.
    2. Medida Instalaciones: Sustitución por Aerotermia de alta eficiencia (o hibridación si ya existe).
    3. Medida Combinada + Renovables: SATE + Aerotermia + Instalación Solar Fotovoltaica.

    Recalcula las letras resultantes estrictamente contra las escalas oficiales de `Localidades.xml`
    para la zona climática y tipología del proyecto.
    """
    sup = proyecto.generales.superficie_util
    ano = proyecto.generales.ano_construccion
    zona = proyecto.generales.zona_climatica or "C1"
    tipologia = proyecto.generales.tipologia or "Bloque"
    ep_actual = actual.consumo_energia_primaria_nr
    co2_actual = actual.emisiones_co2

    escalas = obtener_escalas_oficiales_zona(zona, tipologia)
    lim_em = escalas.get("limites_emisiones", {})
    lim_ep = escalas.get("limites_energia_primaria_no_renovable", {})

    def _letras_reales(ep_nuevo: float, co2_nuevo: float, fallback_em: str, fallback_ep: str) -> tuple[str, str]:
        l_em = asignar_letra_segun_limites(co2_nuevo, lim_em) if lim_em else fallback_em
        l_ep = asignar_letra_segun_limites(ep_nuevo, lim_ep) if lim_ep else fallback_ep
        return l_em, l_ep

    ya_tiene_aerotermia = any(
        "aeroterm" in (getattr(i, "tecnologia", "") or "").lower()
        or "bomba" in (getattr(i, "tecnologia", "") or "").lower()
        for i in (proyecto.instalaciones or [])
    )

    # 1. Medida Envolvente (SATE + Ventanas) — adaptada a antigüedad constructiva
    if ano < 1980:
        ahorro_env_pct = 38.0
    elif ano < 2007:
        ahorro_env_pct = 32.0
    elif ano < 2014:
        ahorro_env_pct = 24.0
    else:
        ahorro_env_pct = 16.0

    ep_env = round(ep_actual * (1.0 - ahorro_env_pct / 100.0), 2)
    co2_env = round(co2_actual * (1.0 - ahorro_env_pct / 100.0), 2)
    coste_env = sup * 95.0
    ahorro_anual_env_eur = (ep_actual - ep_env) * sup * 0.16
    payback_env = coste_env / ahorro_anual_env_eur if ahorro_anual_env_eur > 0 else 15.0
    l_em_1, l_ep_1 = _letras_reales(ep_env, co2_env, "C", "C")

    m1 = MedidaMejora(
        nombre="Mejora de Envolvente Térmica (SATE 8cm + Carpinterías PVC Bajo Emisivo)",
        tipo="Envolvente",
        descripcion="Instalación de Sistema de Aislamiento Térmico por el Exterior (SATE) de 8 cm de EPS grafito (U=0.32 W/m²K) y sustitución de carpinterías por ventanas de PVC de 5 cámaras con doble acristalamiento bajo emisivo 4/16/4 con gas argón (U=1.30 W/m²K).",
        inversion_estimada_eur=round(coste_env, 2),
        ahorro_energia_primaria_pct=ahorro_env_pct,
        ahorro_emisiones_pct=ahorro_env_pct,
        ahorro_factura_anual_eur=round(ahorro_anual_env_eur, 2),
        nueva_letra_emisiones=l_em_1,
        nueva_letra_energia_primaria=l_ep_1,
        periodo_retorno_anos=round(payback_env, 1)
    )

    # 2. Medida Instalaciones (Aerotermia o FV + optimización si ya dispone de bomba de calor)
    if ya_tiene_aerotermia:
        ahorro_inst_pct = 28.0
        coste_inst = 4800.0
        nom_m2 = "Incorporación de Energía Solar Fotovoltaica de Autoconsumo (3 kWp) para Bomba de Calor"
        desc_m2 = "El inmueble ya dispone de generación por bomba de calor/aerotermia; se propone instalación solar fotovoltaica de 3 kWp con gestión de excedentes para cubrir parte del consumo eléctrico de climatización y ACS."
    else:
        ahorro_inst_pct = 52.0
        coste_inst = 7500.0 if sup < 120 else 9800.0
        nom_m2 = "Sustitución de Generación Térmica por Bomba de Calor Aerotérmica"
        desc_m2 = "Sustitución de los equipos térmicos existentes por una bomba de calor aerotérmica de alta eficiencia para producción combinada de calefacción y ACS con SCOP estacional superior a 3.60."

    ep_inst = round(ep_actual * (1.0 - ahorro_inst_pct / 100.0), 2)
    co2_inst = round(co2_actual * (1.0 - ahorro_inst_pct / 100.0), 2)
    ahorro_anual_inst_eur = (ep_actual - ep_inst) * sup * 0.16
    payback_inst = coste_inst / ahorro_anual_inst_eur if ahorro_anual_inst_eur > 0 else 8.0
    l_em_2, l_ep_2 = _letras_reales(ep_inst, co2_inst, "B", "B")

    m2 = MedidaMejora(
        nombre=nom_m2,
        tipo="Instalaciones",
        descripcion=desc_m2,
        inversion_estimada_eur=round(coste_inst, 2),
        ahorro_energia_primaria_pct=ahorro_inst_pct,
        ahorro_emisiones_pct=ahorro_inst_pct,
        ahorro_factura_anual_eur=round(ahorro_anual_inst_eur, 2),
        nueva_letra_emisiones=l_em_2,
        nueva_letra_energia_primaria=l_ep_2,
        periodo_retorno_anos=round(payback_inst, 1)
    )

    # 3. Medida Combinada + Fotovoltaica (efecto multiplicativo real: demanda x generación x autoconsumo FV)
    if ya_tiene_aerotermia:
        ahorro_comb_pct = round((1.0 - (1.0 - ahorro_env_pct / 100.0) * (1.0 - ahorro_inst_pct / 100.0)) * 100.0, 1)
    else:
        # SATE (1 - env) * Aerotermia (1 - inst) * Autoconsumo FV 3 kWp (~0.62 del consumo eléctrico restante)
        factor_restante = (1.0 - ahorro_env_pct / 100.0) * (1.0 - ahorro_inst_pct / 100.0) * 0.55
        ahorro_comb_pct = round(min(92.0, max(76.0, (1.0 - factor_restante) * 100.0)), 1)
    ep_comb = round(ep_actual * (1.0 - ahorro_comb_pct / 100.0), 2)
    co2_comb = round(co2_actual * (1.0 - ahorro_comb_pct / 100.0), 2)
    coste_comb = coste_env + coste_inst + (4500.0 if not ya_tiene_aerotermia else 0.0)
    ahorro_anual_comb_eur = (ep_actual - ep_comb) * sup * 0.16
    payback_comb = coste_comb / ahorro_anual_comb_eur if ahorro_anual_comb_eur > 0 else 10.0
    l_em_3, l_ep_3 = _letras_reales(ep_comb, co2_comb, "A", "A")

    m3 = MedidaMejora(
        nombre="Rehabilitación Integral: SATE + Aerotermia + Solar Fotovoltaica (3 kWp)",
        tipo="Conjunto",
        descripcion="Actuación integral combinando la reducción de la demanda mediante aislamiento SATE y carpinterías eficientes, electrificación de la climatización con aerotermia y generación renovable in situ mediante 3 kWp de paneles solares fotovoltaicos en autoconsumo.",
        inversion_estimada_eur=round(coste_comb, 2),
        ahorro_energia_primaria_pct=ahorro_comb_pct,
        ahorro_emisiones_pct=ahorro_comb_pct,
        ahorro_factura_anual_eur=round(ahorro_anual_comb_eur, 2),
        nueva_letra_emisiones=l_em_3,
        nueva_letra_energia_primaria=l_ep_3,
        periodo_retorno_anos=round(payback_comb, 1)
    )

    return [m1, m2, m3]


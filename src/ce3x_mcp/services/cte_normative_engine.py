"""
Motor Normativo Oficial del Código Técnico de la Edificación (CTE) para CE3X-MCP-Server.

Implementa de forma nativa e independiente (sin depender de hojas Excel externas ni sufrir sus
limitaciones de número de viviendas o categorías) las exigencias reglamentarias vigentes:
1. CTE DB-HE 4 (RD 732/2019 y RD 450/2022, Anexo F): Demanda diaria de ACS a 60 °C (l/día),
   ocupación normativa por dormitorios (Tabla b), mezcla ilimitada de categorías de viviendas,
   factor de centralización f_c en edificios multifamiliares y usos terciarios (Tabla a).
2. CTE DB-HS 3 (2017 / RD 732/2019, Tabla 2.1): Caudales mínimos de ventilación en viviendas
   (l/s y m³/h) y tasa oficial de renovaciones/hora (`ren/h`) para CE3X, sin límite de viviendas.
3. CTE DA DB-HE / 3 (Atlas oficial de Puentes Térmicos): Transmitancias térmicas lineales ψ
   (W/m·K) por tipología constructiva (sin aislamiento, aislamiento interior, en cámara o SATE
   exterior) para los 9 encuentros reglamentarios, con exportación directa a OBJ 4[2] de CE3X.

PRINCIPIO DE PRIMACÍA NORMATIVA:
- Prevalece siempre el cálculo oficial del CTE sobre cualquier hoja de cálculo no oficial.
- Cuando se facilita un valor procedente de Excel auxiliar, se contrasta frente al CTE y se
  reporta la conformidad o desviación, aplicando el criterio reglamentario CTE.
"""

from __future__ import annotations

from typing import Any

# ==============================================================================
# 1. CTE DB-HE 4 (ANEXO F) — DEMANDA DIARIA DE ACS A 60 °C
# ==============================================================================
# Tabla b (Anexo F, CTE DB-HE 4): Ocupación de cálculo según número de dormitorios
_OCUPACION_POR_DORMITORIOS_HE4: dict[int, float] = {
    0: 1.5,  # Estudio / loft (asimilable a 1 dormitorio)
    1: 1.5,
    2: 3.0,
    3: 4.0,
    4: 5.0,
    5: 6.0,
    6: 6.5,
    7: 7.0,
}

# Tabla a (Anexo F, CTE DB-HE 4): Demanda de referencia a 60 °C [litros/(día·unidad)]
_DEMANDA_REF_TERCIARIO_HE4: dict[str, tuple[float, str]] = {
    "vivienda": (28.0, "persona"),
    "vivienda_unifamiliar": (28.0, "persona"),
    "vivienda_multifamiliar": (28.0, "persona"),
    "hospital_clinica": (55.0, "cama"),
    "hotel_5_estrellas": (69.0, "cama"),
    "hotel_4_estrellas": (55.0, "cama"),
    "hotel_3_estrellas": (41.0, "cama"),
    "hotel_2_estrellas": (34.0, "cama"),
    "hotel_1_estrella": (28.0, "cama"),
    "hostal_pension": (28.0, "cama"),
    "camping": (41.0, "emplazamiento"),
    "residencia": (41.0, "cama"),
    "centro_penitenciario": (28.0, "persona"),
    "vestuario_ducha": (21.0, "servicio"),
    "escuela_sin_ducha": (3.0, "alumno"),
    "escuela_con_ducha": (21.0, "alumno"),
    "cuartel": (28.0, "persona"),
    "fabrica_taller": (21.0, "persona"),
    "oficina": (2.0, "persona"),
    "gimnasio": (21.0, "usuario"),
    "restaurante": (8.0, "comida"),
    "cafeteria": (1.0, "almuerzo"),
    "comercio": (1.0, "persona"),
}

# Temperaturas medias anuales del agua fría de red por provincia (UNE 94002 / CTE DB-HE 4)
_TEMP_RED_PROVINCIA_C: dict[str, float] = {
    "A CORUÑA": 12.8, "LUGO": 11.4, "OURENSE": 12.2, "PONTEVEDRA": 13.0,
    "ASTURIAS": 12.3, "CANTABRIA": 12.8, "VIZCAYA": 12.6, "GUIPÚZCOA": 12.4, "ÁLAVA": 11.2,
    "NAVARRA": 11.6, "LA RIOJA": 12.0, "LEÓN": 10.6, "BURGOS": 10.2, "SORIA": 10.3,
    "PALENCIA": 10.8, "ZAMORA": 11.5, "VALLADOLID": 11.3, "SALAMANCA": 11.2, "ÁVILA": 10.1,
    "SEGOVIA": 10.8, "MADRID": 12.1, "GUADALAJARA": 11.8, "TOLEDO": 13.0, "CUENCA": 11.3,
    "CIUDAD REAL": 12.8, "ALBACETE": 12.4, "TERUEL": 10.9, "HUESCA": 11.8, "ZARAGOZA": 12.9,
    "LLEIDA": 12.6, "GIRONA": 13.4, "BARCELONA": 14.3, "TARRAGONA": 14.4,
    "CASTELLÓN": 14.8, "VALENCIA": 15.2, "ALICANTE": 15.7, "MURCIA": 15.5,
    "CÁCERES": 13.8, "BADAJOZ": 14.4, "HUELVA": 15.8, "SEVILLA": 16.0, "CÓRDOBA": 15.3,
    "JAÉN": 14.6, "GRANADA": 13.3, "ALMERÍA": 16.3, "MÁLAGA": 16.0, "CÁDIZ": 16.1,
    "ILLES BALEARS": 15.4, "LAS PALMAS": 18.0, "SANTA CRUZ DE TENERIFE": 18.0,
    "CEUTA": 16.0, "MELILLA": 16.2,
}


def factor_centralizacion_he4(numero_viviendas: int) -> float:
    """Factor de centralización f_c oficial del CTE DB-HE 4 Anexo F para instalaciones centralizadas."""
    n = max(1, int(numero_viviendas))
    if n <= 3:
        return 1.00
    if n <= 10:
        return 0.95
    if n <= 20:
        return 0.90
    if n <= 50:
        return 0.85
    if n <= 75:
        return 0.80
    if n <= 100:
        return 0.75
    return 0.70


def _temp_agua_red_provincia(provincia: str) -> float:
    p = (provincia or "A Coruña").strip().upper()
    if p in _TEMP_RED_PROVINCIA_C:
        return _TEMP_RED_PROVINCIA_C[p]
    for k, v in _TEMP_RED_PROVINCIA_C.items():
        if k in p or p in k:
            return v
    return 12.8


def calcular_acs_cte_db_he4(
    numero_dormitorios: int = 2,
    numero_viviendas: int = 1,
    viviendas_por_dormitorios: dict[str | int, int] | None = None,
    es_instalacion_centralizada: bool = False,
    numero_personas: float | None = None,
    provincia: str = "A Coruña",
    uso_terciario: str | None = None,
    unidades_terciario: float | None = None,
    valor_excel_referencia_l_dia: float | None = None,
) -> dict[str, Any]:
    """
    Calcula la demanda oficial de ACS a 60 °C (l/día) y energía anual (kWh/año) conforme al
    CTE DB-HE 4 (RD 732/2019 y RD 450/2022, Anexo F), sin límite de viviendas ni categorías.
    """
    desglose_viviendas: list[dict[str, Any]] = []
    f_c = 1.0
    total_viviendas = 0

    if uso_terciario and uso_terciario.strip().lower() not in ("", "vivienda", "viviendabloque", "viviendaunifamiliar"):
        clave = uso_terciario.strip().lower().replace(" ", "_")
        ratio_l, unidad_lbl = _DEMANDA_REF_TERCIARIO_HE4.get(clave, (21.0, "unidad"))
        uds = max(1.0, float(unidades_terciario or numero_personas or 1.0))
        demanda_bruta = uds * ratio_l
        personas_eq = uds
        tipo_aplicado = f"Terciario ({clave}: {ratio_l} l/día·{unidad_lbl})"
    elif numero_personas is not None and float(numero_personas) > 0:
        personas_eq = float(numero_personas)
        demanda_bruta = personas_eq * 28.0
        total_viviendas = max(1, int(numero_viviendas))
        f_c = factor_centralizacion_he4(total_viviendas) if (es_instalacion_centralizada and total_viviendas > 1) else 1.0
        tipo_aplicado = "Residencial (ocupación directa)"
    elif viviendas_por_dormitorios:
        personas_eq = 0.0
        for d_key, cant in viviendas_por_dormitorios.items():
            c_int = max(0, int(cant))
            if c_int == 0:
                continue
            d_int = max(0, int(d_key))
            ocup_u = _OCUPACION_POR_DORMITORIOS_HE4.get(min(d_int, 7), 7.0)
            pers_cat = ocup_u * c_int
            personas_eq += pers_cat
            total_viviendas += c_int
            desglose_viviendas.append({
                "dormitorios": d_int,
                "num_viviendas": c_int,
                "ocupacion_por_vivienda": ocup_u,
                "personas_subtotal": round(pers_cat, 2),
                "demanda_bruta_l_dia": round(pers_cat * 28.0, 1),
            })
        demanda_bruta = personas_eq * 28.0
        f_c = factor_centralizacion_he4(total_viviendas) if (es_instalacion_centralizada and total_viviendas > 1) else 1.0
        tipo_aplicado = f"Residencial mixto ({total_viviendas} viviendas, {len(desglose_viviendas)} categorías)"
    else:
        d_int = max(0, int(numero_dormitorios))
        total_viviendas = max(1, int(numero_viviendas))
        ocup_u = _OCUPACION_POR_DORMITORIOS_HE4.get(min(d_int, 7), 7.0)
        personas_eq = ocup_u * total_viviendas
        demanda_bruta = personas_eq * 28.0
        f_c = factor_centralizacion_he4(total_viviendas) if (es_instalacion_centralizada and total_viviendas > 1) else 1.0
        desglose_viviendas.append({
            "dormitorios": d_int,
            "num_viviendas": total_viviendas,
            "ocupacion_por_vivienda": ocup_u,
            "personas_subtotal": round(personas_eq, 2),
            "demanda_bruta_l_dia": round(demanda_bruta, 1),
        })
        tipo_aplicado = f"Residencial ({total_viviendas} viv. de {d_int} dorm.)"

    litros_dia_60c = round(demanda_bruta * f_c, 1)
    temp_red_c = _temp_agua_red_provincia(provincia)
    delta_t = 60.0 - temp_red_c
    # 1.163 Wh/(l·K) = 0.001163 kWh/(l·K)
    demanda_diaria_kwh = litros_dia_60c * 0.001163 * delta_t
    demanda_anual_kwh = round(demanda_diaria_kwh * 365.0, 1)

    if litros_dia_60c < 100.0:
        contrib_min_pct = 0
        nota_ambito = "Inferior a 100 l/día: exento de contribución renovable mínima obligatoria (CTE DB-HE 4.1.1), aunque el valor de demanda sí aplica a CE3X."
    elif litros_dia_60c < 5000.0:
        contrib_min_pct = 60
        nota_ambito = "Contribución renovable mínima reglamentaria: 60 % (CTE DB-HE 4.3.1, demanda entre 100 y 5.000 l/día)."
    else:
        contrib_min_pct = 70
        nota_ambito = "Contribución renovable mínima reglamentaria: 70 % (CTE DB-HE 4.3.1, demanda >= 5.000 l/día)."

    contraste_excel = None
    if valor_excel_referencia_l_dia is not None:
        diff = round(float(valor_excel_referencia_l_dia) - litros_dia_60c, 2)
        conforme = abs(diff) <= max(1.0, litros_dia_60c * 0.02)
        contraste_excel = {
            "valor_excel_l_dia": round(float(valor_excel_referencia_l_dia), 1),
            "valor_cte_oficial_l_dia": litros_dia_60c,
            "diferencia_l_dia": diff,
            "conforme_cte": conforme,
            "criterio_aplicado": "CTE DB-HE 4 oficial (primacía normativa)",
        }

    return {
        "valido": True,
        "normativa": "CTE DB-HE 4 (RD 732/2019 / RD 450/2022, Anexo F)",
        "tipo_calculo": tipo_aplicado,
        "numero_viviendas_total": total_viviendas,
        "ocupantes_calculo": round(personas_eq, 2),
        "factor_centralizacion_fc": f_c,
        "provincia": provincia,
        "temperatura_agua_red_media_c": temp_red_c,
        "salto_termico_delta_t_c": round(delta_t, 1),
        "demanda_diaria_litros_60c": litros_dia_60c,
        "demanda_diaria_kwh": round(demanda_diaria_kwh, 2),
        "demanda_anual_kwh_ano": demanda_anual_kwh,
        "contribucion_renovable_minima_cte_pct": contrib_min_pct,
        "contribucion_solar_minima_recomendada_pct": contrib_min_pct if contrib_min_pct > 0 else 60,
        "nota_normativa": nota_ambito,
        "desglose_viviendas": desglose_viviendas,
        "valor_para_panel_ce3x": litros_dia_60c,
        "contraste_excel": contraste_excel,
    }


# ==============================================================================
# 2. CTE DB-HS 3 (TABLA 2.1) — CAUDALES DE VENTILACIÓN Y RENOVACIONES/HORA
# ==============================================================================
def _caudal_minimo_vivienda_hs3_ls(
    dormitorios: int,
    num_locales_humedos: int | None = None,
) -> dict[str, float]:
    """
    Aplica literalmente la Tabla 2.1 del CTE DB-HS 3 (Sección HS 3, Calidad del aire interior):
    - 0 dormitorios (estudio): secos = 6 l/s, mínimo total húmedos = 12 l/s (6 l/s por local).
    - 1 dormitorio: dorm. ppal 8 + estar 6 = 14 l/s; húmedos = max(12, 6 * n_hum).
    - 2 dormitorios: dorm. ppal 8 + 1×4 + estar 8 = 20 l/s; húmedos = max(24, 7 * n_hum).
    - >= 3 dormitorios: dorm. ppal 8 + (d-1)×4 + estar 10; húmedos = max(33, 8 * n_hum).
    """
    d = max(0, int(dormitorios))
    if d == 0:
        q_secos = 6.0
        q_min_local_hum = 6.0
        q_min_total_hum = 12.0
        n_hum_def = 2
    elif d == 1:
        q_secos = 8.0 + 6.0
        q_min_local_hum = 6.0
        q_min_total_hum = 12.0
        n_hum_def = 2
    elif d == 2:
        q_secos = 8.0 + 4.0 + 8.0
        q_min_local_hum = 7.0
        q_min_total_hum = 24.0
        n_hum_def = 2
    else:
        q_secos = 8.0 + 4.0 * (d - 1) + 10.0
        q_min_local_hum = 8.0
        q_min_total_hum = 33.0
        n_hum_def = 3

    n_hum = max(1, int(num_locales_humedos)) if num_locales_humedos is not None else n_hum_def
    q_humedos = max(q_min_total_hum, q_min_local_hum * n_hum)
    q_diseno = max(q_secos, q_humedos)
    return {
        "q_secos_ls": q_secos,
        "q_humedos_ls": q_humedos,
        "q_diseno_ls": q_diseno,
        "locales_humedos_considerados": float(n_hum),
    }


def calcular_ventilacion_cte_db_hs3(
    superficie_util_m2: float,
    altura_libre_m: float = 2.55,
    numero_dormitorios: int = 2,
    viviendas_por_dormitorios: dict[str | int, int] | None = None,
    num_locales_humedos_por_vivienda: int | None = None,
    valor_excel_referencia_ren_h: float | None = None,
) -> dict[str, Any]:
    """
    Calcula el caudal mínimo reglamentario de ventilación (l/s y m³/h) y la tasa de renovación
    horaria (`ren/h`) conforme a la Tabla 2.1 del CTE DB-HS 3, sin límite de viviendas ni categorías.
    """
    sup = max(1.0, float(superficie_util_m2))
    alt = max(1.5, float(altura_libre_m))
    volumen_m3 = sup * alt

    desglose: list[dict[str, Any]] = []
    q_total_ls = 0.0
    total_viviendas = 0

    if viviendas_por_dormitorios:
        for d_key, cant in viviendas_por_dormitorios.items():
            c_int = max(0, int(cant))
            if c_int == 0:
                continue
            d_int = max(0, int(d_key))
            c_viv = _caudal_minimo_vivienda_hs3_ls(d_int, num_locales_humedos_por_vivienda)
            q_sub = c_viv["q_diseno_ls"] * c_int
            q_total_ls += q_sub
            total_viviendas += c_int
            desglose.append({
                "dormitorios": d_int,
                "num_viviendas": c_int,
                "caudal_por_vivienda_ls": c_viv["q_diseno_ls"],
                "caudal_subtotal_ls": round(q_sub, 2),
            })
    else:
        d_int = max(0, int(numero_dormitorios))
        c_viv = _caudal_minimo_vivienda_hs3_ls(d_int, num_locales_humedos_por_vivienda)
        q_total_ls = c_viv["q_diseno_ls"]
        total_viviendas = 1
        desglose.append({
            "dormitorios": d_int,
            "num_viviendas": 1,
            "caudal_secos_ls": c_viv["q_secos_ls"],
            "caudal_humedos_ls": c_viv["q_humedos_ls"],
            "caudal_por_vivienda_ls": c_viv["q_diseno_ls"],
        })

    q_total_m3h = q_total_ls * 3.6
    ren_h_exacto = q_total_m3h / volumen_m3
    ren_h_ce3x = round(ren_h_exacto, 2)

    contraste_excel = None
    if valor_excel_referencia_ren_h is not None:
        diff = round(float(valor_excel_referencia_ren_h) - ren_h_ce3x, 3)
        conforme = abs(diff) <= 0.03
        contraste_excel = {
            "valor_excel_ren_h": round(float(valor_excel_referencia_ren_h), 2),
            "valor_cte_oficial_ren_h": ren_h_ce3x,
            "diferencia_ren_h": diff,
            "conforme_cte": conforme,
            "criterio_aplicado": "CTE DB-HS 3 Tabla 2.1 oficial (primacía normativa)",
        }

    return {
        "valido": True,
        "normativa": "CTE DB-HS 3 (Tabla 2.1 — Calidad del aire interior)",
        "superficie_util_m2": round(sup, 2),
        "altura_libre_m": round(alt, 2),
        "volumen_habitable_m3": round(volumen_m3, 3),
        "numero_viviendas_total": total_viviendas,
        "caudal_minimo_ls": round(q_total_ls, 2),
        "caudal_minimo_m3_h": round(q_total_m3h, 2),
        "ventilacion_exacta_ren_h": round(ren_h_exacto, 4),
        "ventilacion_ce3x_ren_h": ren_h_ce3x,
        "desglose_viviendas": desglose,
        "contraste_excel": contraste_excel,
    }


# ==============================================================================
# 3. CTE DA DB-HE / 3 — ATLAS OFICIAL DE PUENTES TÉRMICOS (Ψ en W/m·K)
# ==============================================================================
# Valores reglamentarios de referencia del Documento de Apoyo DA DB-HE / 3 (CTE)
# según la posición del aislamiento térmico en fachada:
#   - sin_aislamiento      : Fábrica tradicional anterior a NBE-CT-79 (<1980)
#   - aislamiento_camara   : Hoja doble con aislamiento en cámara interrumpido en forjados/pilares (1980-2006)
#   - aislamiento_interior : Trasdosado interior continuo en muros (interrumpido en forjados)
#   - aislamiento_exterior : SATE / fachada ventilada continua exterior (CTE 2013/2019)
_ATLAS_PSI_DA_DB_HE3: dict[str, dict[str, float]] = {
    "frente_forjado": {
        "sin_aislamiento": 0.45,
        "aislamiento_camara": 0.56,
        "aislamiento_interior": 0.48,
        "aislamiento_exterior": 0.08,
    },
    "cubierta_plana": {
        "sin_aislamiento": 0.52,
        "aislamiento_camara": 0.46,
        "aislamiento_interior": 0.44,
        "aislamiento_exterior": 0.10,
    },
    "suelo_aire": {
        "sin_aislamiento": 0.46,
        "aislamiento_camara": 0.44,
        "aislamiento_interior": 0.42,
        "aislamiento_exterior": 0.09,
    },
    "suelo_terreno": {
        "sin_aislamiento": 0.35,
        "aislamiento_camara": 0.40,
        "aislamiento_interior": 0.36,
        "aislamiento_exterior": 0.14,
    },
    "pilar_fachada": {
        "sin_aislamiento": 0.55,
        "aislamiento_camara": 0.62,
        "aislamiento_interior": 0.32,
        "aislamiento_exterior": 0.06,
    },
    "esquina_saliente": {
        "sin_aislamiento": 0.12,
        "aislamiento_camara": 0.08,
        "aislamiento_interior": 0.07,
        "aislamiento_exterior": 0.04,
    },
    "esquina_entrante": {
        "sin_aislamiento": -0.15,
        "aislamiento_camara": -0.09,
        "aislamiento_interior": -0.08,
        "aislamiento_exterior": -0.04,
    },
    "contorno_hueco_jamba": {
        "sin_aislamiento": 0.24,
        "aislamiento_camara": 0.19,
        "aislamiento_interior": 0.14,
        "aislamiento_exterior": 0.06,
    },
    "contorno_hueco_dintel": {
        "sin_aislamiento": 0.28,
        "aislamiento_camara": 0.22,
        "aislamiento_interior": 0.16,
        "aislamiento_exterior": 0.07,
    },
    "contorno_hueco_alfeizar": {
        "sin_aislamiento": 0.26,
        "aislamiento_camara": 0.20,
        "aislamiento_interior": 0.15,
        "aislamiento_exterior": 0.06,
    },
    "caja_persiana": {
        "sin_aislamiento": 0.52,
        "aislamiento_camara": 0.40,
        "aislamiento_interior": 0.34,
        "aislamiento_exterior": 0.14,
    },
}

_TIPO_PT_A_NOMBRE_CE3X: dict[str, str] = {
    "frente_forjado": "Encuentro de fachada con forjado",
    "cubierta_plana": "Encuentro de fachada con cubierta",
    "suelo_aire": "Encuentro de fachada con suelo en contacto con el aire",
    "suelo_terreno": "Encuentro de fachada con solera",
    "pilar_fachada": "Pilar integrado en fachada",
    "esquina_saliente": "Esquina hacia el exterior",
    "esquina_entrante": "Esquina hacia el interior",
    "contorno_hueco_jamba": "Contorno de hueco",
    "contorno_hueco_dintel": "Contorno de hueco",
    "contorno_hueco_alfeizar": "Contorno de hueco",
    "caja_persiana": "Caja de persiana",
}


def inferir_posicion_aislamiento_por_ano(ano_construccion: int) -> str:
    """Infiere la solución constructiva típica de aislamiento por año si no se especifica."""
    if ano_construccion < 1980:
        return "sin_aislamiento"
    if ano_construccion < 2013:
        return "aislamiento_camara"
    return "aislamiento_exterior"


def _normalizar_posicion_aislamiento(pos: str | None, ano_construccion: int) -> str:
    if not pos:
        return inferir_posicion_aislamiento_por_ano(ano_construccion)
    low = pos.strip().lower()
    if "sate" in low or "exterior" in low or "ventilada" in low:
        return "aislamiento_exterior"
    if "interior" in low or "trasdos" in low:
        return "aislamiento_interior"
    if "camara" in low or "cámara" in low or "interrump" in low:
        return "aislamiento_camara"
    if "sin" in low:
        return "sin_aislamiento"
    return inferir_posicion_aislamiento_por_ano(ano_construccion)


def calcular_puentes_termicos_da_db_he3(
    ano_construccion: int = 2004,
    posicion_aislamiento: str | None = None,
    encuentros: list[dict[str, Any]] | None = None,
    perimetro_forjado_m: float = 0.0,
    perimetro_cubierta_m: float = 0.0,
    perimetro_suelo_aire_m: float = 0.0,
    perimetro_suelo_terreno_m: float = 0.0,
    longitud_pilares_m: float = 0.0,
    longitud_esquinas_salientes_m: float = 0.0,
    longitud_esquinas_entrantes_m: float = 0.0,
    longitud_jambas_m: float = 0.0,
    longitud_dinteles_m: float = 0.0,
    longitud_alfeizares_m: float = 0.0,
    longitud_cajas_persiana_m: float = 0.0,
    cerramiento_defecto: str = "Fachada Principal",
) -> dict[str, Any]:
    """
    Calcula la matriz detallada de Puentes Térmicos conforme al Atlas oficial CTE DA DB-HE / 3
    (pilares, frentes de forjado, cubiertas, suelos, esquinas, jambas, dinteles, alféizares y
    capialzados), devolviendo tanto el balance térmico (W/K) como `puentes_termicos_ce3x`
    listos para inyectar en el Objeto 4[2] de CE3X v3.2.
    """
    pos_norm = _normalizar_posicion_aislamiento(posicion_aislamiento, ano_construccion)

    items: list[dict[str, Any]] = []
    if encuentros:
        for e in encuentros:
            tipo = str(e.get("tipo", "frente_forjado")).strip().lower()
            long_m = float(e.get("longitud_m", 0.0))
            if long_m <= 0:
                continue
            pos_e = _normalizar_posicion_aislamiento(e.get("posicion_aislamiento"), ano_construccion)
            psi_atlas = _ATLAS_PSI_DA_DB_HE3.get(tipo, _ATLAS_PSI_DA_DB_HE3["frente_forjado"])[pos_e]
            psi_val = float(e["psi_w_mk"]) if e.get("psi_w_mk") is not None else psi_atlas
            items.append({
                "tipo_atlas": tipo,
                "tipo_ce3x": _TIPO_PT_A_NOMBRE_CE3X.get(tipo, "Encuentro de fachada con forjado"),
                "nombre": str(e.get("nombre") or f"PT {tipo.replace('_', ' ').title()}"),
                "cerramiento_asociado": str(e.get("cerramiento_asociado") or cerramiento_defecto),
                "posicion_aislamiento": pos_e,
                "longitud_m": round(long_m, 2),
                "psi_w_mk": round(psi_val, 3),
                "perdida_w_k": round(psi_val * long_m, 2),
            })
    else:
        pares_auto = [
            ("frente_forjado", perimetro_forjado_m),
            ("cubierta_plana", perimetro_cubierta_m),
            ("suelo_aire", perimetro_suelo_aire_m),
            ("suelo_terreno", perimetro_suelo_terreno_m),
            ("pilar_fachada", longitud_pilares_m),
            ("esquina_saliente", longitud_esquinas_salientes_m),
            ("esquina_entrante", longitud_esquinas_entrantes_m),
            ("contorno_hueco_jamba", longitud_jambas_m),
            ("contorno_hueco_dintel", longitud_dinteles_m),
            ("contorno_hueco_alfeizar", longitud_alfeizares_m),
            ("caja_persiana", longitud_cajas_persiana_m),
        ]
        for tipo, long_m in pares_auto:
            if float(long_m) <= 0:
                continue
            psi_val = _ATLAS_PSI_DA_DB_HE3[tipo][pos_norm]
            items.append({
                "tipo_atlas": tipo,
                "tipo_ce3x": _TIPO_PT_A_NOMBRE_CE3X[tipo],
                "nombre": f"PT {_TIPO_PT_A_NOMBRE_CE3X[tipo]} ({tipo.split('_')[-1]})",
                "cerramiento_asociado": cerramiento_defecto,
                "posicion_aislamiento": pos_norm,
                "longitud_m": round(float(long_m), 2),
                "psi_w_mk": round(psi_val, 3),
                "perdida_w_k": round(psi_val * float(long_m), 2),
            })

    perdida_total_w_k = round(sum(it["perdida_w_k"] for it in items), 2)
    puentes_termicos_ce3x = [
        {
            "nombre": it["nombre"],
            "tipo": it["tipo_ce3x"],
            "psi_w_mk": it["psi_w_mk"],
            "longitud_m": it["longitud_m"],
            "cerramiento_asociado": it["cerramiento_asociado"],
        }
        for it in items
    ]

    return {
        "valido": True,
        "normativa": "CTE DA DB-HE / 3 (Atlas oficial de Puentes Térmicos)",
        "ano_construccion": ano_construccion,
        "posicion_aislamiento_aplicada": pos_norm,
        "num_encuentros": len(items),
        "perdida_total_puentes_termicos_w_k": perdida_total_w_k,
        "desglose_encuentros": items,
        "puentes_termicos_ce3x": puentes_termicos_ce3x,
        "tabla_referencia_psi_w_mk": {k: v[pos_norm] for k, v in _ATLAS_PSI_DA_DB_HE3.items()},
    }

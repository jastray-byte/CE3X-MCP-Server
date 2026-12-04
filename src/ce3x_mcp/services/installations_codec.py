"""
Serializador y constructor exacto del Objeto 5 (Instalaciones Térmicas) para archivos
nativos .cex de CE3X v3.2 (Python 2.7 / wxPython / Cython, pickle protocolo 0, Latin-1).

Elimina por completo las calderas heredadas de plantilla (92 % + 8 %) e inyecta los
equipos reales del inmueble con la estructura exacta de las 14 sublistas de `OBJ 5`:
- OBJ 5[0]: Sólo ACS (`'ACS'`, 11 elementos) — termo eléctrico, calentador gas/GLP, aerotermia ACS, caldera ACS.
- OBJ 5[1]: Sólo Calefacción (`'calefaccion'`, 10 elementos) — radiadores eléctricos, caldera, biomasa, bomba de calor/aerotermia.
- OBJ 5[2]: Sólo Refrigeración (`'refrigeracion'`, 10 elementos) — máquina frigorífica / split / bomba de calor frío.
- OBJ 5[4]: Mixto Calefacción y ACS (`'mixto2'`, 10 elementos) — calderas mixtas (Estándar, Baja Temperatura, Condensación, Efecto Joule).
- OBJ 5[3], [5..13]: vacíos `[]` en uso residencial (o preservados en terciario si existieran).

Reglas de rigor CE3X v3.2:
- Todas las etiquetas de combustible y generador se normalizan contra las listas oficiales
  de `Calculos/listadosWeb.pyd` y los paneles `Instalaciones/panel*.pyd`.
- En CE3X los rendimientos se almacenan en porcentaje (`100.0` = 100 %, `95.0` = 95 %, `320.0` = SCOP 3,2).
- La cobertura por servicio (ACS, Calefacción, Refrigeración) se valida para que nunca supere el 100 %
  (evitando el bloqueo modal de CE3X al calificar).
- Para bombas de calor / aerotermia con servicio mixto Calefacción+ACS(+Refrigeración), el equipo se
  desdobla automáticamente en `OBJ 5[0]` (`ACS`) + `OBJ 5[1]` (`calefaccion`) (+ `OBJ 5[2]` si refrigera),
  tal como exige el diálogo oficial de CE3X v3.2.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ce3x_mcp.services.envelope_codec import AsciiStr


def _fmt_num(val: float, decimals: int = 2) -> str:
    if decimals <= 0:
        return str(round(float(val)))
    txt = f"{float(val):.{decimals}f}"
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
    return txt if txt else "0"


def normalizar_combustible_ce3x(vector: str) -> str:
    """Normaliza el vector energético a la grafía exacta oficial de CE3X v3.2 (`listadosWeb.pyd`)."""
    v = (vector or "Gas Natural").strip().lower()
    if any(k in v for k in ("electr", "joule", "aero", "bomba")):
        return "Electricidad"
    if any(k in v for k in ("gasoleo", "gasóleo", "gasoil", "diesel")):
        return "Gasóleo-C"
    if any(k in v for k in ("glp", "butano", "propano")):
        return "GLP"
    if any(k in v for k in ("pellet", "pelet", "densif")):
        return "Biomasa densificada (pelets)"
    if any(k in v for k in ("biomasa", "leña", "lena", "astilla")):
        return "Biomasa no densificada"
    if any(k in v for k in ("carbon", "carbón")):
        return "Carbón"
    return "Gas Natural"


def normalizar_generador_ce3x(tecnologia: str, servicio: str = "calefaccion") -> str:
    """Normaliza la tecnología de generación al string exacto de `wx.Choice` de CE3X v3.2."""
    t = (tecnologia or "").strip().lower()
    s = (servicio or "").strip().lower()
    if "ref" in s and "cal" not in s and "acs" not in s:
        return "Maquina frigorífica"
    if any(k in t for k in ("vrf", "vrv", "caudal ref")):
        return "Bomba de Calor - Caudal Ref. Variable"
    if any(k in t for k in ("aeroterm", "bomba", "bdc", "split", "inverter", "geoterm", "heat pump")):
        return "Bomba de Calor"
    if any(k in t for k in ("joule", "termo", "radiador elect", "acumulador elect", "emisor elect", "estufa elect", "calefactor", "electric")):
        return "Efecto Joule"
    if "condens" in t:
        return "Caldera Condensación"
    if any(k in t for k in ("baja temp", "baja_temp", "low temp")):
        return "Caldera Baja Temperatura"
    if any(k in t for k in ("frigor", "enfriadora", "chiller")):
        return "Maquina frigorífica"
    return "Caldera Estándar"


def normalizar_rendimiento_pct(valor: float | None, generador: str, servicio: str = "calefaccion") -> float:
    """
    Convierte un rendimiento expresado en tanto por uno / SCOP / COP (`<= 10.0`)
    o ya en porcentaje (`> 10.0`) al formato en porcentaje (%) de CE3X v3.2.
    """
    if valor is None:
        if generador == "Efecto Joule":
            return 100.0
        if "Bomba de Calor" in generador:
            return 280.0 if "acs" in servicio.lower() else 320.0
        if generador == "Maquina frigorífica":
            return 260.0
        if generador == "Caldera Condensación":
            return 95.0
        if generador == "Caldera Baja Temperatura":
            return 88.0
        return 80.0

    v = float(valor)
    if v <= 0:
        raise ValueError(f"El rendimiento debe ser mayor que cero (recibido: {valor}).")
    # Valores <= 10.0 se interpretan como ratio/SCOP/SEER (ej. 0.95 -> 95.0%, 3.5 -> 350.0%)
    if v <= 10.0:
        return round(v * 100.0, 1)
    return round(v, 1)


def _construir_bloque_acumulador(
    tiene_acumulador: bool,
    volumen_litros: float = 80.0,
    temp_alta_c: float = 60.0,
    temp_baja_c: float = 50.0,
) -> list[Any]:
    if not tiene_acumulador:
        return [False]
    vol = max(10.0, float(volumen_litros))
    # UA aproximada por defecto CE3X según volumen del depósito
    ua_est = round(max(1.5, 0.22 * (vol ** 0.66)), 1)
    return [
        True,
        _fmt_num(vol, 0),
        _fmt_num(temp_alta_c, 0),
        _fmt_num(temp_baja_c, 0),
        _fmt_num(ua_est, 1),
        "Por defecto",
        "4",
    ]


def construir_equipo_acs_ce3x(
    nombre: str,
    superficie_m2: float,
    cobertura_pct: float = 100.0,
    tecnologia: str = "Efecto Joule",
    vector_energetico: str | None = None,
    rendimiento_estacional: float | None = None,
    tiene_acumulador: bool | None = None,
    volumen_acumulador_l: float = 80.0,
    subgrupo: str = "Edificio Objeto",
) -> list[Any]:
    """Construye una entrada exacta de `OBJ 5[0]` (Sólo ACS, 11 elementos)."""
    gen = normalizar_generador_ce3x(tecnologia, "ACS")
    comb = normalizar_combustible_ce3x(vector_energetico or ("Electricidad" if gen in ("Efecto Joule", "Bomba de Calor") else "Gas Natural"))
    rend_pct = normalizar_rendimiento_pct(rendimiento_estacional, gen, "ACS")
    sup_cub = round(float(superficie_m2) * float(cobertura_pct) / 100.0, 2)
    acum_flag = tiene_acumulador if tiene_acumulador is not None else (gen == "Efecto Joule" or "Bomba de Calor" in gen)
    bloque_acum = _construir_bloque_acumulador(acum_flag, volumen_acumulador_l)

    return [
        str(nombre).strip(),
        AsciiStr("ACS"),
        [rend_pct, "", ""],
        gen,
        comb,
        [[_fmt_num(sup_cub), _fmt_num(cobertura_pct, 1)], ["", ""], ["", ""]],
        "Conocido (Ensayado/justificado)",
        [_fmt_num(rend_pct, 1)],
        bloque_acum,
        ["25", "", ""],
        subgrupo,
    ]


def construir_equipo_calefaccion_ce3x(
    nombre: str,
    superficie_m2: float,
    cobertura_pct: float = 100.0,
    tecnologia: str = "Caldera Condensación",
    vector_energetico: str | None = None,
    rendimiento_estacional: float | None = None,
    subgrupo: str = "Edificio Objeto",
) -> list[Any]:
    """Construye una entrada exacta de `OBJ 5[1]` (Sólo Calefacción, 10 elementos)."""
    gen = normalizar_generador_ce3x(tecnologia, "calefaccion")
    comb = normalizar_combustible_ce3x(vector_energetico or ("Electricidad" if gen in ("Efecto Joule", "Bomba de Calor", "Bomba de Calor - Caudal Ref. Variable") else "Gas Natural"))
    rend_pct = normalizar_rendimiento_pct(rendimiento_estacional, gen, "calefaccion")
    sup_cub = round(float(superficie_m2) * float(cobertura_pct) / 100.0, 2)

    return [
        str(nombre).strip(),
        AsciiStr("calefaccion"),
        ["", rend_pct, ""],
        gen,
        comb,
        [["", ""], [_fmt_num(sup_cub), _fmt_num(cobertura_pct, 1)], ["", ""]],
        "Conocido (Ensayado/justificado)",
        [_fmt_num(rend_pct, 1)],
        ["", "25", ""],
        subgrupo,
    ]


def construir_equipo_refrigeracion_ce3x(
    nombre: str,
    superficie_m2: float,
    cobertura_pct: float = 100.0,
    rendimiento_estacional: float | None = None,
    subgrupo: str = "Edificio Objeto",
) -> list[Any]:
    """Construye una entrada exacta de `OBJ 5[2]` (Sólo Refrigeración, 10 elementos)."""
    rend_pct = normalizar_rendimiento_pct(rendimiento_estacional, "Maquina frigorífica", "refrigeracion")
    sup_cub = round(float(superficie_m2) * float(cobertura_pct) / 100.0, 2)

    return [
        str(nombre).strip(),
        AsciiStr("refrigeracion"),
        ["", "", rend_pct],
        "Maquina frigorífica",
        "Electricidad",
        [["", ""], ["", ""], [_fmt_num(sup_cub), _fmt_num(cobertura_pct, 1)]],
        "Conocido (Ensayado/justificado)",
        [_fmt_num(rend_pct, 1)],
        ["", "", "25"],
        subgrupo,
    ]


def construir_equipo_mixto2_ce3x(
    nombre: str,
    superficie_m2: float,
    cobertura_cal_pct: float = 100.0,
    cobertura_acs_pct: float = 100.0,
    tecnologia: str = "Caldera Condensación",
    vector_energetico: str | None = None,
    rendimiento_estacional: float | None = None,
    potencia_nominal_kw: float = 24.0,
    estado_aislamiento: str = "Bien aislada y mantenida",
    tiene_acumulador: bool = False,
    volumen_acumulador_l: float = 100.0,
    modo_conocido: bool = True,
    subgrupo: str = "Edificio Objeto",
) -> list[Any]:
    """
    Construye una entrada exacta de `OBJ 5[4]` (Mixto Calefacción + ACS, 10 elementos)
    para calderas (Estándar, Baja Temperatura, Condensación) o Efecto Joule.
    """
    gen = normalizar_generador_ce3x(tecnologia, "mixto2")
    if "Bomba de Calor" in gen:
        raise ValueError("En CE3X v3.2, Bomba de Calor / Aerotermia debe declararse mediante equipos separados ACS + Calefacción.")
    comb = normalizar_combustible_ce3x(vector_energetico or ("Electricidad" if gen == "Efecto Joule" else "Gas Natural"))
    rend_pct = normalizar_rendimiento_pct(rendimiento_estacional, gen, "mixto2")
    sup_acs = round(float(superficie_m2) * float(cobertura_acs_pct) / 100.0, 2)
    sup_cal = round(float(superficie_m2) * float(cobertura_cal_pct) / 100.0, 2)
    bloque_acum = _construir_bloque_acumulador(tiene_acumulador, volumen_acumulador_l)

    if modo_conocido:
        modo_str = "Conocido (Ensayado/justificado)"
        detalle: list[Any] = [_fmt_num(rend_pct, 1)]
    else:
        modo_str = "Estimado según Instalación"
        detalle = [
            estado_aislamiento or "Bien aislada y mantenida",
            _fmt_num(rend_pct, 1),
            "0.2",
            _fmt_num(potencia_nominal_kw, 1),
            [False, False, True, False, False, True, False],
            [1.0, 0.0],
        ]

    return [
        str(nombre).strip(),
        AsciiStr("mixto2"),
        [rend_pct, rend_pct, ""],
        gen,
        comb,
        [[_fmt_num(sup_acs), _fmt_num(cobertura_acs_pct, 1)], [_fmt_num(sup_cal), _fmt_num(cobertura_cal_pct, 1)], ["", ""]],
        modo_str,
        detalle,
        bloque_acum,
        subgrupo,
    ]


def construir_obj5_instalaciones_ce3x(
    instalaciones: Sequence[dict[str, Any]],
    superficie_util_m2: float,
    subgrupo: str = "Edificio Objeto",
) -> tuple[list[list[Any]], dict[str, Any]]:
    """
    Construye el Objeto 5 completo (lista de 14 sublistas) de CE3X v3.2 a partir de
    una lista limpia de equipos reales del inmueble.

    Cada dict de `instalaciones` admite:
    - nombre (str): Nombre descriptivo del equipo.
    - tipo_servicio (str): 'ACS', 'Calefaccion', 'Refrigeracion', 'MixtoCalACS' ('mixto2'),
                           'MixtoCalRef', o 'MixtoCalRefACS' ('mixto3').
    - tecnologia (str): 'Caldera Condensación', 'Caldera Estándar', 'Caldera Baja Temperatura',
                        'Efecto Joule', 'Bomba de Calor' / 'Aerotermia', 'Maquina frigorífica'.
    - vector_energetico (str): 'Gas Natural', 'Electricidad', 'Gasóleo-C', 'GLP',
                               'Biomasa densificada (pelets)', 'Biomasa no densificada'.
    - rendimiento_estacional (float, opcional): Ratio/SCOP (ej. 0.95, 3.4) o % (ej. 95, 340).
    - rendimiento_acs (float, opcional): Rendimiento específico de ACS si difiere en aerotermia.
    - rendimiento_refrigeracion (float, opcional): SEER/EER si incluye refrigeración.
    - cobertura_pct (float, opcional): Porcentaje de demanda cubierta (por defecto 100.0).
    - potencia_nominal_kw (float, opcional): Potencia nominal en kW (por defecto 24.0).
    - tiene_acumulador (bool, opcional): Si dispone de depósito acumulador ACS.
    - volumen_acumulador_l (float, opcional): Volumen en litros del acumulador ACS.
    """
    if not instalaciones:
        raise ValueError("Debe especificar al menos una instalación térmica real.")
    if superficie_util_m2 <= 0:
        raise ValueError("La superficie útil habitable debe ser mayor que cero.")

    obj5: list[list[Any]] = [[] for _ in range(14)]
    tot_acs = 0.0
    tot_cal = 0.0
    tot_ref = 0.0
    avisos: list[str] = []

    for idx, inst in enumerate(instalaciones):
        nom = str(inst.get("nombre") or f"Equipo Térmico {idx+1}").strip()
        srv_raw = str(inst.get("tipo_servicio") or "MixtoCalACS").strip().lower().replace("ó", "o")
        tec = str(inst.get("tecnologia") or "Caldera Condensación").strip()
        vec = inst.get("vector_energetico")
        cob = float(inst.get("cobertura_pct", 100.0))
        if cob <= 0 or cob > 100.0:
            raise ValueError(f"La cobertura del equipo '{nom}' debe estar entre 0 y 100 % (recibido: {cob}).")

        rend_main = inst.get("rendimiento_estacional")
        rend_acs = inst.get("rendimiento_acs", rend_main)
        rend_ref = inst.get("rendimiento_refrigeracion", inst.get("seer"))
        pot_kw = float(inst.get("potencia_nominal_kw", 24.0))
        tiene_acum = inst.get("tiene_acumulador")
        vol_l = float(inst.get("volumen_acumulador_l", 80.0))

        gen_norm = normalizar_generador_ce3x(tec, srv_raw)
        es_bdc = "Bomba de Calor" in gen_norm

        quiere_acs = ("acs" in srv_raw) or ("mixto2" in srv_raw) or ("mixto3" in srv_raw)
        quiere_cal = ("cal" in srv_raw) or ("mixto" in srv_raw) or ("clima" in srv_raw)
        quiere_ref = ("ref" in srv_raw) or ("mixto3" in srv_raw) or ("clima" in srv_raw)

        if quiere_cal and quiere_acs and not quiere_ref and not es_bdc:
            # Caldera mixta Calefacción + ACS -> OBJ 5[4] (mixto2)
            eq = construir_equipo_mixto2_ce3x(
                nombre=nom,
                superficie_m2=superficie_util_m2,
                cobertura_cal_pct=cob,
                cobertura_acs_pct=cob,
                tecnologia=tec,
                vector_energetico=vec,
                rendimiento_estacional=rend_main,
                potencia_nominal_kw=pot_kw,
                tiene_acumulador=bool(tiene_acum) if tiene_acum is not None else False,
                volumen_acumulador_l=vol_l,
                modo_conocido=True,
                subgrupo=subgrupo,
            )
            obj5[4].append(eq)
            tot_acs += cob
            tot_cal += cob
        else:
            # Equipos de servicio único o Bomba de Calor / Aerotermia desdoblada por servicio
            if quiere_acs:
                nom_acs = f"{nom} (ACS)" if (quiere_cal or quiere_ref) else nom
                obj5[0].append(
                    construir_equipo_acs_ce3x(
                        nombre=nom_acs,
                        superficie_m2=superficie_util_m2,
                        cobertura_pct=cob,
                        tecnologia=tec,
                        vector_energetico=vec,
                        rendimiento_estacional=rend_acs,
                        tiene_acumulador=tiene_acum,
                        volumen_acumulador_l=vol_l,
                        subgrupo=subgrupo,
                    )
                )
                tot_acs += cob
            if quiere_cal:
                nom_cal = f"{nom} (Calefacción)" if (quiere_acs or quiere_ref) else nom
                obj5[1].append(
                    construir_equipo_calefaccion_ce3x(
                        nombre=nom_cal,
                        superficie_m2=superficie_util_m2,
                        cobertura_pct=cob,
                        tecnologia=tec,
                        vector_energetico=vec,
                        rendimiento_estacional=rend_main,
                        subgrupo=subgrupo,
                    )
                )
                tot_cal += cob
            if quiere_ref:
                nom_ref = f"{nom} (Refrigeración)" if (quiere_acs or quiere_cal) else nom
                obj5[2].append(
                    construir_equipo_refrigeracion_ce3x(
                        nombre=nom_ref,
                        superficie_m2=superficie_util_m2,
                        cobertura_pct=cob,
                        rendimiento_estacional=rend_ref,
                        subgrupo=subgrupo,
                    )
                )
                tot_ref += cob

    if tot_acs > 100.01:
        raise ValueError(f"La cobertura total de ACS ({tot_acs:.1f} %) supera el 100 %. CE3X bloqueará la calificación.")
    if tot_cal > 100.01:
        raise ValueError(f"La cobertura total de Calefacción ({tot_cal:.1f} %) supera el 100 %. CE3X bloqueará la calificación.")
    if tot_ref > 100.01:
        raise ValueError(f"La cobertura total de Refrigeración ({tot_ref:.1f} %) supera el 100 %. CE3X bloqueará la calificación.")

    if tot_acs < 100.0:
        avisos.append(f"Cobertura ACS = {tot_acs:.1f} % (< 100 %): CE3X completará el resto con equipo por defecto.")
    if 0 < tot_cal < 100.0:
        avisos.append(f"Cobertura Calefacción = {tot_cal:.1f} % (< 100 %): CE3X completará el resto con equipo por defecto.")

    resumen = {
        "num_equipos_acs": len(obj5[0]),
        "num_equipos_calefaccion": len(obj5[1]),
        "num_equipos_refrigeracion": len(obj5[2]),
        "num_equipos_mixto_cal_acs": len(obj5[4]),
        "cobertura_total_acs_pct": round(tot_acs, 1),
        "cobertura_total_calefaccion_pct": round(tot_cal, 1),
        "cobertura_total_refrigeracion_pct": round(tot_ref, 1),
        "calderas_plantilla_eliminadas": True,
        "avisos": avisos,
    }
    return obj5, resumen

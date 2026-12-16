"""Auditoría integral de coherencia física, normativa CTE y documental para archivos .cex de CE3X v3.2."""

from __future__ import annotations

import io
import os
import pickle  # nosec B403
from typing import Any

from ce3x_mcp.services.cte_normative_engine import (
    calcular_acs_cte_db_he4,
    calcular_ventilacion_cte_db_hs3,
)
from ce3x_mcp.services.envelope_codec import obtener_u_masa_defecto_ce3x
from ce3x_mcp.services.project_header_codec import crear_imagen_limpia_b64


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(str(val).strip().replace(",", "."))
    except Exception:
        return default


def auditar_coherencia_de_cex(
    ruta_cex: str,
    numero_dormitorios: int | None = None,
    num_locales_humedos: int | None = None,
    es_ultima_planta: bool | None = None,
    es_planta_baja_o_sobre_enh: bool | None = None,
) -> dict[str, Any]:
    """
    Ejecuta una auditoría integral de coherencia física, normativa (CTE DB-HS 3 / DB-HE 4 / CE3X)
    y documental sobre cualquier archivo nativo .cex de CE3X v3.2.
    """
    from ce3x_mcp.services.cex_codec import (
        _CE3XSafeUnpickler,
        leer_datos_proyecto_de_cex,
        leer_envolvente_de_cex,
        leer_instalaciones_de_cex,
        leer_patrones_sombra_de_cex,
        localizar_objetos_top_level_cex,
    )
    if not os.path.exists(ruta_cex):
        raise FileNotFoundError(f"Archivo .cex no encontrado: {ruta_cex}")

    with open(ruta_cex, "rb") as f:
        raw = f.read()

    chunks, _ = localizar_objetos_top_level_cex(raw)
    u_check = _CE3XSafeUnpickler(io.BytesIO(raw.replace(b"\r\n", b"\n")), encoding="latin1")
    num_cargados = 0
    while True:
        try:
            u_check.load()
            num_cargados += 1
        except EOFError:
            break

    datos = leer_datos_proyecto_de_cex(ruta_cex)
    env = leer_envolvente_de_cex(ruta_cex)
    inst = leer_instalaciones_de_cex(ruta_cex)
    sombras = leer_patrones_sombra_de_cex(ruta_cex)

    adm = datos["datos_administrativos"]
    gen = datos["datos_generales"]

    errores_criticos: list[str] = []
    advertencias: list[str] = []

    if num_cargados != len(chunks):
        errores_criticos.append(f"Integridad pickle incompleta: {num_cargados}/{len(chunks)} objetos cargados.")

    texto_adm = " ".join(str(v) for v in adm.values()).lower()
    for marcador in ("pamplona", "cener", "barañáin", "baranain", "ejemplo"):
        if marcador in texto_adm:
            errores_criticos.append(f"Posible dato residual de plantilla en OBJ 2 ('{marcador}').")

    cli = str(adm.get("nombre_cliente") or "").strip()
    if not cli or "pendiente" in cli.lower():
        advertencias.append("Datos del cliente/propiedad vacíos o marcados como pendientes en OBJ 2.")

    cp = str(adm.get("codigo_postal") or "").strip()
    if not (len(cp) == 5 and cp.isdigit()):
        advertencias.append(f"Código postal '{cp}' no tiene formato válido de 5 dígitos.")

    rcs = [str(r).strip() for r in (adm.get("referencias_catastrales") or []) if str(r).strip()]
    if not rcs:
        advertencias.append("No figura ninguna Referencia Catastral en OBJ 2.")
    else:
        for rc in rcs:
            if len(rc) not in (14, 20) or not rc.isalnum():
                advertencias.append(f"Referencia Catastral '{rc}' con longitud/formato atípico ({len(rc)} caracteres).")

    if str(adm.get("nif_tecnico") or "").strip() in ("", "00000000T", "00000000Z"):
        advertencias.append("NIF del técnico vacío o con valor genérico de plantilla.")

    sup_u = _to_float(gen.get("superficie_util_m2"), 0.0)
    alt_l = _to_float(gen.get("altura_libre_m"), 0.0)
    vent_cex = _to_float(gen.get("ventilacion_ren_h"), 0.0)
    acs_cex = _to_float(gen.get("demanda_acs_l_dia"), 0.0)
    ano_c = int(_to_float(gen.get("ano_construccion"), 1982))
    zona_c = str(gen.get("zona_climatica") or "C1").strip().upper()
    tipo_edif = str(gen.get("tipo_edificio") or "")
    es_residencial = "terciario" not in tipo_edif.lower()

    if sup_u <= 0 or alt_l <= 0:
        errores_criticos.append(f"Dimensiones inválidas en OBJ 3: superficie={sup_u} m², altura_libre={alt_l} m.")

    obj3_raw = pickle.loads(chunks[2], encoding="latin1")  # nosec B301
    img_edif_raw = str(obj3_raw[17] if len(obj3_raw) > 17 else "")
    plano_sit_raw = str(obj3_raw[18] if len(obj3_raw) > 18 else "")
    placeholder_edif = crear_imagen_limpia_b64(200, 134, "Sin imagen edificio")
    placeholder_sit = crear_imagen_limpia_b64(212, 134, "Sin plano situacion")

    if len(img_edif_raw) < 200 or img_edif_raw == placeholder_edif:
        advertencias.append("Imagen del edificio ausente o tarjeta placeholder en OBJ 3[17].")
    if len(plano_sit_raw) < 200 or plano_sit_raw == placeholder_sit:
        advertencias.append("Plano de situación ausente o tarjeta placeholder en OBJ 3[18].")

    if es_residencial and numero_dormitorios is not None and sup_u > 0 and alt_l > 0:
        hs3 = calcular_ventilacion_cte_db_hs3(
            superficie_util_m2=sup_u,
            altura_libre_m=alt_l,
            numero_dormitorios=numero_dormitorios,
            num_locales_humedos_por_vivienda=num_locales_humedos,
        )
        vent_cte = float(hs3["ventilacion_ce3x_ren_h"])
        if abs(vent_cex - vent_cte) > 0.03:
            advertencias.append(
                f"Ventilación en .cex ({vent_cex:.2f} ren/h) difiere del mínimo CTE DB-HS 3 ({vent_cte:.2f} ren/h para {sup_u:.2f} m² × {alt_l:.2f} m)."
            )
        he4 = calcular_acs_cte_db_he4(
            numero_dormitorios=numero_dormitorios,
            provincia=str(gen.get("provincia") or "A Coruña"),
        )
        acs_cte = float(he4["demanda_diaria_litros_60c"])
        if abs(acs_cex - acs_cte) > 5.0:
            advertencias.append(
                f"Demanda ACS en .cex ({acs_cex:.1f} l/día) difiere de CTE DB-HE 4 ({acs_cte:.1f} l/día para {numero_dormitorios} dorm.)."
            )

    opacos = env.get("opacos") or []
    huecos = env.get("huecos") or []
    if not opacos:
        errores_criticos.append("No hay cerramientos opacos definidos en OBJ 4.")

    patrones_validos = set(sombras.get("nombres_desplegable") or sombras.get("desplegable_ce3x") or ["Sin patrón"])
    patrones_validos.update(str(p[0]) for p in (sombras.get("patrones") or []) if isinstance(p, (list, tuple)) and p)
    patrones_validos.add("Sin patrón")

    mapa_opacos = {str(o["nombre"]): o for o in opacos}
    huecos_por_opaco: dict[str, float] = {}
    for h in huecos:
        padre = str(h.get("cerramiento_asociado") or "")
        if padre not in mapa_opacos:
            errores_criticos.append(f"Hueco '{h.get('nombre')}' asociado a cerramiento inexistente '{padre}'.")
        else:
            huecos_por_opaco[padre] = huecos_por_opaco.get(padre, 0.0) + float(h.get("superficie_m2") or 0.0)
        pat_h = str(h.get("patron_sombra") or "Sin patrón")
        if pat_h not in patrones_validos:
            errores_criticos.append(f"Hueco '{h.get('nombre')}' referencia patrón de sombra inexistente '{pat_h}'.")

    sup_cubiertas_techo = 0.0
    tiene_particion_inf = False
    for o in opacos:
        nom_o = str(o["nombre"])
        sup_o = float(o.get("superficie_m2") or 0.0)
        if huecos_por_opaco.get(nom_o, 0.0) > sup_o + 0.05:
            errores_criticos.append(
                f"En '{nom_o}', la suma de huecos ({huecos_por_opaco[nom_o]:.2f} m²) supera la superficie del cerramiento ({sup_o:.2f} m²)."
            )
        pat_o = str(o.get("patron_sombra") or "Sin patrón")
        if pat_o not in patrones_validos:
            errores_criticos.append(f"Cerramiento '{nom_o}' referencia patrón de sombra inexistente '{pat_o}'.")

        tipo_o = str(o.get("tipo") or "")
        contacto_o = str(o.get("contacto") or "").lower()
        if tipo_o == "Cubierta" or (tipo_o == "Partición Interior" and "superior" in contacto_o):
            sup_cubiertas_techo += sup_o
        if tipo_o == "Suelo" or (tipo_o == "Partición Interior" and "inferior" in contacto_o):
            tiene_particion_inf = True

        if str(o.get("modo_obtencion") or "").lower() == "por defecto" and float(o.get("transmitancia_u") or 0.0) > 0:
            sub_pi = "superior" if "superior" in contacto_o else ("inferior" if "inferior" in contacto_o else ("terreno" if "terreno" in contacto_o else ""))
            u_esp, _ = obtener_u_masa_defecto_ce3x(ano_c, tipo_o, zona_climatica=zona_c, subtipo=sub_pi)
            u_act = float(o["transmitancia_u"])
            if abs(u_act - u_esp) > 0.25 and not (tipo_o == "Cubierta" and abs(u_act - 2.63) <= 0.05):
                advertencias.append(
                    f"'{nom_o}' ('Por defecto', {ano_c}, {zona_c}) tiene U={u_act:.2f} W/m²K frente a {u_esp:.2f} W/m²K en tablas CE3X."
                )

    if es_ultima_planta is True:
        if sup_cubiertas_techo <= 0:
            errores_criticos.append("Inmueble en última planta sin Cubierta ni Partición Superior en OBJ 4.")
        elif sup_u > 0 and abs(sup_cubiertas_techo - sup_u) / sup_u > 0.10:
            advertencias.append(
                f"Superficie de cubierta/techo ({sup_cubiertas_techo:.2f} m²) difiere >10 % de la superficie útil ({sup_u:.2f} m²)."
            )

    if es_planta_baja_o_sobre_enh is False and tiene_particion_inf:
        advertencias.append("Planta intermedia con Suelo o Partición Inferior definida (verificar si debe ser adiabático).")

    if inst.get("tiene_caldera_heredada_plantilla"):
        errores_criticos.append("Persisten las calderas heredadas de plantilla (92 % + 8 %) en OBJ 5.")

    equipos = inst.get("equipos") or []
    cob_acs = 0.0
    for eq in equipos:
        rends = eq.get("rendimientos_pct") or {}
        for k_r, v_r in rends.items():
            if isinstance(v_r, (int, float)) and (v_r <= 0 or v_r > 600):
                errores_criticos.append(f"Rendimiento anómalo en '{eq.get('nombre')}' ({k_r}={v_r} %).")
        cob = (eq.get("cobertura_m2_pct") or {}).get("acs")
        if isinstance(cob, list) and len(cob) >= 2:
            cob_acs += _to_float(cob[1], 0.0)

    if es_residencial and abs(cob_acs - 100.0) > 1.0:
        errores_criticos.append(f"Cobertura de ACS en residencial es {cob_acs:.1f} % (CE3X exige 100 %).")

    penalizacion = len(errores_criticos) * 25 + len(advertencias) * 5
    puntuacion = max(0, min(100, 100 - penalizacion))

    return {
        "valido": len(errores_criticos) == 0,
        "archivo_cex": os.path.abspath(ruta_cex),
        "puntuacion_coherencia": puntuacion,
        "errores_criticos": errores_criticos,
        "advertencias_normativas": advertencias,
        "resumen_datos": {
            "superficie_util_m2": sup_u,
            "altura_libre_m": alt_l,
            "volumen_habitable_m3": round(sup_u * alt_l, 2),
            "zona_climatica": zona_c,
            "ano_construccion": ano_c,
            "ventilacion_ren_h": vent_cex,
            "demanda_acs_l_dia": acs_cex,
            "num_opacos": env.get("num_cerramientos_opacos", 0),
            "num_huecos": env.get("num_huecos", 0),
            "superficie_opacos_m2": env.get("superficie_opacos_total_m2", 0.0),
            "superficie_cubierta_techo_m2": round(sup_cubiertas_techo, 2),
            "superficie_huecos_m2": env.get("superficie_huecos_total_m2", 0.0),
            "cobertura_acs_pct": round(cob_acs, 1),
            "objetos_pickle_verificados": num_cargados,
        },
    }

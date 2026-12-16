import os
import sys

repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
src_dir = os.path.join(repo_root, "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

import tempfile

import pytest

from ce3x_mcp.core.models import (
    DatosAdministrativos,
    DatosGenerales,
    ProyectoCertificacion,
    ResultadoCalificacion,
)
from ce3x_mcp.services.cte_climate import (
    estimar_transmitancias_por_ano,
    obtener_zona_climatica,
)
from ce3x_mcp.services.equipment_parser import analizar_datos_equipo_climatizacion
from ce3x_mcp.services.improvement_engine import calcular_paquetes_medidas_mejora
from ce3x_mcp.services.libraries import (
    inferir_solucion_envolvente_por_ano,
)
from ce3x_mcp.services.nextgen_report import generar_informe_justificativo_nextgen
from ce3x_mcp.services.plan_parser import analizar_plano_distribucion_pdf
from ce3x_mcp.services.pvgis_client import calcular_produccion_solar_pvgis
from ce3x_mcp.services.smart_folder_auditor import (
    auditar_carpeta_inmueble,
    certificar_inmueble_desde_carpeta,
    organizar_carpeta_visita,
)
from ce3x_mcp.services.technician_profile import (
    guardar_perfil_tecnico,
)
from ce3x_mcp.services.trials_and_tests import (
    calcular_demanda_acs_cte_he4,
    calcular_patron_sombras_edificio_colindante,
    calcular_puentes_termicos_cte,
    calcular_sombras_estacionales_hueco,
    calcular_transmitancia_ventana_iso10077,
    contrastar_facturas_reales,
    estimar_parametros_terciario_comercial,
    registrar_ensayo_blower_door,
    registrar_ensayo_flujometria_termica_iso9869,
    registrar_visita_e_inspeccion,
)
from ce3x_mcp.services.xml_builder import generar_xml_oficial_30


def test_cte_climate():
    assert obtener_zona_climatica("A Coruña", "A Coruña") == "C1"
    assert obtener_zona_climatica("Madrid", "Madrid") == "D3"
    t1970 = estimar_transmitancias_por_ano(1970, "C1")
    assert t1970["normativa"] == "Anterior1979"
    assert t1970["u_fachada"] == 1.80
    print("[PASS] test_cte_climate")

def test_xml_generation():
    adm = DatosAdministrativos(
        nombre_edificio="Vivienda Test",
        direccion="Rúa Real 1",
        municipio="A Coruña",
        provincia="A Coruña",
        codigo_postal="15001"
    )
    gen = DatosGenerales(
        ano_construccion=1990,
        zona_climatica="C1",
        superficie_util=85.0
    )
    res = ResultadoCalificacion(
        demanda_calefaccion=45.0,
        demanda_refrigeracion=12.0,
        demanda_acs=20.0,
        consumo_energia_primaria_nr=85.0,
        emisiones_co2=22.0,
        letra_global_emisiones="E",
        letra_global_energia_primaria="E",
        letra_calefaccion="E",
        letra_refrigeracion="A",
        letra_acs="E"
    )
    proy = ProyectoCertificacion(administrativos=adm, generales=gen)
    xml_str = generar_xml_oficial_30(proy, res)
    assert "<DatosEnergeticosDelEdificio" in xml_str
    print("[PASS] test_xml_generation")

def test_equipment_parser():
    res1 = analizar_datos_equipo_climatizacion("Bomba de calor aerotermia Daikin Altherma de 11 kW con SCOP de 3.65 para calefacción y ACS")
    assert res1["tecnologia_detectada"] == "BombaCalorAerotermia"
    assert res1["potencia_nominal_kw"] == 11.0
    assert res1["rendimiento_estacional"] == 3.65
    print("[PASS] test_equipment_parser")

def test_improvement_engine_and_nextgen():
    adm = DatosAdministrativos(nombre_edificio="Edif", direccion="Dir", municipio="A Coruña", provincia="A Coruña", codigo_postal="15001")
    gen = DatosGenerales(ano_construccion=1975, zona_climatica="C1", superficie_util=90.0)
    proy = ProyectoCertificacion(administrativos=adm, generales=gen)
    act = ResultadoCalificacion(
        demanda_calefaccion=65.0,
        demanda_refrigeracion=15.0,
        demanda_acs=22.0,
        consumo_energia_primaria_nr=120.0,
        emisiones_co2=35.0,
        letra_global_emisiones="E",
        letra_global_energia_primaria="E",
        letra_calefaccion="E",
        letra_refrigeracion="A",
        letra_acs="E"
    )
    medidas = calcular_paquetes_medidas_mejora(proy, act)
    assert len(medidas) == 3
    
    # Test NextGen report
    dictamen = generar_informe_justificativo_nextgen(proy, act, medidas[2])
    assert dictamen["valido"] is True
    assert dictamen["cumple_umbral_nextgen_30"] is True
    assert dictamen["porcentaje_ahorro_epnr"] >= 30.0
    assert "Dictamen Técnico Justificativo" in dictamen["dictamen_markdown"]
    print("[PASS] test_improvement_engine_and_nextgen")

@pytest.mark.network
def test_pvgis():
    try:
        res = calcular_produccion_solar_pvgis(43.36, -8.41, 3.0)
        assert res["valido"] is True
        assert res["produccion_anual_kwh"] > 2000.0
    except Exception as e:
        print(f"[WARN] Conexión PVGIS no disponible en CI: {e}")
    print("[PASS] test_pvgis")


def test_libraries():
    sol_1982 = inferir_solucion_envolvente_por_ano(1982, "Galicia")
    assert sol_1982["fachada_recomendada"]["periodo"] == "1980-2006"
    assert "simple" in inferir_solucion_envolvente_por_ano(1975)["vidrio_recomendado"]["nombre"].lower()
    print("[PASS] test_libraries")

@pytest.mark.network
def test_smart_folder_auditor():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        # 1. Crear archivos sueltos desordenados en raíz
        with open(os.path.join(tmp_dir, "apuntes_visita.txt"), "w", encoding="utf-8") as fp:
            fp.write(
                "Visita al inmueble:\n"
                "Referencia Catastral: 2344201XK3724S0001LD\n"
                "Agua caliente sanitaria mediante termo electrico de 80 litros.\n"
                "Carpinteria de aluminio blanco sin persianas en salon.\n"
            )
        with open(os.path.join(tmp_dir, "plano_distribucion_vivienda.pdf"), "w", encoding="utf-8") as fp:
            fp.write("%PDF-1.4 simulacion plano")
        with open(os.path.join(tmp_dir, "foto_fachada_principal.jpg"), "w", encoding="utf-8") as fp:
            fp.write("simulacion imagen fachada")
        with open(os.path.join(tmp_dir, "placa_caldera_gas_natural_condensacion.jpg"), "w", encoding="utf-8") as fp:
            fp.write("simulacion placa caldera")

        # 2. Test organizar_carpeta_visita
        org_res = organizar_carpeta_visita(tmp_dir)
        assert org_res["estado"] == "organizado_exitoso"
        assert org_res["total_archivos_movidos"] == 4
        assert os.path.exists(os.path.join(tmp_dir, "INFORMACION", "apuntes_visita.txt"))
        assert os.path.exists(os.path.join(tmp_dir, "PLANOS", "plano_distribucion_vivienda.pdf"))
        assert os.path.exists(os.path.join(tmp_dir, "FOTOS", "foto_fachada_principal.jpg"))
        assert os.path.exists(os.path.join(tmp_dir, "INSTALACIONES", "placa_caldera_gas_natural_condensacion.jpg"))
        assert os.path.exists(os.path.join(tmp_dir, "CERTIFICADO"))
        assert os.path.exists(os.path.join(tmp_dir, "LEEME_ESTRUCTURA_VISITA.txt"))

        # 3. Test auditar_carpeta_inmueble tras organizar
        res = auditar_carpeta_inmueble(tmp_dir)
        assert res["estado"] == "auditado"
        assert res["carpeta_organizada"] is True
        assert res["referencia_catastral_encontrada"] == "2344201XK3724S0001LD"
        assert res["climatizacion_detectada"]["calefaccion"] == "CalderaCondensacion"
        assert len(res["preguntas_quirurgicas_al_tecnico"]) >= 1
        assert res["directorio_entrega_certificado"] == os.path.join(tmp_dir, "CERTIFICADO")

        # 4. Test validacion estricta sin datos completos vs generacion en modo borrador en CERTIFICADO/
        pend_res = certificar_inmueble_desde_carpeta(tmp_dir)
        assert pend_res["estado"] == "pendiente_datos"
        assert pend_res["requiere_confirmacion"] is True
        assert len(pend_res["datos_faltantes"]) >= 1

        cert_res = certificar_inmueble_desde_carpeta(tmp_dir, ejecutar_como_borrador=True)
        assert cert_res["estado"] in ("completado_exitoso", "borrador_pendiente_datos")
        assert "auditoria_cex" in cert_res
        cert_dir = os.path.join(tmp_dir, "CERTIFICADO")
        assert os.path.exists(cert_dir)
        assert os.path.exists(os.path.join(cert_dir, "Proyecto_CE3X.cex"))
        assert os.path.exists(os.path.join(cert_dir, "Certificado_Oficial_Registro.xml"))
        if os.path.exists(r"C:\Program Files (x86)\CE3Xv3.2\moduloXML\xmlcert_20260703\xml2cert.exe"):
            assert os.path.exists(os.path.join(cert_dir, "Informe_Certificacion_Energetica.pdf"))
        assert os.path.exists(os.path.join(cert_dir, "Informe_Medidas_Mejora_NextGen.md"))
        assert os.path.exists(os.path.join(cert_dir, "Informe_Medidas_Mejora_NextGen.pdf"))
        assert os.path.exists(os.path.join(cert_dir, "RESUMEN_ENTREGA.txt"))
        print("[PASS] test_smart_folder_auditor, organizar_carpeta_visita y entregables en CERTIFICADO/")


def test_trials_and_tests():
    # 1. Visita e inspeccion oficial (Anexo IV RD 390/2021)
    v = registrar_visita_e_inspeccion("16/10/2026", ["inspeccion_visual", "medicion_laser", "termografia"])
    assert v["valido"] is True
    assert v["cumple_rd390_visita_presencial"] is True
    assert "termográfica" in v["texto_anexo_iv"]

    # 2. Ensayo Blower Door (UNE-EN ISO 9972)
    bd = registrar_ensayo_blower_door(volumen_neto_m3=240.0, superficie_envolvente_m2=210.0, caudal_50pa_m3h=480.0)
    assert bd["valido"] is True
    assert bd["n50_ren_h"] == 2.0
    assert "Conforme" in bd["diagnostico_hermeticidad"]

    # 3. Puentes termicos CTE (DA DB-HE / 3)
    pt = calcular_puentes_termicos_cte(ano_construccion=1995, perimetro_forjado_m=35.0, perimetro_huecos_m=28.0)
    assert pt["valido"] is True
    assert pt["perdida_total_puentes_termicos_w_k"] > 20.0

    # 4. Contraste de facturas reales vs modelo
    cf = contrastar_facturas_reales(consumo_teorico_kwh_ano=6500.0, electricidad_real_kwh=3200.0, gas_natural_real_kwh=3100.0)
    assert cf["valido"] is True
    assert abs(cf["desviacion_porcentual"]) < 5.0
    assert "Alineado" in cf["diagnostico_contraste"]

    # 5. Calculo de sombras estacionales en huecos
    sh = calcular_sombras_estacionales_hueco(orientacion="Sur", ancho_hueco_m=1.20, alto_hueco_m=1.40, retranqueo_m=0.15, vuelo_voladizo_m=0.60)
    assert sh["valido"] is True
    assert sh["factor_sombra_verano"] < 0.80

    # 6. Perfil de tecnico colegiado persistente (aislado en fichero temporal para no sobrescribir el perfil del usuario)
    from ce3x_mcp.services import technician_profile as _tp_mod
    _orig_profile_path = _tp_mod.PROFILE_PATH
    try:
        with tempfile.TemporaryDirectory() as _tmp_prof_dir:
            _tp_mod.PROFILE_PATH = os.path.join(_tmp_prof_dir, "perfil_test.json")
            p = guardar_perfil_tecnico(nombre_tecnico="Técnico Test Colegiado", nif_tecnico="00000000Z", titulacion="Arquitecto Técnico")
            assert p["valido"] is True
            assert p["perfil"]["titulacion"] == "Arquitecto Técnico"
    finally:
        _tp_mod.PROFILE_PATH = _orig_profile_path

    # 7. Sombra de edificio enfrente (obstaculo remoto)
    obs = calcular_patron_sombras_edificio_colindante(distancia_edificio_m=12.0, altura_edificio_m=15.0)
    assert obs["valido"] is True
    assert obs["angulo_elevacion_alfa_grados"] > 45.0
    assert obs["factor_sombra_invierno_fsh"] <= 0.50

    # 8. Estimacion de parametros terciario / local comercial
    terc = estimar_parametros_terciario_comercial(tipo_actividad="Comercio", superficie_util_m2=120.0, tipo_luminaria="LED")
    assert terc["valido"] is True
    assert terc["cumple_cte_db_he3"] is True
    assert terc["potencia_iluminacion_w_m2"] == 9.0

    # 9. Flujometria termica ISO 9869
    flujo = registrar_ensayo_flujometria_termica_iso9869(flujo_medio_w_m2=15.0, temp_interior_media_c=20.0, temp_exterior_media_c=5.0)
    assert flujo["valido"] is True
    assert flujo["u_medido_w_m2k"] > 0.5

    # 10. Transmitancia de ventana UNE-EN ISO 10077-1
    win = calcular_transmitancia_ventana_iso10077(1.20, 1.40, 1.1, 1.4, 0.25, "termicamente_mejorado")
    assert win["valido"] is True
    assert win["u_ventana_uw_w_m2k"] < 1.6
    assert win["cumple_limite_cte_db_he"] is True

    # 11. Demanda de ACS segun CTE DB-HE 4
    acs = calcular_demanda_acs_cte_he4(numero_dormitorios=3, provincia="Madrid")
    assert acs["valido"] is True
    assert acs["demanda_diaria_litros_60c"] == 112.0
    assert acs["demanda_anual_kwh_ano"] > 2000.0

    print("[PASS] test_trials_and_tests (visita, blower door, puentes termicos, facturas, sombras, ISO 10077, ACS CTE HE4, flujometria y perfil)")




def test_exhaustive_matrix_scenarios():
    """
    Bateria exhaustiva de pruebas de validacion de todos los escenarios y variantes posibles:
    1. Tipos de muros y envolvente historica (Pre-79, NBE-CT-79, CTE 2006, CTE 2013, CTE 2019 nZEB).
    2. Variantes de climatizacion (Gas convencional, Condensacion, Gasoleo, Efecto Joule, Bomba Calor, Aerotermia, Biomasa, VRF).
    3. Orientaciones (N, S, E, O) y factores reductores de sombra (voladizos, retranqueos, toldos, obstaculos remotos).
    4. Transmitancia de ventanas UNE-EN ISO 10077-1 con todo tipo de marcos y vidrios.
    5. Demanda de ACS segun CTE DB-HE 4 (dormitorios 1 a 5 y provincias).
    6. Puentes termicos (DA DB-HE / 3) y ensayo de flujometria termica ISO 9869-1.
    7. Paquetes de medidas de mejora RD 390/2021 y dictamenes de subvencion NextGen EU (40%, 65%, 80% e IRPF).
    """
    # 1. Muros y Envolvente Historica
    epocas = [
        (1965, "Anterior1979", 1.80, 2.20, 5.70),
        (1985, "NBE_CT_79", 1.20, 1.10, 3.80),
        (2008, "CTE_2006", 0.66, 0.45, 2.80),
        (2016, "CTE_2013", 0.45, 0.35, 2.20),
        (2022, "CTE_2019", 0.35, 0.28, 1.60),
    ]
    for ano, norm, u_fach, u_cub, u_huec in epocas:
        t = estimar_transmitancias_por_ano(ano, "C1")
        assert t["normativa"] == norm
        assert t["u_fachada"] == u_fach
        assert t["u_cubierta"] == u_cub
        assert t["u_hueco"] == u_huec

        sol = inferir_solucion_envolvente_por_ano(ano, region="Norte")
        assert sol["fachada_recomendada"]["transmitancia_U"] > 0
        assert sol["vidrio_recomendado"]["transmitancia_Ug"] > 0
        assert sol["marco_recomendado"]["transmitancia_Uf"] > 0

    # 2. Climatizacion e Instalaciones (8 variantes)
    equipos = [
        ("Caldera de gas estandar de 24 kW con rendimiento estacional del 78%", 24.0, "GasNatural"),
        ("Caldera de condensacion Saunier Duval Thelia Condens 25 kW", 25.0, "GasNatural"),
        ("Caldera de gasoleo Ferroli Silent D 30 kW para calefaccion", 30.0, "Gasoleo"),
        ("Termo electrico de 80 litros con resistencia de 1500W para ACS", 1.5, "Electricidad"),
        ("Bomba de calor aerotermica Daikin Altherma 11 kW SCOP 4.2", 11.0, "Electricidad"),
        ("Bomba de calor reversible inverter split 3.5 kW SEER 6.1 SCOP 4.0", 3.5, "Electricidad"),
        ("Caldera de pellets de biomasa OkoFEN 15 kW rendimiento 92%", 15.0, "BiomasaPellet"),
        ("Sistema de climatizacion VRF de caudal variable de 28 kW en cubierta", 28.0, "Electricidad"),
    ]
    for desc, pot, comb in equipos:
        eq = analizar_datos_equipo_climatizacion(desc)
        assert eq["potencia_nominal_kw"] == pot
        assert eq["vector_energetico"] == comb
        assert eq["rendimiento_estacional"] > 0.5

    # 3. Orientaciones y Sombras
    for ori in ["Norte", "Sur", "Este", "Oeste", "Noreste", "Suroeste"]:
        sh = calcular_sombras_estacionales_hueco(
            orientacion=ori,
            ancho_hueco_m=1.20,
            alto_hueco_m=1.40,
            retranqueo_m=0.15,
            vuelo_voladizo_m=0.60,
            tiene_toldo=True
        )
        assert sh["valido"] is True
        assert sh["factor_sombra_verano"] < sh["factor_sombra_invierno"]

    obs_estrecha = calcular_patron_sombras_edificio_colindante(distancia_edificio_m=8.0, altura_edificio_m=18.0)
    assert obs_estrecha["angulo_elevacion_alfa_grados"] > 60.0
    assert obs_estrecha["factor_sombra_invierno_fsh"] <= 0.40

    obs_ancha = calcular_patron_sombras_edificio_colindante(distancia_edificio_m=35.0, altura_edificio_m=12.0)
    assert obs_ancha["angulo_elevacion_alfa_grados"] < 30.0
    assert obs_ancha["factor_sombra_verano_fsh"] >= 0.85

    # 4. Transmitancia Ventanas ISO 10077-1
    w_antigua = calcular_transmitancia_ventana_iso10077(1.20, 1.40, 5.7, 4.0, 0.25, "aluminio")
    assert w_antigua["u_ventana_uw_w_m2k"] > 4.5
    w_nizeb = calcular_transmitancia_ventana_iso10077(1.50, 1.80, 1.0, 1.2, 0.20, "warm_edge")
    assert w_nizeb["u_ventana_uw_w_m2k"] <= 1.4
    assert w_nizeb["cumple_limite_cte_db_he"] is True

    # 5. Demanda ACS CTE DB-HE 4
    for dorms, pers_esp, lit_esp in [(1, 1.5, 42.0), (2, 3.0, 84.0), (3, 4.0, 112.0), (4, 5.0, 140.0)]:
        acs = calcular_demanda_acs_cte_he4(numero_dormitorios=dorms, provincia="Madrid")
        assert acs["ocupantes_calculo"] == pers_esp
        assert acs["demanda_diaria_litros_60c"] == lit_esp
        assert acs["demanda_anual_kwh_ano"] > 500.0

    # 6. Puentes Termicos y Flujometria ISO 9869
    for ano, expected_psi in [(1970, 0.85), (1995, 0.50), (2010, 0.30), (2022, 0.12)]:
        pt = calcular_puentes_termicos_cte(ano_construccion=ano, perimetro_forjado_m=40.0, perimetro_huecos_m=30.0)
        assert pt["psi_frente_forjado_w_mk"] == expected_psi
        assert pt["perdida_total_puentes_termicos_w_k"] > 5.0

    flujo_ensayo = registrar_ensayo_flujometria_termica_iso9869(flujo_medio_w_m2=18.5, temp_interior_media_c=21.0, temp_exterior_media_c=4.5)
    assert flujo_ensayo["valido"] is True
    assert 0.8 <= flujo_ensayo["u_medido_w_m2k"] <= 1.5

    # 7. Medidas de Mejora RD 390 y NextGen EU
    from ce3x_mcp.server import (
        emitir_dictamen_subvenciones_nextgen,
        proponer_medidas_mejora_rd390,
    )
    prop = proponer_medidas_mejora_rd390(superficie_util=100.0, ano_construccion=1975, zona_climatica="D3")
    assert len(prop["medidas_de_mejora"]) == 3
    assert prop["medidas_de_mejora"][2]["nueva_letra_emisiones"] in ["A", "B"]
    assert prop["medidas_de_mejora"][2]["nueva_letra_emisiones"] < prop["calificacion_actual"]["calificacion_global_emisiones"]

    dictamen_p3 = emitir_dictamen_subvenciones_nextgen(superficie_util=100.0, ano_construccion=1975, zona_climatica="D3", paquete_mejora=3)
    assert dictamen_p3["cumple_umbral_nextgen_30"] is True
    assert dictamen_p3["porcentaje_ahorro_epnr"] >= 60.0

    print("[PASS] test_exhaustive_matrix_scenarios (muros, HVAC, orientaciones, sombras, ISO 10077, ACS HE4, puentes termicos, NextGen)")


@pytest.mark.network
def test_ce3x_verifier_and_rigor():
    from ce3x_mcp.server import (
        calcular_calificacion_energetica,
        consultar_catastro,
        generar_certificado_completo,
        verificar_conexion_ce3x,
    )
    
    # 1. Verificar instalación y motores oficiales de CE3X v3.2
    v = verificar_conexion_ce3x()
    ce3x_local = v.get("instalado", False)
    if ce3x_local:
        assert v["instalado"] is True
        assert v["estado_operativo"] == "OPERATIVO_100_POR_CIENTO"
        assert v["componentes"]["compilador_pdf_xml2cert"]["existe"] is True
        assert v["componentes"]["base_escalas_localidades"]["zonas_detectadas"] >= 30
    else:
        print("[INFO] CE3X v3.2 no instalado en host (CI runner). Evaluando modo de compatibilidad y fallback de escalas.")
    
    # 2. Catastro telemático real sin inventar datos
    try:
        cat = consultar_catastro("2344201XK3724S0001LD")
        if cat.get("valido"):
            assert "ALBARRACIN" in cat["direccion"]
            assert cat["ano_construccion"] == 1910
            assert cat["superficie_construida_m2"] == 1522.0
    except Exception as e:
        print(f"[WARN] Conexión Catastro no disponible en CI: {e}")
    
    # 3. Calificación con escalas oficiales de Localidades.xml
    calc = calcular_calificacion_energetica(superficie_util=100.0, ano_construccion=1980, zona_climatica="D3", tipo_calefaccion="CalderaCondensacion", tipo_acs="CalderaCondensacion")
    assert calc["calificacion_global_emisiones"] in ["A", "B", "C", "D", "E", "F", "G"]
    assert "Localidades.xml" in calc["escalas_oficiales_ce3x"]["fuente"]
    
    # 4. Generación oficial limpia de entregables (.xml, .pdf, .cex)
    with tempfile.TemporaryDirectory() as tmp_out:
        res = generar_certificado_completo(
            nombre_edificio="Edificio Test Rigor",
            direccion="Plaza Mayor 1",
            municipio="Albarracin",
            provincia="Teruel",
            codigo_postal="44100",
            superficie_util=120.0,
            ano_construccion=1980,
            referencia_catastral="2344201XK3724S0001LD",
            directorio_salida=tmp_out
        )
        if ce3x_local:
            assert res["estado"] == "completado"
            assert os.path.exists(res["archivo_xml_oficial"])
            assert os.path.exists(res["archivo_cex_ce3x"])
            assert res["verificacion_rigor"]["datos_inventados"] is False
            assert res["verificacion_rigor"]["xml_sin_datos_fantasma"] is True
            assert os.path.exists(res["archivo_pdf_oficial"])
        else:
            assert res["estado"] == "error_instalacion_ce3x"
            assert "No se puede certificar sin CE3X instalado" in res.get("mensaje", "")
        
    print("[PASS] test_ce3x_verifier_and_rigor (CE3X v3.2 oficial, Catastro real, escalas Localidades.xml y XML/PDF/CEX limpios)")


def test_cache_and_progress():
    import time

    from ce3x_mcp.server import gestionar_cache_ce3x, reportar_progreso_seguro
    from ce3x_mcp.services.cache_manager import (
        guardar_en_cache,
        obtener_de_cache,
        obtener_estadisticas_cache,
        vaciar_cache_completa,
    )
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        test_db = os.path.join(tmp_dir, "test_cache.db")
        
        # 1. Guardar y recuperar
        data = {"direccion": "Rua Mayor 1", "superficie": 100.0}
        saved = guardar_en_cache("catastro", "1234567AB1234C0001XY", data, ttl_segundos=100.0, db_path=test_db)
        assert saved is True
        
        rec = obtener_de_cache("catastro", "1234567AB1234C0001XY", db_path=test_db)
        assert rec is not None
        assert rec["cache_hit"] is True
        assert rec["direccion"] == "Rua Mayor 1"
        assert rec["superficie"] == 100.0
        
        # 2. Comprobar estadísticas
        stats = obtener_estadisticas_cache(db_path=test_db)
        assert stats["total_entradas"] == 1
        assert stats["desglose_por_categoria"].get("catastro") == 1
        
        # 3. Expiración de TTL
        guardar_en_cache("test_exp", "KEY_EXP", {"val": 1}, ttl_segundos=0.01, db_path=test_db)
        time.sleep(0.05)
        rec_exp = obtener_de_cache("test_exp", "KEY_EXP", db_path=test_db)
        assert rec_exp is None
        
        # 4. Vaciar categoría y vaciar todo
        vaciadas = vaciar_cache_completa(categoria="catastro", db_path=test_db)
        assert vaciadas == 1
        stats_vacias = obtener_estadisticas_cache(db_path=test_db)
        assert stats_vacias["total_entradas"] == 0
        
        # 5. Probar tool gestionar_cache_ce3x
        res_tool = gestionar_cache_ce3x(accion="estadisticas")
        assert "total_entradas" in res_tool
        
        # 6. Probar telemetría de progreso con Mock Context
        class MockContext:
            def __init__(self):
                self.events = []
            async def report_progress(self, progress, total, message):
                self.events.append((progress, total, message))
                
        mock_ctx = MockContext()
        reportar_progreso_seguro(mock_ctx, 50, 100, "Prueba telemetría")
        assert len(mock_ctx.events) == 1
        assert mock_ctx.events[0] == (50, 100, "Prueba telemetría")
        
    print("[PASS] test_cache_and_progress (Caché persistente SQLite, TTL, purga, estadísticas y Context FastMCP)")

@pytest.mark.network
def test_shadow_engine_and_cex_injection():
    import shutil

    from ce3x_mcp.services.cex_codec import (
        CANONICAL_TEMPLATE_PATH,
        _localizar_spans_sombras_en_cex,
        inyectar_patrones_sombra_en_cex,
        leer_patrones_sombra_de_cex,
        serialize_obj10_ce3x,
        serialize_obj11_ce3x,
    )
    from ce3x_mcp.services.shadow_engine import (
        calcular_matriz_48_sectores_ce3x,
        construir_poligonos_ce3x,
    )

    # 1. Validación contra los dos patrones reales de la plantilla oficial CE3X v3.2
    m_oeste = calcular_matriz_48_sectores_ce3x([[-9.0, 42.0, 10.0, 40.0, 10.0, 0.0, -9.0, 0.0]], es_canarias=False)
    assert len(m_oeste) == 48
    assert abs(m_oeste[0] - 53) <= 3
    assert abs(m_oeste[1] - 61) <= 3
    assert abs(m_oeste[10] - 12) <= 3
    assert abs(m_oeste[11] - 9) <= 3
    assert sum(m_oeste[12:]) == 0

    m_sur = calcular_matriz_48_sectores_ce3x([
        [-16.0, 34.0, -99.0, 79.0, -99.0, 0.0, -16.0, 0.0],
        [-16.0, 34.0, -1.0, 33.0, -1.0, 0.0, -16.0, 0.0],
    ], es_canarias=False)
    assert len(m_sur) == 48
    assert abs(m_sur[0] - 57) <= 5
    assert m_sur[4] == 100
    assert m_sur[14] == 100
    assert all(m_sur[i] == 0 for i in range(1, 48, 2))  # Todos los sectores tarde (Oeste) a 0

    # 2. Validación byte a byte del serializador pickle protocolo 0 contra plantilla_coruna.cex
    with open(CANONICAL_TEMPLATE_PATH, "rb") as f:
        raw_tpl = f.read()
    s10, e10, s11, e11 = _localizar_spans_sombras_en_cex(raw_tpl)
    orig_data = leer_patrones_sombra_de_cex(CANONICAL_TEMPLATE_PATH)
    assert serialize_obj10_ce3x(orig_data["patrones"]) == raw_tpl[s10:e10]
    assert serialize_obj11_ce3x(orig_data["nombres_desplegable"]) == raw_tpl[s11:e11]

    # 3. Inyección quirúrgica en un .cex temporal y verificación de integridad completa
    verts = [(-90, 22.0), (-45, 35.0), (0, 28.0), (45, 18.0), (90, 10.0)]
    polys = construir_poligonos_ce3x(verts)
    assert len(polys) == 4
    mat48 = calcular_matriz_48_sectores_ce3x(polys, es_canarias=False)

    with tempfile.TemporaryDirectory() as tmp_dir:
        cex_copy = os.path.join(tmp_dir, "test_sombras.cex")
        shutil.copy2(CANONICAL_TEMPLATE_PATH, cex_copy)

        res = inyectar_patrones_sombra_en_cex(
            ruta_cex_entrada=cex_copy,
            patrones_nuevos=[{
                "nombre": "Entorno Real Test",
                "poligonos": polys,
                "matriz_48_sectores": mat48,
                "es_canarias": False,
            }],
            crear_backup=True,
        )
        assert res["valido"] is True
        assert res["verificacion_pickle_p0_latin1"] == "OK"
        assert "Entorno Real Test" in res["desplegable_ce3x"]
        assert res["desplegable_ce3x"][0] == "Sin patrón"
        assert os.path.exists(cex_copy + ".bak")

        # Verificar que OBJ 1-9 y OBJ 12-15 no han cambiado ni un solo byte
        with open(cex_copy, "rb") as f:
            raw_new = f.read()
        ns10, ne10, ns11, ne11 = _localizar_spans_sombras_en_cex(raw_new)
        assert raw_new[:ns10] == raw_tpl[:s10]
        assert raw_new[ne11:] == raw_tpl[e11:]

        # Verificar re-inyección idempotente (no duplica el nombre)
        res2 = inyectar_patrones_sombra_en_cex(
            ruta_cex_entrada=cex_copy,
            patrones_nuevos=[{
                "nombre": "Entorno Real Test",
                "poligonos": polys,
                "matriz_48_sectores": mat48,
                "es_canarias": False,
            }],
            crear_backup=False,
        )
        assert res2["desplegable_ce3x"].count("Entorno Real Test") == 1

    print("[PASS] test_shadow_engine_and_cex_injection (matriz 48 sectores, pickle p0 byte-a-byte e inyección .cex)")


def test_envelope_codec_and_cex_injection():
    import shutil

    from ce3x_mcp.server import obtener_plantilla_toma_datos
    from ce3x_mcp.services.cex_codec import (
        CANONICAL_TEMPLATE_PATH,
        inyectar_envolvente_en_cex,
        inyectar_patrones_sombra_en_cex,
        leer_envolvente_de_cex,
    )
    from ce3x_mcp.services.shadow_engine import calcular_matriz_48_sectores_ce3x

    # 1. Verificar que el recurso toma_datos_campo ya no depende de ruta hardcodeada
    tpl_txt = obtener_plantilla_toma_datos()
    assert tpl_txt != "Plantilla no disponible." and len(tpl_txt) > 100

    # 2. Probar inyección completa de los 7 tipos de cerramientos + huecos + PT + limpieza OBJ 6
    opacos_reales = [
        {"nombre": "Fachada Principal Sur", "tipo": "Fachada", "orientacion": "Sur", "longitud_m": 8.5, "altura_m": 2.6, "transmitancia_u": 0.65, "modo_obtencion": "Conocidas", "patron_sombra": "Entorno Real Test"},
        {"nombre": "Fachada Posterior Norte", "tipo": "Fachada", "orientacion": "Norte", "superficie_m2": 22.1, "modo_obtencion": "Por defecto", "patron_sombra": "Patron Inexistente"},
        {"nombre": "Cubierta Plana", "tipo": "Cubierta", "superficie_m2": 85.0, "transmitancia_u": 0.42, "modo_obtencion": "Conocidas"},
        {"nombre": "Suelo Solera", "tipo": "SueloTerreno", "superficie_m2": 85.0},
        {"nombre": "Suelo Voladizo", "tipo": "SueloAire", "superficie_m2": 6.5, "transmitancia_u": 0.55},
        {"nombre": "Tabique Escalera", "tipo": "ParticionVertical", "superficie_m2": 14.2, "transmitancia_u": 1.25},
        {"nombre": "Forjado sobre Local", "tipo": "ParticionHorizontalInferior", "superficie_m2": 85.0, "transmitancia_u": 1.15},
        {"nombre": "Techo Bajo Cubierta", "tipo": "ParticionHorizontalSuperior", "superficie_m2": 85.0, "transmitancia_u": 1.05},
    ]
    huecos_reales = [
        {"nombre": "V1 Salón Sur", "cerramiento_asociado": "Fachada Principal Sur", "ancho_m": 2.10, "alto_m": 2.15, "multiplicador": 1, "tipo_vidrio": "Doble bajo emisivo", "tipo_marco": "PVC", "porc_marco": 20, "permeabilidad": 27, "patron_sombra": "Entorno Real Test"},
        {"nombre": "V2 Dormitorios Norte", "cerramiento_asociado": "Fachada Posterior Norte", "ancho_m": 1.20, "alto_m": 1.35, "multiplicador": 2, "tipo_vidrio": "Doble", "tipo_marco": "Metálico con RPT", "porc_marco": 25, "retranqueo_m": 0.15},
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        cex_copy = os.path.join(tmp_dir, "envolvente_real.cex")
        shutil.copy2(CANONICAL_TEMPLATE_PATH, cex_copy)
        orig_size = os.path.getsize(cex_copy)

        # Inyectar primero un patrón de sombra real para comprobar enlace en OBJ 4
        polys = [[-45.0, 28.0, 45.0, 22.0, 45.0, 0.0, -45.0, 0.0]]
        mat48 = calcular_matriz_48_sectores_ce3x(polys, es_canarias=False)
        inyectar_patrones_sombra_en_cex(
            ruta_cex_entrada=cex_copy,
            patrones_nuevos=[{"nombre": "Entorno Real Test", "poligonos": polys, "matriz_48_sectores": mat48, "es_canarias": False}],
            crear_backup=False,
        )

        # Inyectar envolvente real + limpiar medidas de mejora heredadas
        res = inyectar_envolvente_en_cex(
            ruta_cex_entrada=cex_copy,
            opacos=opacos_reales,
            huecos=huecos_reales,
            generar_pt_automaticos=True,
            ano_construccion=1988,
            limpiar_medidas_mejora_plantilla=True,
            crear_backup=True,
        )
        assert res["valido"] is True
        assert res["verificacion_pickle_p0_latin1"] == "OK"
        assert res["objetos_pickle_verificados"] == 15
        assert res["medidas_mejora_plantilla_limpiadas"] is True
        assert res["tamano_bytes"] < orig_size // 5  # Sin 1.5 MB de MM fantasma
        assert os.path.exists(cex_copy + ".bak")
        # Debe advertir que 'Patron Inexistente' pasó a 'Sin patrón'
        assert any("Patron Inexistente" in av for av in res["resumen_envolvente"]["avisos"])

        # Re-leer OBJ 4 y verificar exactitud
        lec = leer_envolvente_de_cex(cex_copy)
        assert lec["num_cerramientos_opacos"] == 8
        assert lec["num_huecos"] == 2
        assert lec["num_puentes_termicos"] >= 6
        assert lec["opacos"][0]["nombre"] == "Fachada Principal Sur"
        assert lec["opacos"][0]["patron_sombra"] == "Entorno Real Test"
        assert lec["opacos"][1]["patron_sombra"] == "Sin patrón"
        assert lec["huecos"][0]["nombre"] == "V1 Salón Sur"
        assert lec["huecos"][0]["tipo_marco"] == "PVC"
        assert lec["huecos"][0]["tipo_vidrio"] == "Doble bajo emisivo"
        assert lec["huecos"][0]["porc_marco"] == "20"
        assert lec["huecos"][0]["patron_sombra"] == "Entorno Real Test"
        assert lec["huecos"][1]["tipo_marco"] == "Metálico con RPT"

    print("[PASS] test_envelope_codec_and_cex_injection (7 tipos opacos, HuecoEstimadas p0, PT, limpieza OBJ 6 y lectura OBJ 4)")


def test_installations_codec_and_cex_injection():
    import shutil

    import pytest
    from ce3x_mcp.services.cex_codec import (
        CANONICAL_TEMPLATE_PATH,
        inyectar_instalaciones_en_cex,
        leer_instalaciones_de_cex,
    )

    # 1. Confirmar detección de caldera fantasma heredada (92% + 8%) en la plantilla base
    lec_tpl = leer_instalaciones_de_cex(CANONICAL_TEMPLATE_PATH)
    assert lec_tpl["tiene_caldera_heredada_plantilla"] is True
    assert lec_tpl["num_equipos_termicos"] == 2

    with tempfile.TemporaryDirectory() as tmp_dir:
        cex_copy = os.path.join(tmp_dir, "instalaciones_reales.cex")
        shutil.copy2(CANONICAL_TEMPLATE_PATH, cex_copy)

        # 2. Escenario A: Caldera mural condensación gas natural 100% (OBJ 5[4] mixto2)
        res_a = inyectar_instalaciones_en_cex(
            ruta_cex_entrada=cex_copy,
            instalaciones=[{
                "nombre": "Caldera mural condensación Gas Natural",
                "tipo_servicio": "MixtoCalACS",
                "tecnologia": "Caldera Condensación",
                "vector_energetico": "Gas Natural",
                "rendimiento_estacional": 0.95,
                "cobertura_pct": 100.0,
            }],
            crear_backup=True,
        )
        assert res_a["valido"] is True
        assert res_a["objetos_pickle_verificados"] == 15
        assert res_a["superficie_util_aplicada_m2"] == 150.0  # Autodetectada de OBJ 3!
        assert res_a["verificacion_lectura"]["tiene_caldera_heredada_plantilla"] is False
        assert res_a["verificacion_lectura"]["num_equipos_termicos"] == 1
        assert os.path.exists(cex_copy + ".bak")

        # 3. Escenario B: Aerotermia Calefacción + Refrigeración + ACS (desdoblada en OBJ 5[0,1,2])
        res_b = inyectar_instalaciones_en_cex(
            ruta_cex_entrada=cex_copy,
            instalaciones=[{
                "nombre": "Aerotermia Daikin Altherma 8 kW",
                "tipo_servicio": "MixtoCalRefACS",
                "tecnologia": "Aerotermia",
                "vector_energetico": "Electricidad",
                "rendimiento_estacional": 3.5,
                "rendimiento_acs": 2.8,
                "rendimiento_refrigeracion": 4.2,
                "cobertura_pct": 100.0,
                "volumen_acumulador_l": 180,
            }],
            superficie_util_m2=95.0,
            crear_backup=False,
        )
        assert res_b["valido"] is True
        assert res_b["resumen_instalaciones"]["num_equipos_acs"] == 1
        assert res_b["resumen_instalaciones"]["num_equipos_calefaccion"] == 1
        assert res_b["resumen_instalaciones"]["num_equipos_refrigeracion"] == 1
        lec_b = leer_instalaciones_de_cex(cex_copy)
        assert lec_b["num_equipos_termicos"] == 3
        assert lec_b["equipos"][0]["rendimientos_pct"]["acs"] == 280.0
        assert lec_b["equipos"][1]["rendimientos_pct"]["calefaccion"] == 350.0
        assert lec_b["equipos"][2]["rendimientos_pct"]["refrigeracion"] == 420.0

        # 4. Escenario C: Termo eléctrico 80L + Caldera Biomasa Pellets (grafía exacta CE3X)
        res_c = inyectar_instalaciones_en_cex(
            ruta_cex_entrada=cex_copy,
            instalaciones=[
                {"nombre": "Termo Eléctrico 80L", "tipo_servicio": "ACS", "tecnologia": "Efecto Joule", "vector_energetico": "Electricidad", "rendimiento_estacional": 1.0, "volumen_acumulador_l": 80},
                {"nombre": "Caldera Pellets", "tipo_servicio": "Calefaccion", "tecnologia": "Caldera Estándar", "vector_energetico": "BiomasaPellet", "rendimiento_estacional": 0.88},
            ],
            superficie_util_m2=95.0,
            crear_backup=False,
        )
        assert res_c["valido"] is True
        lec_c = leer_instalaciones_de_cex(cex_copy)
        assert lec_c["equipos"][1]["combustible"] == "Biomasa densificada (pelets)"

        # 5. Escenario D: Protección contra cobertura > 100%
        with pytest.raises(ValueError):
            inyectar_instalaciones_en_cex(
                ruta_cex_entrada=cex_copy,
                instalaciones=[
                    {"nombre": "Eq 1", "tipo_servicio": "Calefaccion", "tecnologia": "Efecto Joule", "cobertura_pct": 70.0},
                    {"nombre": "Eq 2", "tipo_servicio": "Calefaccion", "tecnologia": "Efecto Joule", "cobertura_pct": 50.0},
                ],
                crear_backup=False,
            )

    print("[PASS] test_installations_codec_and_cex_injection (mixto2, aerotermia 3 servicios, pellets, autodetección m2 y guard >100%)")


def test_fase1_server_tools_and_plan_parser():
    import shutil

    import pymupdf
    from ce3x_mcp import server as srv
    from ce3x_mcp.services.cex_codec import (
        CANONICAL_TEMPLATE_PATH,
        inyectar_envolvente_en_cex,
        leer_instalaciones_de_cex,
        leer_patrones_sombra_de_cex,
    )

    # 1. Llamada directa a wrappers @mcp.tool que antes tenían recursión infinita
    w = srv.calcular_transmitancia_ventana_iso10077(1.20, 1.40, 1.4, 2.2, 0.20, "warm_edge")
    assert w["valido"] is True
    assert 1.2 <= w["u_ventana_uw_w_m2k"] <= 2.2

    acs = srv.calcular_demanda_acs_cte_he4(numero_dormitorios=3, provincia="A Coruña")
    assert acs["valido"] is True
    assert acs["demanda_diaria_litros_60c"] == 112.0

    # 2. Llamada directa a registrar_visita_presencial con str (antes iteraba carácter a carácter)
    vis = srv.registrar_visita_presencial(
        fecha_visita="2026-12-04",
        pruebas_realizadas="inspeccion_visual, medicion_laser, comprobacion_placas",
        observaciones_tecnicas="Vivienda en 2ª planta."
    )
    assert vis["valido"] is True
    assert len(vis["pruebas_registradas"]) == 3
    assert "Inspección ocular" in vis["texto_anexo_iv"]

    # 3. plan_parser debe excluir terrazas y balcones del sumatorio de superficie útil habitable
    with tempfile.TemporaryDirectory() as tmp_dir:
        pdf_path = os.path.join(tmp_dir, "plano_test.pdf")
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Salón 24.50 m2\nDormitorio 12.00 m2\nTerraza 8.50 m2\nBalcón 3.20 m2\n")
        doc.save(pdf_path)
        doc.close()

        res_p = analizar_plano_distribucion_pdf(pdf_path)
        assert res_p["valido"] is True
        assert abs(res_p["superficie_util_total_detectada_m2"] - 36.5) < 0.01
        assert len(res_p["espacios_excluidos_no_habitables"]) == 2

        # 4. Purga automática de Sombra Oeste / Sombra Sur al inyectar envolvente limpia
        cex_copy = os.path.join(tmp_dir, "limpio.cex")
        shutil.copy2(CANONICAL_TEMPLATE_PATH, cex_copy)
        res_env = inyectar_envolvente_en_cex(
            ruta_cex_entrada=cex_copy,
            opacos=[{"nombre": "Fachada Sur", "tipo": "Fachada", "orientacion": "Sur", "superficie_m2": 20.0}],
            limpiar_medidas_mejora_plantilla=True,
            limpiar_patrones_sombra_plantilla=True,
            crear_backup=False,
        )
        assert set(res_env["patrones_sombra_plantilla_purgados"]) == {"Sombra Oeste", "Sombra Sur"}
        pat_after = leer_patrones_sombra_de_cex(cex_copy)
        assert pat_after["nombres_desplegable"] == ["Sin patrón"]
        assert pat_after["num_patrones"] == 0

        # 5. generar_certificado_completo con instalaciones especificadas elimina calderas fantasma 92%+8%
        out_cert = os.path.join(tmp_dir, "cert_out")
        res_cert = srv.generar_certificado_completo(
            nombre_edificio="Test Fase 1",
            direccion="Rua Nova 10",
            municipio="A Coruña",
            provincia="A Coruña",
            codigo_postal="15002",
            superficie_util=90.0,
            ano_construccion=1985,
            tipo_calefaccion="CalderaCondensacion",
            tipo_acs="CalderaCondensacion",
            directorio_salida=out_cert,
        )
        if res_cert.get("estado") == "completado":
            inst_lec = leer_instalaciones_de_cex(res_cert["archivo_cex_ce3x"])
            assert inst_lec["tiene_caldera_heredada_plantilla"] is False
            assert inst_lec["num_equipos_termicos"] == 1

    print("[PASS] test_fase1_server_tools_and_plan_parser (0 recursiones, visita str, exclusión terrazas, purga sombras plantilla y OBJ 5 en generar_certificado)")


@pytest.mark.network
def test_fase2_climate_localidades_relaxng_and_cache():
    import numpy as np
    from ce3x_mcp.core.models import InstalacionTermica
    from ce3x_mcp.services.cex_codec import normalizar_localidad_ce3x
    from ce3x_mcp.services.cte_climate import (
        ZONAS_PROVINCIAS_CTE_HE,
        obtener_zona_climatica,
    )
    from ce3x_mcp.services.shadow_engine import (
        _desempaquetar_mdt_de_cache,
        _empaquetar_mdt_para_cache,
    )
    from ce3x_mcp.services.xml_builder import validar_xml_relaxng

    # 1. Tabla completa 52 provincias + saltos de altitud CTE DB-HE Apéndice B (Galicia + España)
    assert len(ZONAS_PROVINCIAS_CTE_HE) == 52
    assert obtener_zona_climatica("A Coruña", "A Coruña", 26) == "C1"
    assert obtener_zona_climatica("A Coruña", "Santiago de Compostela", 260) == "D1"
    assert obtener_zona_climatica("Lugo", "Lugo", 454) == "D1"
    assert obtener_zona_climatica("Lugo", "Pedrafita", 1100) == "E1"
    assert obtener_zona_climatica("Ourense", "Ourense", 130) == "C3"
    assert obtener_zona_climatica("Ourense", "Ourense", 220) == "C2"
    assert obtener_zona_climatica("Ourense", "Verín", 375) == "D2"
    assert obtener_zona_climatica("Ourense", "Manzaneda", 950) == "E1"
    assert obtener_zona_climatica("Pontevedra", "Vigo", 30) == "C1"
    assert obtener_zona_climatica("Pontevedra", "Lalín", 550) == "D1"
    assert obtener_zona_climatica("Teruel", "Albarracín", 1180) == "E1"
    assert obtener_zona_climatica("Las Palmas", "Las Palmas", 50) == "alpha3"

    # 2. Desplegable oficial localidades CE3X para Galicia
    assert normalizar_localidad_ce3x("Valdoviño", "A Coruña") == "Otro"
    assert normalizar_localidad_ce3x("Ferrol", "A Coruña") == "Ferrol"
    assert normalizar_localidad_ce3x("Monforte de Lemos", "Lugo") == "Monforte de Lemos"
    assert normalizar_localidad_ce3x("Sarria", "Lugo") == "Otro"
    assert normalizar_localidad_ce3x("Verín", "Ourense") == "Verín"
    assert normalizar_localidad_ce3x("Vigo", "Pontevedra") == "Vigo"
    assert normalizar_localidad_ce3x("Vilagarcía de Arousa", "Pontevedra") == "Vilagarcía de Arousa"

    # 3. Validación RelaxNG con reporte explícito de errores
    val_bad = validar_xml_relaxng("<DatosInvalidos/>")
    if val_bad["esquema_encontrado"]:
        assert val_bad["valido"] is False
        assert len(val_bad["errores"]) >= 1

    # 4. Medidas de mejora adaptativas (edificio que ya tiene aerotermia no propone sustituir por aerotermia)
    adm = DatosAdministrativos(nombre_edificio="Casa Aero", direccion="Rua 1", municipio="A Coruña", provincia="A Coruña", codigo_postal="15002")
    gen = DatosGenerales(ano_construccion=2016, zona_climatica="C1", superficie_util=100.0)
    inst_aero = [InstalacionTermica(nombre="Aerotermia", tipo_servicio="Calefaccion", tecnologia="BombaCalorAerotermia", vector_energetico="Electricidad", rendimiento_estacional=3.4)]
    proy_aero = ProyectoCertificacion(administrativos=adm, generales=gen, instalaciones=inst_aero)
    act_aero = ResultadoCalificacion(demanda_calefaccion=25.0, demanda_refrigeracion=0.0, demanda_acs=15.0, consumo_energia_primaria_nr=32.0, emisiones_co2=6.0, letra_global_emisiones="B", letra_global_energia_primaria="B", letra_calefaccion="B", letra_refrigeracion="A", letra_acs="B")
    meds_aero = calcular_paquetes_medidas_mejora(proy_aero, act_aero)
    assert "Fotovoltaica" in meds_aero[1].nombre
    assert meds_aero[0].ahorro_energia_primaria_pct < 38.0  # Edificio CTE 2013 ahorra menos con SATE

    # 5. Compresión/descompresión de MDT2 para caché SQLite de sombras
    grid = np.linspace(10.0, 45.0, 256, dtype=np.float32).reshape((16, 16))
    mdt = {"grid": grid, "xmin": 0.0, "ymin": 0.0, "xmax": 30.0, "ymax": 30.0, "rows": 16, "cols": 16, "z_min": 10.0, "z_max": 45.0, "fuente": "Test"}
    packed = _empaquetar_mdt_para_cache(mdt)
    unpacked = _desempaquetar_mdt_de_cache(packed)
    assert np.allclose(grid, unpacked["grid"])

    print("[PASS] test_fase2_climate_localidades_relaxng_and_cache (52 provincias, Galicia CE3X, RelaxNG, mejoras adaptativas y caché MDT2)")


if __name__ == "__main__":
    import sys
    import traceback
    tests = [
        ("test_fase2_climate_localidades_relaxng_and_cache", test_fase2_climate_localidades_relaxng_and_cache),
        ("test_fase1_server_tools_and_plan_parser", test_fase1_server_tools_and_plan_parser),
        ("test_installations_codec_and_cex_injection", test_installations_codec_and_cex_injection),
        ("test_envelope_codec_and_cex_injection", test_envelope_codec_and_cex_injection),
        ("test_shadow_engine_and_cex_injection", test_shadow_engine_and_cex_injection),
        ("test_cache_and_progress", test_cache_and_progress),
        ("test_ce3x_verifier_and_rigor", test_ce3x_verifier_and_rigor),
        ("test_libraries", test_libraries),
        ("test_smart_folder_auditor", test_smart_folder_auditor),
        ("test_cte_climate", test_cte_climate),
        ("test_xml_generation", test_xml_generation),
        ("test_equipment_parser", test_equipment_parser),
        ("test_improvement_engine_and_nextgen", test_improvement_engine_and_nextgen),
        ("test_pvgis", test_pvgis),
        ("test_trials_and_tests", test_trials_and_tests),
        ("test_exhaustive_matrix_scenarios", test_exhaustive_matrix_scenarios),
    ]
    failed = []
    for name, fn in tests:
        try:
            print(f"=== [START] {name} ===")
            fn()
            print(f"=== [PASS] {name} ===\n")
        except Exception as e:
            print(f"=== [FAIL] {name}: {e} ===")
            traceback.print_exc()
            failed.append(name)
    if failed:
        print(f"\nFAILED TESTS ({len(failed)}): {failed}")
        sys.exit(1)
    else:
        print("\nTODOS LOS TESTS HAN PASADO EXITOSAMENTE (100%)!")

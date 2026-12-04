"""Pruebas unitarias v2.1.0: motor normativo oficial CTE DB-HE 4, DB-HS 3, Atlas DA DB-HE / 3 y primacía CTE."""

from __future__ import annotations

import ce3x_mcp.server as mcp_server
from ce3x_mcp.services.cte_normative_engine import (
    calcular_acs_cte_db_he4,
    calcular_puentes_termicos_da_db_he3,
    calcular_ventilacion_cte_db_hs3,
    factor_centralizacion_he4,
)


def test_cte_he4_vivienda_individual_y_bloque_mixto_sin_limites():
    # Caso Carballo 5ºB: 1 vivienda, 2 dormitorios -> 3 personas * 28 = 84 l/día exactos
    r1 = calcular_acs_cte_db_he4(numero_dormitorios=2, provincia="A Coruña", valor_excel_referencia_l_dia=84.0)
    assert r1["demanda_diaria_litros_60c"] == 84.0
    assert r1["ocupantes_calculo"] == 3.0
    assert r1["contraste_excel"]["conforme_cte"] is True

    # Caso discrepancia con Excel: prevalece siempre el CTE
    r_disc = calcular_acs_cte_db_he4(numero_dormitorios=2, provincia="A Coruña", valor_excel_referencia_l_dia=112.0)
    assert r_disc["demanda_diaria_litros_60c"] == 84.0
    assert r_disc["contraste_excel"]["conforme_cte"] is False

    # Bloque de 58 viviendas con 5 categorías distintas de dormitorios (supera límites de Excel) + centralizada
    # Personas: 6*1.5 + 18*3.0 + 24*4.0 + 8*5.0 + 2*6.0 = 9 + 54 + 96 + 40 + 12 = 211 personas
    # Demanda bruta = 211 * 28 = 5908 l/día; N=58 -> f_c = 0.80 -> 4726.4 l/día
    r_blq = calcular_acs_cte_db_he4(
        viviendas_por_dormitorios={"1": 6, "2": 18, "3": 24, "4": 8, "5": 2},
        es_instalacion_centralizada=True,
        provincia="A Coruña",
    )
    assert r_blq["numero_viviendas_total"] == 58
    assert r_blq["factor_centralizacion_fc"] == 0.80
    assert r_blq["demanda_diaria_litros_60c"] == 4726.4
    assert r_blq["contribucion_renovable_minima_cte_pct"] == 60
    assert factor_centralizacion_he4(120) == 0.70

    # Uso terciario (Hotel 4*, 100 camas -> 5500 l/día >= 5000 -> 70 % renovable)
    r_hot = calcular_acs_cte_db_he4(uso_terciario="hotel_4_estrellas", unidades_terciario=100, provincia="Málaga")
    assert r_hot["demanda_diaria_litros_60c"] == 5500.0
    assert r_hot["contribucion_renovable_minima_cte_pct"] == 70


def test_cte_hs3_ventilacion_vivienda_y_bloque_mixto():
    # Caso Carballo 5ºB: 2 dormitorios, 57.06 m², h=2.55 m -> q=24 l/s = 86.4 m³/h -> 0.5938 ren/h -> 0.59 ren/h
    r_car = calcular_ventilacion_cte_db_hs3(
        superficie_util_m2=57.06,
        altura_libre_m=2.55,
        numero_dormitorios=2,
        valor_excel_referencia_ren_h=0.59,
    )
    assert r_car["caudal_minimo_ls"] == 24.0
    assert abs(r_car["ventilacion_exacta_ren_h"] - 0.5938) < 0.001
    assert r_car["ventilacion_ce3x_ren_h"] == 0.59
    assert r_car["contraste_excel"]["conforme_cte"] is True

    # Bloque mixto de 24 viviendas (4 de 1D + 12 de 2D + 8 de 3D):
    # q = 4*14 + 12*24 + 8*33 = 56 + 288 + 264 = 608 l/s = 2188.8 m³/h
    r_blq = calcular_ventilacion_cte_db_hs3(
        superficie_util_m2=1800.0,
        altura_libre_m=2.60,
        viviendas_por_dormitorios={"1": 4, "2": 12, "3": 8},
    )
    assert r_blq["numero_viviendas_total"] == 24
    assert r_blq["caudal_minimo_ls"] == 608.0
    assert r_blq["ventilacion_ce3x_ren_h"] == 0.47


def test_atlas_da_db_he3_puentes_termicos_y_wrappers_mcp():
    r_cam = calcular_puentes_termicos_da_db_he3(
        ano_construccion=2004,
        posicion_aislamiento="aislamiento_camara",
        perimetro_forjado_m=15.0,
        perimetro_cubierta_m=15.0,
        longitud_pilares_m=10.2,
        longitud_jambas_m=28.0,
        longitud_dinteles_m=10.0,
        longitud_alfeizares_m=8.2,
        longitud_cajas_persiana_m=10.0,
    )
    r_sate = calcular_puentes_termicos_da_db_he3(
        ano_construccion=2004,
        posicion_aislamiento="aislamiento_exterior",
        perimetro_forjado_m=15.0,
        perimetro_cubierta_m=15.0,
        longitud_pilares_m=10.2,
        longitud_jambas_m=28.0,
        longitud_dinteles_m=10.0,
        longitud_alfeizares_m=8.2,
        longitud_cajas_persiana_m=10.0,
    )
    assert r_cam["valido"] is True
    assert len(r_cam["puentes_termicos_ce3x"]) == 7
    # SATE exterior reduce drásticamente las pérdidas lineales respecto a cámara interrumpida
    assert r_sate["perdida_total_puentes_termicos_w_k"] < r_cam["perdida_total_puentes_termicos_w_k"] * 0.35

    # Wrappers MCP directos en server.py
    w_acs = mcp_server.calcular_demanda_acs_cte_he4(numero_dormitorios=2, provincia="A Coruña")
    assert w_acs["demanda_diaria_litros_60c"] == 84.0
    w_vent = mcp_server.calcular_ventilacion_cte_hs3(superficie_util_m2=57.06, altura_libre_m=2.55, numero_dormitorios=2)
    assert w_vent["ventilacion_ce3x_ren_h"] == 0.59
    w_pt = mcp_server.calcular_puentes_termicos_atlas_cte(ano_construccion=2004, perimetro_forjado_m=12.0, longitud_pilares_m=5.1)
    assert w_pt["valido"] is True and w_pt["num_encuentros"] == 2

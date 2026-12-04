"""Pruebas unitarias v1.9.0: serialización gramatical OBJ 2/OBJ 3, imágenes embebidas y sombras por fachada + sombras propias."""

from __future__ import annotations

import base64
import io
import pickle
from pathlib import Path

from ce3x_mcp.services.cex_codec import (
    CANONICAL_TEMPLATE_PATH,
    guardar_fichero_cex_completo,
    leer_datos_proyecto_de_cex,
    localizar_objetos_top_level_cex,
)
from ce3x_mcp.services.project_header_codec import (
    normalizar_titulacion_ce3x,
)
from ce3x_mcp.services.shadow_engine import (
    _crear_mdt_plano,
    calcular_horizonte_sombras_360,
    calcular_matriz_48_sectores_ce3x,
    resolver_punto_observador_fachada,
)
from PIL import Image


def _crear_png_prueba(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (400, 300)) -> Path:
    im = Image.new("RGB", size, color)
    im.save(path, format="PNG")
    return path


def test_obj2_obj3_gramatical_sin_herencias_pamplona(tmp_path: Path):
    foto_fachada = _crear_png_prueba(tmp_path / "fachada.png", (18, 77, 94), (600, 400))
    plano_sit = _crear_png_prueba(tmp_path / "situacion.png", (116, 150, 80), (500, 320))
    out_cex = tmp_path / "proyecto_v190.cex"

    guardar_fichero_cex_completo(
        ruta_salida=str(out_cex),
        nombre_edificio="Vivienda Prueba Carballo 5B",
        direccion="Rúa Cemiterio Vello, 11-15 - 5ºB",
        municipio="Carballo",
        provincia="A Coruña",
        codigo_postal="15100",
        ano_construccion=2004,
        superficie_util=57.06,
        altura_libre=2.55,
        zona_climatica="C1",
        referencia_catastral="5541224NH2854S0108YQ",
        nombre_tecnico="Técnico Prueba Colegiado",
        razon_social="Estudio Técnico S.L.U.",
        nif_tecnico="12345678Z",
        cif_empresa="B12345678",
        titulacion="Arquitecto Técnico",
        domicilio_tecnico="Rúa Profesional, 1",
        municipio_tecnico="Oleiros",
        provincia_tecnico="A Coruña",
        codigo_postal_tecnico="15173",
        telefono_tecnico="981000001",
        email_tecnico="tecnico@estudio.example",
        nombre_cliente="Propietario Ejemplo",
        tipo_edificio="Vivienda Individual",
        numero_plantas_habitables=1,
        plantas_sobre_rasante=6,
        plantas_bajo_rasante=1,
        demanda_acs_l_dia=84.0,
        masa_particiones="Ligera",
        ventilacion_ren_h=0.59,
        ruta_imagen_edificio=str(foto_fachada),
        ruta_plano_situacion=str(plano_sit),
        generar_plano_pnoa=False,
    )

    assert out_cex.exists()
    raw = out_cex.read_bytes()
    chunks, usa_crlf = localizar_objetos_top_level_cex(raw)
    assert usa_crlf is True
    assert len(chunks) == 15

    # Comparar imágenes contra la plantilla original para garantizar 0 herencia de Pamplona
    raw_tpl = Path(CANONICAL_TEMPLATE_PATH).read_bytes()
    chunks_tpl, _ = localizar_objetos_top_level_cex(raw_tpl)
    obj3_tpl = pickle.loads(chunks_tpl[2], encoding="latin1")  # nosec B301
    obj2 = pickle.loads(chunks[1], encoding="latin1")  # nosec B301
    obj3 = pickle.loads(chunks[2], encoding="latin1")  # nosec B301

    assert len(obj2) == 29
    assert len(obj3) == 26

    # Verificar orden exacto en OBJ 2 (sin intercambios ni fugas de domicilio técnico al cliente)
    assert obj2[2] == "Carballo"
    assert obj2[3] == "A Coruña"
    assert obj2[10] == "Técnico Prueba Colegiado"
    assert obj2[11] == "Estudio Técnico S.L.U."
    assert obj2[16] == "Carballo"
    assert obj2[17] == "A Coruña"
    assert obj2[18] == "15100"
    assert obj2[19] == "12345678Z"
    assert obj2[20] == "B12345678"
    assert obj2[22] == "A Coruña"
    assert obj2[23] == "Oleiros"
    assert obj2[24] == "15173"
    assert obj2[25] == "Arquitectura técnica o aparejadores"
    assert obj2[26] == "Ninguna"
    assert obj2[28] == "ResidencialPrivado"

    # Verificar valores reales en OBJ 3
    assert obj3[0] == "NBE-CT-79_aPartir1998"
    assert obj3[2] == "A Coruña"
    assert obj3[3] == "Carballo"
    assert obj3[6] == "57.06"
    assert obj3[7] == "2.55"
    assert obj3[8] == "1"
    assert obj3[9] == "84"
    assert obj3[10] == "Ligera"
    assert obj3[16] == "0.59"
    assert obj3[19] == "2004"
    assert obj3[22] == "57.06"
    assert obj3[24] == "1"
    assert obj3[25] == "6"

    # Imágenes embebidas válidas, alto 134 px y distintas de Pamplona
    assert obj3[17] != obj3_tpl[17]
    assert obj3[18] != obj3_tpl[18]
    im17 = Image.open(io.BytesIO(base64.b64decode(obj3[17])))
    im18 = Image.open(io.BytesIO(base64.b64decode(obj3[18])))
    assert im17.size[1] == 134
    assert im18.size[1] == 134

    # Lectura estructurada vía leer_datos_proyecto_de_cex
    resumen = leer_datos_proyecto_de_cex(str(out_cex))
    assert resumen["valido"] is True
    assert resumen["datos_administrativos"]["nombre_tecnico"] == "Técnico Prueba Colegiado"
    assert resumen["datos_generales"]["demanda_acs_l_dia"] == "84"
    assert resumen["datos_generales"]["plantas_sobre_rasante"] == "6"


def test_obj2_municipio_otro_y_titulaciones():
    assert normalizar_titulacion_ce3x("Arquitecto Técnico") == "Arquitectura técnica o aparejadores"
    assert normalizar_titulacion_ce3x("Aparejador") == "Arquitectura técnica o aparejadores"
    assert normalizar_titulacion_ce3x("Arquitecto") == "Arquitectura"


def test_sombras_propias_edificio_en_L_por_fachada():
    """
    Edificio sintético en L:
    - Cuerpo principal: x=[0, 20], y=[0, 10], 6 plantas (19 m).
    - Ala saliente al Sur en el extremo Este: x=[12, 20], y=[-12, 0], 6 plantas (19 m).
    Al observar desde la fachada Sur del cuerpo principal (y=0, x=0..12), el ala saliente
    al Sureste debe proyectar una sombra propia intensa (> 45°), mientras que con
    `incluir_sombras_propias=False` desaparece por completo.
    """
    rc = "TESTLBUILDING1"
    parts = [
        {
            "id": "BU.TESTLBUILDING1.part1",
            "refcat": rc,
            "floors": 6,
            "height_m": 19.0,
            "centroid": (10.0, 5.0),
            "ring": [(0.0, 0.0), (20.0, 0.0), (20.0, 10.0), (0.0, 10.0), (0.0, 0.0)],
            "holes": [],
        },
        {
            "id": "BU.TESTLBUILDING1.part2",
            "refcat": rc,
            "floors": 6,
            "height_m": 19.0,
            "centroid": (16.0, -6.0),
            "ring": [(12.0, -12.0), (20.0, -12.0), (20.0, 0.0), (12.0, 0.0), (12.0, -12.0)],
            "holes": [],
        },
    ]
    mdt = _crear_mdt_plano(-100.0, -100.0, 100.0, 100.0, z_const=0.0)

    # Observador en la fachada Sur retraída del ala principal (x=6, y=-0.35), planta 1 (obs_z=4.5 m)
    prof_con_propias = calcular_horizonte_sombras_360(
        obs_x=6.0,
        obs_y=-0.35,
        obs_z=4.5,
        mdt=mdt,
        building_parts=parts,
        exclude_refcat=rc,
        max_dist_m=100.0,
        incluir_sombras_propias=True,
        facade_normal=(0.0, -1.0),
    )
    prof_sin_propias = calcular_horizonte_sombras_360(
        obs_x=6.0,
        obs_y=-0.35,
        obs_z=4.5,
        mdt=mdt,
        building_parts=parts,
        exclude_refcat=rc,
        max_dist_m=100.0,
        incluir_sombras_propias=False,
        facade_normal=(0.0, -1.0),
    )

    assert prof_con_propias["sombras_propias_detectadas"] is True
    assert prof_con_propias["max_elev_sombra_propia_deg"] > 45.0
    assert prof_con_propias["sectors"]["Sureste (-68° a -22°)"]["elev_max_deg"] > 45.0
    assert prof_con_propias["sectors"]["Sureste (-68° a -22°)"]["obstaculo_dominante"]["es_sombra_propia"] is True
    # Hemisferio trasero (Norte) debe permanecer en 0° sin auto-bloqueo del propio muro
    idx_norte = prof_con_propias["az_degs"].index(180)
    assert prof_con_propias["elev_total"][idx_norte] == 0.0

    assert prof_sin_propias["sombras_propias_detectadas"] is False
    assert prof_sin_propias["max_elev_sombra_propia_deg"] == 0.0

    mat48 = calcular_matriz_48_sectores_ce3x(prof_con_propias["poligonos_ce3x"], es_canarias=False)
    assert len(mat48) == 48
    assert max(mat48) >= 50


def test_resolver_observador_patio_interior_y_fachada_exterior():
    """Verifica el posicionamiento en fachada exterior y en patio interior (gml:interior hole)."""
    rc = "TESTPATIO00001"
    outer = [(0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0), (0.0, 0.0)]
    hole = [(10.0, 10.0), (10.0, 20.0), (20.0, 20.0), (20.0, 10.0), (10.0, 10.0)]
    parts = [
        {
            "id": "BU.TESTPATIO00001.part1",
            "refcat": rc,
            "floors": 5,
            "height_m": 16.0,
            "centroid": (15.0, 15.0),
            "ring": outer,
            "holes": [hole],
        }
    ]
    mdt = _crear_mdt_plano(-50.0, -50.0, 80.0, 80.0, z_const=0.0)

    # Fachada exterior Oeste: debe situarse fuera del borde x=0 (obs_x < 0)
    obs_oeste = resolver_punto_observador_fachada(15.0, 15.0, parts, rc, fachada_observador="Oeste", planta_observador=2)
    assert obs_oeste["resuelto_en_huella"] is True
    assert obs_oeste["obs_x"] < 0.0
    assert obs_oeste["facade_normal"][0] < -0.9

    # Fachada de patio mirando al Sur: debe situarse en el lado Norte del patio (y ≈ 19.65) mirando hacia y=10
    obs_patio = resolver_punto_observador_fachada(15.0, 15.0, parts, rc, fachada_observador="Patio_Sur", planta_observador=2)
    assert obs_patio["resuelto_en_huella"] is True
    assert obs_patio["es_patio"] is True
    assert 10.0 < obs_patio["obs_x"] < 20.0
    assert 18.5 < obs_patio["obs_y"] < 20.0
    assert obs_patio["facade_normal"][1] < -0.9

    # El muro opuesto del patio (a 10 m de distancia, +8.5 m de altura relativa) arroja sombra propia ~40°
    prof_patio = calcular_horizonte_sombras_360(
        obs_x=obs_patio["obs_x"],
        obs_y=obs_patio["obs_y"],
        obs_z=7.5,
        mdt=mdt,
        building_parts=parts,
        exclude_refcat=rc,
        incluir_sombras_propias=True,
        facade_normal=obs_patio["facade_normal"],
    )
    assert prof_patio["sombras_propias_detectadas"] is True
    assert prof_patio["sectors"]["Sur (-22° a +22°)"]["elev_max_deg"] > 35.0

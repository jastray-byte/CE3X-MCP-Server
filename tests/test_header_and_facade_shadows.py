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


def test_imagen_exif_transpose_vertical(tmp_path):
    """Verifica que imagen_archivo_a_b64_ce3x corrige la orientación EXIF (Orientation=6 -> vertical)."""
    import base64
    import io
    from PIL import Image

    from ce3x_mcp.services.project_header_codec import imagen_archivo_a_b64_ce3x

    img_path = tmp_path / "fachada_movil.jpg"
    im = Image.new("RGB", (400, 200), (20, 80, 120))
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90 CW / 270 CCW to become 200x400 portrait
    im.save(img_path, format="JPEG", exif=exif.tobytes())

    b64 = imagen_archivo_a_b64_ce3x(str(img_path))
    raw_png = base64.b64decode(b64)
    with Image.open(io.BytesIO(raw_png)) as out_im:
        w, h = out_im.size
    assert h == 134
    assert w < h  # Tras exif_transpose debe ser vertical (w < h)


def test_actualizar_datos_proyecto_en_cex_preserva_envolvente_e_instalaciones(tmp_path):
    """Verifica actualización quirúrgica de OBJ 2/OBJ 3 y sincronización de superficie en OBJ 5."""
    from PIL import Image

    from ce3x_mcp.server import actualizar_datos_proyecto_en_cex
    from ce3x_mcp.services.cex_codec import (
        guardar_fichero_cex_completo,
        leer_envolvente_de_cex,
        leer_instalaciones_de_cex,
    )

    cex_orig = tmp_path / "base_1d.cex"
    cex_clon = tmp_path / "clon_3d.cex"
    foto_path = tmp_path / "fachada.jpg"
    Image.new("RGB", (300, 200), (100, 140, 80)).save(foto_path, format="JPEG")

    guardar_fichero_cex_completo(
        ruta_salida=str(cex_orig),
        nombre_edificio="Vivienda 1D",
        direccion="Calle Mayor 10 - 1D",
        municipio="A Coruña",
        provincia="A Coruña",
        codigo_postal="15002",
        ano_construccion=1937,
        superficie_util=60.0,
        altura_libre=2.90,
        referencia_catastral="1234567NJ4083S0001AA",
        nombre_cliente="Cliente Anterior",
        telefono_cliente="600111222",
        email_cliente="anterior@example.com",
        ventilacion_ren_h=0.41,
        demanda_acs_l_dia=84.0,
        generar_plano_pnoa=False,
        opacos=[{"nombre": "Fachada Sur", "tipo": "Fachada", "orientacion": "Sur", "superficie_m2": 12.0}],
        instalaciones=[{"nombre": "Termo", "tipo_servicio": "ACS", "tecnologia": "Efecto Joule", "vector_energetico": "Electricidad", "rendimiento_estacional": 1.0}],
    )

    res = actualizar_datos_proyecto_en_cex(
        ruta_cex_entrada=str(cex_orig),
        ruta_cex_salida=str(cex_clon),
        nombre_edificio="Vivienda 3D",
        direccion="Calle Mayor 10 - 3D",
        referencia_catastral="1234567NJ4083S0007BB",
        limpiar_datos_cliente=True,
        superficie_util_m2=55.92,
        altura_libre_m=2.50,
        ventilacion_ren_h=0.36,
        demanda_acs_l_dia=42.0,
        ruta_imagen_edificio=str(foto_path),
    )

    assert res["valido"] is True
    assert res["datos_administrativos"]["nombre_edificio"] == "Vivienda 3D"
    assert res["datos_administrativos"]["referencias_catastrales"] == ["1234567NJ4083S0007BB"]
    assert res["datos_administrativos"]["nombre_cliente"] == ""
    assert res["datos_generales"]["superficie_util_m2"] == "55.92"
    assert res["datos_generales"]["altura_libre_m"] == "2.5"
    assert res["datos_generales"]["ventilacion_ren_h"] == "0.36"
    assert res["datos_generales"]["demanda_acs_l_dia"] == "42"
    assert res["datos_generales"]["imagen_edificio_b64_len"] > 100

    env = leer_envolvente_de_cex(str(cex_clon))
    assert env["num_cerramientos_opacos"] == 1
    assert env["opacos"][0]["nombre"] == "Fachada Sur"

    inst = leer_instalaciones_de_cex(str(cex_clon))
    assert inst["num_equipos_termicos"] == 1
    assert inst["equipos"][0]["cobertura_m2_pct"]["acs"] == ["55.92", "100"]


def test_reportar_progreso_seguro_en_hilo_anyio():
    """Verifica que reportar_progreso_seguro despacha desde hilo trabajador anyio sin asyncio.run."""
    import anyio
    from ce3x_mcp.server import reportar_progreso_seguro

    events = []

    class FakeFastMCPContext:
        session = object()

        async def report_progress(self, progress, total, message):
            await anyio.sleep(0)
            events.append((progress, total, message))

    ctx = FakeFastMCPContext()

    async def runner():
        await anyio.to_thread.run_sync(reportar_progreso_seguro, ctx, 40, 100, "En hilo anyio")

    anyio.run(runner)
    assert events == [(40, 100, "En hilo anyio")]


def test_tablas_u_oficiales_ce3x_y_auditoria_coherencia(tmp_path):
    """Verifica tablas U/masa oficiales de CE3X v3.2 por banda/zona y la auditoría de coherencia."""
    from PIL import Image

    from ce3x_mcp.server import auditar_coherencia_cex
    from ce3x_mcp.services.cex_codec import CANONICAL_TEMPLATE_PATH, guardar_fichero_cex_completo
    from ce3x_mcp.services.envelope_codec import obtener_u_masa_defecto_ce3x

    # 1. Tablas oficiales Manual Fundamentos Técnicos CE3X v3.2
    assert obtener_u_masa_defecto_ce3x(1937, "Fachada", "C1") == (2.38, 168.0)
    assert obtener_u_masa_defecto_ce3x(1937, "Cubierta", "C1", "Cubierta plana") == (2.17, 344.0)
    assert obtener_u_masa_defecto_ce3x(1937, "Cubierta", "C1", "Cubierta inclinada") == (2.63, 180.0)
    assert obtener_u_masa_defecto_ce3x(1937, "Suelo", "C1", "aire") == (2.50, 50.0)
    assert obtener_u_masa_defecto_ce3x(1995, "Fachada", "C1") == (1.60, 200.0)
    assert obtener_u_masa_defecto_ce3x(1995, "Fachada", "D1") == (1.40, 200.0)
    assert obtener_u_masa_defecto_ce3x(2010, "Fachada", "C1") == (0.73, 200.0)
    assert obtener_u_masa_defecto_ce3x(2016, "Cubierta", "C1") == (0.23, 344.0)

    # 2. Auditoría sobre plantilla base debe detectar calderas fantasma 92%+8% y Pamplona
    audit_tpl = auditar_coherencia_cex(CANONICAL_TEMPLATE_PATH)
    assert audit_tpl["valido"] is False
    assert any("92 % + 8 %" in e for e in audit_tpl["errores_criticos"])

    # 3. Proyecto coherente completo -> puntuación 100
    cex_ok = tmp_path / "coherente.cex"
    foto = tmp_path / "fachada.jpg"
    sit = tmp_path / "sit.png"
    Image.new("RGB", (400, 300), (40, 90, 110)).save(foto, format="JPEG")
    Image.new("RGB", (400, 300), (120, 140, 90)).save(sit, format="PNG")

    guardar_fichero_cex_completo(
        ruta_salida=str(cex_ok),
        nombre_edificio="Vivienda Test Coherente",
        direccion="Calle Real 10 - 3D",
        municipio="A Coruña",
        provincia="A Coruña",
        codigo_postal="15002",
        ano_construccion=1937,
        superficie_util=55.92,
        altura_libre=2.50,
        referencia_catastral="8731012NJ4083S0007HY",
        nombre_cliente="Comunidad Propietarios Test",
        ventilacion_ren_h=0.36,
        demanda_acs_l_dia=42.0,
        ruta_imagen_edificio=str(foto),
        ruta_plano_situacion=str(sit),
        generar_plano_pnoa=False,
        opacos=[
            {"nombre": "Fachada Sur", "tipo": "Fachada", "orientacion": "Sur", "superficie_m2": 15.0, "modo_obtencion": "Por defecto"},
            {"nombre": "Cubierta C1", "tipo": "Cubierta", "orientacion": "Horizontal", "superficie_m2": 55.92, "modo_obtencion": "Por defecto"},
        ],
        huecos=[{"nombre": "VS1", "cerramiento_asociado": "Fachada Sur", "ancho_m": 1.0, "alto_m": 1.2}],
        instalaciones=[{"nombre": "Equipo ACS", "tipo_servicio": "ACS", "tecnologia": "Caldera Estándar", "vector_energetico": "GLP", "rendimiento_estacional": 0.62, "cobertura_pct": 100.0}],
    )

    audit_ok = auditar_coherencia_cex(
        str(cex_ok),
        numero_dormitorios=1,
        num_locales_humedos=2,
        es_ultima_planta=True,
        es_planta_baja_o_sobre_enh=False,
    )
    assert audit_ok["valido"] is True
    assert audit_ok["puntuacion_coherencia"] == 100
    assert audit_ok["resumen_datos"]["volumen_habitable_m3"] == 139.8

    # 4. Detección de desviación en ventilación/ACS cuando se pasa otro nº de dormitorios
    audit_dev = auditar_coherencia_cex(str(cex_ok), numero_dormitorios=4, es_ultima_planta=True)
    assert any("CTE DB-HS 3" in w for w in audit_dev["advertencias_normativas"])
    assert any("CTE DB-HE 4" in w for w in audit_dev["advertencias_normativas"])

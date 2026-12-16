"""Pruebas rápidas 100% offline (con mocks de red): modularización, tipologías, XML seguro y MDT nacional."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image


def test_modular_reexports_backward_compatibility():
    from ce3x_mcp.services.cex_auditor import auditar_coherencia_de_cex as audit_new
    from ce3x_mcp.services.cex_codec import auditar_coherencia_de_cex as audit_compat
    from ce3x_mcp.services.folder_organizer import (
        clasificar_archivo_visita as cls_new,
        organizar_carpeta_visita as org_new,
    )
    from ce3x_mcp.services.smart_folder_auditor import (
        clasificar_archivo_visita as cls_compat,
        organizar_carpeta_visita as org_compat,
    )

    assert audit_new is audit_compat
    assert org_new is org_compat
    assert cls_new is cls_compat
    assert cls_new("caldera_gas.jpg") == "INSTALACIONES"


def test_tipologias_generalizadas_offline(tmp_path: Path, monkeypatch):
    import ce3x_mcp.server as mcp_server
    import ce3x_mcp.services.smart_folder_auditor as sfa
    from ce3x_mcp.services.cex_codec import leer_datos_proyecto_de_cex

    monkeypatch.setattr(
        sfa,
        "consultar_catastro_por_rc",
        lambda rc: {
            "valido": True,
            "referencia_catastral": rc,
            "direccion": "Rúa do Campo 12, Santiago de Compostela",
            "municipio": "Santiago de Compostela",
            "provincia": "Coruña, A",
            "codigo_postal": "15701",
            "ano_construccion": 1998,
            "superficie_construida_m2": 180.0,
            "unidades_constructivas": [],
        },
    )

    # Caso 1: Autodetección Unifamiliar desde notas de visita
    d_uni = tmp_path / "chalet"
    d_uni.mkdir()
    (d_uni / "NOTAS_VISITA.txt").write_text(
        "Vivienda unifamiliar aislada (chalet).\n"
        "Referencia Catastral: 2344201XK3724S0001LD\n"
        "Superficie util: 145 m2\n"
        "Altura libre: 2.75 m\n"
        "Calefaccion y ACS mediante bomba de calor aerotermia.\n",
        encoding="utf-8",
    )

    res_uni = mcp_server.certificar_desde_carpeta_visita(str(d_uni))
    assert res_uni["estado"] == "completado_exitoso"
    assert res_uni["calculo_oficial_ce3x_pendiente"] is True
    datos_cex = leer_datos_proyecto_de_cex(res_uni["entregables"]["proyecto_ce3x"])
    assert "Unifamiliar" in datos_cex["datos_generales"]["tipo_edificio"]

    # Caso 2: Tipología explícita PequenoTerciario (local comercial)
    d_ter = tmp_path / "local"
    d_ter.mkdir()
    (d_ter / "NOTAS_VISITA.txt").write_text(
        "Referencia Catastral: 2344201XK3724S0001LD\n"
        "Superficie util: 95 m2\n"
        "Altura libre: 3.10 m\n"
        "Climatizacion bomba de calor aerotermia.\n",
        encoding="utf-8",
    )
    res_ter = mcp_server.certificar_desde_carpeta_visita(str(d_ter), tipologia="PequenoTerciario")
    assert res_ter["estado"] == "completado_exitoso"
    datos_ter = leer_datos_proyecto_de_cex(res_ter["entregables"]["proyecto_ce3x"])
    assert "Terciario" in datos_ter["datos_generales"]["tipo_edificio"]


def test_mdt_nacional_ign_fallback_offline(monkeypatch):
    from ce3x_mcp.services import shadow_engine as se

    monkeypatch.setattr(
        se,
        "refcat_a_coordenadas_oficiales",
        lambda rc, usar_cache=True: {
            "refcat_14": rc[:14],
            "direccion": "Plaza Mayor 1, Madrid",
            "latitud": 40.4155,
            "longitud": -3.7074,
            "epsg_utm": 25830,
            "x_utm": 440000.0,
            "y_utm": 4474000.0,
            "es_canarias": False,
            "en_galicia": False,
        },
    )

    arr = np.full((16, 16), 652.5, dtype=np.float32)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="TIFF")
    tiff_bytes = buf.getvalue()

    class _FakeResp:
        content = tiff_bytes

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(se.requests, "get", lambda *a, **kw: _FakeResp())

    alt = se.obtener_altitud_terreno_rc("2344201XK3724S0001LD", usar_cache=False)
    assert alt["valido"] is True
    assert alt["altitud_m"] == 652.5
    assert "IGN" in alt["fuente"]

    # Cobertura Canarias (EPSG:4083 / Elevacion4083_5)
    monkeypatch.setattr(
        se,
        "refcat_a_coordenadas_oficiales",
        lambda rc, usar_cache=True: {
            "refcat_14": rc[:14],
            "direccion": "Avda. Tres de Mayo, Santa Cruz de Tenerife",
            "latitud": 28.4636,
            "longitud": -16.2518,
            "epsg_utm": 25828,
            "x_utm": 377400.0,
            "y_utm": 3149500.0,
            "es_canarias": True,
            "en_galicia": False,
        },
    )
    called_cov: list[str] = []

    def _fake_canarias_get(*args, **kwargs):
        called_cov.append(dict(kwargs.get("params") or []).get("coverageId", ""))
        return _FakeResp()

    monkeypatch.setattr(se.requests, "get", _fake_canarias_get)
    alt_can = se.obtener_altitud_terreno_rc("2344201CS7423N0001AA", usar_cache=False)
    assert alt_can["valido"] is True
    assert "Canarias" in alt_can["fuente"]
    assert called_cov == ["Elevacion4083_5"]


def test_patrones_sombras_por_fachada_dict_con_prefijo(monkeypatch):
    from ce3x_mcp.services import shadow_engine as se

    calls: list[dict] = []

    def _fake_real(**kwargs):
        calls.append(kwargs)
        nom = kwargs.get("nombre_patron") or f"Auto {kwargs.get('fachada_observador')}"
        etiqueta, _, _ = se._parsear_fachada_observador(kwargs.get("fachada_observador"))
        return {
            "valido": True,
            "fachada_observador": etiqueta,
            "patron_ce3x": {"nombre": nom, "poligonos": [], "matriz_48_sectores": [0] * 48},
            "carta_solar_png": kwargs.get("ruta_carta_solar_png"),
        }

    monkeypatch.setattr(se, "calcular_patron_sombras_real_desde_rc", _fake_real)

    res = se.calcular_patrones_sombras_por_fachadas_desde_rc(
        referencia_catastral="8731012NJ4083S0007HY",
        fachadas=[
            {"nombre": "Muro de fachada FS 1", "orientacion": "Sur", "planta_observador": 3},
            {"nombre": "Muro de fachada FS 2", "orientacion": "Sur", "planta_observador": 3},
            {"nombre": "Cubierta C 1", "orientacion": "Horizontal", "planta_observador": 4},
        ],
        planta_observador=3,
        prefijo_nombre="PSS sobre",
    )

    assert res["num_fachadas_calculadas"] == 3
    nombres = [p["nombre"] for p in res["patrones_ce3x"]]
    assert nombres == [
        "PSS sobre Muro de fachada FS 1",
        "PSS sobre Muro de fachada FS 2",
        "PSS sobre Cubierta C 1",
    ]
    assert [c["planta_observador"] for c in calls] == [3, 3, 4]
    assert [f["fachada_observador"] for f in res["fachadas"]] == ["Sur", "Sur", "Centro"]


def test_norte_sin_patron_en_certificar_carpeta(tmp_path: Path, monkeypatch):
    import ce3x_mcp.services.shadow_engine as se
    import ce3x_mcp.services.smart_folder_auditor as sfa
    from ce3x_mcp.services.cex_codec import leer_envolvente_de_cex, leer_patrones_sombra_de_cex

    carpeta = tmp_path / "piso_norte"
    carpeta.mkdir()

    monkeypatch.setattr(
        sfa,
        "auditar_carpeta_inmueble",
        lambda *a, **kw: {
            "valido": True,
            "directorio_entrega_certificado": str(carpeta / "CERTIFICADO"),
            "datos_faltantes_criticos": [],
            "datos_listos_para_ce3x": {
                "nombre_edificio": "Test Norte",
                "direccion": "Calle Prueba 1",
                "municipio": "A Coruña",
                "provincia": "A Coruña",
                "codigo_postal": "15002",
                "zona_climatica": "C1",
                "referencia_catastral": "8731012NJ4083S0007HY",
                "ano_construccion": 1985,
                "superficie_util": 60.0,
                "superficie_util_confirmada": True,
                "altura_libre": 2.50,
                "altura_libre_confirmada": True,
                "numero_dormitorios": 2,
                "tipo_calefaccion": "CalderaGasNatural",
                "tipo_acs": "CalderaGasNatural",
                "tipologia": "ViviendaBloque",
                "tipo_edificio_cex": "Vivienda dentro de un bloque",
                "orientaciones_fachadas": ["Sur", "Norte"],
                "opacos_dxf": [
                    {"nombre": "Muro Sur", "tipo": "Fachada", "orientacion": "Sur", "superficie_m2": 12.0},
                    {"nombre": "Muro Norte", "tipo": "Fachada", "orientacion": "Norte", "superficie_m2": 10.0},
                    {"nombre": "Cubierta", "tipo": "Cubierta", "subtipo": "inclinada", "superficie_m2": 60.0},
                ],
                "huecos_dxf": [
                    {"nombre": "Ventana Sur", "cerramiento_asociado": "Muro Sur", "orientacion": "Sur", "ancho_m": 1.2, "alto_m": 1.2},
                    {"nombre": "Ventana Norte", "cerramiento_asociado": "Muro Norte", "orientacion": "Norte", "ancho_m": 1.0, "alto_m": 1.0},
                ],
            },
        },
    )

    monkeypatch.setattr(
        se,
        "calcular_patron_sombras_real_desde_rc",
        lambda **kwargs: {
            "valido": True,
            "fachada_observador": se._parsear_fachada_observador(kwargs.get("fachada_observador"))[0],
            "patron_ce3x": {
                "nombre": kwargs.get("nombre_patron") or "Auto",
                "poligonos": [[0.0, 20.0, 10.0, 20.0, 10.0, 0.0, 0.0, 0.0]],
                "matriz_48_sectores": [0] * 48,
                "es_canarias": False,
            },
            "carta_solar_png": None,
        },
    )

    res = sfa.certificar_inmueble_desde_carpeta(
        ruta_carpeta=str(carpeta),
        incluir_sombras_reales=True,
        planta_observador=2,
        plantas_sobre_rasante=3,
    )
    assert res["estado"] == "completado_exitoso"
    cex_path = res["entregables"]["proyecto_ce3x"]
    som = leer_patrones_sombra_de_cex(cex_path)
    assert som["nombres_desplegable"] == [
        "Sin patrón",
        "PSS sobre Muro Sur",
        "PSS sobre Cubierta",
    ]
    env = leer_envolvente_de_cex(cex_path)
    op_pat = {o["nombre"]: o["patron_sombra"] for o in env["opacos"]}
    hu_pat = {h["nombre"]: h["patron_sombra"] for h in env["huecos"]}
    assert op_pat["Muro Sur"] == "PSS sobre Muro Sur"
    assert op_pat["Muro Norte"] == "Sin patrón"
    assert op_pat["Cubierta"] == "PSS sobre Cubierta"
    assert hu_pat["Ventana Sur"] == "PSS sobre Muro Sur"
    assert hu_pat["Ventana Norte"] == "Sin patrón"


def test_lidar_pnoa_enriquecimiento_y_salvaguardas():
    from ce3x_mcp.services import shadow_engine as se

    arr = np.full((40, 40), 15.2, dtype=np.float32)
    # Mitad Este (cols >= 20): vuelo antiguo con altura menor (10.0 m)
    arr[:, 20:] = 10.0
    mdsn = {
        "grid": arr,
        "xmin30": 440000.0,
        "ymin30": 4474000.0,
        "xmax30": 440100.0,
        "ymax30": 4474100.0,
        "rows": 40,
        "cols": 40,
        "epsg_src": 25830,
    }
    parts = [
        # Edificio 4 plantas cuya cubierta LiDAR (15.2 m) mejora la estimación Catastro (13.0 m)
        {
            "id": "b1",
            "refcat": "RC1",
            "floors": 4,
            "height_m": 13.0,
            "centroid": (440025.0, 4474050.0),
            "ring": [(440015, 4474040), (440035, 4474040), (440035, 4474060), (440015, 4474060), (440015, 4474040)],
            "holes": [],
        },
        # Edificio nuevo de 8 plantas (25 m) donde LiDAR antiguo solo veía 10.0 m -> debe conservar Catastro
        {
            "id": "b2",
            "refcat": "RC2",
            "floors": 8,
            "height_m": 25.0,
            "centroid": (440075.0, 4474050.0),
            "ring": [(440065, 4474040), (440085, 4474040), (440085, 4474060), (440065, 4474060), (440065, 4474040)],
            "holes": [],
        },
        # Anexo diminuto de patio de 1 planta (4 m) con sangrado 15.2 m -> debe conservar Catastro
        {
            "id": "b3",
            "refcat": "RC3",
            "floors": 1,
            "height_m": 4.0,
            "centroid": (440025.0, 4474020.0),
            "ring": [(440023, 4474018), (440027, 4474018), (440027, 4474022), (440023, 4474022), (440023, 4474018)],
            "holes": [],
        },
    ]
    n_upd = se.enriquecer_edificios_con_lidar_pnoa(
        parts, {"epsg_utm": 25830, "es_canarias": False}, 440000.0, 4474000.0, 440100.0, 4474100.0, mdsn=mdsn
    )
    assert n_upd == 1
    assert parts[0]["height_m"] == 15.2
    assert parts[0]["height_source"] == "PNOA-LiDAR (mdsn_e025)"
    assert parts[1]["height_m"] == 25.0
    assert parts[2]["height_m"] == 4.0


def test_posicion_relativa_dxf_evita_medianera_y_distingue_tramos():
    from ce3x_mcp.services import shadow_engine as se

    # Edificio propio en L con retranqueo trasero Este libre y medianera Este exterior adosada a vecino
    own_ring = [(0.0, 0.0), (12.0, 0.0), (12.0, 6.0), (8.0, 6.0), (8.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
    neigh_ring = [(12.0, 0.0), (22.0, 0.0), (22.0, 10.0), (12.0, 10.0), (12.0, 0.0)]
    parts = [
        {"id": "own", "refcat": "OWN14CHAR00000", "floors": 4, "height_m": 13.0, "centroid": (5.0, 4.5), "ring": own_ring, "holes": []},
        {"id": "nei", "refcat": "NEI14CHAR00000", "floors": 5, "height_m": 16.0, "centroid": (17.0, 5.0), "ring": neigh_ring, "holes": []},
    ]

    # Dos tramos Sur en distintas posiciones horizontales (Oeste vs Este de la fachada)
    p_fs1 = se.resolver_punto_observador_fachada(5.0, 4.5, parts, "OWN14CHAR00000", "Sur", planta_observador=3, posicion_relativa=[0.2, 0.0])
    p_fs2 = se.resolver_punto_observador_fachada(5.0, 4.5, parts, "OWN14CHAR00000", "Sur", planta_observador=3, posicion_relativa=[0.8, 0.0])
    assert p_fs1["resuelto_en_huella"] and p_fs2["resuelto_en_huella"]
    assert p_fs1["obs_x"] < 4.0 and p_fs2["obs_x"] > 8.0

    # Fachada Este: debe descartar x=12 (medianera cerrada con vecino) y elegir el retranqueo abierto x=8
    p_fe = se.resolver_punto_observador_fachada(5.0, 4.5, parts, "OWN14CHAR00000", "Este", planta_observador=3, posicion_relativa=[0.85, 0.85])
    assert p_fe["resuelto_en_huella"]
    assert 7.5 <= p_fe["obs_x"] <= 9.0
    assert 6.0 <= p_fe["obs_y"] <= 10.0

    # Vecino Oeste más bajo que la planta 3 (3 plantas, h=10 m <= 10.5+1.5): NO bloquea fachada Oeste
    parts_con_bajo_w = parts + [
        {"id": "low_w", "refcat": "LOWW14CHAR0000", "floors": 3, "height_m": 10.0, "centroid": (-5.0, 5.0), "ring": [(-10.0, 0.0), (0.0, 0.0), (0.0, 10.0), (-10.0, 10.0), (-10.0, 0.0)], "holes": []}
    ]
    p_fw = se.resolver_punto_observador_fachada(5.0, 4.5, parts_con_bajo_w, "OWN14CHAR00000", "Oeste", planta_observador=3, posicion_relativa=[0.0, 0.5])
    assert p_fw["facade_normal"][0] < -0.8
    assert p_fw["obs_x"] < 0.0


def test_subhuella_topologica_utm_y_marco_auxiliar_dxf(tmp_path: Path):
    from ce3x_mcp.services import shadow_engine as se
    from ce3x_mcp.services.dxf_envelope_parser import analizar_plano_dxf_envolvente

    # 1. Sub-huella topológica en bloque de 12 m E-O: vivienda Oeste+Sur de 6 m de ancho
    own_ring = [(0.0, 0.0), (12.0, 0.0), (12.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
    parts = [{"id": "own", "refcat": "OWN14CHAR00000", "floors": 4, "height_m": 13.0, "centroid": (6.0, 5.0), "ring": own_ring, "holes": []}]
    # Extremo derecho (u_rel=1.0) de una vivienda solo Oeste+Sur (ancho 6 m) NO debe irse a x=12, sino quedarse <= 6.0 m
    p_sub = se.resolver_punto_observador_fachada(
        6.0, 5.0, parts, "OWN14CHAR00000", "Sur", planta_observador=3,
        posicion_relativa=[0.9, 0.0],
        dimensiones_dxf_m=[6.0, 10.0],
        longitudes_por_orientacion={"Oeste": 7.0, "Sur": 6.0},
        marco_completo=False,
    )
    assert p_sub["ubicacion_origen"] == "subhuella_topologica_dxf"
    assert p_sub["obs_x"] <= 6.5

    # 2. DXF georreferenciado en UTM real
    p_utm = se.resolver_punto_observador_fachada(
        6.0, 5.0, parts, "OWN14CHAR00000", "Sur", planta_observador=3,
        punto_dxf_utm=[4.2, 0.0],
    )
    assert p_utm["ubicacion_origen"] == "dxf_utm_exacto"
    assert p_utm["obs_x"] == 4.2 and p_utm["obs_y"] < 0.0

    # 3. DXF con polilínea auxiliar EDIFICIO de 20x10 rodeando vivienda en mitad Oeste (0..10)
    dxf_p = tmp_path / "con_marco_aux.dxf"
    dxf_lines = [
        "0", "SECTION", "2", "ENTITIES",
        # Contorno completo del edificio (20x10 = 200 m2) en capa EDIFICIO
        "0", "LWPOLYLINE", "8", "EDIFICIO", "90", "4", "70", "1",
        "10", "0.0", "20", "0.0", "10", "20.0", "20", "0.0",
        "10", "20.0", "20", "10.0", "10", "0.0", "20", "10.0",
        # Vivienda en mitad Oeste (0..10, 0..10)
        "0", "TEXT", "8", "ENVOLVENTE", "10", "0.0", "20", "5.0", "1", "FO 1",
        "0", "TEXT", "8", "ENVOLVENTE", "10", "10.0", "20", "0.0", "1", "FS 1",
        "0", "TEXT", "8", "ENVOLVENTE", "10", "5.0", "20", "10.0", "1", "FN 1",
        "0", "ENDSEC", "0", "EOF",
    ]
    dxf_p.write_text("\n".join(dxf_lines), encoding="latin1")
    dxf_res = analizar_plano_dxf_envolvente(str(dxf_p))
    assert dxf_res["valido"] is True
    assert dxf_res["marco_referencia_dxf"] == "contorno_edificio_auxiliar"
    pos_fs1 = next(o["posicion_relativa_dxf"] for o in dxf_res["opacos_ce3x"] if o["codigo_dxf"] == "FS 1")
    # Como x=10 sobre marco 0..20, u_rel debe ser 0.50 (NO 1.00)
    assert abs(pos_fs1[0] - 0.5) < 0.02


def test_normalizacion_provincias_sin_espacio_y_subtipo_cubierta():
    from ce3x_mcp.services.cex_codec import normalizar_provincia_ce3x
    from ce3x_mcp.services.envelope_codec import construir_obj4_envolvente_ce3x

    assert normalizar_provincia_ce3x("Madrid") == "Madrid"
    assert normalizar_provincia_ce3x("Ávila") == "Ávila"
    obj4, _ = construir_obj4_envolvente_ce3x(
        opacos=[{"nombre": "Cubierta C 1", "tipo": "Cubierta", "subtipo": "inclinada", "superficie_m2": 55.79}],
        ano_construccion=1937,
        zona_climatica="C1",
    )
    assert obj4[0][0][9] == ["Cubierta inclinada"]
    assert obj4[0][0][10] == ""
    assert obj4[0][0][11] == ""


def test_medianera_len13_y_altura_desde_obj3(tmp_path: Path):
    from ce3x_mcp.services.cex_codec import (
        guardar_fichero_cex_completo,
        inyectar_envolvente_en_cex,
        leer_envolvente_de_cex,
    )

    cex_path = tmp_path / "test_med_alt.cex"
    guardar_fichero_cex_completo(
        ruta_salida=str(cex_path),
        nombre_edificio="Test Medianera",
        direccion="Calle Test 1",
        municipio="A Coruña",
        provincia="A Coruña",
        codigo_postal="15002",
        ano_construccion=1937,
        superficie_util=55.79,
        altura_libre=2.50,
        zona_climatica="C1",
        generar_plano_pnoa=False,
    )
    inyectar_envolvente_en_cex(
        ruta_cex_entrada=str(cex_path),
        opacos=[
            {"nombre": "Muro de fachada FS 1", "tipo": "Fachada", "orientacion": "Sur", "superficie_m2": 9.40},
            {"nombre": "Medianería MNO 1", "tipo": "Medianera", "longitud_m": 6.31, "altura_m": 2.50},
            {"nombre": "Cubierta C 1", "tipo": "Cubierta", "subtipo": "inclinada", "superficie_m2": 55.79},
        ],
        generar_pt_automaticos=True,
        ano_construccion=1937,
        crear_backup=False,
    )
    env = leer_envolvente_de_cex(str(cex_path))
    ops = {o["nombre"]: o for o in env["opacos"]}
    assert ops["Muro de fachada FS 1"]["longitud_m"] == 3.76
    assert ops["Muro de fachada FS 1"]["altura_m"] == 2.5
    assert ops["Medianería MNO 1"]["tipo"] == "Medianera"
    assert ops["Medianería MNO 1"]["contacto"] == "edificio"
    assert ops["Medianería MNO 1"]["transmitancia_u"] == 0.0
    assert "longitud_m" not in ops["Cubierta C 1"]
    pts_noms = [pt["nombre"] for pt in env["puentes_termicos"]]
    assert not any("MNO 1" in n for n in pts_noms)


def test_dxf_segmento_real_sin_cota_y_medianera_solapada(tmp_path: Path):
    from ce3x_mcp.services.dxf_envelope_parser import analizar_plano_dxf_envolvente

    dxf_p = tmp_path / "segmento_y_medianera.dxf"
    lines = [
        "0", "SECTION", "2", "ENTITIES",
        # Polígono interior útil con retranqueo Sur-Oeste (FO 1) de 0.83 m y fachada Oeste (FO 2) de 6.81 m
        "0", "LWPOLYLINE", "8", "04.CUBIERTAS", "90", "4", "70", "1",
        "10", "0.00", "20", "0.00",
        "10", "0.83", "20", "0.00",
        "10", "0.83", "20", "6.81",
        "10", "0.00", "20", "6.81",
        # Cota de fondo interior (2.82 m) que toca el mismo extremo que FO 1 (0,0) pero no es FO 1
        "0", "DIMENSION", "8", "_Cotas", "13", "0.00", "23", "0.00", "14", "2.82", "24", "0.00", "42", "2.82",
        # Cota real de FO 2 (6.81 m) y MNO 1 (6.31 m)
        "0", "DIMENSION", "8", "_Cotas", "13", "0.00", "23", "0.00", "14", "0.00", "24", "6.81", "42", "6.81",
        "0", "DIMENSION", "8", "_Cotas", "13", "0.83", "23", "6.81", "14", "7.14", "24", "6.81", "42", "6.31",
        "0", "MTEXT", "8", "COTAS", "10", "0.40", "20", "-0.40", "1", "FO 1",
        "0", "MTEXT", "8", "COTAS", "10", "-0.50", "20", "3.40", "1", "FO 2",
        "0", "MTEXT", "8", "COTAS", "10", "-0.50", "20", "4.00", "1", "MO 1",
        "0", "MTEXT", "8", "COTAS", "10", "4.00", "20", "7.20", "1", "MNO 1",
        "0", "MTEXT", "8", "04.CUBIERTAS", "10", "0.40", "20", "3.00", "1", "C 1",
        "0", "ENDSEC", "0", "EOF",
    ]
    dxf_p.write_text("\n".join(lines), encoding="latin1")
    res = analizar_plano_dxf_envolvente(str(dxf_p), altura_libre_defecto_m=2.50, norte_grados=90.0)
    ops = {o["codigo_dxf"]: o for o in res["opacos_ce3x"]}
    assert ops["FO 1"]["longitud_m"] == 0.83
    assert ops["FO 1"]["origen_medicion"] == "geometria_segmento_dxf"
    meds = {m["codigo_dxf"]: m for m in res["medianerias_dxf"]}
    assert meds["MO 1"]["solapada_con_fachada"] == "Fachada FO 2"
    assert "solapada_con_fachada" not in meds["MNO 1"]

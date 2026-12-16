"""
Módulo de codificación y mutación de archivos nativos de proyecto CE3X (.cex).
Preserva la estructura binaria exacta de 15 objetos y pickle protocolo 0 requerida
por el intérprete congelado de CE3X v3.2 (wxPython y Cython), eliminando todos los datos
fantasma de ejemplos (CENER, Pamplona, etc.) e inyectando con precisión milimétrica los
datos administrativos y térmicos del inmueble y técnico sin corromper la matriz de simulación.
"""

import io
import os
import pickle
import pickletools
import shutil
from collections.abc import Sequence
from typing import Any

from ce3x_mcp.services.envelope_codec import (
    AsciiStr,
    construir_obj4_envolvente_ce3x,
    dumps_ce3x_p0,
)
from ce3x_mcp.services.installations_codec import (
    construir_obj5_instalaciones_ce3x,
)
from ce3x_mcp.services.project_header_codec import (
    construir_obj2_datos_administrativos,
    construir_obj3_datos_generales,
    descargar_plano_situacion_pnoa_b64,
    imagen_archivo_a_b64_ce3x,
    normalizar_grado_proteccion_ce3x,
    normalizar_masa_particiones_ce3x,
    normalizar_tipo_edificio_ce3x,
    normalizar_titulacion_ce3x,
    normalizar_uso_edificio_ce3x,
    normativa_por_ano_ce3x,
)
from ce3x_mcp.services.technician_profile import obtener_perfil_tecnico

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CANONICAL_TEMPLATE_PATH = os.path.join(PACKAGE_DIR, "templates", "plantilla_coruna.cex")
FALLBACK_TEMPLATE_PATH = r"C:\Program Files (x86)\CE3Xv3.2\Ejemplos\2 Vivienda dentro de bloque.cex"

# Mapeo oficial de normalización de provincias de CE3X (Calculos/listados.pyd)
# Verificado directamente con la GUI oficial de CE3X v3.2 (52 provincias y ciudades autónomas)
PROVINCIAS_CE3X = {
    "A CORUÑA": "A Coruña",
    "A CORUNA": "A Coruña",
    "CORUÑA": "A Coruña",
    "CORUNA": "A Coruña",
    "LA CORUÑA": "A Coruña",
    "ALAVA": "Álava",
    "ÁLAVA": "Álava",
    "ARABA": "Álava",
    "ALBACETE": "Albacete",
    "ALICANTE": "Alicante",
    "ALACANT": "Alicante",
    "ALMERIA": "Almería",
    "ALMERÍA": "Almería",
    "ASTURIAS": "Asturias",
    "AVILA": "Ávila",
    "ÁVILA": "Ávila",
    "BADAJOZ": "Badajoz",
    "BARCELONA": "Barcelona",
    "BURGOS": "Burgos",
    "CACERES": "Cáceres",
    "CÁCERES": "Cáceres",
    "CADIZ": "Cádiz",
    "CÁDIZ": "Cádiz",
    "CANTABRIA": "Cantabria",
    "CASTELLON": "Castellón",
    "CASTELLÓN": "Castellón",
    "CASTELLO": "Castellón",
    "CEUTA": "Ceuta",
    "CIUDAD REAL": "Ciudad Real",
    "CORDOBA": "Córdoba",
    "CÓRDOBA": "Córdoba",
    "CUENCA": "Cuenca",
    "GIRONA": "Girona",
    "GERONA": "Girona",
    "GRANADA": "Granada",
    "GUADALAJARA": "Guadalajara",
    "GUIPUZCOA": "Guipúzcoa",
    "GUIPÚZCOA": "Guipúzcoa",
    "GIPUZKOA": "Guipúzcoa",
    "HUELVA": "Huelva",
    "HUESCA": "Huesca",
    "ILLES BALEARS": "Illes Balears",
    "BALEARES": "Illes Balears",
    "ISLAS BALEARES": "Illes Balears",
    "JAEN": "Jaén",
    "JAÉN": "Jaén",
    "LA RIOJA": "La Rioja",
    "RIOJA": "La Rioja",
    "LAS PALMAS": "Las Palmas",
    "LEON": "León",
    "LEÓN": "León",
    "LLEIDA": "Lleida",
    "LERIDA": "Lleida",
    "LÉRIDA": "Lleida",
    "LUGO": "Lugo",
    "MADRID": "Madrid",
    "MALAGA": "Málaga",
    "MÁLAGA": "Málaga",
    "MELILLA": "Melilla",
    "MURCIA": "Murcia",
    "NAVARRA": "Navarra",
    "NAFARROA": "Navarra",
    "OURENSE": "Ourense",
    "ORENSE": "Ourense",
    "PALENCIA": "Palencia",
    "PONTEVEDRA": "Pontevedra",
    "SALAMANCA": "Salamanca",
    "SANTA CRUZ DE TENERIFE": "Santa Cruz de Tenerife",
    "TENERIFE": "Santa Cruz de Tenerife",
    "SEGOVIA": "Segovia",
    "SEVILLA": "Sevilla",
    "SORIA": "Soria",
    "TARRAGONA": "Tarragona",
    "TERUEL": "Teruel",
    "TOLEDO": "Toledo",
    "VALENCIA": "Valencia",
    "VALÈNCIA": "Valencia",
    "VALLADOLID": "Valladolid",
    "VIZCAYA": "Vizcaya",
    "BIZKAIA": "Vizcaya",
    "ZAMORA": "Zamora",
    "ZARAGOZA": "Zaragoza"
}

# Localidades predefinidas oficiales en los desplegables de CE3X por provincia (verificadas contra Calculos/listados.pyd)
# Cualquier municipio no incluido en la lista de su provincia figura en CE3X como "Otro"
LOCALIDADES_CE3X_POR_PROVINCIA = {
    "A Coruña": ["Arteixo", "Carballo", "A Coruña", "Ferrol", "Narón", "Oleiros", "Ribeira", "Santiago de Compostela", "Otro"],
    "Lugo": ["Lugo", "Monforte de Lemos", "Viveiro", "Otro"],
    "Ourense": ["A Rúa", "O Barco de Valdeorras", "Ourense", "Verín", "Otro"],
    "Pontevedra": ["A Estrada", "Cangas", "Lalín", "Marín", "Pontevedra", "Redondela", "Vigo", "Vilagarcía de Arousa", "Otro"],
    "Álava": ["Amurrio", "Llodio", "Salvatierra", "Vitoria-Gasteiz", "Otro"],
    "Albacete": ["Albacete", "Almansa", "Hellin", "Villarrobledo", "Otro"],
    "Asturias": ["Avilés", "Gijón", "Langreo", "Mieres", "Oviedo", "Siero", "Otro"],
    "Cantabria": ["Camargo", "Castro-Urdiales", "Santander", "Torrelavega", "Otro"],
    "León": ["Astorga", "León", "Ponferrada", "San Andrés del Rabanedo", "Otro"],
    "Madrid": ["Alcalá de Henares", "Alcobendas", "Alcorcón", "Aranjuez", "Collado Villalba", "Coslada", "Fuenlabrada", "Getafe", "Las Rozas de Madrid", "Leganés", "Madrid", "Majadahonda", "Móstoles", "Parla", "Pozuelo de Alarcón", "Rivas-Vaciamadrid", "San Sebastián de los Reyes", "Torrejón de Ardoz", "Valdemoro", "Otro"],
    "Barcelona": ["Badalona", "Barberá del Vallés", "Barcelona", "Castelldefels", "Cornellà de Llobregat", "Gavá", "Granollers", "Hospitalet de Llobregat", "Manresa", "Mataró", "Mollet del Vallés", "Moncada i Reixach", "Rubí", "Sabadell", "Sant Cugat del Vallès", "Santa Coloma de Gramenet", "Terrassa", "Vic", "Vilanova i la Geltrú", "Otro"],
    "Valencia": ["Alaquàs", "Aldaia", "Algemesí", "Alzira", "Burjassot", "Cullera", "Gandia", "Mislata", "Ontinyent", "Paterna", "Sagunto", "Sueca", "Torrent", "Valencia", "Xátiva", "Otro"],
    "Sevilla": ["Alcalá de Guadaira", "Carmona", "Dos Hermanas", "Écija", "Mairena del Aljarafe", "Morón de la Frontera", "Sevilla", "Utrera", "Otro"],
    "Málaga": ["Antequera", "Benalmádena", "Estepona", "Fuengirola", "Málaga", "Marbella", "Mijas", "Rincón de la Victoria", "Ronda", "Torremolinos", "Vélez-Málaga", "Otro"],
    "Zaragoza": ["Calatayud", "Utebo", "Zaragoza", "Otro"],
    "Vizcaya": ["Barakaldo", "Basauri", "Bilbao", "Durango", "Erandio", "Galdakao", "Getxo", "Portugalete", "Santurtzi", "Sestao", "Otro"],
    "Guipúzcoa": ["Donostia-San Sebastián", "Éibar", "Errenteria", "Irún", "Zarautz", "Otro"],
    "Navarra": ["Alsasua", "Barañáin", "Pamplona", "Tudela", "Otro"],
    "La Rioja": ["Alfaro", "Arnedo", "Calahorra", "Haro", "Logroño", "Otro"],
    "Illes Balears": ["Eivissa", "Inca", "Mahón", "Manacor", "Palma de Mallorca", "Otro"],
    "Las Palmas": ["Arrecife", "Arucas", "Galdar", "Las Palmas de Gran Canaria", "Telde", "Otro"],
    "Santa Cruz de Tenerife": ["Icod de los Vinos", "Puerto de la Cruz", "San Cristóbal de La Laguna", "Santa Cruz de Tenerife", "Otro"],
}

def normalizar_provincia_ce3x(nombre: str) -> str:
    """Devuelve el nombre de provincia con la grafía y espacios exactos requeridos por CE3X."""
    if not nombre:
        return "A Coruña"
    limpio = nombre.strip().upper()
    return PROVINCIAS_CE3X.get(limpio, nombre.strip())

def normalizar_localidad_ce3x(municipio: str, provincia: str) -> str:
    """
    Devuelve la localidad admitida en el desplegable Choice de CE3X.
    Si el municipio figura en la lista predefinida de la provincia, devuelve su grafía exacta.
    Si no figura entre los municipios principales predefinidos por CE3X, devuelve 'Otro'.
    """
    prov_norm = normalizar_provincia_ce3x(provincia).strip()
    mun_limpio = (municipio or "").strip()
    if prov_norm in LOCALIDADES_CE3X_POR_PROVINCIA:
        lista = LOCALIDADES_CE3X_POR_PROVINCIA[prov_norm]
        for loc in lista:
            if loc.lower() == mun_limpio.lower():
                return loc
        return "Otro"
    return mun_limpio

def leer_fichero_cex(ruta_archivo: str) -> list[Any]:
    """
    Lee un archivo nativo .cex de CE3X normalizando los saltos CRLF y resolviendo
    las dependencias de clases compiladas en Python 2.
    """
    with open(ruta_archivo, "rb") as f:
        raw = f.read()
    cleaned = raw.replace(b"\r\n", b"\n")
    stream = io.BytesIO(cleaned)
    unpickler = pickle.Unpickler(stream, encoding="latin1")  # nosec B301
    
    objetos = []
    while True:
        try:
            obj = unpickler.load()
            objetos.append(obj)
        except EOFError:
            break
        except Exception:
            break
    return objetos

def _reescalar_obj5_plantilla(chunk_obj5_lf: bytes, superficie_util: float) -> bytes:
    """Sincroniza de forma gramatical las superficies (92 % / 8 %) de las calderas de plantilla en OBJ 5."""
    try:
        obj5 = pickle.loads(chunk_obj5_lf, encoding="latin1")  # nosec B301
    except Exception:
        return chunk_obj5_lf
    if not isinstance(obj5, list):
        return chunk_obj5_lf
    sup1 = round(float(superficie_util) * 0.92, 2)
    sup2 = round(float(superficie_util) - sup1, 2)
    sup1_str = f"{sup1:.2f}".rstrip("0").rstrip(".")
    sup2_str = f"{sup2:.2f}".rstrip("0").rstrip(".")
    for blk in obj5[:6]:
        if not isinstance(blk, list):
            continue
        for eq in blk:
            if not (isinstance(eq, list) and len(eq) > 5 and isinstance(eq[5], list)):
                continue
            for pair in eq[5]:
                if isinstance(pair, list) and len(pair) >= 2:
                    if str(pair[0]).strip() in ("138.0", "138"):
                        pair[0] = sup1_str
                    elif str(pair[0]).strip() in ("12.0", "12"):
                        pair[0] = sup2_str
    return dumps_ce3x_p0(obj5, crlf=False)


def guardar_fichero_cex_completo(
    ruta_salida: str,
    nombre_edificio: str,
    direccion: str,
    municipio: str = "A Coruña",
    provincia: str = "A Coruña",
    codigo_postal: str = "15001",
    ano_construccion: int = 1982,
    superficie_util: float = 150.0,
    altura_libre: float = 2.6,
    zona_climatica: str = "C1",
    referencia_catastral: str = "",
    nombre_tecnico: str | None = None,
    nif_tecnico: str | None = None,
    cif_empresa: str | None = None,
    titulacion: str | None = None,
    colegio_profesional: str | None = None,
    numero_colegiado: str | None = None,
    domicilio_tecnico: str | None = None,
    municipio_tecnico: str | None = None,
    provincia_tecnico: str | None = None,
    codigo_postal_tecnico: str | None = None,
    telefono_tecnico: str | None = None,
    email_tecnico: str | None = None,
    razon_social: str | None = None,
    nombre_cliente: str | None = None,
    nif_cliente: str | None = None,
    direccion_cliente: str | None = None,
    municipio_cliente: str | None = None,
    provincia_cliente: str | None = None,
    codigo_postal_cliente: str | None = None,
    telefono_cliente: str | None = None,
    email_cliente: str | None = None,
    tipo_edificio: str = "Vivienda dentro de un bloque",
    tipologia: str | None = None,
    numero_plantas_habitables: int = 1,
    plantas_sobre_rasante: int = 1,
    plantas_bajo_rasante: int = 0,
    numero_viviendas: int = 1,
    demanda_acs_l_dia: float | None = None,
    masa_particiones: str = "Media",
    ventilacion_ren_h: float = 0.63,
    ensayo_estanqueidad: bool = False,
    n50_ren_h: float | None = None,
    superficie_calculo_cte: float | None = None,
    ruta_imagen_edificio: str | None = None,
    ruta_plano_situacion: str | None = None,
    generar_plano_pnoa: bool = True,
    normativa_forzada: str | None = None,
    uso_edificio: str | None = None,
    patrones_sombra: list[dict[str, Any]] | None = None,
    opacos: Sequence[dict[str, Any]] | None = None,
    huecos: Sequence[dict[str, Any]] | None = None,
    puentes_termicos: Sequence[dict[str, Any]] | None = None,
    generar_pt_automaticos: bool = True,
    instalaciones: Sequence[dict[str, Any]] | None = None,
    **kwargs
) -> str:
    """
    Genera un archivo de proyecto .cex 100 % compatible con CE3X v3.2 mediante serialización
    gramatical completa de OBJ 2 (Datos Administrativos) y OBJ 3 (Datos Generales) en pickle
    protocolo 0 Latin-1, sin mutaciones frágiles por índice de línea y sin heredar datos ni
    imágenes de Pamplona de la plantilla base.
    """
    template_path = CANONICAL_TEMPLATE_PATH if os.path.exists(CANONICAL_TEMPLATE_PATH) else FALLBACK_TEMPLATE_PATH
    if not os.path.exists(template_path):
        raise FileNotFoundError(f"Plantilla base CE3X no encontrada en {template_path}")

    with open(template_path, "rb") as f:
        raw_template = f.read()

    chunks, usa_crlf = localizar_objetos_top_level_cex(raw_template)

    # Cargar perfil de técnico persistente
    perfil = obtener_perfil_tecnico()
    tec_nom = (nombre_tecnico or perfil.get("nombre_tecnico", "Técnico Certificador Colegiado")).strip()
    tec_nif = (nif_tecnico or perfil.get("nif_tecnico", "00000000T")).strip()
    tec_cif = (cif_empresa or perfil.get("cif_empresa") or tec_nif).strip()
    tec_tit = (titulacion or perfil.get("titulacion", "Arquitectura técnica o aparejadores")).strip()
    tec_dir = (domicilio_tecnico or perfil.get("domicilio", "Domicilio Profesional")).strip()
    tec_mun = (municipio_tecnico or perfil.get("municipio", municipio)).strip()
    tec_prov = (provincia_tecnico or perfil.get("provincia", provincia)).strip()
    tec_cp = (codigo_postal_tecnico or perfil.get("codigo_postal", codigo_postal)).strip()
    tec_tel = (telefono_tecnico or perfil.get("telefono", "981000000")).strip()
    tec_email = (email_tecnico or perfil.get("email", "tecnico@certificador.es")).strip()
    tec_empresa = (razon_social or perfil.get("razon_social", tec_nom)).strip()

    cli_nom = (nombre_cliente or "").strip()
    grado_prot = kwargs.get("grado_proteccion", "Ninguna")

    # Imágenes embebidas reales (OBJ 3[17] edificio y OBJ 3[18] plano situación)
    img_edif_b64: str | None = None
    if ruta_imagen_edificio and os.path.exists(ruta_imagen_edificio):
        img_edif_b64 = imagen_archivo_a_b64_ce3x(ruta_imagen_edificio)

    plano_sit_b64: str | None = None
    if ruta_plano_situacion and os.path.exists(ruta_plano_situacion):
        plano_sit_b64 = imagen_archivo_a_b64_ce3x(ruta_plano_situacion, alto_px=134, ancho_max_px=240)
    elif generar_plano_pnoa and referencia_catastral and len(referencia_catastral.strip()) >= 14:
        plano_sit_b64 = descargar_plano_situacion_pnoa_b64(referencia_catastral.strip())

    # Construir y serializar OBJ 2 (Datos Administrativos, 29 elementos)
    obj2 = construir_obj2_datos_administrativos(
        nombre_edificio=nombre_edificio,
        direccion=direccion,
        municipio=municipio,
        provincia=provincia,
        codigo_postal=codigo_postal,
        referencia_catastral=referencia_catastral,
        nombre_tecnico=tec_nom,
        nif_tecnico=tec_nif,
        cif_empresa=tec_cif,
        titulacion=tec_tit,
        domicilio_tecnico=tec_dir,
        municipio_tecnico=tec_mun,
        provincia_tecnico=tec_prov,
        codigo_postal_tecnico=tec_cp,
        telefono_tecnico=tec_tel,
        email_tecnico=tec_email,
        razon_social=tec_empresa,
        nombre_cliente=cli_nom,
        direccion_cliente=direccion_cliente,
        municipio_cliente=municipio_cliente,
        provincia_cliente=provincia_cliente,
        codigo_postal_cliente=codigo_postal_cliente,
        telefono_cliente=telefono_cliente,
        email_cliente=email_cliente,
        grado_proteccion=grado_prot,
        uso_edificio=uso_edificio,
        tipo_edificio=tipo_edificio,
        normalizar_provincia_fn=normalizar_provincia_ce3x,
        normalizar_localidad_fn=normalizar_localidad_ce3x,
    )

    # Construir y serializar OBJ 3 (Datos Generales, 26 elementos)
    obj3 = construir_obj3_datos_generales(
        ano_construccion=ano_construccion,
        tipo_edificio=tipo_edificio,
        provincia=provincia,
        municipio=municipio,
        zona_climatica=zona_climatica,
        superficie_util=superficie_util,
        altura_libre=altura_libre,
        numero_plantas_habitables=numero_plantas_habitables,
        plantas_sobre_rasante=plantas_sobre_rasante,
        plantas_bajo_rasante=plantas_bajo_rasante,
        numero_viviendas=numero_viviendas,
        demanda_acs_l_dia=demanda_acs_l_dia,
        masa_particiones=masa_particiones,
        ventilacion_ren_h=ventilacion_ren_h,
        ensayo_estanqueidad=ensayo_estanqueidad,
        n50_ren_h=n50_ren_h,
        superficie_calculo_cte=superficie_calculo_cte,
        imagen_edificio_b64=img_edif_b64,
        plano_situacion_b64=plano_sit_b64,
        normativa_forzada=normativa_forzada,
        normalizar_provincia_fn=normalizar_provincia_ce3x,
        normalizar_localidad_fn=normalizar_localidad_ce3x,
    )

    chunks[1] = dumps_ce3x_p0(obj2, crlf=False)
    chunks[2] = dumps_ce3x_p0(obj3, crlf=False)

    # Si no se inyectan instalaciones propias, sincronizar superficies de plantilla en OBJ 5
    if not instalaciones and superficie_util and len(chunks) > 4:
        chunks[4] = _reescalar_obj5_plantilla(chunks[4], float(superficie_util))

    nuevo_lf = b"".join(chunks)
    resultado_bytes = nuevo_lf.replace(b"\n", b"\r\n") if usa_crlf else nuevo_lf
    os.makedirs(os.path.dirname(os.path.abspath(ruta_salida)), exist_ok=True)
    with open(ruta_salida, "wb") as f:
        f.write(resultado_bytes)

    if patrones_sombra:
        inyectar_patrones_sombra_en_cex(
            ruta_cex_entrada=ruta_salida,
            patrones_nuevos=patrones_sombra,
            ruta_cex_salida=ruta_salida,
            crear_backup=False,
        )

    if opacos:
        inyectar_envolvente_en_cex(
            ruta_cex_entrada=ruta_salida,
            opacos=opacos,
            huecos=huecos,
            puentes_termicos=puentes_termicos,
            generar_pt_automaticos=generar_pt_automaticos,
            ano_construccion=ano_construccion,
            ruta_cex_salida=ruta_salida,
            limpiar_medidas_mejora_plantilla=True,
            crear_backup=False,
        )

    if instalaciones:
        inyectar_instalaciones_en_cex(
            ruta_cex_entrada=ruta_salida,
            instalaciones=instalaciones,
            superficie_util_m2=superficie_util,
            ruta_cex_salida=ruta_salida,
            limpiar_medidas_mejora_plantilla=True,
            crear_backup=False,
        )

    return ruta_salida


def _encode_ce3x_p0_str(s: str) -> bytes:
    """Codifica un string exactamente como Python 2.7 pickle protocolo 0 de CE3X v3.2."""
    cleaned = str(s).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
    return b"V" + cleaned.encode("latin1", errors="replace")


def serialize_obj10_ce3x(patrones: list[list[Any]]) -> bytes:
    """
    Serializa el Objeto 10 (lista de patrones de sombra) de forma idéntica byte a byte
    al formato Python 2.7 / pickle protocolo 0 que espera CE3X v3.2.
    Cada elemento es: [nombre: str, poligonos: List[List[float]], matriz48: List[int], es_canarias: bool].
    """
    if not patrones:
        return b"(lp0\r\n."
    lines: list[bytes] = [b"(lp0"]
    memo = 1
    for p_idx, pat in enumerate(patrones):
        nombre, poligonos, matriz48, es_canarias = pat[0], pat[1], pat[2], bool(pat[3])
        if len(matriz48) != 48:
            raise ValueError(f"La matriz de sombras del patrón '{nombre}' debe tener exactamente 48 enteros (tiene {len(matriz48)}).")
        prefix = b"(" if p_idx == 0 else b"aa("
        lines.append(prefix + f"lp{memo}".encode("ascii"))
        memo += 1
        lines.append(_encode_ce3x_p0_str(nombre))
        lines.append(f"p{memo}".encode("ascii"))
        memo += 1
        lines.append(f"a(lp{memo}".encode("ascii"))
        memo += 1
        if poligonos:
            for poly_idx, poly in enumerate(poligonos):
                ppref = b"(" if poly_idx == 0 else b"aa("
                lines.append(ppref + f"lp{memo}".encode("ascii"))
                memo += 1
                for v_idx, val in enumerate(poly):
                    vpref = b"F" if v_idx == 0 else b"aF"
                    lines.append(vpref + repr(float(val)).encode("ascii"))
            lines.append(f"aaa(lp{memo}".encode("ascii"))
        else:
            lines.append(f"a(lp{memo}".encode("ascii"))
        memo += 1
        for m_idx, mval in enumerate(matriz48):
            mpref = b"I" if m_idx == 0 else b"aI"
            val_clamped = max(0, min(100, int(round(mval))))
            lines.append(mpref + str(val_clamped).encode("ascii"))
        flag_bytes = b"I01" if es_canarias else b"I00"
        lines.append(b"aa" + flag_bytes)
    lines.append(b"aa.")
    return b"\r\n".join(lines)


def serialize_obj11_ce3x(nombres: list[str]) -> bytes:
    """
    Serializa el Objeto 11 (desplegable de nombres de patrones de sombra)
    exactamente como Python 2.7 / pickle protocolo 0 de CE3X v3.2.
    """
    if not nombres:
        return b"(lp0\r\n."
    lines: list[bytes] = [b"(lp0"]
    memo = 1
    for idx, nom in enumerate(nombres):
        pref = b"" if idx == 0 else b"a"
        lines.append(pref + _encode_ce3x_p0_str(nom))
        lines.append(f"p{memo}".encode("ascii"))
        memo += 1
    lines.append(b"a.")
    return b"\r\n".join(lines)


def _localizar_spans_sombras_en_cex(raw: bytes) -> tuple[int, int, int, int]:
    """
    Localiza los rangos de bytes exactos (start10, end10, start11, end11) de los Objetos 10 y 11
    en cualquier archivo .cex válido de CE3X v3.2 sin alterar ningún otro objeto.
    """
    idx_sin_patron = raw.rfind(b"VSin patr")
    if idx_sin_patron == -1:
        raise ValueError("No se encontró el bloque de patrones de sombra ('Sin patrón') en el archivo .cex.")

    # OBJ 11 comienza en el '(lp0' inmediatamente anterior a 'VSin patr'
    start11 = raw.rfind(b"(lp0", 0, idx_sin_patron)
    if start11 == -1:
        raise ValueError("No se pudo localizar el inicio del Objeto 11 (nombres de patrones) en el .cex.")

    # OBJ 11 termina en el primer '.' tras idx_sin_patron (el fin de objeto pickle protocolo 0)
    dot11 = raw.find(b".", idx_sin_patron)
    if dot11 == -1:
        raise ValueError("No se pudo localizar el delimitador final del Objeto 11 en el .cex.")
    end11 = dot11 + 1

    # OBJ 10 termina justo antes de start11 (en el '.' que precede a '(lp0') y comienza en el '(lp0' anterior
    end10 = start11
    start10 = raw.rfind(b"(lp0", 0, end10)
    if start10 == -1:
        raise ValueError("No se pudo localizar el inicio del Objeto 10 (geometría de sombras) en el .cex.")

    return start10, end10, start11, end11


def leer_patrones_sombra_de_cex(ruta_cex: str) -> dict[str, Any]:
    """Lee únicamente los Objetos 10 y 11 (patrones de sombra) de un archivo .cex sin cargar el resto."""
    with open(ruta_cex, "rb") as f:
        raw = f.read()
    start10, end10, start11, end11 = _localizar_spans_sombras_en_cex(raw)
    obj10 = pickle.loads(raw[start10:end10].replace(b"\r\n", b"\n"), encoding="latin1")  # nosec B301
    obj11 = pickle.loads(raw[start11:end11].replace(b"\r\n", b"\n"), encoding="latin1")  # nosec B301
    return {
        "patrones": obj10,
        "nombres_desplegable": obj11,
        "num_patrones": len(obj10),
    }


def inyectar_patrones_sombra_en_cex(
    ruta_cex_entrada: str,
    patrones_nuevos: list[dict[str, Any]],
    ruta_cex_salida: str | None = None,
    crear_backup: bool = True,
) -> dict[str, Any]:
    """
    Inyecta uno o varios patrones de sombras reales en los Objetos 10 y 11 de cualquier archivo
    .cex de CE3X v3.2, preservando intactos byte a byte los Objetos 1 a 9 y 12 a 15.

    Cada diccionario de `patrones_nuevos` debe contener:
    - nombre (str): Nombre del patrón en CE3X (ej. 'Entorno Real 8134709 P2').
    - poligonos (List[List[float]]): Cuadriláteros [az1, el1, az2, el2, az2, 0.0, az1, 0.0].
    - matriz_48_sectores (List[int]): 48 enteros (0..100%) de sombreamiento solar.
    - es_canarias (bool, opcional): False para Península/Baleares, True para Canarias.
    """
    if not os.path.exists(ruta_cex_entrada):
        raise FileNotFoundError(f"Archivo .cex de entrada no encontrado: {ruta_cex_entrada}")
    if not patrones_nuevos:
        raise ValueError("Debe proporcionar al menos un patrón de sombra para inyectar.")

    with open(ruta_cex_entrada, "rb") as f:
        raw = f.read()

    start10, end10, start11, end11 = _localizar_spans_sombras_en_cex(raw)
    obj10_actual: list[list[Any]] = pickle.loads(raw[start10:end10].replace(b"\r\n", b"\n"), encoding="latin1")  # nosec B301
    obj11_actual: list[str] = pickle.loads(raw[start11:end11].replace(b"\r\n", b"\n"), encoding="latin1")  # nosec B301

    if not obj11_actual or obj11_actual[0] != "Sin patrón":
        obj11_actual = ["Sin patrón"] + [n for n in obj11_actual if n != "Sin patrón"]

    nombres_inyectados: list[str] = []
    for p in patrones_nuevos:
        nom = str(p["nombre"]).strip()
        if not nom or nom == "Sin patrón":
            raise ValueError("El nombre del patrón de sombra no puede estar vacío ni ser 'Sin patrón'.")
        poligonos = [[float(v) for v in poly] for poly in p.get("poligonos", [])]
        matriz48 = [max(0, min(100, int(round(v)))) for v in p["matriz_48_sectores"]]
        es_canarias = bool(p.get("es_canarias", False))
        entrada_ce3x = [nom, poligonos, matriz48, es_canarias]

        # Reemplazar si ya existe un patrón con el mismo nombre; si no, añadir al final
        reemplazado = False
        for i, existing in enumerate(obj10_actual):
            if existing and str(existing[0]).strip() == nom:
                obj10_actual[i] = entrada_ce3x
                reemplazado = True
                break
        if not reemplazado:
            obj10_actual.append(entrada_ce3x)

        if nom not in obj11_actual:
            obj11_actual.append(nom)
        nombres_inyectados.append(nom)

    # Usar el mismo estilo de saltos de línea del fichero original (CE3X usa CRLF \r\n)
    usa_crlf = b"\r\n" in raw[:4096]
    bytes_obj10 = serialize_obj10_ce3x(obj10_actual)
    bytes_obj11 = serialize_obj11_ce3x(obj11_actual)
    if not usa_crlf:
        bytes_obj10 = bytes_obj10.replace(b"\r\n", b"\n")
        bytes_obj11 = bytes_obj11.replace(b"\r\n", b"\n")

    nuevo_raw = raw[:start10] + bytes_obj10 + bytes_obj11 + raw[end11:]

    destino = ruta_cex_salida or ruta_cex_entrada
    backup_path = None
    if crear_backup and os.path.abspath(destino) == os.path.abspath(ruta_cex_entrada):
        backup_path = ruta_cex_entrada + ".bak"
        shutil.copy2(ruta_cex_entrada, backup_path)

    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    with open(destino, "wb") as f:
        f.write(nuevo_raw)

    # Validación obligatoria de re-lectura (round-trip pickle protocol 0)
    verificacion = leer_patrones_sombra_de_cex(destino)
    for nom in nombres_inyectados:
        if nom not in verificacion["nombres_desplegable"]:
            raise RuntimeError(f"Error de verificación tras escribir el .cex: falta '{nom}' en OBJ 11.")

    return {
        "valido": True,
        "archivo_cex_salida": os.path.abspath(destino),
        "archivo_backup": os.path.abspath(backup_path) if backup_path else None,
        "patrones_inyectados": nombres_inyectados,
        "total_patrones_en_cex": verificacion["num_patrones"],
        "desplegable_ce3x": verificacion["nombres_desplegable"],
        "verificacion_pickle_p0_latin1": "OK",
    }


class _CE3XSafeUnpickler(pickle.Unpickler):
    """Unpickler seguro que deserializa clases compiladas de CE3X sin requerir sus .pyd."""

    def find_class(self, module: str, name: str) -> Any:
        try:
            return super().find_class(module, name)
        except Exception:
            class _CE3XProxy:
                _ce3x_class = f"{module}.{name}"

                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    self._args = args

                def __setstate__(self, state: Any) -> None:
                    if isinstance(state, dict):
                        self.__dict__.update(state)
                    else:
                        self._state = state

            return _CE3XProxy


def localizar_objetos_top_level_cex(raw: bytes) -> tuple[list[bytes], bool]:
    """
    Divide cualquier archivo .cex válido en sus 15 objetos pickle protocolo 0 independientes
    utilizando el parser gramatical oficial `pickletools.genops`.
    Devuelve `(lista_chunks_lf, usa_crlf)`.
    """
    usa_crlf = b"\r\n" in raw[:4096]
    lf = raw.replace(b"\r\n", b"\n")
    buf = io.BytesIO(lf)
    chunks: list[bytes] = []
    while buf.tell() < len(lf):
        start = buf.tell()
        found_stop = False
        for op, _arg, _pos in pickletools.genops(buf):
            if op.name == "STOP":
                chunks.append(lf[start : buf.tell()])
                found_stop = True
                break
        if not found_stop:
            break
    if len(chunks) < 11:
        raise ValueError(f"Archivo .cex inválido o truncado: solo se encontraron {len(chunks)} objetos pickle (se esperaban 15).")
    return chunks, usa_crlf


def leer_envolvente_de_cex(ruta_cex: str) -> dict[str, Any]:
    """
    Lee únicamente el Objeto 4 (Envolvente Térmica) de cualquier archivo .cex de CE3X v3.2
    y devuelve un resumen estructurado de cerramientos opacos, huecos y puentes térmicos.
    """
    if not os.path.exists(ruta_cex):
        raise FileNotFoundError(f"Archivo .cex no encontrado: {ruta_cex}")
    with open(ruta_cex, "rb") as f:
        raw = f.read()

    chunks, _ = localizar_objetos_top_level_cex(raw)
    obj4 = _CE3XSafeUnpickler(io.BytesIO(chunks[3]), encoding="latin1").load()
    opacos_raw = obj4[0] if len(obj4) > 0 else []
    huecos_raw = obj4[1] if len(obj4) > 1 else []
    pts_raw = obj4[2] if len(obj4) > 2 else []

    opacos = []
    for o in opacos_raw:
        if isinstance(o, list) and len(o) == 13 and str(o[-1]).strip().lower() == "edificio":
            opacos.append({
                "nombre": o[0],
                "tipo": "Medianera",
                "superficie_m2": float(o[2]) if o[2] else 0.0,
                "transmitancia_u": float(o[3]) if o[3] is not None else 0.0,
                "orientacion": "Adiabática",
                "patron_sombra": o[7] or "Sin patrón",
                "modo_obtencion": "Adiabática",
                "contacto": "edificio",
                "longitud_m": float(o[8]) if o[8] else None,
                "altura_m": float(o[9]) if o[9] else None,
            })
        elif isinstance(o, list) and len(o) >= 15:
            item_op: dict[str, Any] = {
                "nombre": o[0],
                "tipo": o[1],
                "superficie_m2": float(o[2]) if o[2] else 0.0,
                "transmitancia_u": float(o[3]) if o[3] is not None else None,
                "orientacion": o[5],
                "patron_sombra": o[7],
                "modo_obtencion": o[8],
                "contacto": o[-1],
            }
            if str(o[1]) in ("Fachada", "Cubierta") and o[10] and o[11]:
                item_op["longitud_m"] = float(o[10])
                item_op["altura_m"] = float(o[11])
            elif str(o[1]) == "Suelo" and o[-1] == "terreno" and o[12] and o[13]:
                item_op["longitud_m"] = float(o[12])
                item_op["altura_m"] = float(o[13])
            elif str(o[1]) == "Suelo" and o[-1] == "aire" and o[10] and o[11]:
                item_op["longitud_m"] = float(o[10])
                item_op["altura_m"] = float(o[11])
            opacos.append(item_op)

    huecos = []
    for h in huecos_raw:
        d = getattr(h, "__dict__", {})
        huecos.append({
            "nombre": d.get("descripcion", ""),
            "cerramiento_asociado": d.get("cerramientoAsociado", ""),
            "orientacion": d.get("orientacion", ""),
            "ancho_m": float(d["longitud"]) if d.get("longitud") else 0.0,
            "alto_m": float(d["altura"]) if d.get("altura") else 0.0,
            "multiplicador": int(d["multiplicador"]) if d.get("multiplicador") else 1,
            "superficie_m2": float(d["superficie"]) if d.get("superficie") else 0.0,
            "tipo_vidrio": d.get("tipoVidrio", ""),
            "tipo_marco": d.get("tipoMarco", ""),
            "u_vidrio": d.get("Uvidrio"),
            "g_vidrio": d.get("Gvidrio"),
            "u_marco": d.get("Umarco"),
            "porc_marco": d.get("porcMarco"),
            "patron_sombra": d.get("patronSombras", "Sin patrón"),
        })

    pts = []
    for pt in pts_raw:
        if isinstance(pt, list) and len(pt) >= 8:
            pts.append({
                "nombre": pt[0],
                "tipo": pt[2],
                "psi_w_mk": float(pt[3]) if pt[3] is not None else 0.0,
                "longitud_m": float(pt[4]) if pt[4] is not None else 0.0,
                "cerramiento_asociado": pt[7],
            })

    return {
        "valido": True,
        "archivo_cex": os.path.abspath(ruta_cex),
        "num_cerramientos_opacos": len(opacos),
        "num_huecos": len(huecos),
        "num_puentes_termicos": len(pts),
        "superficie_opacos_total_m2": round(sum(o["superficie_m2"] for o in opacos), 2),
        "superficie_huecos_total_m2": round(sum(h["superficie_m2"] for h in huecos), 2),
        "opacos": opacos,
        "huecos": huecos,
        "puentes_termicos": pts,
    }


def inyectar_envolvente_en_cex(
    ruta_cex_entrada: str,
    opacos: Sequence[dict[str, Any]],
    huecos: Sequence[dict[str, Any]] | None = None,
    puentes_termicos: Sequence[dict[str, Any]] | None = None,
    generar_pt_automaticos: bool = True,
    ano_construccion: int = 1982,
    ruta_cex_salida: str | None = None,
    limpiar_medidas_mejora_plantilla: bool = True,
    limpiar_patrones_sombra_plantilla: bool = True,
    crear_backup: bool = True,
) -> dict[str, Any]:
    """
    Inyecta una envolvente térmica real completa (cerramientos opacos, huecos y puentes térmicos)
    en el Objeto 4 de cualquier archivo .cex nativo de CE3X v3.2.

    Preserva intactos los Objetos 1-3, 5 y 8-15 (datos administrativos, generales, instalaciones,
    patrones de sombra, etc.). Si `limpiar_medidas_mejora_plantilla=True`, vacía OBJ 6 y OBJ 7[2]
    para eliminar cualquier medida de mejora heredada que referencie cerramientos antiguos.
    """
    if not os.path.exists(ruta_cex_entrada):
        raise FileNotFoundError(f"Archivo .cex de entrada no encontrado: {ruta_cex_entrada}")

    with open(ruta_cex_entrada, "rb") as f:
        raw = f.read()

    chunks, usa_crlf = localizar_objetos_top_level_cex(raw)

    # Leer zona climática desde OBJ 3[4], altura libre desde OBJ 3[7] y patrones de sombra en OBJ 11
    zona_climatica = "C1"
    altura_libre_obj3 = 2.6
    try:
        obj3_cur = pickle.loads(chunks[2], encoding="latin1")  # nosec B301
        if isinstance(obj3_cur, list):
            if len(obj3_cur) > 4 and str(obj3_cur[4]).strip():
                zona_climatica = str(obj3_cur[4]).strip().upper()
            if len(obj3_cur) > 7 and str(obj3_cur[7]).strip():
                altura_libre_obj3 = float(str(obj3_cur[7]).strip().replace(",", "."))
    except Exception:
        pass

    obj11_disponibles: list[str] = ["Sin patrón"]
    try:
        obj11_loaded = pickle.loads(chunks[10], encoding="latin1")  # nosec B301
        if isinstance(obj11_loaded, list) and obj11_loaded:
            obj11_disponibles = [str(x) for x in obj11_loaded]
    except Exception:
        pass

    obj4_nuevo, resumen_env = construir_obj4_envolvente_ce3x(
        opacos=opacos,
        huecos=huecos,
        puentes_termicos=puentes_termicos,
        generar_pt_automaticos=generar_pt_automaticos,
        ano_construccion=ano_construccion,
        patrones_disponibles=obj11_disponibles,
        zona_climatica=zona_climatica,
        altura_libre_defecto=altura_libre_obj3,
    )

    chunks[3] = dumps_ce3x_p0(obj4_nuevo, crlf=False)

    medidas_limpiadas = False
    if limpiar_medidas_mejora_plantilla and len(chunks) >= 7:
        chunks[5] = b"(lp0\n."
        try:
            obj7 = pickle.loads(chunks[6], encoding="latin1")  # nosec B301
            if isinstance(obj7, list) and len(obj7) >= 3:
                obj7[2] = []
                chunks[6] = dumps_ce3x_p0(obj7, crlf=False)
        except Exception:
            pass
        medidas_limpiadas = True

    patrones_plantilla_purgados: list[str] = []
    if limpiar_patrones_sombra_plantilla and medidas_limpiadas and len(chunks) >= 11:
        refs_usadas = {str(o[7]) for o in obj4_nuevo[0] if len(o) > 7}
        refs_usadas.update(str(h.state.get("patronSombras", "Sin patrón")) for h in obj4_nuevo[1])
        patrones_fantasma = {"Sombra Oeste", "Sombra Sur"}
        try:
            obj10_cur = pickle.loads(chunks[9], encoding="latin1")  # nosec B301
            obj11_cur = pickle.loads(chunks[10], encoding="latin1")  # nosec B301
            if isinstance(obj10_cur, list) and isinstance(obj11_cur, list):
                a_purgar = {p for p in patrones_fantasma if p not in refs_usadas and p in obj11_cur}
                if a_purgar:
                    obj10_limpio = [pat for pat in obj10_cur if not (pat and str(pat[0]) in a_purgar)]
                    obj11_limpio = [nom for nom in obj11_cur if str(nom) not in a_purgar]
                    if not obj11_limpio or obj11_limpio[0] != "Sin patrón":
                        obj11_limpio = ["Sin patrón"] + [n for n in obj11_limpio if n != "Sin patrón"]
                    chunks[9] = serialize_obj10_ce3x(obj10_limpio).replace(b"\r\n", b"\n")
                    chunks[10] = serialize_obj11_ce3x(obj11_limpio).replace(b"\r\n", b"\n")
                    patrones_plantilla_purgados = sorted(a_purgar)
        except Exception:
            pass

    nuevo_lf = b"".join(chunks)
    nuevo_raw = nuevo_lf.replace(b"\n", b"\r\n") if usa_crlf else nuevo_lf

    destino = ruta_cex_salida or ruta_cex_entrada
    backup_path = None
    if crear_backup and os.path.abspath(destino) == os.path.abspath(ruta_cex_entrada):
        backup_path = ruta_cex_entrada + ".bak"
        shutil.copy2(ruta_cex_entrada, backup_path)

    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    with open(destino, "wb") as f:
        f.write(nuevo_raw)

    # Verificación obligatoria de integridad de los 15 objetos pickle tras escribir
    with open(destino, "rb") as f:
        raw_check = f.read()
    chunks_check, _ = localizar_objetos_top_level_cex(raw_check)
    u_check = _CE3XSafeUnpickler(io.BytesIO(raw_check.replace(b"\r\n", b"\n")), encoding="latin1")
    num_cargados = 0
    while True:
        try:
            u_check.load()
            num_cargados += 1
        except EOFError:
            break

    if num_cargados != len(chunks_check):
        raise RuntimeError(f"Error de verificación tras escribir el .cex: cargados {num_cargados}/{len(chunks_check)} objetos.")

    lectura = leer_envolvente_de_cex(destino)
    return {
        "valido": True,
        "archivo_cex_salida": os.path.abspath(destino),
        "archivo_backup": os.path.abspath(backup_path) if backup_path else None,
        "tamano_bytes": len(raw_check),
        "objetos_pickle_verificados": num_cargados,
        "medidas_mejora_plantilla_limpiadas": medidas_limpiadas,
        "patrones_sombra_plantilla_purgados": patrones_plantilla_purgados,
        "resumen_envolvente": resumen_env,
        "verificacion_lectura": {
            "num_cerramientos_opacos": lectura["num_cerramientos_opacos"],
            "num_huecos": lectura["num_huecos"],
            "num_puentes_termicos": lectura["num_puentes_termicos"],
            "superficie_opacos_total_m2": lectura["superficie_opacos_total_m2"],
            "superficie_huecos_total_m2": lectura["superficie_huecos_total_m2"],
        },
        "verificacion_pickle_p0_latin1": "OK",
    }


def leer_instalaciones_de_cex(ruta_cex: str) -> dict[str, Any]:
    """
    Lee únicamente el Objeto 5 (Instalaciones Térmicas) de cualquier archivo .cex de CE3X v3.2
    y detecta si persisten calderas heredadas de la plantilla base (92 % + 8 %).
    """
    if not os.path.exists(ruta_cex):
        raise FileNotFoundError(f"Archivo .cex no encontrado: {ruta_cex}")
    with open(ruta_cex, "rb") as f:
        raw = f.read()

    chunks, _ = localizar_objetos_top_level_cex(raw)
    obj5 = _CE3XSafeUnpickler(io.BytesIO(chunks[4]), encoding="latin1").load()

    def _parse_equipo(eq: list[Any], categoria: str) -> dict[str, Any]:
        cobs = eq[5] if len(eq) > 5 and isinstance(eq[5], list) else [["", ""], ["", ""], ["", ""]]
        rends = eq[2] if len(eq) > 2 and isinstance(eq[2], list) else ["", "", ""]
        return {
            "categoria": categoria,
            "nombre": eq[0] if len(eq) > 0 else "",
            "tipo_ce3x": eq[1] if len(eq) > 1 else "",
            "generador": eq[3] if len(eq) > 3 else "",
            "combustible": eq[4] if len(eq) > 4 else "",
            "rendimientos_pct": {"acs": rends[0], "calefaccion": rends[1], "refrigeracion": rends[2]},
            "cobertura_m2_pct": {"acs": cobs[0], "calefaccion": cobs[1], "refrigeracion": cobs[2]},
            "modo_rendimiento": eq[6] if len(eq) > 6 else "",
        }

    equipos: list[dict[str, Any]] = []
    for idx_blk, cat in [(0, "ACS"), (1, "Calefaccion"), (2, "Refrigeracion"), (3, "Climatizacion"), (4, "MixtoCalACS"), (5, "MixtoCalRefACS")]:
        if idx_blk < len(obj5) and isinstance(obj5[idx_blk], list):
            for eq in obj5[idx_blk]:
                if isinstance(eq, list):
                    equipos.append(_parse_equipo(eq, cat))

    tiene_herencia_plantilla = any("Caldera centralizada 2" in str(e.get("nombre", "")) for e in equipos)
    return {
        "valido": True,
        "archivo_cex": os.path.abspath(ruta_cex),
        "num_equipos_termicos": len(equipos),
        "equipos": equipos,
        "tiene_caldera_heredada_plantilla": tiene_herencia_plantilla,
    }


def inyectar_instalaciones_en_cex(
    ruta_cex_entrada: str,
    instalaciones: Sequence[dict[str, Any]],
    superficie_util_m2: float | None = None,
    ruta_cex_salida: str | None = None,
    limpiar_medidas_mejora_plantilla: bool = True,
    crear_backup: bool = True,
) -> dict[str, Any]:
    """
    Inyecta las instalaciones térmicas reales (Objeto 5) en cualquier archivo .cex de CE3X v3.2,
    eliminando las calderas heredadas de plantilla (92 % + 8 %) y preservando intactos los demás objetos.
    Si `superficie_util_m2` es None, la lee automáticamente del Objeto 3 (Datos Generales) del .cex.
    """
    if not os.path.exists(ruta_cex_entrada):
        raise FileNotFoundError(f"Archivo .cex de entrada no encontrado: {ruta_cex_entrada}")

    with open(ruta_cex_entrada, "rb") as f:
        raw = f.read()

    chunks, usa_crlf = localizar_objetos_top_level_cex(raw)

    # Autodetectar superficie útil real del Objeto 3 si no se especifica
    sup_final = float(superficie_util_m2) if superficie_util_m2 and float(superficie_util_m2) > 0 else None
    if sup_final is None:
        try:
            obj3 = pickle.loads(chunks[2], encoding="latin1")  # nosec B301
            if isinstance(obj3, list) and len(obj3) > 6 and obj3[6]:
                sup_final = float(str(obj3[6]).replace(",", "."))
        except Exception:
            pass
    if sup_final is None or sup_final <= 0:
        sup_final = 100.0

    obj5_nuevo, resumen_inst = construir_obj5_instalaciones_ce3x(
        instalaciones=instalaciones,
        superficie_util_m2=sup_final,
    )

    # Preservar iluminación/ventilación terciaria (índices 7..13) si ya existían en un .cex terciario
    try:
        obj5_actual = _CE3XSafeUnpickler(io.BytesIO(chunks[4]), encoding="latin1").load()
        if isinstance(obj5_actual, list) and len(obj5_actual) == 14:
            for k in range(7, 14):
                if obj5_actual[k]:
                    obj5_nuevo[k] = obj5_actual[k]
    except Exception:
        pass

    chunks[4] = dumps_ce3x_p0(obj5_nuevo, crlf=False)

    medidas_limpiadas = False
    if limpiar_medidas_mejora_plantilla and len(chunks) >= 7:
        chunks[5] = b"(lp0\n."
        try:
            obj7 = pickle.loads(chunks[6], encoding="latin1")  # nosec B301
            if isinstance(obj7, list) and len(obj7) >= 3:
                obj7[2] = []
                chunks[6] = dumps_ce3x_p0(obj7, crlf=False)
        except Exception:
            pass
        medidas_limpiadas = True

    nuevo_lf = b"".join(chunks)
    nuevo_raw = nuevo_lf.replace(b"\n", b"\r\n") if usa_crlf else nuevo_lf

    destino = ruta_cex_salida or ruta_cex_entrada
    backup_path = None
    if crear_backup and os.path.abspath(destino) == os.path.abspath(ruta_cex_entrada):
        backup_path = ruta_cex_entrada + ".bak"
        shutil.copy2(ruta_cex_entrada, backup_path)

    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    with open(destino, "wb") as f:
        f.write(nuevo_raw)

    # Verificación integral de los 15 objetos pickle
    with open(destino, "rb") as f:
        raw_check = f.read()
    chunks_check, _ = localizar_objetos_top_level_cex(raw_check)
    u_check = _CE3XSafeUnpickler(io.BytesIO(raw_check.replace(b"\r\n", b"\n")), encoding="latin1")
    num_cargados = 0
    while True:
        try:
            u_check.load()
            num_cargados += 1
        except EOFError:
            break
    if num_cargados != len(chunks_check):
        raise RuntimeError(f"Error de verificación tras inyectar OBJ 5: cargados {num_cargados}/{len(chunks_check)} objetos.")

    lectura = leer_instalaciones_de_cex(destino)
    return {
        "valido": True,
        "archivo_cex_salida": os.path.abspath(destino),
        "archivo_backup": os.path.abspath(backup_path) if backup_path else None,
        "superficie_util_aplicada_m2": sup_final,
        "tamano_bytes": len(raw_check),
        "objetos_pickle_verificados": num_cargados,
        "medidas_mejora_plantilla_limpiadas": medidas_limpiadas,
        "resumen_instalaciones": resumen_inst,
        "verificacion_lectura": {
            "num_equipos_termicos": lectura["num_equipos_termicos"],
            "tiene_caldera_heredada_plantilla": lectura["tiene_caldera_heredada_plantilla"],
        },
        "verificacion_pickle_p0_latin1": "OK",
    }

def leer_datos_proyecto_de_cex(ruta_cex: str) -> dict[str, Any]:
    """Lee OBJ 2 (Datos Administrativos) y OBJ 3 (Datos Generales) de un .cex en formato estructurado."""
    if not os.path.exists(ruta_cex):
        raise FileNotFoundError(f"Archivo .cex no encontrado: {ruta_cex}")
    with open(ruta_cex, "rb") as f:
        raw = f.read()
    chunks, _ = localizar_objetos_top_level_cex(raw)
    obj2 = pickle.loads(chunks[1], encoding="latin1")  # nosec B301
    obj3 = pickle.loads(chunks[2], encoding="latin1")  # nosec B301
    return {
        "valido": True,
        "archivo_cex": os.path.abspath(ruta_cex),
        "datos_administrativos": {
            "nombre_edificio": obj2[0] if len(obj2) > 0 else "",
            "direccion": obj2[1] if len(obj2) > 1 else "",
            "localidad": obj2[2] if len(obj2) > 2 else "",
            "provincia": obj2[3] if len(obj2) > 3 else "",
            "codigo_postal": obj2[14] if len(obj2) > 14 else "",
            "referencias_catastrales": obj2[15] if len(obj2) > 15 else [],
            "nombre_cliente": obj2[5] if len(obj2) > 5 else "",
            "localidad_cliente": obj2[16] if len(obj2) > 16 else "",
            "provincia_cliente": obj2[17] if len(obj2) > 17 else "",
            "codigo_postal_cliente": obj2[18] if len(obj2) > 18 else "",
            "nombre_tecnico": obj2[10] if len(obj2) > 10 else "",
            "razon_social": obj2[11] if len(obj2) > 11 else "",
            "nif_tecnico": obj2[19] if len(obj2) > 19 else "",
            "cif_empresa": obj2[20] if len(obj2) > 20 else "",
            "titulacion": obj2[25] if len(obj2) > 25 else "",
            "grado_proteccion": obj2[26] if len(obj2) > 26 else "Ninguna",
            "uso_edificio": obj2[28] if len(obj2) > 28 else "ResidencialPrivado",
        },
        "datos_generales": {
            "normativa": obj3[0] if len(obj3) > 0 else "",
            "tipo_edificio": obj3[1] if len(obj3) > 1 else "",
            "provincia": obj3[2] if len(obj3) > 2 else "",
            "localidad": obj3[3] if len(obj3) > 3 else "",
            "zona_climatica": obj3[4] if len(obj3) > 4 else "",
            "superficie_util_m2": obj3[6] if len(obj3) > 6 else "",
            "altura_libre_m": obj3[7] if len(obj3) > 7 else "",
            "plantas_habitables": obj3[8] if len(obj3) > 8 else "",
            "demanda_acs_l_dia": obj3[9] if len(obj3) > 9 else "",
            "masa_particiones": obj3[10] if len(obj3) > 10 else "",
            "ventilacion_ren_h": obj3[16] if len(obj3) > 16 else "",
            "ano_construccion": obj3[19] if len(obj3) > 19 else "",
            "superficie_cte_m2": obj3[22] if len(obj3) > 22 else "",
            "numero_viviendas": obj3[23] if len(obj3) > 23 else "",
            "plantas_bajo_rasante": obj3[24] if len(obj3) > 24 else "",
            "plantas_sobre_rasante": obj3[25] if len(obj3) > 25 else "",
            "imagen_edificio_b64_len": len(obj3[17]) if len(obj3) > 17 and isinstance(obj3[17], str) else 0,
            "plano_situacion_b64_len": len(obj3[18]) if len(obj3) > 18 and isinstance(obj3[18], str) else 0,
        },
    }


def _fmt_cex_num(val: float, decimales: int = 2) -> str:
    txt = f"{float(val):.{decimales}f}"
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
    return txt if txt else "0"


def _sincronizar_superficie_equipos_obj5(chunk_obj5_lf: bytes, sup_anterior: float | None, sup_nueva: float) -> bytes:
    """Actualiza en OBJ 5 las coberturas que cubrían el 100 % de la superficie útil anterior."""
    try:
        obj5 = pickle.loads(chunk_obj5_lf, encoding="latin1")  # nosec B301
    except Exception:
        return chunk_obj5_lf
    if not isinstance(obj5, list):
        return chunk_obj5_lf
    sup_nueva_str = _fmt_cex_num(sup_nueva, 2)
    modificado = False
    for blk in obj5[:6]:
        if not isinstance(blk, list):
            continue
        for eq in blk:
            if not (isinstance(eq, list) and len(eq) > 5 and isinstance(eq[5], list)):
                continue
            for pair in eq[5]:
                if isinstance(pair, list) and len(pair) >= 2:
                    pct_txt = str(pair[1]).strip().replace(",", ".")
                    try:
                        pct_val = float(pct_txt)
                    except ValueError:
                        pct_val = -1.0
                    if abs(pct_val - 100.0) <= 0.1:
                        pair[0] = sup_nueva_str
                        modificado = True
                    elif sup_anterior is not None and sup_anterior > 0:
                        try:
                            s_old = float(str(pair[0]).strip().replace(",", "."))
                            if abs(s_old - sup_anterior) <= 0.05:
                                pair[0] = sup_nueva_str
                                modificado = True
                        except ValueError:
                            pass
    return dumps_ce3x_p0(obj5, crlf=False) if modificado else chunk_obj5_lf


def actualizar_datos_proyecto_de_cex(
    ruta_cex_entrada: str,
    ruta_cex_salida: str | None = None,
    nombre_edificio: str | None = None,
    direccion: str | None = None,
    municipio: str | None = None,
    provincia: str | None = None,
    codigo_postal: str | None = None,
    referencia_catastral: str | list[str] | None = None,
    nombre_cliente: str | None = None,
    contacto_cliente: str | None = None,
    direccion_cliente: str | None = None,
    municipio_cliente: str | None = None,
    provincia_cliente: str | None = None,
    codigo_postal_cliente: str | None = None,
    telefono_cliente: str | None = None,
    email_cliente: str | None = None,
    limpiar_datos_cliente: bool = False,
    aplicar_perfil_tecnico: bool = False,
    grado_proteccion: str | None = None,
    uso_edificio: str | None = None,
    ano_construccion: int | None = None,
    tipo_edificio: str | None = None,
    zona_climatica: str | None = None,
    superficie_util_m2: float | None = None,
    altura_libre_m: float | None = None,
    numero_plantas_habitables: int | None = None,
    plantas_sobre_rasante: int | None = None,
    plantas_bajo_rasante: int | None = None,
    numero_viviendas: int | None = None,
    demanda_acs_l_dia: float | None = None,
    masa_particiones: str | None = None,
    ventilacion_ren_h: float | None = None,
    superficie_calculo_cte_m2: float | None = None,
    ruta_imagen_edificio: str | None = None,
    ruta_plano_situacion: str | None = None,
    generar_plano_pnoa: bool = False,
    normativa_forzada: str | None = None,
    sincronizar_superficie_obj5: bool = True,
    crear_backup: bool = True,
) -> dict[str, Any]:
    """
    Actualiza selectivamente OBJ 2 (Datos Administrativos) y OBJ 3 (Datos Generales) en cualquier
    archivo nativo .cex de CE3X v3.2 preservando intactos la envolvente (OBJ 4), instalaciones (OBJ 5)
    y demás objetos del proyecto.
    """
    if not os.path.exists(ruta_cex_entrada):
        raise FileNotFoundError(f"Archivo .cex de entrada no encontrado: {ruta_cex_entrada}")

    with open(ruta_cex_entrada, "rb") as f:
        raw = f.read()

    chunks, usa_crlf = localizar_objetos_top_level_cex(raw)
    obj2 = list(pickle.loads(chunks[1], encoding="latin1"))  # nosec B301
    obj3 = list(pickle.loads(chunks[2], encoding="latin1"))  # nosec B301

    while len(obj2) < 29:
        obj2.append([] if len(obj2) == 27 else "")
    while len(obj3) < 26:
        obj3.append("")

    # --- OBJ 2: Datos Administrativos ---
    if nombre_edificio is not None:
        obj2[0] = str(nombre_edificio).strip()
    if direccion is not None:
        obj2[1] = str(direccion).strip()

    prov_actual = str(obj2[3] or "A Coruña")
    if provincia is not None:
        prov_actual = normalizar_provincia_ce3x(provincia)
        obj2[3] = prov_actual
        obj3[2] = prov_actual

    if municipio is not None:
        mun_raw = str(municipio).strip()
        loc_norm = normalizar_localidad_ce3x(mun_raw, prov_actual)
        obj2[2] = loc_norm
        obj2[4] = mun_raw if loc_norm == "Otro" else ""
        obj3[3] = loc_norm
        obj3[21] = mun_raw if loc_norm == "Otro" else ""

    if codigo_postal is not None:
        obj2[14] = str(codigo_postal).strip()

    if referencia_catastral is not None:
        if isinstance(referencia_catastral, list):
            rcs = [str(r).strip().upper() for r in referencia_catastral if str(r).strip()]
        else:
            rc_s = str(referencia_catastral).strip().upper()
            rcs = [rc_s] if rc_s else [""]
        obj2[15] = rcs

    if limpiar_datos_cliente:
        for idx_cli in (5, 6, 7, 8, 9, 16, 17, 18):
            obj2[idx_cli] = ""

    if nombre_cliente is not None:
        obj2[5] = str(nombre_cliente).strip()
    if contacto_cliente is not None:
        obj2[6] = str(contacto_cliente).strip()
    if direccion_cliente is not None:
        obj2[7] = str(direccion_cliente).strip()
    if telefono_cliente is not None:
        obj2[8] = str(telefono_cliente).strip()
    if email_cliente is not None:
        obj2[9] = str(email_cliente).strip()
    if municipio_cliente is not None:
        obj2[16] = str(municipio_cliente).strip()
    if provincia_cliente is not None:
        obj2[17] = normalizar_provincia_ce3x(provincia_cliente) if provincia_cliente.strip() else ""
    if codigo_postal_cliente is not None:
        obj2[18] = str(codigo_postal_cliente).strip()

    if aplicar_perfil_tecnico:
        perfil = obtener_perfil_tecnico()
        if perfil.get("nombre_tecnico"):
            obj2[10] = str(perfil["nombre_tecnico"]).strip()
        if perfil.get("razon_social"):
            obj2[11] = str(perfil["razon_social"]).strip()
        if perfil.get("telefono"):
            obj2[12] = str(perfil["telefono"]).strip()
        if perfil.get("email"):
            obj2[13] = str(perfil["email"]).strip()
        if perfil.get("nif_tecnico") or perfil.get("nif"):
            obj2[19] = str(perfil.get("nif_tecnico") or perfil.get("nif")).strip()
        if perfil.get("cif_empresa"):
            obj2[20] = str(perfil["cif_empresa"]).strip()
        if perfil.get("domicilio"):
            obj2[21] = str(perfil["domicilio"]).strip()
        if perfil.get("provincia"):
            obj2[22] = normalizar_provincia_ce3x(str(perfil["provincia"]))
        if perfil.get("municipio"):
            obj2[23] = str(perfil["municipio"]).strip()
        if perfil.get("codigo_postal"):
            obj2[24] = str(perfil["codigo_postal"]).strip()
        if perfil.get("titulacion"):
            obj2[25] = normalizar_titulacion_ce3x(str(perfil["titulacion"]))

    if grado_proteccion is not None:
        obj2[26] = normalizar_grado_proteccion_ce3x(grado_proteccion)
    if uso_edificio is not None:
        obj2[28] = normalizar_uso_edificio_ce3x(uso_edificio, tipo_edificio or str(obj3[1] or "Vivienda Individual"))

    # --- OBJ 3: Datos Generales ---
    if ano_construccion is not None:
        obj3[19] = str(int(ano_construccion))
        if normativa_forzada is None:
            obj3[0] = normativa_por_ano_ce3x(int(ano_construccion))
    if normativa_forzada is not None:
        obj3[0] = str(normativa_forzada).strip()

    if tipo_edificio is not None:
        obj3[1] = normalizar_tipo_edificio_ce3x(tipo_edificio)
    if zona_climatica is not None:
        obj3[4] = str(zona_climatica).strip().upper()

    sup_anterior: float | None = None
    try:
        sup_anterior = float(str(obj3[6]).strip().replace(",", "."))
    except Exception:
        sup_anterior = None

    if superficie_util_m2 is not None:
        sup_u = max(1.0, float(superficie_util_m2))
        sup_u_str = _fmt_cex_num(sup_u, 2)
        era_igual_cte = str(obj3[22]).strip() == str(obj3[6]).strip()
        obj3[6] = sup_u_str
        if superficie_calculo_cte_m2 is None and (era_igual_cte or not str(obj3[22]).strip()):
            obj3[22] = sup_u_str
        if sincronizar_superficie_obj5 and len(chunks) > 4:
            chunks[4] = _sincronizar_superficie_equipos_obj5(chunks[4], sup_anterior, sup_u)

    if superficie_calculo_cte_m2 is not None:
        obj3[22] = _fmt_cex_num(max(1.0, float(superficie_calculo_cte_m2)), 2)

    if altura_libre_m is not None:
        obj3[7] = _fmt_cex_num(max(1.5, float(altura_libre_m)), 2)
    if numero_plantas_habitables is not None:
        obj3[8] = str(max(1, int(numero_plantas_habitables)))
    if demanda_acs_l_dia is not None:
        obj3[9] = _fmt_cex_num(max(0.0, float(demanda_acs_l_dia)), 1)
    if masa_particiones is not None:
        obj3[10] = normalizar_masa_particiones_ce3x(masa_particiones)
    if ventilacion_ren_h is not None:
        obj3[16] = _fmt_cex_num(max(0.0, float(ventilacion_ren_h)), 2)
    if numero_viviendas is not None:
        obj3[23] = str(max(1, int(numero_viviendas)))
    if plantas_bajo_rasante is not None:
        obj3[24] = str(max(0, int(plantas_bajo_rasante)))
    if plantas_sobre_rasante is not None:
        obj3[25] = str(max(1, int(plantas_sobre_rasante)))

    # Imágenes (deben mantenerse como AsciiStr para serializar como S'...' en pickle protocolo 0)
    obj3[15] = AsciiStr(str(obj3[15] or "W"))
    if ruta_imagen_edificio:
        obj3[17] = AsciiStr(imagen_archivo_a_b64_ce3x(ruta_imagen_edificio))
    else:
        obj3[17] = AsciiStr(str(obj3[17] or ""))

    if ruta_plano_situacion:
        obj3[18] = AsciiStr(imagen_archivo_a_b64_ce3x(ruta_plano_situacion, alto_px=134, ancho_max_px=240))
    elif generar_plano_pnoa:
        rcs_act = obj2[15] if isinstance(obj2[15], list) else []
        rc_prim = str(rcs_act[0]).strip() if rcs_act else ""
        if len(rc_prim) >= 14:
            pnoa_b64 = descargar_plano_situacion_pnoa_b64(rc_prim)
            obj3[18] = AsciiStr(pnoa_b64 or str(obj3[18] or ""))
        else:
            obj3[18] = AsciiStr(str(obj3[18] or ""))
    else:
        obj3[18] = AsciiStr(str(obj3[18] or ""))

    chunks[1] = dumps_ce3x_p0(obj2, crlf=False)
    chunks[2] = dumps_ce3x_p0(obj3, crlf=False)

    nuevo_lf = b"".join(chunks)
    nuevo_raw = nuevo_lf.replace(b"\n", b"\r\n") if usa_crlf else nuevo_lf

    destino = ruta_cex_salida or ruta_cex_entrada
    backup_path = None
    if crear_backup and os.path.abspath(destino) == os.path.abspath(ruta_cex_entrada):
        backup_path = ruta_cex_entrada + ".bak"
        shutil.copy2(ruta_cex_entrada, backup_path)

    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    with open(destino, "wb") as f:
        f.write(nuevo_raw)

    with open(destino, "rb") as f:
        raw_check = f.read()
    chunks_check, _ = localizar_objetos_top_level_cex(raw_check)
    u_check = _CE3XSafeUnpickler(io.BytesIO(raw_check.replace(b"\r\n", b"\n")), encoding="latin1")
    num_cargados = 0
    while True:
        try:
            u_check.load()
            num_cargados += 1
        except EOFError:
            break
    if num_cargados != len(chunks_check):
        raise RuntimeError(f"Error de verificación tras actualizar OBJ 2/OBJ 3: cargados {num_cargados}/{len(chunks_check)} objetos.")

    res = leer_datos_proyecto_de_cex(destino)
    res["archivo_cex_salida"] = os.path.abspath(destino)
    res["archivo_backup"] = os.path.abspath(backup_path) if backup_path else None
    res["objetos_pickle_verificados"] = num_cargados
    res["verificacion_pickle_p0_latin1"] = "OK"
    return res


from ce3x_mcp.services.cex_auditor import auditar_coherencia_de_cex  # noqa: F401

guardar_fichero_cex_basico = guardar_fichero_cex_completo

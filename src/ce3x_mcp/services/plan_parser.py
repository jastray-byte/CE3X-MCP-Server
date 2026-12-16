import re
from typing import Any

import pymupdf

# Estancias estrictamente habitables acondicionadas computables en CE3X
PALABRAS_ESTANCIA = [
    "salón", "salon", "estar", "comedor", "dormitorio", "habitación", "habitacion",
    "cocina", "baño", "bano", "aseo", "pasillo", "distribuidor", "vestíbulo",
    "vestibulo", "recibidor", "despacho", "vestidor", "lavadero", "despensa",
    "estudio", "ropero", "hall", "buhardilla"
]

# Espacios exteriores o no habitables que NO computan como superficie útil habitable en CE3X
PALABRAS_NO_HABITABLES = [
    "terraza", "tendedero", "balcón", "balcon", "patio", "porche", "garaje",
    "trastero", "galería abierta", "galeria abierta", "escalera", "portal", "soportal"
]

_RE_ALTURA_PDF = re.compile(
    r"(?:altura\s*(?:libre)?\s*(?:de\s*planta)?|h\.?\s*l\.?|h)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*m?\b",
    re.IGNORECASE,
)
_RE_DORMITORIO_PDF = re.compile(r"\b(?:dormitorio|hab\.?|habitaci[oó]n)\b", re.IGNORECASE)

def analizar_plano_distribucion_pdf(pdf_path: str) -> dict[str, Any]:
    """
    Abre y analiza un plano de distribución arquitectónico en PDF mediante PyMuPDF.
    Extrae:
    - Textos de estancias (ej. Salón, Dormitorio, Cocina, Baño, Vestidor, Galería) y sus superficies en m².
    - Cuadros de carpinterías y dimensiones de ventanas (ej. 120x120, 150x210).
    - Sumatorio de superficie útil estimada.
    """
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as e:
        return {"valido": False, "error": f"No se pudo abrir el archivo PDF: {e!s}"}
        
    estancias_detectadas: list[dict[str, Any]] = []
    espacios_excluidos: list[dict[str, Any]] = []
    ventanas_detectadas: list[dict[str, Any]] = []
    alturas_detectadas: list[float] = []
    dormitorios_detectados: list[str] = []
    textos_completos: list[str] = []
    
    # Expresiones regulares para cazar recintos y superficies
    regex_superficie = re.compile(r'(\d+[.,]\d+)\s*(?:m2|m²|mts2)', re.IGNORECASE)
    regex_ventana = re.compile(r'(?:V|H|P)\s*[-_]?\s*(\d+)\s*[:xX/]\s*(\d+)', re.IGNORECASE)

    for page_idx in range(len(doc)):
        page = doc[page_idx]
        blocks = page.get_text("blocks")  # (x0, y0, x1, y1, text, block_no, block_type)
        
        for b in blocks:
            text = b[4].strip()
            textos_completos.append(text)
            lineas = [l.strip() for l in text.split('\n') if l.strip()]
            
            # 1. Buscar estancias habitables vs espacios excluidos no habitables y alturas libres
            for i, linea in enumerate(lineas):
                for mh in _RE_ALTURA_PDF.finditer(linea):
                    try:
                        hv = float(mh.group(1).replace(",", "."))
                        if 1.8 <= hv <= 6.0:
                            alturas_detectadas.append(round(hv, 2))
                    except ValueError:
                        pass

                linea_lower = linea.lower()
                es_excluido = any(p in linea_lower for p in PALABRAS_NO_HABITABLES)
                es_habitable = (not es_excluido) and any(p in linea_lower for p in PALABRAS_ESTANCIA)
                if not (es_excluido or es_habitable):
                    continue
                if es_habitable and _RE_DORMITORIO_PDF.search(linea):
                    dormitorios_detectados.append(linea)

                area = 0.0
                match_sup = regex_superficie.search(linea)
                if match_sup:
                    try:
                        area = float(match_sup.group(1).replace(',', '.'))
                    except ValueError:
                        pass
                elif i + 1 < len(lineas):
                    match_next = regex_superficie.search(lineas[i + 1])
                    if match_next:
                        try:
                            area = float(match_next.group(1).replace(',', '.'))
                        except ValueError:
                            pass
                if area <= 0:
                    match_block = regex_superficie.search(text)
                    if match_block:
                        try:
                            area = float(match_block.group(1).replace(',', '.'))
                        except ValueError:
                            pass

                registro = {
                    "nombre": linea,
                    "superficie_m2": area,
                    "pagina": page_idx + 1
                }
                if es_excluido:
                    espacios_excluidos.append(registro)
                else:
                    estancias_detectadas.append(registro)
                        
            # 2. Buscar menciones a ventanas
            match_v = regex_ventana.finditer(text)
            for mv in match_v:
                ancho_cm = float(mv.group(1))
                alto_cm = float(mv.group(2))
                ancho_m = ancho_cm / 100.0 if ancho_cm > 10 else ancho_cm
                alto_m = alto_cm / 100.0 if alto_cm > 10 else alto_cm
                area_m2 = round(ancho_m * alto_m, 2)
                ventanas_detectadas.append({
                    "codigo": mv.group(0),
                    "ancho_m": round(ancho_m, 2),
                    "alto_m": round(alto_m, 2),
                    "area_m2": area_m2,
                    "pagina": page_idx + 1
                })

    # Deduplicar estancias
    estancias_unicas = []
    nombres_vistos = set()
    for est in estancias_detectadas:
        key = (est["nombre"].lower(), est["superficie_m2"])
        if key not in nombres_vistos:
            nombres_vistos.add(key)
            estancias_unicas.append(est)
            
    superficie_util_total = sum(e["superficie_m2"] for e in estancias_unicas if e["superficie_m2"] > 0)
    alturas_unicas = sorted(set(alturas_detectadas))
    altura_libre_m = round(sum(alturas_unicas) / len(alturas_unicas), 2) if alturas_unicas else None
    dormitorios_unicos = sorted({d.lower(): d for d in dormitorios_detectados}.values())

    return {
        "valido": True,
        "paginas_analizadas": len(doc),
        "num_estancias_detectadas": len(estancias_unicas),
        "estancias": estancias_unicas,
        "superficie_util_total_detectada_m2": round(superficie_util_total, 2),
        "altura_libre_m": altura_libre_m,
        "alturas_detectadas_m": alturas_unicas,
        "numero_dormitorios": len(dormitorios_unicos),
        "dormitorios_detectados": dormitorios_unicos,
        "espacios_excluidos_no_habitables": espacios_excluidos,
        "num_ventanas_detectadas": len(ventanas_detectadas),
        "ventanas": ventanas_detectadas
    }

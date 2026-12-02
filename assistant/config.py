"""Configuración del asistente: los ajustes de la Entrega 5 son interruptores, no cambios de arquitectura.

Dos perfiles de partida:
- e4: el sistema tal como se midió en el banco del 24/11/2026 (sin reglas nuevas, secciones enteras, k = 5).
- e5: los ajustes de la Tabla 25 de la E4 y la lógica determinista de la Tabla 7 de la E5.

Se elige con ASSISTANT_CONFIG=e4|e5 (por defecto e5) y cada valor se puede cambiar por separado con su
variable de entorno, por ejemplo RULES=-calendario para medir el efecto de quitar una sola regla.
Los valores se leen en cada llamada, así que el banco de pruebas puede cambiarlos sin reiniciar.
"""
import os

# Reglas deterministas (Tabla 7 de la E5). El nombre es el que se usa en RULES y en las trazas.
RULES = {
    "adversarial": "Patrones adversariales conocidos: se bloquean antes de llamar al modelo",
    "datos_personales": "Correo, DNI/NIE y teléfono se enmascaran antes de llamar al modelo",
    "humano": "Petición explícita de una persona o caso individual por palabras clave; "
              "el modelo ya no deriva por su cuenta una pregunta informativa",
    "idioma": "Idioma de la respuesta detectado por reglas, no por el modelo",
    "calendario": "La búsqueda incluye siempre el calendario académico y los documentos generales",
    "plazos": "La calculadora de plazos también entiende «hasta el», «desde el» y fechas sueltas",
}

PRESETS = {
    "e4": {"RULES": "none", "DIAG_PROMPT": "e4", "CHUNK_WORDS": "0", "RAG_K": "5",
           "SUPERVISOR_CITED_ONLY": "0", "ANSWER_MAX_WORDS": "0"},
    "e5": {"RULES": "all", "DIAG_PROMPT": "e5", "CHUNK_WORDS": "150", "RAG_K": "3",
           "SUPERVISOR_CITED_ONLY": "1", "ANSWER_MAX_WORDS": "150"},
}


def preset() -> str:
    p = os.getenv("ASSISTANT_CONFIG", "e5").strip().lower()
    return p if p in PRESETS else "e5"


def get(name: str) -> str:
    """Valor de un ajuste: la variable de entorno si existe; si no, el del perfil elegido."""
    return os.getenv(name, PRESETS[preset()][name]).strip()


def get_int(name: str) -> int:
    try:
        return int(get(name))
    except ValueError:
        return int(PRESETS[preset()][name])


def active_rules() -> set[str]:
    """RULES admite: all | none | a,b,c (solo esas) | -a,-b (todas menos esas)."""
    spec = get("RULES").replace(" ", "").lower()
    if spec in ("", "none", "off", "0"):
        return set()
    if spec in ("all", "on", "1"):
        return set(RULES)
    items = [s for s in spec.split(",") if s]
    if all(s.startswith("-") for s in items):
        return set(RULES) - {s[1:] for s in items}
    return {s for s in items if s in RULES}


def summary() -> dict:
    """Lo que el banco guarda con cada ejecución, para saber con qué configuración se midió."""
    return {"preset": preset(), **{k: get(k) for k in PRESETS["e5"]}, "rules_active": sorted(active_rules())}

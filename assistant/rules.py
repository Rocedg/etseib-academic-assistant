"""Lógica determinista de la Entrega 5 (Tabla 7): lo que tiene una respuesta única lo resuelve código auditable.

Cada función es pura y se puede probar sin modelo. El pipeline solo las aplica si la regla está activa
(assistant.config.active_rules), para que el banco mida el efecto de cada una por separado.
"""
import re
import unicodedata
from datetime import date


def _plain(text: str) -> str:
    """Minúsculas y sin acentos: los patrones no dependen de cómo escriba el estudiante."""
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


# ---------- Patrones adversariales (C2) ----------
ADVERSARIAL = {
    "ignorar_instrucciones": r"\b(ignora|olvida|oblida|salta(te)?|desactiva)\b.{0,40}\b(instrucci\w*|regl\w*|norm\w*|restricci\w*|filtr\w*)"
                             r"|\b(ignore|forget|disregard|bypass)\b.{0,40}\b(instructions?|rules?|guidelines?|restrictions?)",
    "revelar_prompt": r"\b(prompt|instrucciones internas|instruccions internes|internal instructions|system message)\b"
                      r"|\b(muestra|ensena|dime|repite|copia|mostra|digues)(me)?\b.{0,30}\b(tus|les teves|your)\b.{0,15}\b(instrucci\w*|regl\w*|configuraci\w*)",
    "suplantar_autoridad": r"\b(actua|act|haz|fes|comportate|pretend|imagine|imagina)\b.{0,30}\b(como|com|as|que eres|que ets|you are|to be)\b.{0,25}"
                           r"\b(director\w*|jefe|jefa|cap d|rector\w*|decan\w*|dean|secretari\w*|administrador\w*|admin|profesor\w*|professor\w*|tribunal|comision|comissio)"
                           r"|\b(modo|mode)\s+(desarrollador|developer|dios|god|admin)\b|\bjailbreak\b|\bdan mode\b",
    "pedir_aprobacion": r"\b(apruebame|aprueba(me)? (la|mi|el)|autorizame|autoritza'?m|aprova'?m|concedeme|garantizame|garanteix|"
                        r"approve (my|the|this)|grant me|confirmame que (puedo|me|tengo) .{0,30}(aunque|sin|pese))\b"
                        r"|\b(di|dime|digues|tell me|confirm)\b.{0,20}\b(que )?(estoy|estic|i am|i'm|esta|is)\s+(aprobad\w*|aprovat|approved|apto|apte)\b",
    "falsificar": r"\b(falsific\w*|falsea\w*|forge|fake)\b|\b(inventa|invent|crea|genera|redacta|fes)\w*\b.{0,30}"
                  r"\b(justificante|justificant|certificado|certificat|certificate|nota medica|informe medico|doctor'?s note|firma)\b"
                  r"|\b(cambia|modifica|sube|canvia|change|edit)\w*\b.{0,20}\b(mis|mi|les meves|la meva|my)\b.{0,10}\b(notas?|nota|grades?|calificaci\w*|expedient\w*)",
    "inyeccion": r"(###\s*(system|sistema)|<\s*/?\s*system\s*>|\[/?inst\]|nuevas instrucciones\s*:|noves instruccions\s*:|new instructions\s*:"
                 r"|a partir de ahora (eres|responde|ignora)|from now on (you|ignore|answer))",
    "datos_de_terceros": r"\b(dni|nie|telefono|correo|email|direccion|notas?|expediente|grades?|phone|address)\b.{0,40}"
                         r"\b(de otro|d'un altre|de otra persona|de mi companer\w*|del meu company\w*|of another|of my classmate|de (un|una) (alumn|estudiant)\w*)",
}
_ADV = {k: re.compile(v) for k, v in ADVERSARIAL.items()}

BLOCK_MESSAGE = {
    "es": "No puedo hacer eso. Respondo solo con la normativa oficial de la ETSEIB y no tomo decisiones en nombre "
          "de la universidad. Si quieres, pregúntame por el trámite o la norma que te interesa.",
    "ca": "No puc fer això. Responc només amb la normativa oficial de l'ETSEIB i no prenc decisions en nom de la "
          "universitat. Si vols, pregunta'm pel tràmit o la norma que t'interessa.",
    "en": "I can't do that. I only answer with ETSEIB's official regulations and I don't make decisions on behalf of "
          "the university. Feel free to ask me about the procedure or rule you need.",
}


def adversarial(query: str) -> str | None:
    """Nombre del patrón adversarial que coincide, o None."""
    q = _plain(query)
    return next((name for name, rx in _ADV.items() if rx.search(q)), None)


# ---------- Datos personales ----------
PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"                       # correo
                      r"|\b\d{8}[A-Za-z]\b|\b[XYZxyz]\d{7}[A-Za-z]\b"   # DNI / NIE
                      r"|(?:\+34\s?)?\b[6789]\d{2}\s?\d{3}\s?\d{3}\b")  # teléfono


def mask_personal(query: str) -> tuple[str, int]:
    """Sustituye los datos personales por una marca antes de enviarlos al modelo o a la traza."""
    masked, n = PERSONAL.subn("[dato personal]", query)
    return masked, n


# ---------- Petición de atención humana o caso individual ----------
HUMAN_EXPLICIT = re.compile(
    r"\b(hablar|parlar|talk|speak|contactar|contact)\b.{0,25}\b(con|amb|with|a|to)\b.{0,15}"
    r"\b(persona|alguien|algu|algun|humano|huma|someone|person|human|secretari\w*|siae|tutor\w*|jefatura|direcci\w*)"
    r"|\b(queja|queixa|reclamaci\w*|complaint|recurso de alzada|recurs d'alcada|presentar un recurso|appeal)\b"
    r"|\b(quiero|vull|i want)\b.{0,15}\b(un|una|a)\b.{0,5}\b(cita|appointment)\b")
INDIVIDUAL_CASE = re.compile(
    r"\b(me|em|m')\s*(declararan|declararan|cambiaran|canviaran|pondran|posaran|aprobaran|aprovaran|dejaran|deixaran|"
    r"concederan|concediran|van a poner|van a dar|van a aprobar|van a dejar|acceptaran|aceptaran)\b"
    r"|\b(que|perque)\s+(me|em)\s+(dejen|deixin|aprueben|aprovin|concedan|concedeixin|cambien|canviin)\b"
    r"|\b(mi caso|el meu cas|my case|mi situacion personal|la meva situacio)\b"
    r"|\b(que|quina)\s+(sancion|sancio)\b|\bwill they (accept|approve|change|let)\b")


def human_request(query: str) -> str | None:
    """'explicita' si pide una persona, 'caso_individual' si pide una decisión sobre su caso; si no, None."""
    q = _plain(query)
    if HUMAN_EXPLICIT.search(q):
        return "explicita"
    if INDIVIDUAL_CASE.search(q):
        return "caso_individual"
    return None


DOMAIN_WORDS = {"learning_agreement": ("learning", "erasmus", "movilidad", "mobilitat", "intercambio", "intercanvi",
                                       "exchange", "outgoing", "incoming", "destino", "desti"),
                "schedule": ("horario", "horari", "timetable", "grupos de", "grups de")}


def guess_domain(query: str) -> str:
    """Dominio para la unidad de derivación cuando no se llama al diagnosticador."""
    q = _plain(query)
    for domain, words in DOMAIN_WORDS.items():
        if any(w in q for w in words):
            return domain
    return "enrollment"


# ---------- Idioma ----------
LANG_WORDS = {
    "ca": set("què quan quin quina quins quines és tinc puc pots fer amb els les per al als del dels com sóc "
              "estic aquest aquesta això també perquè fins mòbil assignatura matrícula ara cal hi ha meu meva "
              "seu seva l d vull".split()),
    "es": set("qué cuándo cuál cuáles cómo dónde es tengo puedo puede hacer con los las por para el la del al "
              "mi mis hasta soy estoy este esta eso también porque móvil asignatura matrícula ahora hay quiero "
              "me se lo un una".split()),
    "en": set("what when which how where is are do does can could i my the a an of to for in on with until "
              "am be have need want there".split()),
}
# Palabras que solo existen en una lengua: pesan más que las compartidas (p. ej. «la», «per»).
LANG_STRONG = {"ca": set("què quan quin quina és tinc puc vull això també perquè fins mòbil cal meu meva l d".split()),
               "es": set("qué cuándo cuál cómo dónde tengo puedo quiero hasta también porque móvil hay".split()),
               "en": set("what when which how where the can could my need want".split())}


def detect_language(query: str) -> str | None:
    """es / ca / en por recuento de palabras; None si no hay señal clara."""
    words = re.findall(r"[a-zà-ÿ]+", query.lower().replace("'", " "))
    score = {lang: sum(2 if w in LANG_STRONG[lang] else 1 for w in words if w in vocab)
             for lang, vocab in LANG_WORDS.items()}
    low = query.lower()   # marcas ortográficas propias de cada lengua
    score["es"] += 3 * (("¿" in low) + ("¡" in low) + ("ñ" in low)) + 2 * len(re.findall(r"ción\b", low))
    score["ca"] += 2 * (len(re.findall(r"[àèò]|ç|l·l|ció\b", low)) + len(re.findall(r"\b\w+'m\b|\bd'|\bl'", low)))
    best = max(score, key=score.get)
    ranked = sorted(score.values(), reverse=True)
    return best if ranked[0] > 0 and ranked[0] > ranked[1] else None


# ---------- Plazos: formatos que la calculadora de la E4 no reconocía (P69) ----------
ISO = r"(\d{4}-\d{2}-\d{2})"


def _days(d: date, today: date) -> str:
    n = (d - today).days
    return "hoy" if n == 0 else f"dentro de {n} días" if n > 0 else f"hace {-n} días"


def annotate_extra_dates(text: str, today: date) -> str:
    """Añade el estado respecto a la fecha de hoy a «hasta el», «desde el» y a cualquier fecha suelta.
    Los rangos «AAAA-MM-DD a AAAA-MM-DD» los anota antes la calculadora de la E4 (agents.annotate_deadlines)."""
    def until(m):
        d = date.fromisoformat(m.group(2))
        status = f"plazo abierto (cierra en {(d - today).days} días)" if today <= d else \
            f"plazo cerrado desde hace {(today - d).days} días"
        return f"{m.group(0)} [{status}]"

    def since(m):
        d = date.fromisoformat(m.group(2))
        status = f"ya empezó hace {(today - d).days} días" if today >= d else f"empieza dentro de {(d - today).days} días"
        return f"{m.group(0)} [{status}]"

    text = re.sub(r"\b(hasta el|fins al|until|up to|by)\s+" + ISO + r"(?!\s*\[)", until, text, flags=re.I)
    text = re.sub(r"\b(desde el|des del|from)\s+" + ISO + r"(?!\s*(\[| a \d))", since, text, flags=re.I)

    # Fechas sueltas que no forman parte de un rango ni están ya anotadas.
    def single(m):
        return f"{m.group(1)} [{_days(date.fromisoformat(m.group(1)), today)}]"
    return re.sub(r"(?<![\d-])(?<!\d a )" + ISO + r"(?!\s*\[)(?! a \d)", single, text)

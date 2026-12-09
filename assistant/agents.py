"""Diagnostic, coordination, retrieval-agent, tool, and supervisor components."""
import json
import os
import re
from datetime import date

from . import config as C
from . import rules as R
from .llm import llm_json

SMALL_MODEL = os.getenv("LLM_SMALL_MODEL") or None  # diagnosticador y supervisor; None = el principal

# ---------- Diagnosticador ----------
DIAG_SCHEMA = {"type": "object", "required": ["domain", "tipo", "language", "profile", "missing_data", "subqueries"], "properties": {
    "domain": {"enum": ["enrollment", "learning_agreement", "schedule", "documental"]},
    "tipo": {"enum": ["informational", "guided_task", "incident", "human_support", "out_of_scope"]},
    "language": {"enum": ["ca", "es", "en"]},
    "profile": {"enum": ["grado", "master", "doctorado", "movilidad_entrante", "movilidad_saliente", None]},
    "missing_data": {"type": "array", "items": {"type": "string"}},
    "subqueries": {"type": "array", "items": {"type": "string"}, "maxItems": 3}}}

DIAG_SYSTEM = """Eres el diagnosticador de un asistente académico de la ETSEIB. Clasifica la consulta.
No respondas a la pregunta. Si el estudiante pide hablar con una persona, tipo = human_support.
Rellena profile solo si el estudiante lo ha declarado o lo dice en la consulta; si no, null. No lo deduzcas.
Una pregunta general (cómo funciona la matrícula, plazos, créditos) se puede responder sin perfil:
no añadas "profile" a missing_data por eso.
domain = schedule si pide que le propongas o compares horarios o grupos.
Si la consulta junta varias preguntas distintas, sepáralas en subqueries (máximo 3); si es una sola, deja la lista vacía."""


# E5 (Tabla 25 de la E4): el diagnóstico derivaba preguntas informativas (24 de 62) y pedía datos que ya tenía.
DIAG_SYSTEM_E5 = """Eres el diagnosticador de un asistente académico de la ETSEIB. Clasifica la consulta; no la respondas.
tipo:
- informational: cualquier pregunta sobre normativa, plazos, trámites, requisitos o calendario, aunque esté en primera
  persona ("¿puedo darme de baja?", "¿cómo me apunto a la reevaluación?"). Es el valor por defecto.
- guided_task: quiere que le guíes paso a paso en un trámite.
- human_support: SOLO si pide expresamente hablar con una persona, presentar una queja o un recurso, o pide que la
  universidad decida sobre su caso individual (una excepción, una sanción, aprobarle algo).
- incident: un problema con su expediente o con una aplicación que la normativa no resuelve.
- out_of_scope: no es una consulta académica de la ETSEIB (comida, ocio, compras, consejos personales).
profile: el perfil declarado si lo hay; si no, solo si la consulta lo dice. No lo deduzcas.
missing_data: déjalo vacío salvo que, sin ese dato, la pregunta tenga respuestas distintas e incompatibles
(p. ej. "¿cuándo es la matrícula?" sin decir el cuatrimestre). Nunca pidas el perfil si ya está declarado.
No pidas el cuatrimestre si la respuesta no depende de él (p. ej. el máximo de créditos) o si se deduce de la
fecha de hoy (el plazo o el cuatrimestre en curso o el siguiente, p. ej. "¿todavía puedo...?").
Escribe cada dato que falte como lo entendería un estudiante ("cuatrimestre", "titulación"), nunca con nombres internos.
domain: enrollment (matrícula, bajas, renuncias, normativa académica), learning_agreement (movilidad, Erasmus),
schedule (proponer o comparar horarios o grupos), documental (calendario académico, TFG/TFM, evaluación, reconocimientos).
Si la consulta junta varias preguntas distintas, sepáralas en subqueries (máximo 3); si es una sola, deja la lista vacía."""


def diagnose(query: str, profile: str | None, today=None) -> dict:
    system = DIAG_SYSTEM_E5 if C.get("DIAG_PROMPT") == "e5" else DIAG_SYSTEM
    user = (f"Fecha de hoy: {today}\n" if today else "") + f"Perfil declarado: {profile}\nConsulta: {query}"
    return llm_json(system, user, DIAG_SCHEMA,
                    model=SMALL_MODEL, task="diagnostician")


# Palabras que indican que el estudiante ha dicho su perfil en la consulta.
PROFILE_WORDS = {"grado": ("grado", "grau"), "master": ("máster", "master", "màster"),
                 "doctorado": ("doctorado", "doctorat", "phd"),
                 "movilidad_entrante": ("entrante", "incoming"),
                 "movilidad_saliente": ("erasmus", "saliente", "outgoing", "intercambio")}


def resolve_profile(query: str, declared: str | None, guessed: str | None) -> str | None:
    """Deterministic: the declared profile wins; the model's guess counts only if the query mentions it.
    Without this, the model invents a profile (e.g. "master") and the profile filter discards the right sources."""
    if declared:
        return declared
    q = query.lower()
    return guessed if guessed and any(w in q for w in PROFILE_WORDS.get(guessed, ())) else None


# ---------- Coordinador: reglas, no LLM ----------
AGENTS = {"enrollment": "Matrícula", "learning_agreement": "Learning Agreement", "schedule": "Horarios",
          "documental": "Búsqueda documental"}


def coordinate(diag: dict) -> str:
    if diag["tipo"] in ("human_support", "incident"):
        return "escalate"
    if diag["tipo"] == "out_of_scope":
        return "out_of_scope"
    # The schedule mode deduces term, degree and subjects deterministically and asks for itself what it lacks.
    if diag["domain"] == "schedule" and diag.get("asks_schedule", True):
        return "schedule"
    if diag["domain"] == "schedule":   # habla de clases o fechas, pero no pide un horario: búsqueda documental
        diag["domain"] = "documental"
    # A missing profile alone does not block an answer: retrieval then searches every profile and the
    # pipeline warns which profile the sources apply to. Only other missing data asks for clarification.
    if [m for m in diag["missing_data"] if m != "profile"]:
        return "clarify"
    return diag["domain"]


def find_faq(query: str, faq: list[dict]) -> dict | None:
    """Look up a validated FAQ using simple lexical matching."""
    q = set(re.findall(r"\w+", query.lower()))
    for f in faq:
        keys = set(f["keys"])
        if len(q & keys) / len(keys) >= 0.8:
            return f
    return None


MISSING_ES = {"profile": "tu perfil (grado, máster, doctorado o movilidad)",
              "max_eccts_optional": "si tienes asignaturas repetidas"}   # nombre interno visto en el banco de la E4


def clarify_question(missing: list[str]) -> str:
    return "Para responder necesito saber " + ", ".join(MISSING_ES.get(m, m) for m in missing) + "."


# Datos que se pueden contestar con un botón. Clave: palabra que aparece en el dato que falta (sin tildes).
_DEGREES = {"GETI": "Grado en Ingeniería en Tecnologías Industriales (GETI)", "master": "Un máster de la ETSEIB"}
CLARIFY_OPTIONS = {
    "cuatrimestre": ("¿De qué cuatrimestre me hablas?", {"otoño": "Cuatrimestre de otoño (Q1)",
                                                          "primavera": "Cuatrimestre de primavera (Q2)"}),
    "titulacion": ("¿Qué titulación estudias?", _DEGREES),
    "grado": ("¿Qué titulación estudias?", _DEGREES),
    "repetid": ("¿Tienes asignaturas repetidas?", {"si": "Sí, tengo asignaturas repetidas",
                                                    "no": "No, ninguna repetida"}),
}


def _plain(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def clarify(missing: list[str], today: date | None = None) -> dict:
    """Pide UN dato cada vez (el primero que falta), con botones cuando el dato tiene pocas respuestas posibles.
    Si el cuatrimestre se puede suponer por la fecha, lo propone primero."""
    from . import schedule as S
    # Primero el dato que se contesta con un botón (más rápido para el estudiante); los demás quedan pendientes.
    missing = sorted(missing, key=lambda m: not any(k in _plain(MISSING_ES.get(m, m)) for k in CLARIFY_OPTIONS))
    first = MISSING_ES.get(missing[0], missing[0])
    out = {"question": f"Para responder necesito un dato: {first}.", "missing": missing[0],
           "pending": missing[1:], "options": []}
    for key, (question, opts) in CLARIFY_OPTIONS.items():
        if key in _plain(first):
            out["question"], out["options"] = question, list(opts.values())
            if key == "cuatrimestre" and today:
                guess = opts[S.next_term(today)]
                out["suggested"] = guess
                out["options"] = [guess] + [o for o in out["options"] if o != guess]
                out["question"] = f"¿Te refieres al {guess[0].lower() + guess[1:]}? Es el siguiente periodo de matrícula."
            break
    return out


# ---------- Herramienta determinista de plazos ----------
def deadline_status(start: date, end: date, today: date) -> str:
    """The exact date calculation is done here, not by the LLM."""
    if today < start:
        return f"aún no abierto (abre en {(start - today).days} días)"
    if today <= end:
        return f"abierto (cierra en {(end - today).days} días)"
    return f"cerrado desde hace {(today - end).days} días"


def annotate_deadlines(text: str, today: date) -> str:
    """Busca rangos 'AAAA-MM-DD a AAAA-MM-DD' en un fragmento y añade su estado respecto a today."""
    def sub(m):
        start, end = date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
        return f"{m.group(0)} [{deadline_status(start, end, today)}]"
    text = re.sub(r"(\d{4}-\d{2}-\d{2}) a (\d{4}-\d{2}-\d{2})", sub, text)
    if "plazos" in C.active_rules():   # E5: «hasta el», «desde el» y fechas sueltas (P69)
        text = R.annotate_extra_dates(text, today)
    return text


# ---------- Agente especializado ----------
AGENT_SCHEMA = {"type": "object", "required": ["answer", "citations", "next_actions", "warnings"], "properties": {
    "answer": {"type": "string"}, "citations": {"type": "array", "items": {"type": "integer"}},
    "next_actions": {"type": "array", "items": {"type": "string"}},
    "warnings": {"type": "array", "items": {"type": "string"}}}}

AGENT_SYSTEM = """Eres el agente de {name} del asistente académico de la ETSEIB. Hoy es {today}.
Perfil del estudiante: {profile}. Si no se conoce, di a qué perfil se aplica la información.
Responde SOLO con la información de los fragmentos numerados. Cita cada dato con [n].
Si los fragmentos no contienen la respuesta, dilo explícitamente y no la inventes.
Distingue lo que recomiendas de lo que decide la universidad. Responde en {language}.{limit}"""

LANGUAGE_NAMES = {"es": "castellano", "ca": "catalán", "en": "inglés"}


def answer(agent: str, query: str, fragments, diag: dict, today: date) -> dict:
    context = "\n\n".join(f"[{n}] ({f.source}, {f.section}, versión {f.version})\n{annotate_deadlines(f.text, today)}"
                           for n, (f, _) in enumerate(fragments, 1))
    words = C.get_int("ANSWER_MAX_WORDS")
    system = AGENT_SYSTEM.format(name=AGENTS[agent], today=today.isoformat(),
                                 language=LANGUAGE_NAMES.get(diag["language"], diag["language"])
                                 if "idioma" in C.active_rules() else diag["language"],
                                 profile=diag["profile"] or "no indicado",
                                 limit=f"\nResponde en {words} palabras como máximo." if words > 0 else "")
    return llm_json(system, f"Fragmentos:\n{context}\n\nConsulta: {query}", AGENT_SCHEMA, task="agent")


# ---------- Supervisor: reglas + verificación con LLM ----------
SUPERVISOR_SCHEMA = {"type": "object", "required": ["soportada", "lenguaje_de_decision", "problemas"], "properties": {
    "soportada": {"type": "boolean"}, "lenguaje_de_decision": {"type": "boolean"},
    "problemas": {"type": "array", "items": {"type": "string"}}}}

SUPERVISOR_SYSTEM = """Eres un verificador. Comprueba si CADA afirmación de la answer está respaldada por los fragments.
Marca lenguaje_de_decision si la answer promete decisiones de la universidad ("te lo aprobarán")."""

def supervise(response: dict, fragments, today: date, threshold: float) -> tuple[str, list[str]]:
    reasons = []
    # Reglas deterministas (baratas y fiables)
    if not fragments or fragments[0][1] < threshold:
        reasons.append("recuperación débil")
    if not response["citations"] or any(c < 1 or c > len(fragments) for c in response["citations"]):
        reasons.append("sin citations válidas")
    if any(not f.is_valid(today) for f, _ in fragments):
        reasons.append("source no is_valid")
    if reasons:
        return "escalate", reasons
    # Verificación con LLM (faithfulness). E5: solo lee los fragmentos citados (menos tokens, menos tiempo).
    cited = set(response["citations"]) if C.get("SUPERVISOR_CITED_ONLY") == "1" else None
    # El supervisor ve los fragmentos igual que el agente: con el estado de cada plazo calculado por código
    # (si no, rechaza como «sin respaldo» las fechas y estados que el agente leyó de la anotación).
    ctx = "\n".join(f"[{n}] {annotate_deadlines(f.text, today)}" for n, (f, _) in enumerate(fragments, 1)
                    if cited is None or n in cited)
    v = llm_json(SUPERVISOR_SYSTEM, f"Fragmentos:\n{ctx}\n\nRespuesta:\n{json.dumps(response, ensure_ascii=False)}",
                 SUPERVISOR_SCHEMA, model=SMALL_MODEL, task="supervisor")
    if not v["soportada"]:
        return "escalate", ["afirmaciones sin respaldo"] + v["problemas"]
    if v["lenguaje_de_decision"]:
        return "answer_with_warning", ["La decisión final corresponde a la universidad."]
    return "answer", []


# ---------- Derivación ----------
UNITS = {"enrollment": "Gestión académica (SIAE)", "learning_agreement": "Oficina de movilidad",
         "schedule": "Gestión académica (SIAE)",
            "documental": "SIAE"}  # tabla de derivación: a validar con el SIAE


def create_ticket(query, diag, fragments, reasons):
    """Borrador de ticket. Determinista (sin LLM) y nunca se envía solo: el estudiante lo revisa y lo copia."""
    return {"summary": query[:200], "query": query, "provided_data": {k: diag[k] for k in ("profile", "language")},
            "sources_consulted": [f"{f.source} ({f.version})" for f, _ in fragments],
            "pending_questions": reasons, "recommended_unit": UNITS.get(diag["domain"], "SIAE")}


def ticket_text(t: dict) -> str:
    """Texto listo para pegar en el formulario de la secretaría (o en un correo)."""
    lines = [f"Para: {t['recommended_unit']}", "", "Consulta:", t["query"], ""]
    dp = t["provided_data"]
    lines.append(f"Perfil: {dp.get('profile') or 'sin indicar'} · Idioma: {dp.get('language') or '–'}")
    if t["sources_consulted"]:
        lines.append("Documentos que ha consultado el asistente: " + "; ".join(t["sources_consulted"]))
    if t["pending_questions"]:
        lines.append("Motivo de la derivación: " + "; ".join(t["pending_questions"]))
    lines += ["", "(Borrador preparado por el asistente académico. Revísalo y añade lo que falte antes de enviarlo.)"]
    return "\n".join(lines)


# ---------- Herramienta de horarios: el modelo interpreta, el código decide y combina ----------
SCHED_SCHEMA = {"type": "object", "required": ["subjects", "passed", "course", "n_subjects", "degree", "term",
                                               "prefer", "free_day", "avoid_before"], "properties": {
    "subjects": {"type": "array", "items": {"type": "string"}},
    "passed": {"type": "array", "items": {"type": "string"}},
    "course": {"type": ["integer", "null"], "minimum": 1, "maximum": 4},
    "n_subjects": {"type": ["integer", "null"], "minimum": 1, "maximum": 10},
    "degree": {"type": ["string", "null"]},
    "term": {"enum": ["otoño", "primavera", None]},
    "prefer": {"enum": ["mañana", "tarde", None]},
    "free_day": {"enum": ["lunes", "martes", "miércoles", "jueves", "viernes", None]},
    "avoid_before": {"type": ["string", "null"], "pattern": "^[0-2][0-9]:[0-5][0-9]$"}}}

SCHED_SYSTEM = """Extrae de la consulta los datos para proponer un horario. No propongas ningún horario ni supongas nada.
Asignaturas del plan de estudios (código: nombre): {catalog}.
subjects: códigos de las asignaturas que QUIERE matricular y nombra; lista vacía si no nombra ninguna.
passed: códigos de las asignaturas que dice que YA HA APROBADO; lista vacía si no lo dice.
course: el curso (1-4) solo si lo dice ("estoy en segundo"); si no, null.
n_subjects: cuántas asignaturas quiere hacer, solo si lo dice; si no, null.
degree: la titulación si la nombra (p. ej. "GETI"); si no, null.
term: "otoño" o "primavera" solo si dice el cuatrimestre (Q1/tardor = otoño, Q2/primavera = primavera); si no, null.
prefer: "mañana" o "tarde" si lo dice. free_day: el día que quiere libre. avoid_before: "HH:MM" si no quiere clase antes."""

NUMBERS = {"una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8}
COURSES = {"primero": 1, "primer": 1, "segundo": 2, "tercero": 3, "tercer": 3, "cuarto": 4}
PASSED = re.compile(r"(?:\baprob\w*|\bsuperad[oa]s?|\bhe superado|\baprova\w*|\bja tinc)"
                    r"(.*?)(?=\b(?:y |i )?(?:quiero|necesito|tengo que|me falta|propon\w*|haz\w*|vull)\b|[.;?]|$)")


def schedule_hints(query: str, plan: dict) -> dict:
    """Lo que se puede leer de la consulta sin modelo: asignaturas nombradas (y cuáles dice haber aprobado), curso,
    número de asignaturas, titulación y cuatrimestre. Es la salida del modo de ensayo y la red de seguridad del modelo."""
    from . import schedule as S
    q = S._plain(query)
    passed_part = " ".join(PASSED.findall(q))
    passed = S.mentioned(passed_part, plan) if passed_part.strip() else []
    # «todas las de Q3», «todo segundo curso»: cuatrimestres o cursos enteros aprobados
    quads = {int(x) for x in re.findall(r"\bq([1-8])\b", passed_part)}
    for w in re.findall(r"\b(" + "|".join(COURSES) + r")(?: curso)?\b", passed_part):
        quads |= {2 * COURSES[w] - 1, 2 * COURSES[w]}
    passed += [c for c, s_ in plan.items() if s_["quad"] in quads and c not in passed]
    subjects = [c for c in S.mentioned(query, plan) if c not in passed]
    n = re.search(r"\b(\d{1,2}|" + "|".join(NUMBERS) + r")\s+asignaturas", q)
    c = re.search(r"\b([1-4])\s*(?:\.?\s*[oº]|\.)?\s*(?:curso|de grado)\b|\b(" + "|".join(COURSES) + r")\s+curso\b|estoy en (" +
                  "|".join(COURSES) + r")\b", q)
    course = None
    if c:
        course = int(c.group(1)) if c.group(1) else COURSES[c.group(2) or c.group(3)]
    days = ("lunes", "martes", "miercoles", "jueves", "viernes")
    free = next((d for d in days if re.search(rf"{d} libre|sin clase (?:el |los )?{d}|no (?:tener|quiero) clase (?:el |los )?{d}", q)), None)
    early = re.search(r"antes de las (\d{1,2})", q)
    return {"subjects": subjects, "passed": passed, "course": course,
            "n_subjects": (int(n.group(1)) if n.group(1).isdigit() else NUMBERS[n.group(1)]) if n else None,
            "degree": "GETI" if re.search(r"\bgeti\b|tecnologias industriales|tecnologies industrials", q) else None,
            "term": "otoño" if re.search(r"\bq1\b|otono|tardor", q) else "primavera" if re.search(r"\bq2\b|primavera", q) else None,
            "prefer": "mañana" if "manana" in q else "tarde" if "tarde" in q else None,
            "free_day": {"miercoles": "miércoles"}.get(free, free),
            "avoid_before": f"{int(early.group(1)):02d}:00" if early else None}


def schedule_params(query: str, plan: dict) -> dict:
    hints = schedule_hints(query, plan)
    p = llm_json(SCHED_SYSTEM.format(catalog=", ".join(f"{c}: {v['name']}" for c, v in plan.items())),
                 f"Consulta: {query}", SCHED_SCHEMA, model=SMALL_MODEL, task="schedule_params") or {}
    # Validación determinista: solo cuentan las asignaturas que de verdad se nombran en la consulta.
    named = set(hints["subjects"]) | set(hints["passed"])
    for k in ("subjects", "passed"):
        p[k] = [c for c in p.get(k) or [] if c in named] or hints[k]
    p["subjects"] = [c for c in p["subjects"] if c not in p["passed"]]
    for k in ("course", "n_subjects", "degree", "term", "prefer", "free_day", "avoid_before"):
        if p.get(k) in (None, ""):
            p[k] = hints[k]
    if p.get("avoid_before") and not re.fullmatch(r"[0-2]\d:[0-5]\d", p["avoid_before"]):
        p["avoid_before"] = None
    return p

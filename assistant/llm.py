"""Capa de acceso al model. Todo el system llama a `llm_json` y nunca a un proveedor concreto,
así el model es un parámetro de configuración (Ollama local, API compatible OpenAI/Azure, o mock)."""
import json
import re
import os
import urllib.error
import urllib.request

BACKEND = os.getenv("LLM_BACKEND", "mock")          # mock | ollama | openai
MODEL = os.getenv("LLM_MODEL", "gemma4:26b-a4b")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OPENAI_URL = os.getenv("OPENAI_URL", "https://api.openai.com/v1")  # o un endpoint de Azure / Copilot, etc.
OPENAI_KEY = os.getenv("OPENAI_API_KEY", "")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "qwen3-embedding:0.6b")  # "none" = sin embeddings (solo BM25)
if EMBEDDING_MODEL.strip().lower() in ("", "none"):
    EMBEDDING_MODEL = ""
TIMEOUT = float(os.getenv("LLM_TIMEOUT", "600"))     # en CPU una llamada puede pasar de 2 min
# Tiempo máximo de UNA llamada de chat; 0 = sin límite propio (usa LLM_TIMEOUT). Con GPU una llamada tarda 1-6 s:
# si pasa de aquí es que el modelo se ha ido de vueltas (p. ej. razonamiento sin fin) y es mejor cortar.
CALL_TIMEOUT = float(os.getenv("LLM_CALL_TIMEOUT", "120"))  # en CPU súbelo (p. ej. 300) o ponlo a 0
# El modelo se queda cargado en memoria entre consultas (sin esto Ollama lo descarga a los 5 min y la siguiente
# consulta paga la carga, ≈15-40 s). Se manda en cada llamada, así no depende de cómo se arrancó Ollama.
KEEP_ALIVE = os.getenv("LLM_KEEP_ALIVE", "-1")   # -1 = siempre; también vale una duración como "30m"
if re.fullmatch(r"-?\d+", KEEP_ALIVE.strip()):
    KEEP_ALIVE = int(KEEP_ALIVE)   # Ollama solo acepta un número sin unidad como entero, no como texto


class LLMTimeout(TimeoutError):
    """Una llamada al modelo pasó de LLM_CALL_TIMEOUT."""
STATISTICS = []  # una entrada por llamada a Ollama: tokens y tiempos de lectura del prompt y generación


def _post(url, payload, headers=None, timeout=None):
    req = urllib.request.Request(url, json.dumps(payload).encode(),
                                 {"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout or TIMEOUT) as r:
        return json.loads(r.read())


def _is_timeout(e: Exception) -> bool:
    return isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)


def _chat(body: dict, think: bool) -> dict:
    """Una llamada a /api/chat con tiempo máximo. Si razonando se pasa de tiempo, se repite sin razonar."""
    try:
        return _post(f"{OLLAMA_URL}/api/chat", {**body, "think": think}, timeout=CALL_TIMEOUT or None)
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        return _post(f"{OLLAMA_URL}/api/chat", body, timeout=CALL_TIMEOUT or None)  # modelo sin modo de razonamiento
    except Exception as e:
        if not _is_timeout(e):
            raise
        if think:
            return _chat(body, False)
        raise LLMTimeout(f"el modelo no respondió en {CALL_TIMEOUT:.0f} s") from e


def llm_json(system: str, user: str, schema: dict, model: str | None = None, task: str = "") -> dict:
    """Return a dictionary matching the supplied JSON schema."""
    model = model or MODEL
    if BACKEND == "ollama":
        body = {"model": model, "stream": False, "format": schema, "options": {"temperature": 0},
                "keep_alive": KEEP_ALIVE,
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        # LLM_THINK_TASKS (p. ej. "diagnostician"): tareas a las que se deja razonar. Con think=False, qwen3:8b
        # (Ollama 0.40) marca siempre "cuatrimestre" como dato que falta y casi todo acaba en aclaración.
        think_tasks = {t.strip() for t in os.getenv("LLM_THINK_TASKS", "").split(",") if t.strip()}
        # sin "pensar" por defecto: en CPU el razonamiento previo multiplica la latencia
        r = _chat(body, task in think_tasks or "all" in think_tasks)
        ns = 1e9
        STATISTICS.append({"task": task, "model": model,
                             "tokens_prompt": r.get("prompt_eval_count", 0), "s_prompt": r.get("prompt_eval_duration", 0) / ns,
                             "tokens_gen": r.get("eval_count", 0), "s_gen": r.get("eval_duration", 0) / ns,
                             "s_carga": r.get("load_duration", 0) / ns, "s_total": r.get("total_duration", 0) / ns})
        try:
            return json.loads(r["message"]["content"])
        except json.JSONDecodeError as e:
            raise ValueError(f"JSON inválido de {model} ({task}): {r['message']['content'][:200]!r}") from e
    if BACKEND == "openai":
        r = _post(f"{OPENAI_URL}/chat/completions", {
            "model": model, "temperature": 0,
            "response_format": {"type": "json_schema", "json_schema": {"name": "output", "schema": schema}},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
            {"Authorization": f"Bearer {OPENAI_KEY}"})
        return json.loads(r["choices"][0]["message"]["content"])
    return _mock(task, user)


def embed(textos: list[str]) -> list[list[float]] | None:
    """Embeddings multilingües vía Ollama (p. ej. qwen3-embedding:0.6b). None = solo búsqueda léxica."""
    if BACKEND != "ollama" or not EMBEDDING_MODEL:
        return None
    out = []   # por lotes: en CPU una sola llamada con todo el corpus pasa del TIMEOUT
    for i in range(0, len(textos), 16):
        out += _post(f"{OLLAMA_URL}/api/embed", {"model": EMBEDDING_MODEL, "input": textos[i:i + 16],
                                                     "keep_alive": KEEP_ALIVE})["embeddings"]
    return out


def _mock(task, user):
    """Return deterministic responses for flow testing without a model."""
    lowered = user.lower()
    if task == "diagnostician":
        domain = ("learning_agreement" if any(k in lowered for k in ("learning", "erasmus", "movilidad", "mobilitat"))
                   else "enrollment" if any(k in lowered for k in ("matr", "asignatura", "assignatura")) else "documental")
        category = "human_support" if any(k in lowered for k in ("hablar con", "persona", "queja", "recurso")) else "informational"
        if any(k in lowered for k in ("horario", "grupos")):
            domain = "schedule"
        q = user.split("Consulta:", 1)[-1].strip()
        subs = [re.sub(r"^(?:y|i|and)\s+", "", s.strip(" ¿?.,"), flags=re.I).capitalize() + "?" for s in re.split(r"\?\s*(?:y\s+)?¿|\s+y además\s+", q, flags=re.I) if s.strip(" ¿?.,")]
        return {"domain": domain, "tipo": category, "language": "es", "profile": None, "missing_data": [],
                "subqueries": subs if len(subs) > 1 else []}
    if task == "schedule_params":
        return {}   # modo de ensayo: los datos los lee schedule_hints sin modelo
    if task == "agent":
        return {"answer": "Según la fuente [1], consulta el procedimiento indicado.", "citations": [1],
                "next_actions": ["Revisar la fuente [1]"], "warnings": []}
    if task == "supervisor":
        return {"soportada": True, "lenguaje_de_decision": False, "problemas": []}
    return {}

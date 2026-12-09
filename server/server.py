"""Remote gateway for the assistant: runs the pipeline on the server laptop and serves the web UI.

    Any browser ──HTTPS──▶ Tailscale Funnel ──▶ 127.0.0.1:8080 (this gateway) ──▶ pipeline ──▶ Ollama 127.0.0.1:11434

Only the standard library is used (Python 3.10+). Ollama is never exposed: the gateway runs the whole
RAG pipeline locally and only answers /v1/queries. Everything except / and /health needs a personal token:

    python server/server.py token new edgar      # creates one and prints it ONCE
    python server/server.py token new ana --perfil grado   # signed-in student: the account offers the profile;
                                                           # it is used only if the student allows it (/v1/me/consent)
    python server/server.py token list
    python server/server.py token revoke edgar   # takes effect immediately, no restart
    python server/server.py memory list          # answers reused from the query memory
    python server/server.py memory forget <id>   # drop one (e.g. a wrong answer) · memory clear: drop all

Run:
    python server/server.py                      # real mode: Ollama + qwen3:8b by default
    python server/server.py --mock               # rehearsal on any computer: no model, no token, fake answers

Environment (optional): LLM_MODEL (qwen3:8b), EMBEDDING_MODEL (qwen3-embedding:0.6b), SERVER_PORT (8080),
OLLAMA_URL (http://127.0.0.1:11434), SERVER_DATA (~/.etseib-assistant), MOCK_STAGE_DELAY (1.5 s in --mock).
"""
import hashlib
import hmac
import json
import os
import queue
import secrets
import sys
import threading
import time
import traceback
import urllib.request
import uuid
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MOCK = "--mock" in sys.argv
if MOCK:
    os.environ["LLM_BACKEND"] = "mock"
os.environ.setdefault("LLM_BACKEND", "ollama")
os.environ.setdefault("LLM_MODEL", "qwen3:8b")
os.environ.setdefault("OLLAMA_URL", "http://127.0.0.1:11434")   # read by assistant/llm.py at import time

PORT = int(os.getenv("SERVER_PORT", "8080"))
OLLAMA = os.environ["OLLAMA_URL"]
DATA_DIR = Path(os.getenv("SERVER_DATA", Path.home() / ".etseib-assistant"))
TOKENS = DATA_DIR / "tokens.json"       # only the SHA-256 of each token is stored
ACCESS_LOG = DATA_DIR / "access.jsonl"  # who called what, status and duration (never the query text)
TRACES = DATA_DIR / "traces"            # full trace of every query (debugging and evaluation)
CONSENT = DATA_DIR / "consent.json"     # whether each student lets the assistant use the data of their account
MEMORY_FILE = DATA_DIR / "answer_memory.json"   # verified answers reused for equivalent queries
USE_MEMORY = os.getenv("ANSWER_MEMORY", "on").lower() != "off"
UI = HERE / "ui.html"
MAX_QUEUE = int(os.getenv("SERVER_MAX_QUEUE", "20"))
HISTORY = int(os.getenv("SERVER_HISTORY", "30"))    # recent queries reloaded at start-up
MAX_BODY = 64_000
STAGE_DELAY = float(os.getenv("MOCK_STAGE_DELAY", "1.5")) if MOCK else 0.0
PROFILES = ("grado", "master", "doctorado", "movilidad_entrante", "movilidad_saliente")
MOCK_PROFILE = os.getenv("MOCK_PROFILE") or None   # --mock: simulate a signed-in student with this profile
CORPUS = ROOT / "data" / "corpus"
AUTH = not MOCK                         # --mock only listens on 127.0.0.1 and returns fake answers


# ───────────────────────── tokens ─────────────────────────
def _hash(t): return hashlib.sha256(t.encode()).hexdigest()


def _read_tokens():
    return json.loads(TOKENS.read_text(encoding="utf-8")) if TOKENS.exists() else {}


def token_command(args):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tk = _read_tokens()
    if args[:1] == ["new"] and len(args) in (2, 4) and (len(args) == 2 or args[2] == "--perfil"):
        profile = args[3] if len(args) == 4 else None
        if profile and profile not in PROFILES:
            return print(f"Perfil no válido. Usa uno de: {', '.join(PROFILES)}")
        t = secrets.token_urlsafe(32)
        tk[args[1]] = {"sha256": _hash(t), "created": datetime.now().isoformat(timespec="seconds"), "profile": profile}
        TOKENS.write_text(json.dumps(tk, indent=2), encoding="utf-8")
        print(f"Token para {args[1]}{' (perfil ' + profile + ')' if profile else ''} (cópialo ahora; no se vuelve a mostrar):\n\n{t}\n")
    elif args[:1] == ["revoke"] and len(args) == 2:
        print("Revocado." if tk.pop(args[1], None) else "No existe.")
        TOKENS.write_text(json.dumps(tk, indent=2), encoding="utf-8")
    elif args[:1] == ["list"]:
        for n, v in tk.items():
            print(f"{n:15} creado {v['created']}  perfil {v.get('profile') or '-'}")
    else:
        print("Uso: python server/server.py token new <nombre> [--perfil grado|master|...]  ·  token revoke <nombre>  ·  token list")


def account_profile(user):
    """Profile linked to the account (simulates the student's record after signing in with the UPC account)."""
    if not AUTH:
        return MOCK_PROFILE
    return _read_tokens().get(user, {}).get("profile")


def consent_of(user):
    """True / False once the student has answered, None while they have not been asked."""
    return (json.loads(CONSENT.read_text(encoding="utf-8")) if CONSENT.exists() else {}).get(user)


def set_consent(user, allow):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = json.loads(CONSENT.read_text(encoding="utf-8")) if CONSENT.exists() else {}
    c[user] = bool(allow)
    CONSENT.write_text(json.dumps(c, indent=2), encoding="utf-8")


def profile_of(user):
    """The account's profile is used only if the student allowed it."""
    return account_profile(user) if consent_of(user) else None


def memory_command(args):
    """Operator view of the query memory. The server may keep running: it re-reads the file when it changes."""
    data = json.loads(MEMORY_FILE.read_text(encoding="utf-8")) if MEMORY_FILE.exists() else {"entries": [], "stats": {}}
    if args[:1] == ["list"]:
        for e in data["entries"]:
            print(f"{e['id']}  {e['hits']:>3} usos  {e['profile'] or '-':18} {e['query'][:70]}")
        print(f"\n{len(data['entries'])} entradas · {data['stats']}")
    elif args[:1] == ["forget"] and len(args) == 2:
        n = len(data["entries"])
        data["entries"] = [e for e in data["entries"] if e["id"] != args[1]]
        MEMORY_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print("Olvidada." if len(data["entries"]) < n else "No existe.")
    elif args[:1] == ["clear"]:
        data["entries"] = []
        MEMORY_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print("Memoria vaciada.")
    else:
        print("Uso: python server/server.py memory list|clear|forget <id>")


def who(header):
    """Owner of the token, or None. Constant-time comparison; the file is re-read so revoking needs no restart."""
    if not AUTH:
        return "ensayo"
    if not header or not header.startswith("Bearer "):
        return None
    h = _hash(header[7:].strip())
    for name, v in _read_tokens().items():
        if hmac.compare_digest(h, v["sha256"]):
            return name
    return None


# ───────────────────────── pipeline (single worker queue) ─────────────────────────
JOBS, QUEUE = {}, queue.Queue()
PIPE = {}
CURRENT = {"job": None}   # one worker, so there is at most one running job


def _mark(stage):
    j = JOBS.get(CURRENT["job"])
    if j is not None:
        j["stage"] = stage
        j["stages"].append([stage, round(time.time() - j["started"], 2)])
    if STAGE_DELAY:
        time.sleep(STAGE_DELAY)   # rehearsal only: makes the stages visible in the UI


RELOAD_LOCK = threading.Lock()


def build_index():
    """(Re)construye índice y memoria a partir de data/corpus. Se llama al arrancar y tras actualizar documentos:
    los embeddings de los fragmentos que no han cambiado salen de la caché, así que recargar tarda segundos."""
    A, L = PIPE["agents"], PIPE["llm"]
    from assistant.corpus import load_corpus
    from assistant.memory import AnswerMemory, fingerprint
    from assistant.retrieval import Index
    with RELOAD_LOCK:
        t = time.time()
        index = Index(load_corpus(ROOT / "data" / "corpus"))
        faq = json.loads((ROOT / "data" / "faq.json").read_text(encoding="utf-8"))
        # la huella del corpus cambia con cualquier documento: la memoria descarta las respuestas antiguas
        memory = AnswerMemory(None if MOCK else MEMORY_FILE, fingerprint(index.fragments, faq)) if USE_MEMORY else None
        if memory is not None:
            memory.lookup = _wrap(memory.lookup, "memory")
        search = index.search

        def search_and_record(*a, **k):
            _mark("retrieval")
            res = search(*a, **k)
            j = JOBS.get(CURRENT["job"])
            if j is not None:
                today = k.get("today") or (a[1] if len(a) > 1 else date.today())
                # text as the agent sees it: each deadline annotated by the deterministic deadline tool
                j["retrieved"] = [{"n": n, "id": f.id, "source": f.source, "section": f.section, "url": f.url,
                                   "version": f.version, "score": round(s, 4),
                                   "text": A.annotate_deadlines(f.text, today)[:1500]}
                                  for n, (f, s) in enumerate(res, 1)]
            return res
        index.search = search_and_record
        PIPE.update(index=index, faq=faq, memory=memory, loaded=datetime.now().isoformat(timespec="seconds"))
        return {"fragments": len(index.fragments), "seconds": round(time.time() - t, 1)}


def _wrap(fn, stage):
    def f(*a, **k):
        _mark(stage)
        return fn(*a, **k)
    return f


def load_pipeline():
    sys.path.insert(0, str(ROOT))
    import assistant.agents as A
    import assistant.llm as L
    import assistant.schedule as S
    from assistant.pipeline import handle_query
    PIPE.update(llm=L, handle=handle_query, agents=A)
    # Instrumentation without touching assistant/: pipeline.py calls A.<function>, so wrapping the
    # module attributes is enough for the UI to see the current stage and the retrieved fragments.
    A.diagnose = _wrap(A.diagnose, "diagnosis")
    A.answer = _wrap(A.answer, "drafting")
    A.supervise = _wrap(A.supervise, "verification")
    A.schedule_params = _wrap(A.schedule_params, "drafting")
    S.verify = _wrap(S.verify, "verification")
    r = build_index()   # embeddings computed at start-up (cached on disk)
    print(f"Pipeline cargado en {r['seconds']:.1f} s ({r['fragments']} fragmentos, "
          f"backend {L.BACKEND}, modelo {L.MODEL})")


def worker():
    L = PIPE["llm"]
    while True:
        jid = QUEUE.get()
        j = JOBS[jid]
        if j["status"] == "cancelled":   # cancelled while it was waiting in the queue
            continue
        j.update(status="running", started=time.time(), stage="start", stages=[], retrieved=[])
        CURRENT["job"] = jid
        n0 = len(L.STATISTICS)
        try:
            inp = j["input"]
            today = date.fromisoformat(inp.get("today") or date.today().isoformat())
            trace = PIPE["handle"](inp["query"], PIPE["index"], PIPE["faq"], today, inp.get("profile"),
                                   memory=PIPE["memory"], use_memory=not inp.get("no_memory"),
                                   use_supervisor=not inp.get("no_supervisor"))
            if "retrieved_view" in trace:   # answer from the memory: show the sources it was based on
                j["retrieved"] = trace["retrieved_view"]
            j.update(status="done", result=trace["output"], latency_s=trace["latency_s"],
                     detail={k: trace.get(k) for k in ("diagnosis", "route", "faq", "supervisor", "memory",
                                                       "memory_stored", "subqueries", "schedule", "rules",
                                                       "escalation_source")})
            if trace["output"].get("action") == "escalate":
                j["ticket_status"] = "offered"
        except Exception as e:  # returned to the client; the stack trace stays in the console
            traceback.print_exc()
            trace = {"error": f"{type(e).__name__}: {e}"}
            j.update(status="error", error=trace["error"])
        j["llm_calls"] = [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()}
                          for s in L.STATISTICS[n0:]]
        if j.get("cancel_requested"):   # the student cancelled it while it ran: the result is kept only in the trace
            j["status"] = "cancelled"
        j["finished"] = time.time()
        j["stage"] = j["status"]
        CURRENT["job"] = None
        j["trace"] = trace
        _persist(jid)
        j["event"].set()


def _persist(jid):
    """Write the full trace plus the server view to disk (not in --mock)."""
    if MOCK:
        return
    j = JOBS[jid]
    try:
        TRACES.mkdir(parents=True, exist_ok=True)
        trace = {**j.get("trace", {}), "_server": {k: v for k, v in j.items() if k not in ("event", "trace")}}
        (TRACES / f"{jid}.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2, default=str),
                                            encoding="utf-8")
    except Exception:
        traceback.print_exc()


def load_history():
    """Reload the latest finished queries so the UI history survives a restart."""
    if MOCK or not TRACES.exists():
        return
    for p in sorted(TRACES.glob("*.json"), key=lambda p: p.stat().st_mtime)[-HISTORY:]:
        try:
            trace = json.loads(p.read_text(encoding="utf-8"))
            r = trace.pop("_server", None)
            if r and r.get("status") in ("done", "error", "cancelled"):
                ev = threading.Event()
                ev.set()
                JOBS[r["id"]] = {**r, "trace": trace, "event": ev}
        except Exception:
            pass


def view(jid):
    j = JOBS[jid]
    v = {k: j[k] for k in ("id", "status", "created", "result", "error", "latency_s", "stage", "stages",
                           "retrieved", "detail", "llm_calls", "user", "ticket_status") if k in j}
    r = v.get("result")
    if r and "ticket_draft" in r:
        # the draft is only shown once the student has said yes
        r = {k: x for k, x in r.items() if k != "ticket_draft"}
        if j.get("ticket_status") == "accepted":
            r["ticket"] = j["result"]["ticket_draft"]
            r["ticket_text"] = PIPE["agents"].ticket_text(j["result"]["ticket_draft"]) if PIPE else ""
        v["result"] = r
    v.update(query=j["input"].get("query"), profile=j["input"].get("profile"), today=j["input"].get("today"))
    if j["status"] == "running":
        v["elapsed_s"] = round(time.time() - j["started"], 1)
    if j["status"] == "queued":
        v["ahead"] = sum(1 for t in JOBS.values() if t["status"] in ("queued", "running") and t["created"] < j["created"])
    return v


# ───────────────────────── HTTP ─────────────────────────
class Gateway(BaseHTTPRequestHandler):
    server_version = "ETSEIBAssistant/2"

    def log_message(self, *a):  # own log in access.jsonl
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)
        self._code = code

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("cuerpo demasiado grande")
        return self.rfile.read(n) if n else b""

    def _handle(self, method):
        t0, self._code, user = time.time(), 0, None
        path, _, qs = self.path.partition("?")
        try:
            if path in ("/", "/ui") and method == "GET":   # the page holds no data; it asks for the token
                return self._send(200, UI.read_bytes(), "text/html; charset=utf-8")
            if path == "/health" and method == "GET":
                L = PIPE.get("llm")
                return self._send(200, {"ok": bool(PIPE), "auth": AUTH, "backend": getattr(L, "BACKEND", None),
                                        "model": getattr(L, "MODEL", None), "ollama": None if MOCK else _ollama_version(),
                                        "fragments": len(PIPE["index"].fragments) if PIPE else 0,
                                        "queued": QUEUE.qsize(),
                                        "running_s": round(time.time() - JOBS[CURRENT["job"]]["started"], 1)
                                        if CURRENT["job"] in JOBS else None,
                                        "memory": PIPE["memory"].summary() if PIPE.get("memory") else None})
            if path == "/v1/admin/reload" and method == "POST":   # actualizar_corpus.py, solo desde este PC
                if self.client_address[0] != "127.0.0.1" or self.headers.get("X-Forwarded-For"):
                    return self._send(403, {"error": "solo desde el propio servidor"})
                return self._send(200, build_index())
            user = who(self.headers.get("Authorization"))
            if not user:
                return self._send(401, {"error": "falta un token válido (Authorization: Bearer ...)"})
            if path == "/v1/me" and method == "GET":
                return self._send(200, self._me(user))
            if path == "/v1/me/consent" and method == "POST":
                set_consent(user, json.loads(self._body() or b"{}").get("allow"))
                return self._send(200, self._me(user))
            if path.startswith("/v1/admin/"):
                return self._admin(method, path.split("/")[3:])
            if path.startswith("/v1/docs/") and method == "GET":
                return self._doc(path.rsplit("/", 1)[1])
            if path == "/v1/queries" and method == "GET":
                last = sorted(JOBS.values(), key=lambda t: t["created"], reverse=True)[:HISTORY]
                return self._send(200, [{"id": t["id"], "status": t["status"], "created": t["created"],
                                         "latency_s": t.get("latency_s"), "query": t["input"].get("query"),
                                         "action": (t.get("result") or {}).get("action"),
                                         "escalation_source": (t.get("detail") or {}).get("escalation_source")}
                                        for t in last])
            if path == "/v1/queries" and method == "POST":
                return self._new_query(user, "wait=1" in qs)
            if path.startswith("/v1/queries/") and path.endswith("/cancel") and method == "POST":
                return self._cancel(user, path.split("/")[3])
            if path.startswith("/v1/queries/") and path.endswith("/ticket") and method == "POST":
                return self._ticket(user, path.split("/")[3])
            if path.startswith("/v1/queries/") and method == "GET":
                jid = path.rsplit("/", 1)[1]
                return self._send(200, view(jid)) if jid in JOBS else self._send(404, {"error": "no existe"})
            return self._send(404, {"error": "ruta no permitida"})
        except ValueError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})
        finally:
            _log({"ts": datetime.now().isoformat(timespec="seconds"), "user": user,
                  "ip": self.headers.get("X-Forwarded-For") or self.client_address[0],
                  "method": method, "path": path, "code": self._code, "ms": round((time.time() - t0) * 1000)})

    def _admin(self, method, parts):
        """Actualización de documentos desde la vista técnica (assistant/updater.py)."""
        from assistant import updater as U
        op, arg = parts[0], (parts[1] if len(parts) > 1 else None)
        if op == "docs" and method == "GET":
            return self._send(200, {"docs": U.documents(), "pending": U.pending(), "revertible": U.revertible(),
                                    "loaded": PIPE.get("loaded"), "fragments": len(PIPE["index"].fragments)})
        if method != "POST":
            return self._send(404, {"error": "ruta no permitida"})
        if op == "check":
            body = json.loads(self._body() or b"{}")
            U.check(demo=bool(body.get("demo")), log=lambda *a: None)
            return self._send(200, {"pending": U.pending()})
        if op == "apply" and arg:
            h = U.apply(arg)
            return self._send(200, {"applied": h, "reload": build_index()})
        if op == "discard" and arg:
            return self._send(200, {"discarded": U.discard(arg)})
        if op == "revert" and arg:
            h = U.revert(arg)
            return self._send(200, {"reverted": h, "reload": build_index()})
        return self._send(404, {"error": "ruta no permitida"})

    def _doc(self, doc_id):
        """Full source document used in an answer, so the student can open and check it."""
        stem = doc_id.split("#")[0]
        f = CORPUS / f"{stem}.md"
        if not stem.replace("_", "").replace("-", "").isalnum() or not f.is_file():
            return self._send(404, {"error": "documento no encontrado"})
        raw = f.read_text(encoding="utf-8")
        meta, body = {}, raw
        if raw.startswith("---\n") and "\n---\n" in raw[4:]:
            head, body = raw[4:].split("\n---\n", 1)
            meta = {k.strip(): v.strip() for k, v in (l.split(":", 1) for l in head.splitlines() if ":" in l)}
        return self._send(200, {"id": stem, "title": meta.get("title", stem), "url": meta.get("url", ""),
                                "valid_from": meta.get("valid_from"), "valid_until": meta.get("valid_until"),
                                "profiles": meta.get("profiles", ""), "text": body.strip()})

    def _ticket(self, user, jid):
        """The student answers "¿Quieres que te prepare el borrador del ticket?" (accept: true/false)."""
        j = JOBS.get(jid)
        if not j or j.get("ticket_status") not in ("offered", "accepted", "declined"):
            return self._send(404, {"error": "esta consulta no tiene un ticket que ofrecer"})
        if AUTH and j.get("user") != user:
            return self._send(403, {"error": "solo quien hizo la consulta puede pedir su ticket"})
        try:
            accept = json.loads(self._body() or b"{}").get("accept")
        except json.JSONDecodeError:
            raise ValueError("el cuerpo no es JSON")
        if not isinstance(accept, bool):
            raise ValueError("falta 'accept' (true o false)")
        j["ticket_status"] = "accepted" if accept else "declined"
        _persist(jid)
        return self._send(200, view(jid))

    def _cancel(self, user, jid):
        """Cancel a query. Queued: it never runs. Running: the UI is freed at once; the model call in progress
        ends by itself (at most LLM_CALL_TIMEOUT) and its result is discarded."""
        j = JOBS.get(jid)
        if not j:
            return self._send(404, {"error": "no existe"})
        if AUTH and j.get("user") != user:
            return self._send(403, {"error": "solo quien hizo la consulta puede cancelarla"})
        if j["status"] == "queued":
            j.update(status="cancelled", stage="cancelled", finished=time.time())
            j["event"].set()
            _persist(jid)
        elif j["status"] == "running":
            j["cancel_requested"] = True
            j.update(status="cancelled", stage="cancelled")
        return self._send(200, view(jid))

    def _me(self, user):
        """What the account offers, whether the student allowed its use, and the profile actually applied."""
        offered, p = account_profile(user), profile_of(user)
        return {"user": user, "account": {"profile": offered} if offered else None, "consent": consent_of(user),
                "profile": p, "profile_from_account": bool(p)}

    def _new_query(self, user, wait):
        try:
            e = json.loads(self._body() or b"{}")
        except json.JSONDecodeError:
            raise ValueError("el cuerpo no es JSON")
        if not isinstance(e.get("query"), str) or not e["query"].strip() or len(e["query"]) > 2000:
            raise ValueError("falta 'query' (texto de 1 a 2000 caracteres)")
        if e.get("today"):
            date.fromisoformat(e["today"])   # ValueError -> 400
        if QUEUE.qsize() >= MAX_QUEUE:
            return self._send(429, {"error": f"cola llena ({MAX_QUEUE}); prueba más tarde"})
        account_profile = profile_of(user)
        if account_profile:          # signed-in student: the account's profile wins over what the page sends
            e["profile"] = account_profile
        jid = uuid.uuid4().hex[:12]
        JOBS[jid] = {"id": jid, "status": "queued", "created": time.time(), "user": user,
                     "input": {k: e.get(k) for k in ("query", "profile", "today", "no_memory", "no_supervisor")}, "event": threading.Event()}
        QUEUE.put(jid)
        if wait:
            JOBS[jid]["event"].wait()
            return self._send(200, view(jid))
        return self._send(202, view(jid))

    def do_GET(self): self._handle("GET")
    def do_POST(self): self._handle("POST")


def _ollama_version():
    try:
        with urllib.request.urlopen(OLLAMA + "/api/version", timeout=3) as r:
            return json.loads(r.read()).get("version")
    except Exception as e:
        return f"sin respuesta ({e.__class__.__name__})"


_LOG_LOCK = threading.Lock()


def _log(row):
    if MOCK:
        return
    with _LOG_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with ACCESS_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def main():
    if sys.argv[1:2] == ["token"]:
        return token_command(sys.argv[2:])
    if sys.argv[1:2] == ["memory"]:
        return memory_command(sys.argv[2:])
    if AUTH and not _read_tokens():
        sys.exit("No hay tokens. Crea uno antes:  python server/server.py token new <tu_nombre>")
    load_pipeline()
    load_history()
    threading.Thread(target=worker, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Gateway)   # never 0.0.0.0: outside access only via the tunnel
    print(f"Interfaz: http://127.0.0.1:{PORT}/" + ("   [MODO ENSAYO: respuestas falsas, sin token]" if MOCK else
          f"   ·  Ollama {_ollama_version()}  ·  datos en {DATA_DIR}"))
    srv.serve_forever()


if __name__ == "__main__":
    main()

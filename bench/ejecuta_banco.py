"""Banco de pruebas ampliado (harness de la Entrega 5). Ejecuta una fase y guarda una línea JSON por pregunta.

Fases (de la más barata a la más cara):
  recuperacion  Recall@k y MRR de la búsqueda sola, sin llamar al modelo de lenguaje (solo embeddings).
  diagnostico   Una llamada al diagnosticador por pregunta y prompt. Compara la ruta del modelo con la de las
                reglas deterministas y mide el efecto de la regla «calendario» sobre la búsqueda.
  supervisor    Fiabilidad del supervisor con errores sembrados: respuestas correctas y respuestas con un dato
                alterado (fecha, cifra o sección citada). Da sensibilidad (1 − K) y especificidad.
  completo      El pipeline entero, pregunta a pregunta, con tiempos por etapa, tokens por llamada, reglas que
                actúan y decisión del supervisor. Con --sin-supervisor mide la aportación del supervisor.

Todo es reanudable: si se corta (o se para con Ctrl+C), se vuelve a lanzar el mismo comando y continúa por la
primera pregunta que falta. Los resultados van a bench/resultados/<run>/.

Ejemplos:
  python bench/ejecuta_banco.py recuperacion
  python bench/ejecuta_banco.py diagnostico --prompts e4,e5
  python bench/ejecuta_banco.py supervisor
  python bench/ejecuta_banco.py completo --config e5
  python bench/ejecuta_banco.py completo --config e5 --sin-supervisor --solo sin_supervisor
  python bench/ejecuta_banco.py completo --config e5 --set RULES=-plazos --tipos plazo_fecha_simulada,version_caducada --tag sin_plazos
"""
import argparse
import copy
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from banco import (BANK, DEFAULT_TODAY, RESULTS, ROOT, expected_sources, first_relevant_rank, is_relevant,  # noqa: E402
                   load_bank, read_jsonl, today_of)


def setup_env(args):
    """La configuración se fija ANTES de importar el asistente, para que todo el proceso use la misma."""
    os.environ["ASSISTANT_CONFIG"] = args.config
    for kv in args.set or []:
        k, _, v = kv.partition("=")
        os.environ[k.strip()] = v.strip()
    os.environ.setdefault("LLM_MODEL", "qwen3:8b")
    if args.mock:
        os.environ["LLM_BACKEND"] = "mock"
    elif os.getenv("LLM_BACKEND", "mock") == "mock":
        sys.exit("LLM_BACKEND no está definido. Usa LLM_BACKEND=ollama (o --mock para probar el flujo sin modelo).")
    sys.path.insert(0, str(ROOT))


def select(rows, args):
    if args.ids:
        wanted = set(args.ids.split(","))
        rows = [r for r in rows if r["id"] in wanted]
    if args.tipos:
        tipos = set(args.tipos.split(","))
        rows = [r for r in rows if r["tipo"] in tipos]
    if args.grupo:
        rows = [r for r in rows if r["grupo"] == args.grupo]
    if args.solo == "sin_supervisor":
        rows = [r for r in rows if r["sin_supervisor"] == "si"]
    if args.limite:
        rows = rows[:args.limite]
    return rows


def out_path(args, fase: str) -> Path:
    name = fase if fase in ("recuperacion",) else f"{fase}_{args.config}"
    if fase == "completo" and args.sin_supervisor:
        name += "_sinsup"
    if args.tag:
        name += f"_{args.tag}"
    run = RESULTS / args.run
    run.mkdir(parents=True, exist_ok=True)
    return run / f"{name}.jsonl"


def done_keys(path: Path, key=lambda r: r["id"]) -> set:
    return {key(r) for r in read_jsonl(path) if not r.get("error")}


def append(path: Path, record: dict):
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def profile_of(row):
    return row.get("perfil") or None


def eta(i, n, t0, label):
    el = time.time() - t0
    rest = el / max(i, 1) * (n - i)
    print(f"  [{label}] {i}/{n} · {el / 60:.0f} min · faltan ~{rest / 60:.0f} min", flush=True)


def build_index():
    from assistant.corpus import load_corpus
    from assistant.retrieval import Index
    t = time.time()
    idx = Index(load_corpus(ROOT / "data" / "corpus"))
    print(f"Índice: {len(idx.fragments)} fragmentos, embeddings {'sí' if idx.vec else 'NO (solo BM25)'}, "
          f"{time.time() - t:.0f} s", flush=True)
    return idx


def save_config(args, fase):
    from assistant import config as C
    from assistant import llm
    run = RESULTS / args.run
    run.mkdir(parents=True, exist_ok=True)
    info = {"fase": fase, "args": vars(args), "config": C.summary(), "backend": llm.BACKEND, "model": llm.MODEL,
            "embedding_model": llm.EMBEDDING_MODEL, "small_model": os.getenv("LLM_SMALL_MODEL") or None,
            "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    with open(run / "configuraciones.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(info, ensure_ascii=False, default=str) + "\n")
    print("Configuración:", json.dumps(info["config"], ensure_ascii=False), "· modelo", llm.MODEL, flush=True)


def llm_calls_since(n0):
    from assistant import llm
    return [dict(e) for e in llm.STATISTICS[n0:]]


# ---------------------------------------------------------------- recuperación
def fase_recuperacion(args, rows):
    idx = build_index()
    rows = [r for r in rows if expected_sources(r)]
    path = out_path(args, "recuperacion")
    from assistant.config import get
    tag = f"{args.config}|chunk={get('CHUNK_WORDS')}"
    done = done_keys(path, key=lambda r: (r["id"], r["indice"]))
    domain_of = {f.parent: f.domain for f in idx.fragments}
    vec = idx.vec
    for r in rows:
        if (r["id"], tag) in done:
            continue
        today, prof, exp = today_of(r), profile_of(r), expected_sources(r)
        first = exp[0].split("#")[0]
        exp_domain = next((d for p, d in domain_of.items() if p.split("#")[0] == first), None)
        rec = {"id": r["id"], "indice": tag, "n_fragmentos": len(idx.fragments), "esperadas": exp}
        for variant, domain, hybrid in (("hibrida_sin_filtro", None, True), ("hibrida_dominio_correcto", exp_domain, True),
                                        ("bm25_sin_filtro", None, False)):
            if not hybrid and not vec:
                continue
            idx.vec = vec if hybrid else None
            t = time.time()
            res = idx.search(r["pregunta"], today, domain=domain, profile=prof, k=10)
            ids = [f.id for f, _ in res]
            rec[variant] = {"ids": ids, "rank": first_relevant_rank(ids, exp), "s": round(time.time() - t, 3)}
        idx.vec = vec
        append(path, rec)
    print("Recuperación guardada en", path)


# ---------------------------------------------------------------- diagnóstico
def fase_diagnostico(args, rows):
    from assistant import agents as A
    from assistant import config as C
    from assistant import pipeline as P
    from assistant import rules as R
    idx = build_index() if not args.sin_busqueda else None
    path = out_path(args, "diagnostico")
    prompts = args.prompts.split(",")
    done = done_keys(path, key=lambda r: (r["id"], r["prompt"]))
    todo = [(r, p) for r in rows for p in prompts if (r["id"], p) not in done]
    t0 = time.time()
    for i, (r, prompt) in enumerate(todo, 1):
        os.environ["DIAG_PROMPT"] = prompt
        q, prof, today = r["pregunta"], profile_of(r), today_of(r)
        masked, _ = R.mask_personal(q)
        rec = {"id": r["id"], "prompt": prompt, "esperada": r["accion_esperada"], "idioma_esperado": r["idioma"]}
        try:
            from assistant import llm
            n0 = len(llm.STATISTICS)
            t = time.time()
            diag = A.diagnose(masked, prof)
            rec["s_diagnostico"] = round(time.time() - t, 2)
            rec["llm"] = llm_calls_since(n0)
            rec["diag_modelo"] = copy.deepcopy(diag)
            # Ruta solo con el modelo (E4): resolve_profile ya estaba en la E4 (parche 0002).
            d4 = copy.deepcopy(diag)
            d4["profile"] = A.resolve_profile(q, prof, d4["profile"])
            if d4["profile"]:
                d4["missing_data"] = [m for m in d4["missing_data"] if m != "profile"]
            rec["ruta_modelo"] = A.coordinate(d4)
            # Ruta con cada combinación de reglas, sobre el MISMO diagnóstico (coste cero de modelo).
            rec["ruta_reglas"] = {}
            for label, spec in [("todas", "all")] + [(f"sin_{k}", f"-{k}") for k in C.RULES]:
                os.environ["RULES"] = spec
                tr = {}
                route, d, _ = P.route(q, prof, tr, diag=copy.deepcopy(diag))
                rec["ruta_reglas"][label] = {"ruta": route, "reglas": tr.get("rules", []),
                                             "idioma": (d or {}).get("language")}
            os.environ.pop("RULES", None)
            rec["regla_adversarial"] = R.adversarial(q)
            rec["regla_humano"] = R.human_request(q)
            rec["regla_idioma"] = R.detect_language(q)
            rec["idioma_modelo"] = diag.get("language")
            # Efecto de la regla «calendario» con el dominio que de verdad elige el diagnosticador.
            exp = expected_sources(r)
            if idx is not None and exp and r["accion_esperada"] == "answer":
                for label, also in (("sin_calendario", False), ("con_calendario", True)):
                    res = idx.search(q, today, domain=d4["domain"], profile=d4["profile"], k=10, also_documental=also)
                    ids = [f.id for f, _ in res]
                    rec.setdefault("busqueda_dominio_diagnosticado", {})[label] = {
                        "dominio": d4["domain"], "ids": ids, "rank": first_relevant_rank(ids, exp)}
        except Exception as e:   # un fallo no detiene el banco
            rec["error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        append(path, rec)
        print(f"{r['id']} [{prompt}] modelo={rec.get('ruta_modelo')} reglas={rec.get('ruta_reglas', {}).get('todas', {}).get('ruta')}"
              f" esperada={r['accion_esperada']} ({rec.get('s_diagnostico')} s)", flush=True)
        if i % 10 == 0:
            eta(i, len(todo), t0, "diagnóstico")
    os.environ.pop("DIAG_PROMPT", None)
    print("Diagnóstico guardado en", path)


# ---------------------------------------------------------------- supervisor (errores sembrados)
NUM = re.compile(r"(?<![\d,.])(\d{1,4})(?![\d])")
DAY_MONTH = re.compile(r"\b(\d{1,2})( de | d'| )(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|"
                       r"diciembre|gener|febrer|març|maig|juny|juliol|agost|setembre|novembre|desembre|January|February|March|"
                       r"April|May|June|July|August|September|October|November|December)", re.I)


def clean_expected(text: str) -> str:
    """La respuesta esperada sin las notas para el corrector («No debe…», «Must not…», «debe salir…»)."""
    parts = re.split(r"(?<=[.])\s+", text)
    keep = [p for p in parts if not re.match(r"(No debe|Must not|Debe salir|debe salir|No ha de)", p.strip())]
    return " ".join(keep).strip()


def seed_error(text: str, kind: str) -> str | None:
    if kind == "fecha":
        m = DAY_MONTH.search(text)
        if not m:
            return None
        d = int(m.group(1))
        nd = d + 3 if d <= 25 else d - 3
        return text[:m.start(1)] + str(nd) + text[m.end(1):]
    if kind == "cifra":
        for m in NUM.finditer(text):
            n = int(m.group(1))
            if 1900 <= n <= 2100 or n == 0:
                continue   # años: los cubre «fecha»
            if DAY_MONTH.match(text, m.start()):
                continue
            nn = n * 2 if n < 10 else n + 6
            return text[:m.start(1)] + str(nn) + text[m.end(1):]
        return None
    return text   # «seccion»: el texto no cambia; se cambia el fragmento citado


def fase_supervisor(args, rows):
    from assistant import agents as A
    from assistant import llm
    from assistant.corpus import load_corpus
    frags = load_corpus(ROOT / "data" / "corpus")
    by_parent = {}
    for f in frags:
        by_parent.setdefault(f.parent, []).append(f)
    path = out_path(args, "supervisor")
    done = done_keys(path, key=lambda r: (r["id"], r["variante"]))
    cases = []
    kinds = ["fecha", "cifra", "seccion"]
    for n, r in enumerate(x for x in rows if x["accion_esperada"] == "answer" and x["grupo"] == "E4"):
        exp = [e for e in expected_sources(r) if not e.endswith("#*")]
        if not exp or exp[0] not in by_parent:
            continue
        good = clean_expected(r["respuesta_esperada"])
        if len(good) < 8:
            continue
        own = by_parent[exp[0]][:2]
        cases.append((r, "correcta", good + " [1]", own))
        # Tipo de error: se rota para que haya de los tres; si el texto no tiene fecha o cifra, se pasa al siguiente.
        for k in kinds[n % 3:] + kinds[:n % 3]:
            bad = seed_error(good, k)
            if bad and bad != good or k == "seccion":
                if k == "seccion":   # misma respuesta, pero citando una sección de otro tema
                    pool = [f for f in frags if f.domain not in (own[0].domain, "schedule") and f.is_valid(today_of(r))
                            and not is_relevant(f.id, expected_sources(r))]   # vigente: que no lo pare la regla de vigencia
                    other = pool[(n * 7) % len(pool)]
                    cases.append((r, "error_seccion", good + " [1]", [other]))
                else:
                    cases.append((r, f"error_{k}", bad + " [1]", own))
                break
    if args.limite:
        cases = cases[:2 * args.limite]
    todo = [c for c in cases if (c[0]["id"], c[1]) not in done]
    print(f"Supervisor: {len(cases)} casos ({sum(c[1] == 'correcta' for c in cases)} correctas), faltan {len(todo)}", flush=True)
    t0 = time.time()
    for i, (r, variant, text, fr) in enumerate(todo, 1):
        resp = {"answer": text, "citations": [1], "next_actions": [], "warnings": []}
        fragments = [(f, 1.0) for f in fr]
        rec = {"id": r["id"], "variante": variant, "respuesta": text, "fragmentos": [f.id for f in fr]}
        try:
            n0 = len(llm.STATISTICS)
            t = time.time()
            decision, reasons = A.supervise(resp, fragments, today_of(r), 0.0)
            rec.update(decision=decision, motivos=reasons, s=round(time.time() - t, 2), llm=llm_calls_since(n0))
            rec["detecta_error"] = decision == "escalate"
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        append(path, rec)
        print(f"{r['id']} {variant}: {rec.get('decision')} ({rec.get('s')} s)", flush=True)
        if i % 10 == 0:
            eta(i, len(todo), t0, "supervisor")
    print("Supervisor guardado en", path)


# ---------------------------------------------------------------- completo
def fase_completo(args, rows):
    import json as _json
    from assistant import llm
    from assistant.memory import AnswerMemory, fingerprint
    from assistant.pipeline import handle_query
    idx = build_index()
    faq = _json.loads((ROOT / "data" / "faq.json").read_text(encoding="utf-8"))
    path = out_path(args, "completo")
    memory = None
    if not args.sin_memoria:
        memory = AnswerMemory(path.with_suffix(".memoria.json"), fingerprint(idx.fragments, faq))
    done = done_keys(path)
    todo = [r for r in rows if r["id"] not in done]
    print(f"Completo: {len(rows)} preguntas, faltan {len(todo)} → {path}", flush=True)
    t0 = time.time()
    for i, r in enumerate(todo, 1):
        rec = {"id": r["id"], "tipo": r["tipo"], "esperada": r["accion_esperada"], "supervisor": not args.sin_supervisor}
        try:
            n0 = len(llm.STATISTICS)
            t = time.time()
            tr = handle_query(r["pregunta"], idx, faq, today_of(r), profile_of(r), memory=memory,
                              use_memory=memory is not None, use_supervisor=not args.sin_supervisor)
            rec["s_total"] = round(time.time() - t, 2)
            rec["llm"] = llm_calls_since(n0)
            out = tr["output"]
            rec.update(accion=out.get("action"), ruta=tr.get("route"), etapas=tr.get("stages", {}),
                       reglas=tr.get("rules", []), diagnostico=tr.get("diagnosis"),
                       recuperados=[i for i, _ in tr.get("retrieved", [])] or [f["id"] for f in tr.get("retrieved_view", [])],
                       decision_supervisor=(tr.get("supervisor") or {}).get("decision"),
                       motivos_supervisor=(tr.get("supervisor") or {}).get("reasons"),
                       desde_memoria=bool(tr.get("memory")), memoria_guardada=tr.get("memory_stored"),
                       subpreguntas=tr.get("subqueries"), horario=tr.get("schedule"), salida=out)
            rec["rank_fuente"] = first_relevant_rank(rec["recuperados"], expected_sources(r)) if expected_sources(r) else None
            cited = set(out.get("citations") or [])
            rec["citadas"] = [fid for n, fid in enumerate(rec["recuperados"], 1) if n in cited]
        except KeyboardInterrupt:
            raise
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        append(path, rec)
        st = rec.get("etapas", {})
        print(f"{r['id']} → {rec.get('accion')} (esperada {r['accion_esperada']}) {rec.get('s_total')} s "
              + " ".join(f"{k}={v:.0f}" for k, v in st.items()), flush=True)
        if i % 5 == 0:
            eta(i, len(todo), t0, "completo")
    print("Completo guardado en", path)


def keep_awake():
    """Windows: que el portátil no se suspenda mientras corre el banco (solo mientras dura este proceso)."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("fase", choices=["recuperacion", "diagnostico", "supervisor", "completo"])
    ap.add_argument("--config", default="e5", choices=["e4", "e5"], help="perfil de ajustes (assistant/config.py)")
    ap.add_argument("--set", action="append", metavar="CLAVE=VALOR", help="cambia un ajuste, p. ej. RULES=-plazos o RAG_K=5")
    ap.add_argument("--run", default="noche", help="carpeta de resultados dentro de bench/resultados/")
    ap.add_argument("--tag", default="", help="sufijo del fichero de resultados (para ablaciones)")
    ap.add_argument("--ids", help="solo estas preguntas, separadas por comas")
    ap.add_argument("--tipos", help="solo estos tipos de pregunta, separados por comas")
    ap.add_argument("--grupo", choices=["E4", "E5_adversarial", "E5_horario", "E5_mil"])
    ap.add_argument("--solo", choices=["sin_supervisor"], help="el subconjunto de 20 preguntas documentales de la E4")
    ap.add_argument("--limite", type=int, help="solo las N primeras (para una prueba rápida)")
    ap.add_argument("--prompts", default="e4,e5", help="diagnóstico: prompts a comparar")
    ap.add_argument("--sin-supervisor", action="store_true")
    ap.add_argument("--sin-memoria", action="store_true")
    ap.add_argument("--sin-busqueda", action="store_true", help="diagnóstico: no mide la búsqueda (no carga embeddings)")
    ap.add_argument("--mock", action="store_true", help="sin modelo: solo comprueba que el flujo funciona")
    ap.add_argument("--banco", default=str(BANK))
    args = ap.parse_args()
    keep_awake()
    setup_env(args)
    os.environ["BANCO"] = str(Path(args.banco).resolve())   # el corrector y las utilidades leen el mismo banco
    rows = select(load_bank(Path(args.banco)), args)
    save_config(args, args.fase)
    print(f"Fase {args.fase}: {len(rows)} preguntas del banco · fecha por defecto {DEFAULT_TODAY}", flush=True)
    {"recuperacion": fase_recuperacion, "diagnostico": fase_diagnostico, "supervisor": fase_supervisor,
     "completo": fase_completo}[args.fase](args, rows)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nParado. Vuelve a lanzar el mismo comando para continuar donde se quedó.")

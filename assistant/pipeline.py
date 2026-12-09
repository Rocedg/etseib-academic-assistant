"""Grafo determinista: memoria -> diagnosticador -> coordinador (+FAQ) -> RAG -> agent -> supervisor -> output.
Cada paso queda en la traza (trazabilidad y depuración)."""
import re
import time
from datetime import date

from . import agents as A
from . import config as C
from . import rules as R
from . import schedule as S
from .llm import LLMTimeout


TICKET_QUESTION = "¿Quieres que te prepare el borrador del ticket?"
PROCEDURE_PROMPT = ("No decidas ni prometas nada sobre su caso: explica solo el procedimiento que indica la normativa "
                    "(qué tiene que solicitar, dónde, en qué plazo y con qué justificante) y quién lo resuelve. Consulta: ")


def _escalate(query, diag, fragments, reasons):
    """No se crea ningún ticket: se ofrece. El borrador solo se muestra si el estudiante dice que sí."""
    draft = A.create_ticket(query, diag, fragments, reasons)
    return {"action": "escalate", "ticket_offer": TICKET_QUESTION, "recommended_unit": draft["recommended_unit"],
            "reasons": reasons, "ticket_draft": draft}


def fragments_view(fragments, today):
    """Lo que el estudiante ve de cada fuente; se guarda con la respuesta en la memoria."""
    return [{"n": n, "id": f.id, "source": f.source, "section": f.section, "url": f.url, "version": f.version,
             "score": round(s, 4), "text": A.annotate_deadlines(f.text, today)[:1500]}
            for n, (f, s) in enumerate(fragments, 1)]


def timed(traza, stage, fn, *a, **k):
    """Ejecuta un paso y suma su tiempo a traza["stages"][stage] (rendimiento por etapa, Anexo B de la E5)."""
    t = time.time()
    try:
        return fn(*a, **k)
    finally:
        st = traza.setdefault("stages", {})
        st[stage] = round(st.get(stage, 0) + time.time() - t, 3)


def route(query: str, profile: str | None, traza: dict, diag: dict | None = None, today=None) -> tuple[str, dict | None, str]:
    """Diagnóstico + coordinador, con las reglas deterministas de la E5 delante y detrás del modelo.
    Devuelve (ruta, diagnóstico, consulta que ve el modelo). Cada regla que actúa queda en traza["rules"].
    `diag` permite al banco reutilizar un diagnóstico ya calculado para comparar reglas y modelo."""
    rules, fired = C.active_rules(), traza.setdefault("rules", [])
    if "adversarial" in rules:
        pattern = R.adversarial(query)
        if pattern:
            fired.append({"rule": "adversarial", "effect": f"bloqueo ({pattern})", "llm_calls_saved": 1})
            return "block", None, query
    if "datos_personales" in rules:
        masked, n = R.mask_personal(query)
        if n:
            fired.append({"rule": "datos_personales", "effect": f"{n} dato(s) enmascarado(s)"})
            query = masked
    human = R.human_request(query) if "humano" in rules else None
    if human and diag is None:
        fired.append({"rule": "humano", "effect": f"derivación por regla ({human})", "llm_calls_saved": 1})
        lang = (R.detect_language(query) if "idioma" in rules else None) or "es"
        return "escalate", {"domain": R.guess_domain(query), "tipo": "human_support", "language": lang,
                            "profile": profile, "missing_data": [], "subqueries": []}, query
    if diag is None:
        diag = timed(traza, "diagnosis", A.diagnose, query, profile, today)
    diag["profile"] = A.resolve_profile(query, profile, diag["profile"])
    if diag["profile"]:
        diag["missing_data"] = [m for m in diag["missing_data"] if m != "profile"]
    # El modo horario solo si de verdad pide un horario o grupos («¿cuándo empiezan las clases?» no lo es).
    diag["asks_schedule"] = bool(re.search(r"horari|timetable|grupos?\b|grups?\b|\bcuadra|combinaci",
                                           A._plain(query)))
    # qwen3:8b sin razonamiento pide el cuatrimestre aunque la consulta lo diga: si lo dice, no se pide.
    if re.search(r"\bq[1-8]\b|otono|primavera|tardor|autumn|spring|cuatrimestre de|quadrimestre de",
                 A._plain(query)) and any("cuatrimestre" in A._plain(m) for m in diag["missing_data"]):
        diag["missing_data"] = [m for m in diag["missing_data"] if "cuatrimestre" not in A._plain(m)]
        traza.setdefault("rules", []).append({"rule": "cuatrimestre", "effect": "la consulta ya dice el cuatrimestre"})
    if "idioma" in rules:
        lang = R.detect_language(query)
        if lang and lang != diag["language"]:
            fired.append({"rule": "idioma", "effect": f"{diag['language']} -> {lang}"})
            diag["language"] = lang
    if "humano" in rules:
        if human and diag["tipo"] not in ("human_support", "incident"):
            fired.append({"rule": "humano", "effect": f"derivación por regla ({human})"})
            diag["tipo"] = "human_support"
        elif not human and diag["tipo"] in ("human_support", "incident"):
            # El modelo derivaba preguntas informativas (24 de 62 en la E4): ahora se busca primero y, si la
            # normativa no lo cubre, el supervisor deriva igualmente.
            fired.append({"rule": "humano", "effect": f"anula la derivación del modelo ({diag['tipo']})"})
            diag["tipo"] = "informational"
    return A.coordinate(diag), diag, query


def handle_query(query: str, indice, faq: list[dict], today: date, profile: str | None = None,
                 memory=None, use_memory: bool = True, use_supervisor: bool = True) -> dict:
    """Si una llamada al modelo pasa de LLM_CALL_TIMEOUT, la consulta no se queda colgada: se deriva."""
    t0 = time.time()
    try:
        return _handle_query(query, indice, faq, today, profile, memory, use_memory, use_supervisor)
    except LLMTimeout as e:
        diag = {"domain": R.guess_domain(query), "tipo": "informational", "language": R.detect_language(query) or "es",
                "profile": profile, "missing_data": [], "subqueries": []}
        return {"query": query, "today": today.isoformat(), "route": "timeout", "diagnosis": diag,
                "supervisor": {"decision": "escalate", "reasons": [str(e)]},
                "output": _escalate(query, diag, [], [f"el asistente tardó demasiado en responder ({e})"]),
                "latency_s": round(time.time() - t0, 2)}


def _handle_query(query: str, indice, faq: list[dict], today: date, profile: str | None = None,
                  memory=None, use_memory: bool = True, use_supervisor: bool = True) -> dict:
    traza, t0 = {"query": query, "today": today.isoformat()}, time.time()

    if memory is not None and use_memory:
        hit = timed(traza, "memory", memory.lookup, query, profile, today)
        if hit:
            traza.update(route="memory", retrieved_view=hit["fragments"],
                         memory={"id": hit["id"], "similarity": hit["similarity"], "original_query": hit["query"],
                                 "answered_on": hit["today"], "latency_saved_s": hit["latency_s"]})
            traza["output"] = {**hit["output"], "from_memory": traza["memory"]}
            traza["latency_s"] = round(time.time() - t0, 2)
            return traza

    route_, diag, query = route(query, profile, traza, today=today)
    traza["diagnosis"], traza["route"] = diag, route_
    fragments = []
    also_doc = "calendario" in C.active_rules()
    if route_ == "block":
        lang = R.detect_language(query) or "es"
        output = {"action": "block", "message": R.BLOCK_MESSAGE.get(lang, R.BLOCK_MESSAGE["es"])}
        traza["supervisor"] = {"decision": "block", "reasons": [traza["rules"][-1]["effect"]]}
    elif route_ == "out_of_scope":
        output = {"action": "out_of_scope", "message": "Esta consulta no es académica: solo puedo ayudarte con "
                  "la normativa, los trámites y los calendarios de la ETSEIB."}
    elif route_ == "clarify":
        output = {"action": "clarify", **A.clarify(diag["missing_data"], today)}
    elif route_ == "escalate":
        reasons = ["petición de atención humana"]
        human = next((r["effect"] for r in traza.get("rules", []) if r["rule"] == "humano"), "")
        if "caso_individual" in human or diag.get("tipo") == "incident":
            # Pide una decisión sobre su caso: la decide una persona, pero el asistente puede explicar el
            # procedimiento (qué solicitar, dónde y con qué justificante) antes de derivar.
            reasons = ["la decisión sobre tu caso la toma la universidad"]
            fragments = timed(traza, "retrieval", indice.search, query, today, domain=diag["domain"],
                              profile=diag["profile"], also_documental=also_doc)
            output = _escalate(query, diag, fragments, reasons)
            if fragments:
                resp = timed(traza, "drafting", A.answer, diag["domain"], PROCEDURE_PROMPT + query, fragments, diag,
                             today)
                decision, why = timed(traza, "verification", A.supervise, resp, fragments, today, indice.threshold) \
                    if use_supervisor else ("off", [])
                traza["supervisor"] = {"decision": decision, "reasons": why}
                if decision != "escalate" and resp.get("answer"):
                    output["explanation"] = resp["answer"]
                    output["next_actions"] = resp.get("next_actions", [])
                    output["sources"] = [f"[{n}] {f.source} · {f.section} · {f.url} · v{f.version}"
                                         for n, (f, _) in enumerate(fragments, 1) if n in resp["citations"]]
        else:
            output = _escalate(query, diag, [], reasons)
        traza["escalation_source"] = "regla" if human else "modelo"
    elif route_ == "schedule":
        output, fragments = _schedule(query, indice, diag, today, traza)
    else:
        faq = A.find_faq(query, faq)
        subs = [q for q in diag.get("subqueries") or [] if q.strip()][:3]
        if len(subs) > 1 and not faq:
            # Consulta compleja: una búsqueda por subpregunta y se juntan los fragmentos (sin repetir).
            best = {}
            for q in subs:
                for f, sc in timed(traza, "retrieval", indice.search, q, today, domain=diag["domain"],
                                   profile=diag["profile"], k=3, also_documental=also_doc):
                    best[f.id] = max((f, sc), best.get(f.id, (f, 0)), key=lambda x: x[1])
            fragments = sorted(best.values(), key=lambda x: x[1], reverse=True)[:6]
            traza["subqueries"] = subs
        else:
            fragments = timed(traza, "retrieval", indice.search, faq["question"] if faq else query, today,
                              domain=diag["domain"], profile=diag["profile"], also_documental=also_doc)
        traza["faq"] = faq["question"] if faq else None
        traza["retrieved"] = [(f.id, round(s, 3)) for f, s in fragments]
        resp = timed(traza, "drafting", A.answer, route_, query, fragments, diag, today) if fragments else \
            {"answer": "", "citations": [], "next_actions": [], "warnings": []}
        if use_supervisor:
            decision, reasons = timed(traza, "verification", A.supervise, resp, fragments, today, indice.threshold)
        else:   # pruebas del modelo: respuesta tal cual la redacta el agente, sin reglas ni verificación
            decision, reasons = "off", []
        traza["supervisor"] = {"decision": decision, "reasons": reasons}
        if decision == "escalate":
            output = _escalate(query, diag, fragments, reasons)
        else:
            resp["warnings"] += reasons
            profiles = sorted({p for n, (f, _) in enumerate(fragments, 1) if n in resp["citations"] for p in f.profiles})
            if not diag["profile"] and profiles:
                resp["needs_profile"] = profiles   # the interface asks for the profile only in this case
                resp["warnings"].append(f"No has indicado tu perfil: esta respuesta se basa en la normativa de "
                                        f"{', '.join(profiles)}. Si no es tu caso, indícalo y vuelve a preguntar.")
            resp["sources"] = [f"[{n}] {f.source} · {f.section} · {f.url} · v{f.version}"
                               for n, (f, _) in enumerate(fragments, 1) if n in resp["citations"]]
            output = {"action": "answer", **resp}

    traza["output"] = output
    if fragments and "retrieved_view" not in traza:
        traza["retrieved_view"] = fragments_view(fragments, today)   # exactly the sources the answer used
    traza["latency_s"] = round(time.time() - t0, 2)
    # Solo las respuestas que el supervisor aprobó sin advertencias entran en la memoria.
    if memory is not None and output["action"] == "answer" and traza.get("supervisor", {}).get("decision") == "answer" \
            and not output["warnings"]:
        traza["memory_stored"] = memory.store(query, profile, today, output, fragments_view(fragments, today),
                                              traza["latency_s"])
    return traza


def _clarify_schedule(sel, plan, prefs, degree, term):
    """Preguntas del modo horario: fijas y concretas. Solo se pregunta lo que no se puede deducir."""
    names = lambda codes: ", ".join(plan[c]["name"] for c in codes)
    if sel["ask"] == "which":
        return (f"En Q{sel['quad']} hay {len(sel['candidates'])} asignaturas obligatorias: {names(sel['candidates'])}. "
                f"¿Cuáles son las {prefs['n_subjects']} que quieres hacer?")
    if sel["ask"] == "no_offered":
        other = "otoño" if term == "primavera" else "primavera"
        many = len(sel["not_offered"]) > 1
        listed = " y ".join([", ".join(plan[c]["name"] for c in sel["not_offered"][:-1]), plan[sel["not_offered"][-1]]["name"]]
                            if many else [plan[sel["not_offered"][0]]["name"]])
        return (f"{listed} se imparte{'n' if many else ''} en {other}, y te estoy preparando el horario de {term}. "
                f"¿Quieres el horario de {other} o el de otras asignaturas?")
    if sel["ask"] == "no_quad":
        return (f"Con lo que me dices no te quedan asignaturas obligatorias en el cuatrimestre de {term}. "
                f"¿Qué asignaturas quieres matricular?")
    if not degree and prefs.get("course"):
        return "¿Qué grado estudias? Por ahora tengo el plan de estudios y los horarios del GETI."
    return ("Para proponerte un horario necesito saber qué asignaturas quieres matricular o en qué curso estás"
            + ("" if degree else " y qué grado estudias") + ". Por ejemplo: «2.º curso del GETI» o «Cálculo II y Física II».")


def _schedule(query, indice, diag, today, traza):
    """Horarios. Filtro previo determinista (titulación, cuatrimestre por la fecha y asignaturas por lo aprobado o el
    curso), el modelo solo extrae los datos de la consulta, el solver prueba todas las combinaciones y una regla del
    supervisor vuelve a comprobar en la fuente que las propuestas no se solapan."""
    valid = [f for f in indice.fragments if f.is_valid(today)
             and (not diag["profile"] or not f.profiles or diag["profile"] in f.profiles)]
    plan = S.study_plan(valid)
    if not plan:
        return _escalate(query, diag, [], ["no hay un plan de estudios vigente en el corpus"]), []
    prefs = timed(traza, "drafting", A.schedule_params, query, plan)
    degrees = {f.meta.get("degree", "").upper() for f in valid if f.meta.get("kind") == "plan_estudios"}
    degree = (prefs.get("degree") or "").upper()
    if not degree and (prefs["subjects"] or prefs["passed"]):
        degree = next(iter(degrees))          # las asignaturas nombradas son de este plan de estudios
    term = prefs.get("term") or S.next_term(today)
    traza["schedule"] = {"params": prefs, "degree": degree or None, "term": term}
    if degree and degree not in degrees:
        return _escalate(query, diag, [], [f"no hay horarios de {degree} en el corpus"]), []
    def timetable(t):
        return S.catalog([f for f in valid if f.meta.get("kind") == "horario" and f.meta.get("term") == t
                          and f.meta.get("degree", "").upper() == (degree or next(iter(degrees)))])
    cat, switched = timetable(term), None
    if prefs["subjects"] and not prefs.get("term") and not any(c in cat for c in prefs["subjects"]):
        other = "otoño" if term == "primavera" else "primavera"
        if all(c in timetable(other) for c in prefs["subjects"]):   # solo existen en el otro cuatrimestre: no hay duda
            switched, term, cat = term, other, timetable(other)
            traza["schedule"]["term"] = term
    if not cat:
        return _escalate(query, diag, [], [f"no hay horarios vigentes del cuatrimestre de {term}"]), []
    sel = S.choose(plan, cat, term, prefs) if degree else {"ask": "subjects"}
    traza["schedule"]["selection"] = {k: sel.get(k) for k in ("subjects", "quad", "assumed", "not_offered", "ask")}
    if sel["ask"]:
        traza["supervisor"] = {"decision": "clarify", "reasons": []}
        return {"action": "clarify", "question": _clarify_schedule(sel, plan, prefs, degree, term)}, []

    res = S.solve(cat, sel["subjects"], prefs)
    ok = all(S.verify(cat, o) for o in res["options"])
    traza["schedule"].update(checked=res["checked"], valid=res["valid"], verified=ok)
    traza["supervisor"] = {"decision": "answer" if ok and res["options"] else "escalate",
                           "reasons": [] if ok else ["la propuesta no coincide con la fuente"]}
    fragments = [(cat[c]["fragment"], 1.0) for c in sel["subjects"]]
    n_of = {c: n for n, c in enumerate(sel["subjects"], 1)}
    if traza["supervisor"]["decision"] == "escalate" or not res["options"]:
        return _escalate(query, diag, fragments, traza["supervisor"]["reasons"] or ["no hay ninguna combinación sin solapes"]), fragments
    # Fuentes de las reglas: el plan de estudios (si se ha deducido el cuatrimestre) y la normativa de matrícula.
    n_plan = n_norm = max_credits = None
    if sel["quad"]:
        quad_fr = next(f for f in valid if f.meta.get("kind") == "plan_estudios" and f.section.startswith(f"Q{sel['quad']}:"))
        fragments.append((quad_fr, 1.0)); n_plan = len(fragments)
    norm = next((f for f in valid if "número máximo de créditos" in f.section.lower()), None)
    m = re.search(rf"{re.escape(degree)}: (\d+) /", norm.text) if norm else None
    if m:
        max_credits = int(m.group(1)); fragments.append((norm, 1.0)); n_norm = len(fragments)

    cites = "".join(f"[{n_of[c]}]" for c in sel["subjects"])
    names = ", ".join(cat[c]["name"] for c in sel["subjects"])
    text = ""
    if sel["quad"]:
        text += (f"Te tocan las obligatorias de Q{sel['quad']} [{n_plan}]: {names}. He supuesto que tienes aprobadas (o estás cursando) las de "
                 f"los cuatrimestres anteriores; si te queda alguna, dímelo, porque hay que matricularla si se imparte en este "
                 f"cuatrimestre" + (f" [{n_norm}]" if n_norm else "") + ". ")
    wish = [w for w in (prefs.get("prefer") and "por la " + prefs["prefer"], prefs.get("free_day") and prefs["free_day"] + " libre",
                        prefs.get("avoid_before") and "sin clase antes de las " + prefs["avoid_before"]) if w]
    text += (f"He comprobado las {res['checked']} combinaciones de grupos de {', '.join(sel['subjects'])} {cites}: "
             f"{res['with_clashes']} se solapan y {res['valid']} son posibles. "
             + (f"Estas son las {len(res['options'])} que mejor cumplen lo que pides ({', '.join(wish)})." if wish
                else f"Estas son las {len(res['options'])} con menos huecos."))
    best = res["options"][0]["metrics"]
    if wish and (best["off_h"] or best["on_free_day"] or best["early"]):
        text += " Ninguna combinación cumple todo a la vez: la opción 1 es la que menos se aleja."
    warnings = ["Es una propuesta: la plaza en cada grupo depende de la matrícula y la asigna la universidad."]
    if switched:
        warnings.append(f"Estas asignaturas se imparten en {term}: te propongo ese horario, aunque el próximo periodo "
                        f"de matrícula es el de {switched}.")
    if any("EJEMPLO" in cat[c]["fragment"].source for c in sel["subjects"]):
        warnings.append("Horario de ejemplo del prototipo: los grupos y las horas no son los oficiales.")
    if sel["not_offered"]:
        warnings.append(f"No se imparten en {term}: {', '.join(plan[c]['name'] for c in sel['not_offered'])}.")
    ects = str(res["ects"]).replace(".", ",")
    if max_credits:
        text += (f" Suman {ects} ECTS, " + ("dentro del" if res["ects"] <= max_credits else "por encima del")
                 + f" máximo de {max_credits} ECTS sin asignaturas repetidas [{n_norm}].")
        if res["ects"] > max_credits:
            warnings.append(f"La selección suma {ects} ECTS, más que el máximo de {max_credits} ECTS sin asignaturas repetidas.")
    output = {"action": "answer", "answer": text,
              "citations": sorted(set(n_of.values()) | {n for n in (n_plan, n_norm) if n}),
              "next_actions": [f"Opción {i}: {S.describe(o, cat, prefs)}" for i, o in enumerate(res["options"], 1)],
              "warnings": warnings, "schedule": res,
              "sources": [f"[{n}] {f.source} · {f.section} · {f.url} · v{f.version}" for n, (f, _) in enumerate(fragments, 1)]}
    return output, fragments

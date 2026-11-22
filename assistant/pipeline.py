"""Grafo determinista: memoria -> diagnosticador -> coordinador (+FAQ) -> RAG -> agent -> supervisor -> output.
Cada paso queda en la traza (trazabilidad y depuración)."""
import time
from datetime import date

from . import agents as A
from . import schedule as S


TICKET_QUESTION = "¿Quieres que te prepare el borrador del ticket?"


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


def handle_query(query: str, indice, faq: list[dict], today: date, profile: str | None = None,
                 memory=None, use_memory: bool = True, use_supervisor: bool = True) -> dict:
    traza, t0 = {"query": query, "today": today.isoformat()}, time.time()

    if memory is not None and use_memory:
        hit = memory.lookup(query, profile, today)
        if hit:
            traza.update(route="memory", retrieved_view=hit["fragments"],
                         memory={"id": hit["id"], "similarity": hit["similarity"], "original_query": hit["query"],
                                 "answered_on": hit["today"], "latency_saved_s": hit["latency_s"]})
            traza["output"] = {**hit["output"], "from_memory": traza["memory"]}
            traza["latency_s"] = round(time.time() - t0, 2)
            return traza

    diag = A.diagnose(query, profile)
    diag["profile"] = A.resolve_profile(query, profile, diag["profile"])
    if diag["profile"]:
        diag["missing_data"] = [m for m in diag["missing_data"] if m != "profile"]
    traza["diagnosis"] = diag

    route = A.coordinate(diag)
    traza["route"] = route
    fragments = []
    if route == "clarify":
        output = {"action": "clarify", "question": A.clarify_question(diag["missing_data"])}
    elif route == "escalate":
        output = _escalate(query, diag, [], ["petición de atención humana"])
    elif route == "schedule":
        output, fragments = _schedule(query, indice, diag, today, traza)
    else:
        faq = A.find_faq(query, faq)
        subs = [q for q in diag.get("subqueries") or [] if q.strip()][:3]
        if len(subs) > 1 and not faq:
            # Consulta compleja: una búsqueda por subpregunta y se juntan los fragmentos (sin repetir).
            best = {}
            for q in subs:
                for f, sc in indice.search(q, today, domain=diag["domain"], profile=diag["profile"], k=3):
                    best[f.id] = max((f, sc), best.get(f.id, (f, 0)), key=lambda x: x[1])
            fragments = sorted(best.values(), key=lambda x: x[1], reverse=True)[:6]
            traza["subqueries"] = subs
        else:
            fragments = indice.search(faq["question"] if faq else query, today, domain=diag["domain"], profile=diag["profile"])
        traza["faq"] = faq["question"] if faq else None
        traza["retrieved"] = [(f.id, round(s, 3)) for f, s in fragments]
        resp = A.answer(route, query, fragments, diag, today) if fragments else {"answer": "", "citations": [],
                                                                         "next_actions": [], "warnings": []}
        if use_supervisor:
            decision, reasons = A.supervise(resp, fragments, today, indice.threshold)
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
    if memory is not None and output["action"] == "answer" and traza["supervisor"]["decision"] == "answer" \
            and not output["warnings"]:
        traza["memory_stored"] = memory.store(query, profile, today, output, fragments_view(fragments, today),
                                              traza["latency_s"])
    return traza


def _schedule(query, indice, diag, today, traza):
    """Horarios: el modelo extrae las preferencias, el solver prueba todas las combinaciones y una regla
    del supervisor vuelve a comprobar en la fuente que las propuestas no se solapan."""
    frs = [f for f in indice.fragments if f.domain == "schedule" and f.is_valid(today)
           and (not diag["profile"] or not f.profiles or diag["profile"] in f.profiles)]
    cat = S.catalog(frs)
    if not cat:
        return _escalate(query, diag, [], ["no hay horarios vigentes en el corpus"]), []
    credit_rule = None   # herramienta de créditos: el mínimo sale de la normativa (otra fuente, otra cita)
    for f, _ in indice.search("créditos mínimos matricular cuatrimestre", today, domain="enrollment", profile=diag["profile"], k=3):
        m = A.re.search(r"mínimo de (\d+) créditos", f.text)
        if m:
            credit_rule = (int(m.group(1)), f)
            break
    prefs = A.schedule_params(query, cat)
    res = S.solve(cat, prefs["subjects"], prefs)
    ok = all(S.verify(cat, o) for o in res["options"])
    traza["schedule"] = {"params": prefs, "checked": res["checked"], "valid": res["valid"], "verified": ok}
    traza["supervisor"] = {"decision": "answer" if ok and res["options"] else "escalate",
                           "reasons": [] if ok else ["la propuesta no coincide con la fuente"]}
    fragments = [(cat[c]["fragment"], 1.0) for c in prefs["subjects"]]
    n_of = {c: n for n, c in enumerate(prefs["subjects"], 1)}
    warnings = ["Es una propuesta: la plaza en cada grupo depende de la matrícula y la asigna la universidad."]
    minimum = None
    if credit_rule:
        fragments.append((credit_rule[1], 1.0))
        minimum = (credit_rule[0], len(fragments))
    if traza["supervisor"]["decision"] == "escalate":
        return _escalate(query, diag, fragments, traza["supervisor"]["reasons"] or ["no hay ninguna combinación sin solapes"]), fragments
    cites = "".join(f"[{n_of[c]}]" for c in prefs["subjects"])
    wish = [w for w in (prefs.get("prefer") and "por la " + prefs["prefer"], prefs.get("free_day") and prefs["free_day"] + " libre",
                        prefs.get("avoid_before") and "sin clase antes de las " + prefs["avoid_before"]) if w]
    text = (f"He comprobado las {res['checked']} combinaciones de grupos de {', '.join(prefs['subjects'])} {cites}: "
            f"{res['with_clashes']} se solapan y {res['valid']} son posibles. "
            + (f"Estas son las {len(res['options'])} que mejor cumplen lo que pides ({', '.join(wish)})." if wish
               else f"Estas son las {len(res['options'])} con menos huecos."))
    best = res["options"][0]["metrics"]
    if wish and (best["off_h"] or best["on_free_day"] or best["early"]):
        text += " Ninguna combinación cumple todo a la vez: la opción 1 es la que menos se aleja."
    if minimum:
        n = minimum[1]
        text += (f" Suman {res['ects']} ECTS, " + ("lo que cumple" if res["ects"] >= minimum[0] else "por debajo de")
                 + f" el mínimo de {minimum[0]} créditos por cuatrimestre [{n}].")
        if res["ects"] < minimum[0]:
            warnings.append(f"La selección suma {res['ects']} ECTS, menos que el mínimo de {minimum[0]}.")
    output = {"action": "answer", "answer": text, "citations": sorted(set(n_of.values()) | ({minimum[1]} if minimum else set())),
              "next_actions": [f"Opción {i}: {S.describe(o, cat, prefs)}" for i, o in enumerate(res["options"], 1)],
              "warnings": warnings, "schedule": res,
              "sources": [f"[{n}] {f.source} · {f.section} · {f.url} · v{f.version}" for n, (f, _) in enumerate(fragments, 1)]}
    return output, fragments

"""Grafo determinista: memoria -> diagnosticador -> coordinador (+FAQ) -> RAG -> agent -> supervisor -> output.
Cada paso queda en la traza (trazabilidad y depuración)."""
import time
from datetime import date

from . import agents as A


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
                 memory=None, use_memory: bool = True) -> dict:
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
    else:
        faq = A.find_faq(query, faq)
        fragments = indice.search(faq["question"] if faq else query, today, domain=diag["domain"], profile=diag["profile"])
        traza["faq"] = faq["question"] if faq else None
        traza["retrieved"] = [(f.id, round(s, 3)) for f, s in fragments]
        resp = A.answer(route, query, fragments, diag, today) if fragments else {"answer": "", "citations": [],
                                                                         "next_actions": [], "warnings": []}
        decision, reasons = A.supervise(resp, fragments, today, indice.threshold)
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
    traza["latency_s"] = round(time.time() - t0, 2)
    # Solo las respuestas que el supervisor aprobó sin advertencias entran en la memoria.
    if memory is not None and output["action"] == "answer" and traza["supervisor"]["decision"] == "answer" \
            and not output["warnings"]:
        traza["memory_stored"] = memory.store(query, profile, today, output, fragments_view(fragments, today),
                                              traza["latency_s"])
    return traza

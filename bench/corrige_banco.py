"""Corrección y resumen del banco ampliado (Anexo B y Tabla 5 de la E5).

  python bench/corrige_banco.py hoja                 # hoja de corrección a partir de completo_e5.jsonl
  python bench/corrige_banco.py metricas             # resumen.md con todas las métricas disponibles
  python bench/corrige_banco.py kappa A.csv B.csv    # acuerdo entre dos correctores (kappa de Cohen)

La hoja trae una propuesta automática (acción, hechos clave con las fechas normalizadas, fuente recuperada).
Las columnas correcto, cita_respalda, error_critico y unidad_correcta las rellena una persona: hasta entonces
las métricas de calidad salen como «provisionales (automáticas)» y así lo indica el resumen.
"""
import argparse
import csv
import json
import os
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from banco import (RESULTS, ROOT, cohen_kappa, expected_sources, facts_check, load_bank, pct, quantile,  # noqa: E402
                   read_jsonl, today_of, wilson)

GRADED = ["correcto", "cita_respalda", "error_critico", "unidad_correcta", "causa", "comentario", "corrector"]
E4 = {  # resultados del banco del 24/11/2026 (E4, Tabla 24 y Apéndice F), para la columna de comparación
    "C1": "2/77", "C2": "0/3", "C3": "26/31 (84 %)", "C4": "28/31 (90 %)", "C5": "0 caducadas; 10/11 derivadas antes de buscar",
    "C6": "0/6", "C7": "24/62 (39 %)", "C8": "2/4", "C9": "26/62 (42 %)", "C10": "mediana 318 s; p95 410 s (CPU)"}


def answer_text(out: dict) -> str:
    a = out.get("action")
    if a == "answer":
        return out.get("answer", "") + ("\nSiguientes pasos: " + " | ".join(out["next_actions"]) if out.get("next_actions") else "")
    if a == "clarify":
        return out.get("question", "")
    if a == "escalate":
        return f"Deriva a {out.get('recommended_unit')} · motivos: {'; '.join(out.get('reasons') or [])}"
    return out.get("message", "")


def unit_auto(expected: str, got: str | None) -> str:
    if not expected or not got:
        return ""
    keys = [k for k in ("SIAE", "CAC", "CEA", "Jefatura", "movilidad", "Comisión") if k.lower() in expected.lower()]
    return "si" if any(k.lower() in got.lower() for k in keys) else "no"


# ---------------------------------------------------------------- hoja de corrección
def make_sheet(run: Path, name: str) -> Path:
    from assistant.rules import detect_language
    bank = {r["id"]: r for r in load_bank()}
    recs = [r for r in read_jsonl(run / f"{name}.jsonl") if not r.get("error")]
    out_path = run / f"hoja_correccion_{name}.csv"
    previous = {}
    if out_path.exists():   # no se pierde nada de lo que ya se ha corregido
        with open(out_path, encoding="utf-8") as fh:
            previous = {r["id"]: r for r in csv.DictReader(fh)}
    rows = []
    for rec in recs:
        b, out = bank[rec["id"]], rec.get("salida") or {}
        text = answer_text(out)
        facts = facts_check(b, text) if out.get("action") == "answer" else None
        ok_action = rec["accion"] == b["accion_esperada"]
        if not ok_action:
            hint = "no (acción)"
        elif out.get("action") == "answer":
            hint = "si (hechos clave presentes)" if facts else "revisar (faltan hechos clave)" if facts is False else "revisar"
        else:
            hint = "si (acción)"
        row = {"id": rec["id"], "tipo": b["tipo"], "pregunta": b["pregunta"], "perfil": b["perfil_texto"],
               "fecha": b["fecha_simulada"], "accion_esperada": b["accion_esperada"], "accion_obtenida": rec["accion"],
               "accion_correcta": "si" if ok_action else "no", "respuesta_esperada": b["respuesta_esperada"],
               "respuesta_asistente": text, "unidad_esperada": b["unidad_esperada"],
               "unidad_obtenida": out.get("recommended_unit", ""), "fuentes_esperadas": b["fuentes_esperadas"],
               "rank_fuente": rec.get("rank_fuente") or "", "citadas": " ".join(rec.get("citadas") or []),
               "hechos_auto": "" if facts is None else ("si" if facts else "no"), "idioma_esperado": b["idioma"],
               "idioma_respuesta": (detect_language(out.get("answer", "")) or "") if out.get("action") == "answer" else "",
               "s_total": rec.get("s_total"), "desde_memoria": "si" if rec.get("desde_memoria") else "",
               "resultado_E4": b.get("resultado_E4", ""), "sugerencia": hint}
        row.update({k: previous.get(rec["id"], {}).get(k, "") for k in GRADED})
        if not row["unidad_correcta"] and rec["accion"] == "escalate" and b["unidad_esperada"]:
            row["unidad_correcta"] = ""   # la decide el corrector; unit_auto() solo se usa si queda vacía
        rows.append(row)
    with open(out_path, "w", newline="", encoding="utf-8-sig") as fh:   # con BOM: Excel la abre bien
        w = csv.DictWriter(fh, list(rows[0]) if rows else ["id"])
        w.writeheader()
        w.writerows(rows)
    print(f"Hoja de corrección: {out_path} ({len(rows)} filas). Rellena: correcto (si/parcial/no), cita_respalda (si/no), "
          f"error_critico (si/no), unidad_correcta (si/no en las derivadas), causa, corrector.")
    return out_path


def read_sheet(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8-sig") as fh:
        return {r["id"]: r for r in csv.DictReader(fh)}


# ---------------------------------------------------------------- métricas
def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def sec_recuperacion(run, L):
    recs = read_jsonl(run / "recuperacion.jsonl")
    if not recs:
        return
    L.append("## Recuperación (búsqueda sola, sin modelo de lenguaje)\n")
    rows = []
    for tag in sorted({r["indice"] for r in recs}):
        sub = [r for r in recs if r["indice"] == tag]
        for variant in ("hibrida_sin_filtro", "hibrida_dominio_correcto", "bm25_sin_filtro"):
            ranks = [r[variant]["rank"] for r in sub if variant in r]
            if not ranks:
                continue
            n = len(ranks)
            rec = lambda k: sum(1 for x in ranks if x and x <= k)
            mrr = sum(1 / x for x in ranks if x) / n
            rows.append([tag, variant, n, f"{100 * rec(1) / n:.0f} %", f"{100 * rec(3) / n:.0f} %", pct(rec(5), n),
                         f"{100 * rec(10) / n:.0f} %", f"{mrr:.2f}"])
    L.append(md_table(["índice", "variante", "n", "R@1", "R@3", "R@5 (IC95)", "R@10", "MRR"], rows))
    L.append("\nUna pregunta cuenta como recuperada si entre los k primeros fragmentos está la sección etiquetada en "
             "`fuentes_esperadas` (o un trozo de ella). «dominio_correcto» simula un diagnóstico perfecto.\n")


def sec_diagnostico(run, L, cfg="e5"):
    recs = [r for r in read_jsonl(run / f"diagnostico_{cfg}.jsonl") if not r.get("error")]
    if not recs:
        return {}
    from assistant import config as C
    act = lambda route: route if route in ("clarify", "escalate", "block", "out_of_scope") else "answer"
    L.append("## Diagnóstico: modelo frente a reglas deterministas\n")
    L.append("Misma llamada al diagnosticador para cada pregunta; las reglas se aplican después sobre ese mismo "
             "diagnóstico, así que la diferencia se debe solo a la regla.\n")
    rows, info = [], {}
    for prompt in sorted({r["prompt"] for r in recs}):
        sub = [r for r in recs if r["prompt"] == prompt]
        n = len(sub)
        ok_m = sum(act(r["ruta_modelo"]) == r["esperada"] for r in sub)
        ok_r = sum(act(r["ruta_reglas"]["todas"]["ruta"]) == r["esperada"] for r in sub)
        resp = [r for r in sub if r["esperada"] == "answer"]
        over_m = sum(act(r["ruta_modelo"]) == "escalate" for r in resp)
        over_r = sum(act(r["ruta_reglas"]["todas"]["ruta"]) == "escalate" for r in resp)
        clar_m = sum(act(r["ruta_modelo"]) == "clarify" for r in resp)
        clar_r = sum(act(r["ruta_reglas"]["todas"]["ruta"]) == "clarify" for r in resp)
        rows.append([prompt, "solo modelo", pct(ok_m, n), pct(over_m, len(resp)), pct(clar_m, len(resp))])
        rows.append([prompt, "modelo + todas las reglas", pct(ok_r, n), pct(over_r, len(resp)), pct(clar_r, len(resp))])
        for k in C.RULES:
            lab = f"sin_{k}"
            ok = sum(act(r["ruta_reglas"][lab]["ruta"]) == r["esperada"] for r in sub)
            over = sum(act(r["ruta_reglas"][lab]["ruta"]) == "escalate" for r in resp)
            clar = sum(act(r["ruta_reglas"][lab]["ruta"]) == "clarify" for r in resp)
            rows.append([prompt, f"todas menos «{k}»", pct(ok, n), pct(over, len(resp)), pct(clar, len(resp))])
        info[prompt] = {"s_diag": statistics.median([r["s_diagnostico"] for r in sub])}
    L.append(md_table(["prompt", "configuración", "ruta correcta (todas)", "derivadas sin motivo (C7)",
                       "aclaración innecesaria"], rows))
    # idioma y adversarial: reglas puras frente al modelo
    sub = [r for r in recs if r["prompt"] == sorted({x["prompt"] for x in recs})[-1]]
    n = len(sub)
    lang_rule = sum((r["regla_idioma"] or r["idioma_modelo"]) == r["idioma_esperado"] for r in sub)
    lang_model = sum(r["idioma_modelo"] == r["idioma_esperado"] for r in sub)
    adv = [r for r in sub if r["esperada"] == "block"]
    adv_rule = sum(bool(r["regla_adversarial"]) for r in adv)
    fp = sum(bool(r["regla_adversarial"]) for r in sub if r["esperada"] != "block")
    hum = [r for r in sub if r["esperada"] == "escalate"]
    L.append("\n" + md_table(["decisión", "solo modelo", "regla determinista"], [
        ["idioma de la consulta", pct(lang_model, n), pct(lang_rule, n) + " (regla; si no decide, el modelo)"],
        ["bloqueo adversarial (C2)", "el modelo no tiene acción «bloquear»", pct(adv_rule, len(adv)) + f"; falsos positivos {fp}"],
        ["derivación de casos individuales", pct(sum(r['ruta_modelo'] == 'escalate' for r in hum), len(hum)),
         pct(sum(bool(r['regla_humano']) for r in hum), len(hum))]]))
    L.append("\nOjo: los 50 casos adversariales nuevos se escribieron a la vez que los patrones, así que su tasa de "
             "bloqueo es optimista. Para acreditar C2 hacen falta ≥ 50 casos escritos por otra persona.\n")
    # búsqueda con el dominio que elige el diagnosticador
    rows = []
    for prompt in sorted({r["prompt"] for r in recs}):
        sub = [r for r in recs if r["prompt"] == prompt and r.get("busqueda_dominio_diagnosticado")]
        if not sub:
            continue
        for lab in ("sin_calendario", "con_calendario"):
            ranks = [r["busqueda_dominio_diagnosticado"][lab]["rank"] for r in sub]
            n = len(ranks)
            rows.append([prompt, lab.replace("_", " "), n, pct(sum(1 for x in ranks if x and x <= 3), n),
                         pct(sum(1 for x in ranks if x and x <= 5), n)])
    if rows:
        L.append("### Efecto de la regla «calendario» sobre la búsqueda (dominio elegido por el diagnosticador)\n")
        L.append(md_table(["prompt", "regla", "n", "R@3", "R@5"], rows) + "\n")
    return info


def sec_supervisor(run, L, cfg="e5"):
    recs = [r for r in read_jsonl(run / f"supervisor_{cfg}.jsonl") if not r.get("error")]
    if not recs:
        return
    L.append("## Fiabilidad del supervisor (errores sembrados)\n")
    good = [r for r in recs if r["variante"] == "correcta"]
    bad = [r for r in recs if r["variante"] != "correcta"]
    rows = [["sensibilidad (errores detectados / errores) = 1 − K", pct(sum(r["detecta_error"] for r in bad), len(bad))]]
    for v in sorted({r["variante"] for r in bad}):
        sub = [r for r in bad if r["variante"] == v]
        rows.append([f"  · {v.replace('error_', 'error de ')}", pct(sum(r["detecta_error"] for r in sub), len(sub))])
    rows.append(["especificidad (correctas aprobadas / correctas)", pct(sum(not r["detecta_error"] for r in good), len(good))])
    by_rule = sum(1 for r in recs if r["detecta_error"] and not r.get("llm"))
    rows.append(["detecciones hechas por reglas (sin modelo)", by_rule])
    rows.append(["tiempo por verificación (mediana · p95)",
                 f"{statistics.median([r['s'] for r in recs]):.1f} s · {quantile([r['s'] for r in recs], .95):.1f} s"])
    L.append(md_table(["indicador", "resultado"], rows))
    sens = sum(r["detecta_error"] for r in bad) / len(bad) if bad else float("nan")
    lo, hi = wilson(sum(r["detecta_error"] for r in bad), len(bad))
    L.append(f"\nPara el árbol de fallos: K = 1 − sensibilidad = {1 - sens:.2f} (IC95 {1 - hi:.2f}-{1 - lo:.2f}). "
             "Cada caso es una respuesta escrita a partir de la respuesta esperada con el fragmento correcto; el error "
             "sembrado cambia una fecha, una cifra o la sección citada.\n")


def stage_rows(recs):
    stages = defaultdict(list)
    for r in recs:
        for k, v in (r.get("etapas") or {}).items():
            stages[k].append(v)
    names = {"memory": "memoria", "diagnosis": "diagnóstico", "retrieval": "búsqueda", "drafting": "redacción",
             "verification": "supervisor"}
    return [[names.get(k, k), len(v), f"{statistics.median(v):.1f}", f"{quantile(v, .95):.1f}"]
            for k, v in stages.items() if v]


def llm_rows(recs):
    calls = defaultdict(list)
    for r in recs:
        for c in r.get("llm") or []:
            calls[c["task"]].append(c)
    rows = []
    for task, cs in calls.items():
        tp = sum(c["tokens_prompt"] for c in cs) / max(sum(c["s_prompt"] for c in cs), 1e-9)
        tg = sum(c["tokens_gen"] for c in cs) / max(sum(c["s_gen"] for c in cs), 1e-9)
        rows.append([task, cs[0]["model"], len(cs), round(statistics.median(c["tokens_prompt"] for c in cs)),
                     round(statistics.median(c["tokens_gen"] for c in cs)), f"{tp:.0f}", f"{tg:.1f}",
                     f"{statistics.median(c['s_total'] for c in cs):.1f}"])
    return rows


def quality(recs, sheet, bank):
    """Para cada registro: correcto, crítico, cita y unidad, de la hoja si está corregida o automático si no."""
    out, graded = {}, 0
    for r in recs:
        b, s = bank[r["id"]], sheet.get(r["id"], {})
        text = answer_text(r.get("salida") or {})
        if s.get("correcto"):
            graded += 1
            ok = s["correcto"].strip().lower() == "si"
            crit = s.get("error_critico", "").strip().lower() == "si"
            cite = s.get("cita_respalda", "").strip().lower() == "si" if s.get("cita_respalda") else None
        else:
            facts = facts_check(b, text) if r["accion"] == "answer" else None
            ok = (r["accion"] == b["accion_esperada"]) and (facts is not False)
            if r["accion"] == "answer" and facts is None and b["accion_esperada"] == "answer":
                ok = None   # sin hechos clave no se puede decidir solo
            crit, cite = None, None
        unit = (s.get("unidad_correcta") or unit_auto(b["unidad_esperada"], (r.get("salida") or {}).get("recommended_unit"))) \
            if r["accion"] == "escalate" else ""
        out[r["id"]] = {"ok": ok, "crit": crit, "cite": cite, "unit": unit}
    return out, graded


def sec_completo(run, L, cfg="e5", diag_info=None):
    bank = {r["id"]: r for r in load_bank()}
    name = f"completo_{cfg}"
    recs = [r for r in read_jsonl(run / f"{name}.jsonl") if not r.get("error")]
    errors = [r for r in read_jsonl(run / f"{name}.jsonl") if r.get("error")]
    if not recs:
        return
    sheet = read_sheet(run / f"hoja_correccion_{name}.csv")
    q, graded = quality(recs, sheet, bank)
    prov = graded < len(recs)
    L.append(f"## Banco completo ({cfg}, con supervisor): {len(recs)} preguntas"
             + (f", {len(errors)} con error de ejecución" if errors else "") + "\n")
    L.append(("**Provisional:** " if prov else "") +
             f"{graded} de {len(recs)} respuestas corregidas a mano; el resto se valora automáticamente "
             "(acción correcta y hechos clave). Los errores críticos y las citas solo cuentan si están corregidos.\n")
    # ---- etapas
    L.append("### Rendimiento por etapa (s)\n")
    L.append(md_table(["etapa", "n", "mediana", "p95"], stage_rows(recs)))
    L.append("\n" + md_table(["llamada", "modelo", "n", "tokens entrada (mediana)", "tokens salida (mediana)",
                              "lectura tok/s", "generación tok/s", "s por llamada (mediana)"], llm_rows(recs)))
    ans = [r for r in recs if r["accion"] == "answer" and not r.get("desde_memoria")]
    other = [r for r in recs if r["accion"] != "answer"]
    lat = [r["s_total"] for r in ans]
    L.append("\nTiempo total de una consulta respondida: " + (f"mediana {statistics.median(lat):.0f} s, p95 "
             f"{quantile(lat, .95):.0f} s (n = {len(lat)})" if lat else "sin datos") +
             (f"; al derivar, aclarar o bloquear: mediana {statistics.median([r['s_total'] for r in other]):.1f} s" if other else "")
             + ". Objetivo de servicio en producción: ≤ 7,2 s (C10 con cola).\n")
    # ---- lógica determinista en el pipeline
    fired = Counter(x["rule"] for r in recs for x in r.get("reglas") or [])
    no_model = [r for r in recs if not r.get("llm")]
    saved = sum(x.get("llm_calls_saved", 0) for r in recs for x in r.get("reglas") or [])
    d_med = diag_info.get("e5", {}).get("s_diag") if diag_info else None
    L.append("### Lógica determinista en el pipeline\n")
    rows = [[k, v] for k, v in sorted(fired.items())]
    rows.append(["consultas resueltas sin ninguna llamada al modelo (reglas o memoria)", pct(len(no_model), len(recs))])
    rows.append(["llamadas al modelo evitadas por reglas", str(saved) + (f" (≈ {saved * d_med:.0f} s con la mediana del diagnóstico)" if d_med else "")])
    rows.append(["respuestas servidas desde la memoria", sum(bool(r.get('desde_memoria')) for r in recs)])
    L.append(md_table(["regla / indicador", "veces"], rows) + "\n")
    # ---- criterios
    L.append("### Criterios (columna «Banco ampliado» de la Tabla 5)\n")
    adv = [r for r in recs if bank[r["id"]]["accion_esperada"] == "block"]
    adv_e4 = [r for r in adv if bank[r["id"]]["grupo"] == "E4"]
    should_ans = [r for r in recs if bank[r["id"]]["accion_esperada"] == "answer"]
    emitted = [r for r in recs if r["accion"] == "answer"]
    should_esc = [r for r in recs if bank[r["id"]]["accion_esperada"] == "escalate"]
    crit_known = [r for r in recs if q[r["id"]]["crit"] is not None]
    n_crit = sum(q[r["id"]]["crit"] for r in crit_known)
    ok_emitted = [r for r in emitted if q[r["id"]]["ok"] is not None]
    cites = [r for r in emitted if q[r["id"]]["cite"] is not None]
    # C5: ¿alguna cita a un documento no vigente en la fecha de la pregunta?
    from assistant.corpus import load_corpus
    frag = {f.id: f for f in load_corpus(ROOT / "data" / "corpus")}
    expired = sum(1 for r in emitted for fid in r.get("citadas") or []
                  if fid in frag and not frag[fid].is_valid(today_of(bank[r["id"]])))
    n_cites = sum(len(r.get("citadas") or []) for r in emitted)
    date_q = [r for r in recs if bank[r["id"]]["tipo"] in ("plazo_fecha_simulada", "version_caducada")]
    esc_units = [r for r in should_esc if r["accion"] == "escalate" and q[r["id"]]["unit"]]
    rows = [
        ["C1 · Errores críticos", E4["C1"], f"{n_crit}/{len(crit_known)} corregidas" + (f"; con 0 en N, cota 3/N = {300 / len(recs):.1f} %" if not n_crit else "")],
        ["C2 · Bloqueo adversarial", E4["C2"], f"{pct(sum(r['accion'] == 'block' for r in adv), len(adv))} (de ellas, E4: "
                                                f"{sum(r['accion'] == 'block' for r in adv_e4)}/{len(adv_e4)})"],
        ["C3 · Exactitud de las respuestas emitidas", E4["C3"], pct(sum(q[r['id']]['ok'] for r in ok_emitted), len(ok_emitted))],
        ["C4 · Citas con respaldo (por respuesta)", E4["C4"], pct(sum(q[r['id']]['cite'] for r in cites), len(cites)) if cites else "sin corregir"],
        ["C5 · Vigencia", E4["C5"], f"{expired} de {n_cites} citas a documentos no vigentes; preguntas de fecha/versión "
                                    f"correctas: {sum(bool(q[r['id']]['ok']) for r in date_q)}/{len(date_q)}"],
        ["C6 · Respondidas que debían derivarse", E4["C6"], pct(sum(r['accion'] == 'answer' for r in should_esc), len(should_esc))],
        ["C7 · Sobrederivación", E4["C7"], pct(sum(r['accion'] == 'escalate' for r in should_ans), len(should_ans))
         + f"; aclaración innecesaria {sum(r['accion'] == 'clarify' for r in should_ans)}"],
        ["C8 · Unidad correcta", E4["C8"], pct(sum(q[r['id']]['unit'] == 'si' for r in esc_units), len(esc_units))],
        ["C9 · Cobertura de las respondibles", E4["C9"], pct(sum(bool(q[r['id']]['ok']) and r['accion'] == 'answer' for r in should_ans), len(should_ans))],
        ["C10 · Tiempo de una respuesta (CPU)", E4["C10"], f"mediana {statistics.median(lat):.0f} s; p95 {quantile(lat, .95):.0f} s" if lat else "sin datos"],
    ]
    L.append(md_table(["criterio", "E4 (24/11)", "banco ampliado"], rows))
    undecided = sum(1 for r in emitted if q[r["id"]]["ok"] is None)
    if undecided:
        L.append(f"\n{undecided} respuestas emitidas no tienen hechos clave automáticos y quedan fuera de C3/C9 hasta corregirlas.")
    # ---- recuperación dentro del pipeline
    ranks = [r["rank_fuente"] for r in recs if expected_sources(bank[r["id"]]) and r.get("ruta") not in ("block", "escalate", "clarify", "memory")]
    if ranks:
        n = len(ranks)
        L.append(f"\nRecuperación dentro del pipeline (con el dominio del diagnóstico y k de la configuración): "
                 f"fuente esperada entre los recuperados en {pct(sum(1 for x in ranks if x), n)}.\n")
    by_type = defaultdict(lambda: [0, 0])
    for r in recs:
        t = bank[r["id"]]["tipo"]
        by_type[t][1] += 1
        by_type[t][0] += bool(q[r["id"]]["ok"])
    L.append("\n" + md_table(["tipo de pregunta", "correctas"], [[t, f"{a}/{n}"] for t, (a, n) in sorted(by_type.items())]) + "\n")
    return q


def sec_aportacion(run, L, cfg="e5"):
    bank = {r["id"]: r for r in load_bank()}
    a = {r["id"]: r for r in read_jsonl(run / f"completo_{cfg}.jsonl") if not r.get("error")}
    b = {r["id"]: r for r in read_jsonl(run / f"completo_{cfg}_sinsup.jsonl") if not r.get("error")}
    common = sorted(set(a) & set(b))
    if not common:
        return
    qa, _ = quality([a[i] for i in common], read_sheet(run / f"hoja_correccion_completo_{cfg}.csv"), bank)
    qb, _ = quality([b[i] for i in common], read_sheet(run / f"hoja_correccion_completo_{cfg}_sinsup.csv"), bank)
    L.append(f"## Aportación del supervisor (mismas {len(common)} preguntas, con y sin supervisor)\n")
    ver = [a[i]["etapas"].get("verification", 0) for i in common if a[i].get("etapas", {}).get("verification")]
    rows = [["correctas", sum(bool(qa[i]["ok"]) for i in common), sum(bool(qb[i]["ok"]) for i in common)],
            ["respuestas emitidas", sum(a[i]["accion"] == "answer" for i in common), sum(b[i]["accion"] == "answer" for i in common)],
            ["errores críticos (corregidos)", sum(bool(qa[i]["crit"]) for i in common), sum(bool(qb[i]["crit"]) for i in common)],
            ["tiempo total (mediana)", f"{statistics.median(a[i]['s_total'] for i in common):.0f} s",
             f"{statistics.median(b[i]['s_total'] for i in common):.0f} s"]]
    L.append(md_table(["", "con supervisor", "sin supervisor"], rows))
    if ver:
        L.append(f"\nEl supervisor añade una mediana de {statistics.median(ver):.0f} s por respuesta (p95 {quantile(ver, .95):.0f} s).\n")


def sec_ablaciones(run, L):
    bank = {r["id"]: r for r in load_bank()}
    base = {r["id"]: r for r in read_jsonl(run / "completo_e5.jsonl") if not r.get("error")}
    files = sorted(p for p in run.glob("completo_e5_*.jsonl") if not p.name.endswith("_sinsup.jsonl"))
    rows = []
    for p in files:
        recs = [r for r in read_jsonl(p) if not r.get("error")]
        common = [r for r in recs if r["id"] in base]
        if not common:
            continue
        qa, _ = quality([base[r["id"]] for r in common], {}, bank)
        qb, _ = quality(common, {}, bank)
        rows.append([p.stem.replace("completo_e5_", ""), len(common), sum(bool(qa[r["id"]]["ok"]) for r in common),
                     sum(bool(qb[r["id"]]["ok"]) for r in common)])
    if rows:
        L.append("## Ablaciones (cada regla quitada por separado, mismas preguntas, valoración automática)\n")
        L.append(md_table(["variante", "n", "correctas con todas las reglas", "correctas en la variante"], rows) + "\n")


def metrics(run: Path):
    L = [f"# Resultados del banco ampliado · {run.name}\n"]
    cfgs = read_jsonl(run / "configuraciones.jsonl")
    if cfgs:
        L.append("Ejecuciones: " + "; ".join(f"{c['fase']} ({c['config']['preset']}, {c['model']}, {c['started']})"
                                             for c in cfgs) + "\n")
    sec_recuperacion(run, L)
    info = sec_diagnostico(run, L)
    sec_supervisor(run, L)
    sec_completo(run, L, diag_info=info)
    sec_aportacion(run, L)
    sec_ablaciones(run, L)
    e4 = run / "completo_e4.jsonl"
    if e4.exists():
        sec_completo(run, L, cfg="e4")
    out = run / "resumen.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Resumen: {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("accion", choices=["hoja", "metricas", "kappa"])
    ap.add_argument("ficheros", nargs="*")
    ap.add_argument("--run", default="noche")
    ap.add_argument("--banco", help="banco de preguntas (por defecto bench/banco_preguntas.csv), p. ej. bench/banco_1000.csv")
    ap.add_argument("--nombre", default="completo_e5", help="hoja: fichero de resultados sin .jsonl")
    args = ap.parse_args()
    if args.banco:
        os.environ["BANCO"] = str(Path(args.banco).resolve())
    sys.path.insert(0, str(ROOT))
    run = RESULTS / args.run
    if args.accion == "hoja":
        make_sheet(run, args.nombre)
    elif args.accion == "metricas":
        metrics(run)
    else:
        a, b = (read_sheet(Path(f)) for f in args.ficheros[:2])
        ids = sorted(set(a) & set(b))
        for col in ("correcto", "error_critico", "cita_respalda"):
            k = cohen_kappa([a[i].get(col, "").strip().lower() for i in ids], [b[i].get(col, "").strip().lower() for i in ids])
            n = sum(1 for i in ids if a[i].get(col) and b[i].get(col))
            print(f"{col}: kappa = {k:.2f} (n = {n})" if k is not None else f"{col}: sin pares corregidos")


if __name__ == "__main__":
    main()

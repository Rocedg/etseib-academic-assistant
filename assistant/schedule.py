"""Herramienta de horarios: el modelo solo interpreta la petición; todo lo demás lo decide este código.

Dos tipos de documento del corpus, marcados en la cabecera (kind):
- plan_estudios: las asignaturas obligatorias de cada cuatrimestre (Q1-Q8) de una titulación (degree);
- horario: los grupos y horas de cada asignatura en un cuatrimestre (term: otoño o primavera).
Son fuentes como las demás: tienen vigencia y versión, se abren desde la interfaz y, si cambian, la memoria de
consultas deja de servir respuestas antiguas.

Filtro previo determinista: antes de combinar, el código elige la titulación, el cuatrimestre (por la fecha) y las
asignaturas (las que nombra el estudiante, o las del siguiente cuatrimestre según lo que ha aprobado o el curso que
dice). Con 6 asignaturas y 3 grupos hay 3^6 = 729 combinaciones: se comprueban todas en milisegundos.
"""
import itertools
import re

DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes"]
SUBJECT = re.compile(r"^(?P<name>.+?) \((?P<code>[A-Z0-9]+), (?P<ects>\d+(?:[.,]\d+)?) ECTS\)")
PLAN_QUAD = re.compile(r"^Q(?P<q>\d)\b")
PLAN_LINE = re.compile(r"^- (?P<name>.+?) \((?P<code>[A-Z0-9]+), (?P<ects>\d+(?:[.,]\d+)?) ECTS\)(?: \[(?P<ca>[^\]]+)\])?")
TERM_QUADS = {"otoño": (1, 3, 5, 7), "primavera": (2, 4, 6, 8)}
GROUP = re.compile(r"^- Grupo (?P<g>\w+): (?P<sessions>.+)$")
SESSION = re.compile(r"(lunes|martes|miércoles|jueves|viernes) (\d{2}):(\d{2})-(\d{2}):(\d{2})")


def _minutes(h, m): return int(h) * 60 + int(m)


def catalog(fragments) -> dict:
    """{code: {name, ects, fragment, groups: {g: [(day, start, end), ...]}}} from the schedule fragments."""
    out = {}
    for f in fragments:
        m = SUBJECT.match(f.section)
        if f.domain != "schedule" or not m:
            continue
        groups = {}
        for line in f.text.splitlines():
            g = GROUP.match(line.strip())
            if g:
                groups[g["g"]] = [(DAYS.index(d), _minutes(h1, m1), _minutes(h2, m2))
                                  for d, h1, m1, h2, m2 in SESSION.findall(g["sessions"])]
        out[m["code"]] = {"name": m["name"], "ects": _num(m["ects"]), "fragment": f, "groups": groups}
    return out


def _num(x: str) -> float:
    v = float(x.replace(",", "."))
    return int(v) if v.is_integer() else v


def study_plan(fragments) -> dict:
    """{code: {name, ects, quad, fragment}} from the plan_estudios fragments (one section per quadrimester)."""
    out = {}
    for f in fragments:
        q = PLAN_QUAD.match(f.section)
        if f.meta.get("kind") != "plan_estudios" or not q:
            continue
        for line in f.text.splitlines():
            m = PLAN_LINE.match(line.strip())
            if m:
                out[m["code"]] = {"name": m["name"], "ects": _num(m["ects"]), "quad": int(q["q"]), "fragment": f,
                                  "aliases": [m["ca"]] if m["ca"] else []}
    return out


def next_term(today) -> str:
    """Cuatrimestre del próximo periodo de matrícula: de septiembre a enero se matricula la primavera."""
    return "primavera" if today.month >= 9 or today.month == 1 else "otoño"


def _plain(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def mentioned(text: str, plan: dict) -> list[str]:
    """Asignaturas del plan nombradas en un texto (sin tildes; nombre castellano, catalán o abreviatura).
    Los nombres largos van primero y se tachan al encontrarlos: «Mecánica de Fluidos» no cuenta también como «Mecánica»."""
    t, found = " " + _plain(text) + " ", []
    names = sorted(((_plain(n), c) for c, s in plan.items() for n in [s["name"]] + s.get("aliases", [])), key=lambda x: -len(x[0]))
    for n, code in names:
        m = re.search(rf"(?<!\w){re.escape(n)}(?!\w)", t)
        if m:
            t = t[:m.start()] + " " + t[m.end():]
            if code not in found:
                found.append(code)
    for code in plan:
        if code not in found and re.search(rf"\b{code}\b", text):
            found.append(code)
    return found


def choose(plan: dict, offered: dict, term: str, prefs: dict) -> dict:
    """Filtro previo: qué asignaturas combinar. Devuelve subjects, quad, assumed (cuatrimestre hasta el que se supone
    todo aprobado), not_offered (nombradas pero sin horario en este cuatrimestre) y ask (qué preguntar si falta)."""
    quads = [q for q in TERM_QUADS[term] if any(s["quad"] == q for s in plan.values())]
    explicit = [c for c in prefs.get("subjects") or [] if c in plan]
    passed = [c for c in prefs.get("passed") or [] if c in plan]
    out = {"subjects": [], "quad": None, "assumed": None, "not_offered": [], "ask": None}
    if explicit:
        out["subjects"] = [c for c in explicit if c in offered]
        out["not_offered"] = [c for c in explicit if c not in offered]
        if not out["subjects"]:
            out["ask"] = "no_offered"
        return out
    if passed:
        last = max(plan[c]["quad"] for c in passed)
        later = [q for q in quads if q > last]
        out["quad"] = later[0] if later else None
        out["assumed"] = last
    elif prefs.get("course"):
        c = int(prefs["course"])
        out["quad"] = 2 * c - (1 if term == "otoño" else 0)
        out["assumed"] = out["quad"] - 1 if out["quad"] > 1 else None
    else:
        out["ask"] = "subjects"
        return out
    if out["quad"] is None or out["quad"] not in quads:
        out["ask"] = "no_quad"
        return out
    cand = [c for c, s in plan.items() if s["quad"] == out["quad"] and c not in passed and c in offered]
    n = prefs.get("n_subjects")
    if n and n < len(cand):
        out["ask"] = "which"
        out["candidates"] = cand
        return out
    out["subjects"] = cand
    return out


def _overlap(a, b): return a[0] == b[0] and a[1] < b[2] and b[1] < a[2]


def _metrics(sessions, prefs):
    by_day = {d: sorted((s, e) for dd, s, e in sessions if dd == d) for d in range(5)}
    gaps = sum(max(0, b[0] - a[1]) for d in by_day.values() for a, b in zip(d, d[1:])) / 60
    days = sum(1 for d in by_day.values() if d)
    off = 0.0   # horas fuera de la franja preferida
    if prefs.get("prefer") == "mañana":
        off = sum(max(0, e - max(s, 14 * 60)) for _, s, e in sessions) / 60
    elif prefs.get("prefer") == "tarde":
        off = sum(max(0, min(e, 14 * 60) - s) for _, s, e in sessions) / 60
    free = prefs.get("free_day")
    on_free = sum(1 for d, _, _ in sessions if free in DAYS and d == DAYS.index(free))
    early = sum(1 for _, s, _ in sessions if prefs.get("avoid_before") and s < _minutes(*prefs["avoid_before"].split(":")))
    return {"gaps_h": gaps, "days": days, "off_h": off, "on_free_day": on_free, "early": early}


def solve(cat: dict, codes: list[str], prefs: dict, k: int = 3) -> dict:
    """Every combination without overlaps, ranked: free day > preferred band > no early starts > gaps > days."""
    codes = [c for c in codes if c in cat]
    combos, total, clashes = [], 0, 0
    for choice in itertools.product(*[sorted(cat[c]["groups"]) for c in codes]):
        total += 1
        sessions = [(*s, c) for c, g in zip(codes, choice) for s in cat[c]["groups"][g]]
        if any(_overlap(a, b) for a, b in itertools.combinations(sessions, 2)):
            clashes += 1
            continue
        m = _metrics([s[:3] for s in sessions], prefs)
        combos.append((m["on_free_day"] * 100 + m["off_h"] * 10 + m["early"] * 5 + m["gaps_h"] + m["days"] * 0.5,
                       dict(zip(codes, choice)), sessions, m))
    combos.sort(key=lambda x: x[0])
    return {"checked": total, "with_clashes": clashes, "valid": len(combos),
            "ects": _num(str(sum(cat[c]["ects"] for c in codes))), "names": {c: cat[c]["name"] for c in codes},
            "options": [{"groups": g, "metrics": m,
                         "sessions": [{"day": DAYS[d], "start": f"{s // 60:02d}:{s % 60:02d}",
                                       "end": f"{e // 60:02d}:{e % 60:02d}", "subject": c, "group": g[c]}
                                      for d, s, e, c in sorted(ss)]}
                        for _, g, ss, m in combos[:k]]}


def verify(cat: dict, option: dict) -> bool:
    """Supervisor rule for schedules: re-check from the source that the proposal has no overlaps."""
    ss = [(DAYS.index(s["day"]), _minutes(*s["start"].split(":")), _minutes(*s["end"].split(":")))
          for s in option["sessions"]]
    expected = sorted((d, s, e) for c, g in option["groups"].items() for d, s, e in cat[c]["groups"][g])
    return sorted(ss) == expected and not any(_overlap(a, b) for a, b in itertools.combinations(ss, 2))


def describe(option: dict, cat: dict, prefs: dict) -> str:
    m = option["metrics"]
    parts = [", ".join(f"{c} grupo {g}" for c, g in option["groups"].items()),
             f"{m['days']} días con clase", f"{m['gaps_h']:g} h de huecos"]
    if prefs.get("prefer"):
        parts.append("todo por la " + prefs["prefer"] if m["off_h"] == 0 else f"{m['off_h']:g} h fuera de la {prefs['prefer']}")
    if prefs.get("free_day"):
        parts.append(f"{prefs['free_day']} libre" if m["on_free_day"] == 0 else f"con clase el {prefs['free_day']}")
    return "; ".join(parts)

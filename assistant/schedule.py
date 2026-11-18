"""Herramienta de horarios: el modelo solo interpreta la petición; las combinaciones las calcula este código.

El horario sale del corpus (data/corpus/schedule_example.md), así que es una fuente más: tiene vigencia y versión,
se puede abrir desde la interfaz y, si cambia, la memoria de consultas deja de servir respuestas antiguas.
Con 5 asignaturas y 3 grupos hay 3^5 = 243 combinaciones: se comprueban todas en milisegundos, sin heurísticas.
"""
import itertools
import re

DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes"]
SUBJECT = re.compile(r"^(?P<name>.+?) \((?P<code>[A-Z0-9]+), (?P<ects>\d+) ECTS\)$")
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
        out[m["code"]] = {"name": m["name"], "ects": int(m["ects"]), "fragment": f, "groups": groups}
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
            "ects": sum(cat[c]["ects"] for c in codes),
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

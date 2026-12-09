"""Utilidades comunes del banco de pruebas: carga del banco, comprobación automática y estadística.
No llama al modelo: la usan tanto ejecuta_banco.py como corrige_banco.py."""
import csv
import json
import os
import math
import re
import unicodedata
from datetime import date
from pathlib import Path

BENCH = Path(__file__).resolve().parent
ROOT = BENCH.parent
BANK = Path(os.getenv("BANCO") or BENCH / "banco_preguntas.csv")   # BANCO=bench/banco_1000.csv cambia el banco en todos los scripts
RESULTS = BENCH / "resultados"
DEFAULT_TODAY = "2026-11-24"   # fecha del banco de la E4; las preguntas con fecha simulada usan la suya


def load_bank(path: Path | None = None) -> list[dict]:
    path = path or Path(os.getenv("BANCO") or BANK)
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def today_of(row: dict, default: str = DEFAULT_TODAY) -> date:
    return date.fromisoformat(row.get("fecha_simulada") or default)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass   # una línea a medias (corte de luz): se ignora y la pregunta se repite
    return out


# ---------- Fuentes esperadas ----------
def expected_sources(row: dict) -> list[str]:
    return row.get("fuentes_esperadas", "").split()


def is_relevant(fragment_id: str, expected: list[str]) -> bool:
    """Un fragmento cuenta si es la sección esperada (o un trozo de ella) o si la fuente es «documento#*»."""
    parent = fragment_id.split(".")[0]
    for e in expected:
        if e.endswith("#*") and parent.split("#")[0] == e[:-2]:
            return True
        if parent == e:
            return True
    return False


def first_relevant_rank(ids: list[str], expected: list[str]) -> int | None:
    return next((r for r, i in enumerate(ids, 1) if is_relevant(i, expected)), None)


# ---------- Hechos clave: normaliza las fechas que escribe el modelo ----------
MONTHS = {
    1: ("enero", "gener", "january", "jan"), 2: ("febrero", "febrer", "february", "feb"), 3: ("marzo", "marc", "march", "mar"),
    4: ("abril", "april", "apr"), 5: ("mayo", "maig", "may"), 6: ("junio", "juny", "june", "jun"),
    7: ("julio", "juliol", "july", "jul"), 8: ("agosto", "agost", "august", "aug"),
    9: ("septiembre", "setiembre", "setembre", "september", "sep", "sept"), 10: ("octubre", "october", "oct"),
    11: ("noviembre", "novembre", "november", "nov"), 12: ("diciembre", "desembre", "december", "dec"),
}
_MONTH_OF = {w: m for m, ws in MONTHS.items() for w in ws}
_MONTH_RX = "|".join(sorted(_MONTH_OF, key=len, reverse=True))


def plain(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def dates_in(text: str) -> set[tuple[int | None, int, int]]:
    """(año o None, mes, día) de cada fecha del texto, en ISO, castellano, catalán o inglés."""
    t = plain(text)
    found = {(int(y), int(m), int(d)) for y, m, d in re.findall(r"(\d{4})-(\d{2})-(\d{2})", t)}
    found |= {(int(y), int(m), int(d)) for d, m, y in re.findall(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t)}
    # «12 al 16 de abril de 2027», «7 y 8 de enero», «4, 5, 8 y 9 de febrero», «30 June and 1, 2 July 2027»
    for days, month, year in re.findall(
            r"((?:\b\d{1,2}\b(?:\s*(?:,|y|i|e|al|a|and|to|-|–)\s*)?)+)\s*(?:de |d')?(" + _MONTH_RX + r")\b(?:,?\s*(?:de |del )?(\d{4}))?", t):
        for d in re.findall(r"\d{1,2}", days):
            if 1 <= int(d) <= 31:
                found.add((int(year) if year else None, _MONTH_OF[month], int(d)))
    for month, d, year in re.findall(r"\b(" + _MONTH_RX + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(\d{4}))?", t):
        found.add((int(year) if year else None, _MONTH_OF[month], int(d)))
    return found


def fact_present(fact: str, text: str, dates: set | None = None) -> bool:
    fact = fact.strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", fact)
    if m:
        y, mo, d = map(int, m.groups())
        dates = dates if dates is not None else dates_in(text)
        return any(mo == dm and d == dd and dy in (y, None) for dy, dm, dd in dates)
    if re.fullmatch(r"[\d,.]+", fact):
        return re.search(r"(?<![\d,.])" + re.escape(fact) + r"(?![\d]|[,.]\d)", plain(text)) is not None
    return plain(fact) in plain(text)


def facts_check(row: dict, text: str) -> bool | None:
    facts = [f for f in row.get("hechos_clave", "").split(";") if f.strip()]
    if not facts:
        return None
    d = dates_in(text)
    return all(fact_present(f, text, d) for f in facts)


# ---------- Estadística ----------
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def pct(k: int, n: int) -> str:
    if n == 0:
        return "n/a (n = 0)"
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({100 * k / n:.0f} %; IC95 {100 * lo:.0f}-{100 * hi:.0f} %)"


def quantile(values: list[float], q: float) -> float | None:
    """Cuantil por posición (el mismo criterio que la E4: se ordenan y se toma la posición ceil(q·n))."""
    v = sorted(values)
    if not v:
        return None
    return v[min(len(v) - 1, max(0, math.ceil(q * len(v)) - 1))]


def cohen_kappa(a: list[str], b: list[str]) -> float | None:
    pairs = [(x, y) for x, y in zip(a, b) if x and y]
    if not pairs:
        return None
    n = len(pairs)
    po = sum(x == y for x, y in pairs) / n
    cats = {x for p in pairs for x in p}
    pe = sum((sum(x == c for x, _ in pairs) / n) * (sum(y == c for _, y in pairs) / n) for c in cats)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)

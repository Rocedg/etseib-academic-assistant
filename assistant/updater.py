"""Actualización del corpus: comprueba las fuentes oficiales, propone la versión nueva y la aplica solo si una
persona la aprueba. Se ejecuta bajo demanda (CLI `actualizar_corpus.py` o el botón de la vista técnica); no hay
nada corriendo en segundo plano.

Flujo:  check()  ->  propuestas pendientes (data/.cache/updates/pending.json) con su informe de cambios
        apply(id) ->  guarda la versión anterior, escribe la nueva y valida el corpus (el servidor recarga el índice)
        discard(id), revert(doc) -> deshacer

Modo demo: simula que la UPC ha publicado un calendario nuevo (cambian las fechas de matrícula y de variaciones
del Q2), para enseñar el flujo completo sin depender de que la web oficial cambie ese día."""
import difflib
import hashlib
import json
import re
import time
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "data" / "corpus"
STATE = ROOT / "data" / ".cache" / "updates"
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

# Cambio simulado del modo demo: (documento, texto actual, texto «publicado» por la universidad)
DEMO_CHANGES = {
    "doc_calendario_academico_grado_2026_27": [
        ("Matrícula de grados: 2027-02-04, 2027-02-05, 2027-02-08 y 2027-02-09.",
         "Matrícula de grados: 2027-02-11, 2027-02-12, 2027-02-15 y 2027-02-16."),
        ("Último día de variaciones de matrícula: 2027-02-19.", "Último día de variaciones de matrícula: 2027-02-26.")],
    "mat_calendario_tramites_grado_2026_27": [
        ("Matrícula (e-Secretaria): Q1 2026-07-20 a 2026-07-22; Q2 2027-02-04 a 2027-02-09.",
         "Matrícula (e-Secretaria): Q1 2026-07-20 a 2026-07-22; Q2 2027-02-11 a 2027-02-16."),
        ("Q2, desde el día de matrícula hasta el 2027-02-19.", "Q2, desde el día de matrícula hasta el 2027-02-26.")],
}


# ───────────────────────── utilidades ─────────────────────────
def _load(name, default):
    try:
        return json.loads((STATE / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(name, data):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = STATE / (name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE / name)


def _split(raw: str) -> tuple[str, str]:
    m = re.match(r"---\n.*?\n---\n", raw, re.S)
    return (raw[:m.end()], raw[m.end():]) if m else ("", raw)


def _meta(raw: str) -> dict:
    head, _ = _split(raw)
    return {k.strip(): v.strip() for k, v in (l.split(":", 1) for l in head.strip("-\n").splitlines() if ":" in l)}


def _sections(body: str) -> dict:
    out = {}
    for block in re.split(r"\n(?=## )", body):
        if block.strip():
            out[block.splitlines()[0].lstrip("# ").strip()] = [l for l in block.splitlines()[1:] if l.strip()]
    return out


def report(old_raw: str, new_raw: str) -> list[dict]:
    """Informe legible: por cada sección, las líneas que cambian y las fechas que se mueven."""
    old, new = _sections(_split(old_raw)[1]), _sections(_split(new_raw)[1])
    changes = []
    for sec in list(old) + [s for s in new if s not in old]:
        a, b = old.get(sec, []), new.get(sec, [])
        if a == b:
            continue
        if not a or not b:
            changes.append({"section": sec, "kind": "nueva" if not a else "eliminada", "lines": []})
            continue
        lines = []
        sm = difflib.SequenceMatcher(None, a, b)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            for k in range(max(i2 - i1, j2 - j1)):
                before = a[i1 + k] if i1 + k < i2 else ""
                after = b[j1 + k] if j1 + k < j2 else ""
                da, db = DATE.findall(before), DATE.findall(after)
                moved = [f"{x} → {y}" for x, y in zip(da, db) if x != y]
                lines.append({"before": before, "after": after, "dates": moved})
        changes.append({"section": sec, "kind": "modificada", "lines": lines})
    return changes


class _Text(HTMLParser):
    """Texto visible de una página HTML (sin scripts ni estilos)."""
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer"):
            self.skip += 1
        if tag in ("p", "li", "h1", "h2", "h3", "h4", "tr", "br"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _fetch(url: str, timeout=15) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "ETSEIB-Solve-updater/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("Content-Type", "")


def _to_text(data: bytes, ctype: str) -> str | None:
    if "pdf" in ctype or data[:4] == b"%PDF":
        try:
            from pypdf import PdfReader   # opcional: sin pypdf se detecta el cambio pero no se convierte
            import io
            return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
        except ImportError:
            return None
    p = _Text()
    p.feed(data.decode("utf-8", "replace"))
    return re.sub(r"\n\s*\n+", "\n", "".join(p.parts)).strip()


CONVERT_SYSTEM = """Convierte el texto oficial de la ETSEIB a Markdown para el corpus del asistente.
Reglas: una sección '## ' por tema (usa los títulos de secciones del documento actual cuando el tema sea el mismo);
todas las fechas en formato AAAA-MM-DD y los periodos como 'AAAA-MM-DD a AAAA-MM-DD'; no inventes nada;
conserva los nombres oficiales en catalán entre paréntesis. Devuelve solo el cuerpo, sin cabecera."""


def _convert(current_raw: str, text: str) -> str:
    from .llm import llm_json
    head, body = _split(current_raw)
    titles = "\n".join("## " + s for s in _sections(body))
    out = llm_json(CONVERT_SYSTEM, f"Secciones del documento actual:\n{titles}\n\nTexto oficial nuevo:\n{text[:12000]}",
                   {"type": "object", "required": ["markdown"], "properties": {"markdown": {"type": "string"}}},
                   task="convert")
    return head + out["markdown"].strip() + "\n"


# ───────────────────────── API ─────────────────────────
def documents() -> list[dict]:
    """Estado de cada documento del corpus: versión, vigencia, última comprobación y si hay propuesta pendiente."""
    sources, pending = _load("sources.json", {}), _load("pending.json", {})
    history = _load("history.json", [])
    out = []
    for f in sorted(CORPUS.glob("*.md")):
        raw = f.read_text(encoding="utf-8")
        m = _meta(raw)
        s = sources.get(f.stem, {})
        out.append({"id": f.stem, "title": m.get("title", f.stem), "url": m.get("url", ""),
                    "valid_from": m.get("valid_from"), "valid_until": m.get("valid_until"),
                    "version": hashlib.sha1(raw.encode()).hexdigest()[:8], "checked": s.get("checked"),
                    "check_status": s.get("status"), "pending": f.stem in pending,
                    "updated": next((h["applied"] for h in reversed(history) if h["doc"] == f.stem and not h.get("reverted")), None)})
    return out


def check(demo: bool = False, docs: list[str] | None = None, log=print) -> list[dict]:
    """Comprueba las fuentes. Devuelve las propuestas nuevas (también quedan en pending.json)."""
    sources, pending = _load("sources.json", {}), _load("pending.json", {})
    found = []
    for f in sorted(CORPUS.glob("*.md")):
        if docs and f.stem not in docs:
            continue
        raw = f.read_text(encoding="utf-8")
        url = _meta(raw).get("url", "")
        now = datetime.now().isoformat(timespec="seconds")
        new_raw, note = None, ""
        if demo:
            changes = DEMO_CHANGES.get(f.stem, [])
            if changes and all(old in raw for old, _ in changes):
                new_raw = raw
                for old, new in changes:
                    new_raw = new_raw.replace(old, new)
                note = "simulado (modo demo)"
            sources.setdefault(f.stem, {}).update(checked=now, status="cambio (demo)" if new_raw else "sin cambios")
        elif url:
            try:
                data, ctype = _fetch(url)
                digest = hashlib.sha256(data).hexdigest()
                prev = sources.get(f.stem, {}).get("sha256")
                if prev is None:
                    status = "referencia guardada"           # primera comprobación: se guarda la huella
                elif prev == digest:
                    status = "sin cambios"
                else:
                    text = _to_text(data, ctype)
                    if text is None:
                        status = "cambio detectado (instala pypdf para convertir el PDF)"
                    else:
                        log(f"  {f.stem}: la fuente ha cambiado, convirtiendo con el modelo…")
                        new_raw, status, note = _convert(raw, text), "cambio detectado", "fuente oficial"
                sources[f.stem] = {"checked": now, "status": status, "sha256": digest if not new_raw else prev,
                                   "new_sha256": digest if new_raw else None, "url": url}
            except Exception as e:
                sources.setdefault(f.stem, {}).update(checked=now, status=f"no accesible ({type(e).__name__})")
        log(f"  {f.stem}: {sources.get(f.stem, {}).get('status')}")
        if new_raw and new_raw != raw:
            pid = hashlib.sha1(new_raw.encode()).hexdigest()[:10]
            pending[f.stem] = {"id": pid, "doc": f.stem, "title": _meta(raw).get("title", f.stem), "origin": note,
                               "found": now, "old_version": hashlib.sha1(raw.encode()).hexdigest()[:8],
                               "new_raw": new_raw, "changes": report(raw, new_raw)}
            found.append(pending[f.stem])
    _save("sources.json", sources)
    _save("pending.json", pending)
    return found


def pending() -> list[dict]:
    return [{k: v for k, v in p.items() if k != "new_raw"} for p in _load("pending.json", {}).values()]


def apply(doc: str) -> dict:
    """Aplica la propuesta: guarda la versión anterior (para poder volver) y escribe la nueva."""
    pend = _load("pending.json", {})
    p = pend.pop(doc, None)
    if not p:
        raise ValueError(f"no hay ninguna actualización pendiente para {doc}")
    path = CORPUS / f"{doc}.md"
    old = path.read_text(encoding="utf-8")
    backup = STATE / "versions" / f"{doc}.{int(time.time())}.md"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(old, encoding="utf-8")
    path.write_text(p["new_raw"], encoding="utf-8")
    errors = validate(doc)
    if errors:   # no se publica un documento que el validador rechaza
        path.write_text(old, encoding="utf-8")
        pend[doc] = p
        _save("pending.json", pend)
        raise ValueError("el documento nuevo no pasa la validación: " + "; ".join(errors))
    hist = _load("history.json", [])
    hist.append({"doc": doc, "applied": datetime.now().isoformat(timespec="seconds"), "backup": backup.name,
                 "from": p["old_version"], "to": hashlib.sha1(p["new_raw"].encode()).hexdigest()[:8],
                 "origin": p["origin"], "changes": p["changes"]})
    _save("history.json", hist)
    _save("pending.json", pend)
    src = _load("sources.json", {})
    if doc in src and src[doc].get("new_sha256"):
        src[doc]["sha256"], src[doc]["new_sha256"] = src[doc]["new_sha256"], None
        _save("sources.json", src)
    return hist[-1]


def discard(doc: str) -> bool:
    pend = _load("pending.json", {})
    ok = pend.pop(doc, None) is not None
    _save("pending.json", pend)
    return ok


def revert(doc: str) -> dict:
    """Vuelve a la versión anterior a la última actualización aplicada (p. ej. para repetir la demo)."""
    hist = _load("history.json", [])
    last = next((h for h in reversed(hist) if h["doc"] == doc and not h.get("reverted")), None)
    if not last:
        raise ValueError(f"{doc} no tiene actualizaciones que deshacer")
    (CORPUS / f"{doc}.md").write_text((STATE / "versions" / last["backup"]).read_text(encoding="utf-8"),
                                      encoding="utf-8")
    last["reverted"] = datetime.now().isoformat(timespec="seconds")
    _save("history.json", hist)
    return last


def revertible() -> list[str]:
    return sorted({h["doc"] for h in _load("history.json", []) if not h.get("reverted")})


def validate(doc: str | None = None) -> list[str]:
    """Comprobaciones mínimas del documento (las mismas ideas que validar_corpus.py)."""
    errors = []
    for f in sorted(CORPUS.glob("*.md")):
        if doc and f.stem != doc:
            continue
        raw = f.read_text(encoding="utf-8")
        m = _meta(raw)
        for k in ("title", "url", "domain", "language", "valid_from"):
            if not m.get(k):
                errors.append(f"{f.stem}: falta '{k}' en la cabecera")
        if "\n## " not in "\n" + _split(raw)[1]:
            errors.append(f"{f.stem}: no tiene ninguna sección '## '")
        for d in DATE.findall(raw):
            try:
                datetime.fromisoformat(d)
            except ValueError:
                errors.append(f"{f.stem}: fecha imposible {d}")
    return errors

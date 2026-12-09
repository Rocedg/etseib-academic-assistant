"""Comprueba que los .md del corpus se pueden ingerir tal como los lee assistant/corpus.py.

Uso:  python validar_corpus.py <carpeta> [--today 2026-11-23]
      (p. ej. la carpeta markdown/ de este kit, o data/corpus/ del repositorio)
No modifica nada. Errores = el servidor fallaría o perdería metadatos; avisos = funcionará pero peor."""
import argparse
import re
import sys
from datetime import date
from pathlib import Path

DOMAINS = {"enrollment", "learning_agreement", "schedule", "documental"}
PROFILES = {"grado", "master", "doctorado", "movilidad_entrante", "movilidad_saliente"}
KEYS = {"title", "url", "domain", "language", "valid_from", "valid_until", "profiles", "kind", "degree", "term"}
KINDS = {"plan_estudios", "horario"}   # opcionales: los usa el filtro previo del modo horario
TERMS = {"otoño", "primavera"}
RANGE = re.compile(r"(\d{4}-\d{2}-\d{2}) a (\d{4}-\d{2}-\d{2})")
BAD_DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\s*[–—-]\s*\d{4}-\d{2}-\d{2}\b")


def check(f: Path, today: date):
    err, warn, info = [], [], {}
    raw_bytes = f.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        err.append("empieza con BOM (guárdalo como UTF-8 sin BOM): la cabecera no se leería")
    text = f.read_text(encoding="utf-8").lstrip("﻿")
    if not re.fullmatch(r"[a-z0-9_]+\.md", f.name):
        warn.append("nombre fuera de la convención (minúsculas, dígitos y _)")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        err.append("no hay cabecera: la primera línea debe ser '---' y cerrarse con otra '---'")
        return err, warn, info
    meta = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            err.append(f"línea de cabecera sin ':' (el servidor no arrancaría): {line!r}")
            continue
        k, v = (s.strip() for s in line.split(":", 1))
        meta[k] = v
        if v[:1] in "\"'":
            warn.append(f"{k} lleva comillas: se guardarían tal cual")
    for k in set(meta) - KEYS:
        warn.append(f"clave desconocida, se ignora: {k}")
    for k in ("title", "url", "domain", "valid_from"):
        if not meta.get(k):
            err.append(f"falta {k}")
    if meta.get("domain") and meta["domain"] not in DOMAINS:
        err.append(f"domain '{meta['domain']}' no es uno de {sorted(DOMAINS)}: nunca se recuperaría")
    if meta.get("kind") and meta["kind"] not in KINDS:
        err.append(f"kind '{meta['kind']}' no es uno de {sorted(KINDS)}")
    if meta.get("kind") and not meta.get("degree"):
        err.append("un plan de estudios o un horario necesita degree (p. ej. GETI)")
    if meta.get("kind") == "horario" and meta.get("term") not in TERMS:
        err.append(f"un horario necesita term: {' o '.join(sorted(TERMS))}")
    if meta.get("language", "es") not in ("es", "ca", "en"):
        warn.append(f"language '{meta.get('language')}' inesperado")
    profs = [p.strip() for p in meta.get("profiles", "").split(",") if p.strip()]
    for p in profs:
        if p not in PROFILES:
            err.append(f"perfil '{p}' no existe (válidos: {sorted(PROFILES)})")
    vf = vu = None
    for k in ("valid_from", "valid_until"):
        if meta.get(k):
            try:
                d = date.fromisoformat(meta[k])
                vf, vu = (d, vu) if k == "valid_from" else (vf, d)
            except ValueError:
                err.append(f"{k} no es AAAA-MM-DD: {meta[k]!r} (el servidor no arrancaría)")
    if vf and vu and vf > vu:
        err.append("valid_from es posterior a valid_until")
    body = text[m.end():]
    blocks = [b for b in re.split(r"\n(?=## )", body) if b.strip()]
    if blocks and not blocks[0].lstrip().startswith("## "):
        warn.append("hay texto antes de la primera sección '## ': se convierte en un fragmento suelto")
    titles = []
    for b in blocks:
        title = b.splitlines()[0].lstrip("# ").strip()
        titles.append(title)
        n = len(b.strip())
        if n > 1500:
            warn.append(f"sección larga ({n} car.), la web corta a 1.500: '{title[:60]}'")
        elif n < 80:
            warn.append(f"sección casi vacía ({n} car.): '{title[:60]}'")
        for bad in BAD_DATE.findall(b):
            warn.append(f"fecha en formato no reconocido por la herramienta de plazos: {bad!r} en '{title[:50]}'")
        for a, z in RANGE.findall(b):
            try:
                if date.fromisoformat(a) > date.fromisoformat(z):
                    warn.append(f"plazo al revés {a} a {z} en '{title[:50]}'")
            except ValueError:
                err.append(f"fecha imposible en {a} a {z}")
    dup = {t for t in titles if titles.count(t) > 1}
    if dup:
        warn.append(f"títulos de sección repetidos: {sorted(dup)[:3]}")
    info.update(fragments=len(blocks), ranges=len(RANGE.findall(body)), domain=meta.get("domain"),
                profiles=",".join(profs) or "todos",
                vigente=(vf is None or vf <= today) and (vu is None or today <= vu))
    return err, warn, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("carpeta", type=Path)
    ap.add_argument("--today", default=date.today().isoformat(), help="fecha para decir qué está vigente")
    a = ap.parse_args()
    today = date.fromisoformat(a.today)
    files = sorted(a.carpeta.glob("*.md"))
    if not files:
        sys.exit(f"No hay .md en {a.carpeta}")
    total_err = total_frag = 0
    for f in files:
        err, warn, info = check(f, today)
        total_err += len(err)
        total_frag += info.get("fragments", 0)
        head = (f"{info['domain']:<18} {info['profiles']:<28} {info['fragments']:>3} frag. {info['ranges']:>3} plazos "
                f"{'vigente' if info['vigente'] else 'NO vigente'}") if info else ""
        print(f"{'ERROR' if err else 'aviso' if warn else 'ok':<5}  {f.name:<48} {head}")
        for e in err:
            print("         ✗", e)
        for w in warn:
            print("         ·", w)
    print(f"\n{len(files)} documentos, {total_frag} fragmentos, {total_err} errores (vigencia a {today}).")
    sys.exit(1 if total_err else 0)


if __name__ == "__main__":
    main()

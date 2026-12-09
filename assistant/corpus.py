"""Ingest the corpus into fragments with metadata.
The prototype reads Markdown with a metadata header so each fragment keeps its source,
validity period, profile, and version."""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


@dataclass
class Fragment:
    id: str
    text: str
    source: str
    url: str
    section: str
    domain: str
    language: str
    valid_from: date
    valid_until: date | None
    version: str
    profiles: list[str] = field(default_factory=list)
    parent: str = ""   # sección de origen (fichero#n); igual a id si la sección no se ha partido
    meta: dict = field(default_factory=dict)   # campos extra de la cabecera (kind, degree, term: plan y horarios)

    def is_valid(self, today: date) -> bool:
        return self.valid_from <= today and (self.valid_until is None or today <= self.valid_until)


EXTRA_KEYS = ("kind", "degree", "term")   # plan de estudios y horarios: los usa el filtro previo del modo horario


def _parse_header(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    metadata = dict(l.split(":", 1) for l in m.group(1).splitlines()) if m else {}
    return {k.strip(): v.strip() for k, v in metadata.items()}, text[m.end():] if m else text


def split_words(block: str, size: int, overlap: int = 30) -> list[str]:
    """Parte una sección en trozos de unas `size` palabras sin cortar líneas (salvo líneas muy largas, que se
    parten por frases). Cada trozo repite el título de la sección y solapa unas `overlap` palabras con el anterior."""
    lines = block.strip().splitlines()
    title, body = lines[0], [l for l in lines[1:] if l.strip()]
    units = []
    for line in body:
        if len(line.split()) > size:
            units += [u for u in re.split(r"(?<=[.;:])\s+", line) if u.strip()]
        else:
            units.append(line)
    if sum(len(u.split()) for u in units) <= size * 1.3:
        return [block.strip()]
    chunks, cur = [], []
    for u in units:
        if cur and sum(len(x.split()) for x in cur) + len(u.split()) > size:
            chunks.append(cur)
            keep = []
            for x in reversed(cur):               # solape: las últimas líneas del trozo anterior
                if sum(len(y.split()) for y in keep) + len(x.split()) > overlap:
                    break
                keep.insert(0, x)
            cur = keep
        cur.append(u)
    if cur:
        chunks.append(cur)
    return [title + "\n" + "\n".join(c) for c in chunks]


def load_corpus(folder: Path, chunk_words: int | None = None) -> list[Fragment]:
    """chunk_words = 0: un fragmento por sección (E4). > 0: secciones largas partidas en trozos (E5)."""
    if chunk_words is None:
        from .config import get_int
        chunk_words = get_int("CHUNK_WORDS")
    fragments = []
    for f in sorted(folder.glob("*.md")):
        raw = f.read_text(encoding="utf-8")
        metadata, body = _parse_header(raw)
        version = hashlib.sha1(raw.encode()).hexdigest()[:8]
        for i, block in enumerate(re.split(r"\n(?=## )", body)):
            if not block.strip():
                continue
            section = block.splitlines()[0].lstrip("# ").strip()
            parts = split_words(block, chunk_words) if chunk_words > 0 and block.lstrip().startswith("## ") else [block.strip()]
            for j, part in enumerate(parts):
                fragments.append(Fragment(
                    id=f"{f.stem}#{i}" if len(parts) == 1 else f"{f.stem}#{i}.{j}", parent=f"{f.stem}#{i}",
                    text=part, source=metadata.get("title", f.stem),
                    url=metadata.get("url", ""), section=section, domain=metadata.get("domain", "documental"),
                    language=metadata.get("language", "es"),
                    valid_from=date.fromisoformat(metadata.get("valid_from", "2000-01-01")),
                    valid_until=date.fromisoformat(metadata["valid_until"]) if metadata.get("valid_until") else None,
                    version=version, profiles=[p.strip() for p in metadata.get("profiles", "").split(",") if p.strip()],
                    meta={k: v for k, v in metadata.items() if k in EXTRA_KEYS}))
    return fragments

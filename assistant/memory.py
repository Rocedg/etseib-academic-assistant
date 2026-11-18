"""Memoria de consultas ya respondidas.

Si llega una consulta equivalente a otra que el supervisor ya aprobó, se devuelve la misma respuesta
en milisegundos, sin llamar al modelo. Reglas (todas deterministas, para poder justificarlas en el informe):

- Solo se guardan respuestas con decisión del supervisor "answer" (verificadas, sin advertencias).
- Clave: la consulta normalizada (minúsculas, sin acentos ni palabras vacías) + el perfil declarado.
  Coincide si es la misma consulta o si los conjuntos de palabras se parecen al menos SIMILARITY (Jaccard).
- Se invalida sola: cada entrada lleva la huella del corpus y de las FAQ; si cambia un documento,
  ninguna entrada antigua vuelve a salir.
- Una respuesta que depende de un plazo (el fragmento tiene un rango de fechas) solo vale el mismo día,
  porque el estado del plazo (abierto/cerrado) cambia con la fecha.
- Caduca a los TTL_DAYS días y nunca se guarda una consulta con datos personales (correo, DNI/NIE, teléfono).
- El estudiante puede saltársela ("volver a preguntar al modelo") y el operador puede vaciarla.
"""
import hashlib
import json
import re
import threading
import time
import unicodedata
import uuid
from datetime import date
from pathlib import Path

SIMILARITY = 0.8
TTL_DAYS = 30
MAX_ENTRIES = 2000
DEADLINE = re.compile(r"\d{4}-\d{2}-\d{2} a \d{4}-\d{2}-\d{2}")
PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"            # correo
                      r"|\b\d{8}[A-Za-z]\b|\b[XYZxyz]\d{7}[A-Za-z]\b"  # DNI / NIE
                      r"|(?:\+34\s?)?\b[6789]\d{2}\s?\d{3}\s?\d{3}\b")  # teléfono
STOPWORDS = set("""a al algo como con cual cuando de del el ella en es esta este esto hay la las le lo los me mi
mis o para pero por puedo puede puedes podria debo tengo tiene hay que se si sin sobre su sus te tengo tu un una uno y ya yo i amb com de del dels els en
es la les per que una the of to is in on for and do how can my""".split())


def normalize(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return sorted({w for w in re.findall(r"\w+", t) if w not in STOPWORDS})


def jaccard(a, b) -> float:
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 0.0


def fingerprint(fragments, faq) -> str:
    """Huella del corpus: cambia si cambia cualquier fragmento (texto o versión) o la lista de FAQ."""
    h = hashlib.sha256()
    for f in sorted(fragments, key=lambda f: f.id):
        h.update(f"{f.id}|{f.version}|{f.text}".encode())
    h.update(json.dumps(faq, sort_keys=True, ensure_ascii=False).encode())
    return h.hexdigest()[:16]


class AnswerMemory:
    def __init__(self, path: Path | None, corpus_fp: str):
        self.path, self.fp, self.lock = path, corpus_fp, threading.Lock()
        self.entries, self.stats = [], {"hits": 0, "misses": 0, "stored": 0, "seconds_saved": 0.0}
        self._mtime = None
        self._reload()
        self._purge()

    def _reload(self):
        """Re-read the file if someone else changed it (the operator's `memory forget/clear`)."""
        if not self.path or not self.path.exists() or self.path.stat().st_mtime == self._mtime:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.entries, self.stats = data.get("entries", []), {**self.stats, **data.get("stats", {})}
            self._mtime = self.path.stat().st_mtime
        except (ValueError, OSError):
            pass

    # ---- consulta ----
    def lookup(self, query: str, profile: str | None, today: date) -> dict | None:
        words = normalize(query)
        with self.lock:
            self._reload()
            best, score = None, 0.0
            for e in self.entries:
                if e["profile"] != profile or e["corpus"] != self.fp:
                    continue
                if e["date_sensitive"] and e["today"] != today.isoformat():
                    continue
                s = 1.0 if e["words"] == words else jaccard(e["words"], words)
                if s >= SIMILARITY and s > score:
                    best, score = e, s
            if best is None:
                self.stats["misses"] += 1
                return None
            best["hits"] += 1
            best["last_hit"] = time.time()
            self.stats["hits"] += 1
            self.stats["seconds_saved"] = round(self.stats["seconds_saved"] + best["latency_s"], 1)
            self._save()
            return {**best, "similarity": round(score, 3)}

    # ---- alta ----
    def store(self, query: str, profile: str | None, today: date, output: dict, fragments_view: list,
              latency_s: float) -> str | None:
        if PERSONAL.search(query):
            return None   # minimización de datos: no se guarda nada que identifique al estudiante
        sensitive = any(DEADLINE.search(f.get("text", "")) for f in fragments_view)
        e = {"id": uuid.uuid4().hex[:10], "query": query, "words": normalize(query), "profile": profile,
             "today": today.isoformat(), "date_sensitive": sensitive, "corpus": self.fp, "output": output,
             "fragments": fragments_view, "latency_s": latency_s, "created": time.time(), "hits": 0,
             "last_hit": None}
        with self.lock:
            self._reload()
            # una sola entrada por consulta equivalente: la nueva sustituye a la antigua
            self.entries = [x for x in self.entries if not (x["profile"] == profile and x["words"] == e["words"])]
            self.entries.append(e)
            self.stats["stored"] += 1
            self._purge()
            self._save()
        return e["id"]

    # ---- operador ----
    def forget(self, entry_id: str) -> bool:
        with self.lock:
            n = len(self.entries)
            self.entries = [e for e in self.entries if e["id"] != entry_id]
            self._save()
            return len(self.entries) < n

    def clear(self):
        with self.lock:
            self.entries = []
            self._save()

    def summary(self) -> dict:
        return {"entries": len(self.entries), **self.stats}

    # ---- interno ----
    def _purge(self):
        limit = time.time() - TTL_DAYS * 86400
        self.entries = [e for e in self.entries if e["corpus"] == self.fp and e["created"] >= limit][-MAX_ENTRIES:]

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"entries": self.entries, "stats": self.stats}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(self.path)   # escritura atómica: un corte de luz no deja el fichero a medias
        self._mtime = self.path.stat().st_mtime

"""Watchdog: keeps the gateway (and Ollama) alive and records every outage, so availability (C12) can be measured.

    python server/watchdog.py              # starts server.py as a child process and supervises it
    python server/watchdog.py --report     # availability from the log: uptime, outages, MTTR
    python server/watchdog.py --mock       # same, supervising server.py --mock (rehearsal)

Every CHECK_EVERY seconds it calls GET /health. It restarts the gateway when:
  - the process has exited (crash), or
  - /health fails FAILS_TO_RESTART times in a row (hung process), or
  - one query has been running longer than JOB_LIMIT seconds (stuck model call).
If /health answers but Ollama does not, it tries to start `ollama serve`.
Each event goes to watchdog.jsonl in the data folder (same folder as the gateway's traces).
Standard library only.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = int(os.getenv("SERVER_PORT", "8080"))
DATA_DIR = Path(os.getenv("SERVER_DATA", Path.home() / ".etseib-assistant"))
LOG = DATA_DIR / "watchdog.jsonl"
CHECK_EVERY = float(os.getenv("WATCHDOG_EVERY", "20"))
FAILS_TO_RESTART = int(os.getenv("WATCHDOG_FAILS", "3"))
JOB_LIMIT = float(os.getenv("WATCHDOG_JOB_LIMIT", "900"))   # > LLM_TIMEOUT of one call
START_GRACE = float(os.getenv("WATCHDOG_GRACE", "180"))     # index build at start-up


def log(event, **kw):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    row = {"ts": datetime.now().isoformat(timespec="seconds"), "event": event, **kw}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(row, flush=True)


def health():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=10) as r:
            return json.loads(r.read())
    except Exception:
        return None


def start(extra):
    return subprocess.Popen([sys.executable, str(HERE / "server.py"), *extra], cwd=str(HERE.parent))


def stop(p):
    p.terminate()
    try:
        p.wait(15)
    except subprocess.TimeoutExpired:
        p.kill()


def supervise(extra):
    proc, started, fails, down_since = start(extra), time.time(), 0, None
    log("start", pid=proc.pid)
    while True:
        time.sleep(CHECK_EVERY)
        h = health()
        reason = None
        if proc.poll() is not None:
            reason = f"exited with code {proc.returncode}"
        elif h is None:
            fails += 1
            if time.time() - started > START_GRACE and fails >= FAILS_TO_RESTART:
                reason = f"/health failed {fails} times"
        else:
            fails = 0
            if (h.get("running_s") or 0) > JOB_LIMIT:
                reason = f"query stuck for {h['running_s']:.0f} s"
            elif str(h.get("ollama", "")).startswith("sin respuesta"):
                log("ollama_down")
                try:
                    subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError as e:
                    log("ollama_start_failed", error=str(e))
        if (h is None or proc.poll() is not None) and down_since is None:
            down_since = time.time() - CHECK_EVERY / 2   # the outage began, on average, half a check ago
        if h is not None and down_since is not None:
            log("recovered", downtime_s=round(time.time() - down_since))
            down_since = None
        if reason:
            log("restart", reason=reason)
            if proc.poll() is None:
                stop(proc)
            proc, started, fails = start(extra), time.time(), 0


def report():
    rows = [json.loads(l) for l in LOG.read_text(encoding="utf-8").splitlines()] if LOG.exists() else []
    if not rows:
        return print("Sin registros todavía.")
    t0 = datetime.fromisoformat(rows[0]["ts"])
    total = (datetime.now() - t0).total_seconds()
    downs = [r["downtime_s"] for r in rows if r["event"] == "recovered"]
    restarts = [r for r in rows if r["event"] == "restart"]
    down = sum(downs)
    print(f"Desde {t0:%Y-%m-%d %H:%M} ({total / 3600:.1f} h): {len(restarts)} reinicios, {len(downs)} caídas")
    print(f"Tiempo caído {down / 60:.1f} min · disponibilidad {100 * (1 - down / total):.3f} %")
    if downs:
        print(f"MTTR {sum(downs) / len(downs):.0f} s · MTBF {total / len(downs) / 3600:.1f} h")
    for r in restarts[-10:]:
        print(f"  {r['ts']}  {r['reason']}")


if __name__ == "__main__":
    if "--report" in sys.argv:
        report()
    else:
        supervise(["--mock"] if "--mock" in sys.argv else [])

# Remote server and web UI

Runs the assistant on one always-on laptop (Ollama + the pipeline in `assistant/`) and lets anyone use it from a browser on any computer, without installing anything there.

```
any browser ──HTTPS──▶ Tailscale Funnel ──▶ server.py 127.0.0.1:8080 ──▶ pipeline ──▶ Ollama 127.0.0.1:11434
```

- **Ollama is never exposed.** It listens only on `127.0.0.1`; the gateway runs the whole RAG pipeline locally and only answers `/v1/queries`.
- **Personal tokens.** Every call except `/` and `/health` needs `Authorization: Bearer <token>`. Only SHA-256 hashes are stored; revoking needs no restart.
- **Job queue.** `POST /v1/queries` returns an id immediately; the UI polls it. A query takes 90-105 s on CPU, so the queue keeps one worker and shows the position. Closing the tab does not lose the answer.
- **Web UI** (`ui.html`, served at `/`): the *ETSEIB Solve* look of the poster, mobile first. Students see the question, the answer with a "verified by the supervisor" badge and clickable `[n]` citations, the cited official sources (*Open document* / official website), the steps passed and, when needed, the ticket draft. A banner states that an AI answers and that answers are guidance (EU AI Act, art. 50). The **Technical view** switch in the header (remembered in the browser, or `/?tecnica=1`) adds the profile selector, the simulated date, the supervisor toggle, the live stage timings, all retrieved fragments with scores, the deadline tool, the rules that fired, per-call LLM statistics and the server status.

## Server laptop (once)

Install Git, Python 3.12, Ollama and Tailscale, clone this repository and run from its root:

```powershell
powershell -ExecutionPolicy Bypass -File server\install_server.ps1
```

The script sets `OLLAMA_HOST=127.0.0.1:11434`, pulls `qwen3:8b` and `qwen3-embedding:0.6b`, creates your token, registers the scheduled task `ETSEIB-assistant-server` (starts at log-on, restarts on failure) and publishes the gateway with `tailscale funnel --bg 8080`. Re-running it is safe.

Tokens for the team: `py -3 server\server.py token new ana` · `token list` · `token revoke ana`.

## Using it

Open the `https://<laptop>.<tailnet>.ts.net/` URL in any browser and paste your token. Nothing else is needed on the client.

## Rehearsal without a model

```bash
python server/server.py --mock      # http://127.0.0.1:8080/ - fake answers, no token, nothing written to disk
```

## API

| Method and path | Token | What it does |
|---|---|---|
| `GET /` | No | Web UI (holds no data; asks for the token) |
| `GET /health` | No | Backend, model, Ollama version, fragment count, queue length |
| `GET /v1/queries` | Yes | Latest queries (id, text, status, latency) |
| `POST /v1/queries` | Yes | Body `{"query": "...", "profile": "grado", "today": "2026-10-01", "no_memory": false}`; returns `202` with `id`. `?wait=1` waits for the result. `no_memory: true` skips the query memory |
| `POST /v1/queries/{id}/ticket` | Yes | Answer to "¿Quieres que te prepare el borrador del ticket?": body `{"accept": true}`. Only then does the result include `ticket` and `ticket_text` |
| `GET /v1/queries/{id}` | Yes | `status` (`queued`, `running`, `done`, `error`), `ahead`, `stage`, `stages`, `result`, `retrieved`, `detail`, `llm_calls`, `latency_s` |

## Student profile, ticket offer and query memory

- **Profile at the entrance.** The UI asks once "¿Qué estudias?" (optional, "Prefiero no decirlo" allowed), keeps it in the browser and sends it with every query. It can be changed from the header.
- **Ticket offer.** When a query must go to a person, nothing is created: the student is asked whether they want a draft. If yes, the draft (query, profile, documents already consulted, reason) appears in an editable box to copy into the secretariat's form. The assistant never sends it.
- **Query memory** (`assistant/memory.py`, file `answer_memory.json` in the data folder). Only answers the supervisor approved without warnings are stored. An equivalent query (same normalised words, or Jaccard >= 0.8, same declared profile) is answered in milliseconds without the model. Entries are invalidated when any corpus document or FAQ changes, answers that depend on a deadline only count on the same day, entries expire after 30 days, and queries with an e-mail, DNI/NIE or phone number are never stored. The student can ask the model again; the operator manages it with `python server/server.py memory list|forget <id>|clear`. `ANSWER_MEMORY=off` disables it.

Full traces are written to `%USERPROFILE%\.etseib-assistant\traces\<id>.json`. Never commit tokens or put them in URLs or screenshots.

## Watchdog and availability (C12)

The scheduled task runs `server/watchdog.py`, which starts the gateway and restarts it if it exits, if `/health` fails 3 times in a row (hung) or if one query runs for more than 15 min; it also tries `ollama serve` if Ollama stops answering. Every outage is logged in `watchdog.jsonl`; `python server/watchdog.py --report` prints uptime, outages, MTTR and MTBF.

## Limits

- After a Windows restart the gateway only comes back when someone logs in: pause Windows Update while the laptop is unattended.
- The index is rebuilt at start-up (seconds with the toy corpus, about a minute with ~20 documents on CPU).

# Setup guide

How to install ETSEIB Solve on a server machine, set up a standby machine, keep it updated and fix the usual problems.
Everything runs on the Python 3.10+ standard library; the only external pieces are Ollama (the model) and, to reach it
from outside, Tailscale.

```mermaid
flowchart TD
    A[Clone the repository] --> B{Model needed?}
    B -- "No: rehearsal / UI work" --> M["python server/server.py --mock"]
    B -- Yes --> C{Operating system}
    C -- Windows --> W["server\install_server.ps1<br/>(does every step below)"]
    C -- "Linux / macOS" --> L[Manual steps 1-5]
    W --> T["Open the https://....ts.net URL<br/>and paste your token"]
    L --> T
```

## Contents

- [Requirements](#requirements)
- [Rehearsal mode (no model)](#rehearsal-mode-no-model)
- [Windows server (recommended)](#windows-server-recommended)
- [Linux or macOS server](#linux-or-macos-server)
- [Standby machine](#standby-machine)
- [Tokens and users](#tokens-and-users)
- [Updating](#updating)
- [Updating the corpus](#updating-the-corpus)
- [Operation](#operation)
- [Configuration](#configuration)
- [Troubleshooting](#troubleshooting)

## Requirements

| | Minimum | Notes |
|---|---|---|
| Python | 3.10 | Standard library only, no `pip install` |
| Ollama | any recent | Models `qwen3:8b` (≈ 5 GB) and `qwen3-embedding:0.6b` (≈ 0.6 GB) |
| RAM | 16 GB | `qwen3:8b` on CPU uses ≈ 6 GB |
| GPU | optional | With a GPU a query takes ≈ 6 s; on a laptop CPU, 1.5–3 min |
| Tailscale | any | Only to publish the HTTPS URL; not needed on a local network |
| Disk | 10 GB free | Models, embedding cache and traces |

## Rehearsal mode (no model)

Useful to show the interface, to work on the UI or to check the installation on any computer:

```bash
git clone https://github.com/Rocedg/etseib-academic-assistant.git
cd etseib-academic-assistant
python server/server.py --mock        # http://127.0.0.1:8080/
```

Fake answers with realistic stage timings, no token, nothing written to disk, listening only on `127.0.0.1`.
`MOCK_PROFILE=grado` simulates a signed-in student whose account has a profile.

## Windows server (recommended)

1. Install the requirements (PowerShell):

   ```powershell
   winget install -e --id Git.Git
   winget install -e --id Python.Python.3.12
   winget install -e --id Ollama.Ollama
   winget install -e --id Tailscale.Tailscale
   ```

2. Clone the repository and run the installer from its root:

   ```powershell
   git clone https://github.com/Rocedg/etseib-academic-assistant.git
   cd etseib-academic-assistant
   powershell -ExecutionPolicy Bypass -File server\install_server.ps1
   ```

The installer is safe to run again; every step checks before changing anything. It:

1. checks Python;
2. makes Ollama listen **only on `127.0.0.1`**, keeps the model loaded (`OLLAMA_KEEP_ALIVE=-1`) and pulls both models;
3. creates your personal token (printed **once**);
4. registers the scheduled task `ETSEIB-assistant-server`, which starts `server/watchdog.py` at log-on; the watchdog starts the gateway and restarts it if it crashes or hangs;
5. publishes the gateway with `tailscale funnel --bg 8080` (the first time it shows a link to authorise Funnel);
6. prints a summary with the public URL.

The first start computes the embeddings of the corpus (≈ 25 min on CPU) and caches them in `data/.cache/`; later starts take seconds.

Before leaving the machine unattended: plug it in, keep the lid open and **pause Windows Update**, because after a
restart the gateway only comes back when someone logs in.

## Linux or macOS server

```bash
# 1. Ollama only on localhost, models loaded
export OLLAMA_HOST=127.0.0.1:11434 OLLAMA_KEEP_ALIVE=-1
ollama serve &                      # or the system service
ollama pull qwen3:8b
ollama pull qwen3-embedding:0.6b

# 2. Check the corpus
python3 validar_corpus.py data/corpus

# 3. Create your token
python3 server/server.py token new <your-name>

# 4. Start the gateway under the watchdog
python3 server/watchdog.py          # or: python3 server/server.py (no automatic restart)

# 5. Optional: public HTTPS URL
tailscale funnel --bg 8080
```

To start it at boot, wrap step 4 in a `systemd` user service or a `launchd` agent.

## Standby machine

A standby is just a second installation of the same repository. The production design has two active machines and one
standby; during the course, any team laptop with Ollama can play that role.

```mermaid
sequenceDiagram
    participant S as Student browser
    participant A as Active machine
    participant R as Standby machine
    S->>A: POST /v1/queries
    A--xS: no answer (crash, power cut)
    Note over A: watchdog restarts it (≈ 2 min)
    S->>R: same query to the standby URL
    R-->>S: answer
```

1. Install it exactly like a server ([Windows](#windows-server-recommended) or [Linux/macOS](#linux-or-macos-server)), on the **same branch** as the active machine.
2. Copy the token hashes so the same tokens work on both: `%USERPROFILE%\.etseib-assistant\tokens.json` (or `~/.etseib-assistant/`). Hashes only, never plain tokens.
3. Optionally copy `data/.cache/embeddings.json` from the active machine to skip the first 25-minute indexing.
4. Note its `https://....ts.net` URL and share it as the fallback address.
5. Check that both are aligned: `GET /health` on each must show the same fragment count.

Traces and the query memory stay on each machine; they are not synchronised.

## Tokens and users

```bash
python server/server.py token new ana                  # prints the token once
python server/server.py token new ana --perfil grado   # account with a profile (used only with the student's consent)
python server/server.py token list
python server/server.py token revoke ana               # immediate, no restart
```

Only SHA-256 hashes are stored. Never commit tokens or put them in URLs or screenshots.

## Updating

```powershell
cd etseib-academic-assistant
git pull
Stop-ScheduledTask ETSEIB-assistant-server; Start-ScheduledTask ETSEIB-assistant-server
```

On Linux/macOS, `git pull` and restart `watchdog.py`. Only the embeddings of changed fragments are recomputed.

## Updating the corpus

Each document is a Markdown file in `data/corpus/` with a metadata header (`title`, `url`, `domain`, `language`,
`valid_from`, `valid_until`, `profiles`); every `##` section becomes one fragment.

1. Download the official document from its URL and check it is the latest publication.
2. Convert it to Markdown, one `##` section per topic, dates as `YYYY-MM-DD a YYYY-MM-DD` so the deadline tool reads them.
3. Fill in the header and run `python validar_corpus.py data/corpus` until it reports no errors.
4. Set `valid_until` on the version it replaces (it is filtered out automatically after that date).
5. Restart the gateway. The query memory forgets every answer that relied on a changed document.
6. Run the question bank (`python evaluate.py --today <date>`) to check nothing got worse.

### Timetables and study plan

The schedule mode reads two extra kinds of document, marked with three more header keys:

| Key | Values | Used for |
|---|---|---|
| `kind` | `plan_estudios` or `horario` | Tells the schedule mode which documents to read |
| `degree` | e.g. `GETI` | Pre-filter by degree |
| `term` | `otoño` or `primavera` (timetables only) | Pre-filter by term |

Study plan (`doc_plan_estudios_geti.md`): one section per quadrimester, title starting with `Q<n>:`, one line per subject:

```markdown
## Q4: segundo curso, cuatrimestre de primavera (GETI, obligatorias)
- Dinámica de Sistemas (DS, 4,5 ECTS) [Dinàmica de Sistemes]
```

Timetable (`hor_horarios_geti_<term>_2026_27.md`): one section per subject with the **same abbreviation** as the plan, one line per group:

```markdown
## Dinámica de Sistemas (DS, 4,5 ECTS)
- Grupo 10: lunes 08:00-10:00; martes 08:00-09:00
- Grupo 20: martes 10:00-12:00; jueves 08:00-09:00
```

The timetables in the repository are examples (fictitious groups and hours). To use the official ones, copy each
subject's groups from the ETSEIB timetables into this format, remove `(HORARIO DE EJEMPLO…)` from the title (the
answer then stops warning that the timetable is an example), set `valid_until` to the end of the term and run
`python validar_corpus.py data/corpus`. Another degree is added the same way, with its own plan and `degree`.

## Operation

| Task | Command |
|---|---|
| Health and queue | `GET /health` (no token) |
| Availability report (uptime, outages, MTTR, MTBF) | `python server/watchdog.py --report` |
| Answers served from memory | `python server/server.py memory list` |
| Remove a wrong remembered answer | `python server/server.py memory forget <id>` (`memory clear` removes all) |
| Full trace of a query | `%USERPROFILE%\.etseib-assistant\traces\<id>.json` |
| Overnight test bench | `powershell -ExecutionPolicy Bypass -File bench\noche.ps1` ([bench/README.md](../bench/README.md)) |

## Configuration

All settings are optional environment variables.

| Variable | Default | What it does |
|---|---|---|
| `LLM_BACKEND` | `ollama` on the server, `mock` in the CLI | `ollama`, `openai` (any OpenAI-compatible API) or `mock` |
| `LLM_MODEL` | `qwen3:8b` | Model for diagnosis, agent and supervisor |
| `LLM_SMALL_MODEL` | same as `LLM_MODEL` | Smaller model for diagnosis and supervisor, to cut latency |
| `EMBEDDING_MODEL` | `qwen3-embedding:0.6b` | Embedding model |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Where Ollama listens |
| `LLM_KEEP_ALIVE` | `-1` | Sent with every model call: keeps the model loaded (no 15-40 s reload after 5 idle minutes) |
| `LLM_CALL_TIMEOUT` | `120` | Seconds one model call may take before the query is handed to a person; raise it (e.g. `300`) on CPU, `0` disables it |
| `LLM_THINK_TASKS` | — | Tasks allowed to reason first (`diagnostician`, `agent`, `supervisor` or `all`); slower, retried without reasoning on timeout |
| `ASSISTANT_CONFIG` | `e5` | `e4` (as measured in Entrega 4) or `e5` (final settings) |
| `RULES` | `all` | Deterministic rules: `all`, `none`, `a,b` or `-a,-b` |
| `RAG_K` | `3` (e5) | Fragments passed to the agent |
| `ANSWER_MEMORY` | on | `off` disables the query memory |
| `SERVER_PORT` | `8080` | Gateway port |
| `SERVER_DATA` | `~/.etseib-assistant` | Tokens, traces, memory and logs |
| `SERVER_MAX_QUEUE` | — | Maximum queued queries |
| `WATCHDOG_JOB_LIMIT` | 15 min | A query running longer than this restarts the gateway |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `netstat` shows Ollama on `0.0.0.0` or `::` | `OLLAMA_HOST` was not picked up: restart the machine and run the installer again |
| The URL does not open after a Windows restart | Nobody logged in; log in, or run `Start-ScheduledTask ETSEIB-assistant-server` |
| The gateway does not answer after install | Run `server\start_server.bat` to see the error in the foreground |
| First start takes ≈ 25 min | Embeddings are being computed once; later starts use `data/.cache/` |
| Every answer takes minutes | CPU inference; set `LLM_SMALL_MODEL` or use a GPU machine |
| "Token" dialog keeps appearing | The token was revoked or mistyped; create a new one |
| A wrong answer keeps coming back instantly | It is in the query memory: `memory forget <id>` |

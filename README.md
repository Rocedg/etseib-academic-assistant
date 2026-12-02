# ETSEIB academic assistant

Prototype of an agentic assistant for ETSEIB academic queries: retrieval-augmented answers with citations, deterministic deadline handling, supervision, and escalation. `data/corpus/` holds the real 20-document corpus (the earlier toy corpus is in `data/corpus_ficticio/`).

## Extended test bench (Entrega 5)

`bench/` measures retrieval recall@k, supervisor reliability with seeded errors, per-stage latency and tokens, and the effect of each deterministic rule. To run it overnight on the Ollama machine: `powershell -ExecutionPolicy Bypass -File bench\noche.ps1`. Instructions are in [bench/README.md](bench/README.md); the E4 and E5 settings are switches in `assistant/config.py`.

## Run in mock mode

The mock backend is the default and uses only the Python standard library:

```bash
python main.py "¿Quién firma el Learning Agreement?" --profile movilidad_saliente --today 2026-10-01
python evaluate.py --today 2026-10-01
```

## Run with Ollama

Install Ollama locally, make the required model available, then run:

```bash
set LLM_BACKEND=ollama
set LLM_MODEL=qwen3:8b
set EMBEDDING_MODEL=qwen3-embedding:0.6b
python demo.py
```

On Ubuntu, replace `set` with `export`. The classroom scripts automate the CPU setup and are documented in [docs/classroom-test.md](docs/classroom-test.md).

## Remote server and web UI (demo)

One always-on laptop runs Ollama and the pipeline; anyone opens its HTTPS URL in a browser and pastes a personal token. Setup, API and rehearsal mode (`python server/server.py --mock`) are in [server/README.md](server/README.md).

## Layout

- `assistant/`: Python modules for diagnosis, retrieval, agents, and supervision
- `data/`: real corpus, toy corpus, FAQ, and the small question bank used by `evaluate.py`
- `bench/`: extended test bench, overnight scripts and grading tools
- `main.py`, `evaluate.py`, `demo.py`: CLI entry points
- `scripts/classroom/`: Ubuntu and Windows Ollama test scripts
- `server/`: remote gateway, web UI and Windows setup script for the server laptop
- `docs/`: architecture, classroom, demo, and remote-access guides

The corpus, FAQ content, profile values such as `movilidad_saliente`, and LLM prompt content remain Spanish because the assistant serves Spanish-speaking students.

## Team workflow

Use one branch per task, open a Pull Request into `main`, and do not push directly to `main`.

# Architecture

ETSEIB Solve is a **fixed agent graph**, not a free-running agent: the order of the steps never changes, deterministic
rules run before and after the model, and every step is written to a trace. The model only interprets the question
and writes the answer; anything with an unambiguous result (deadlines, credits, schedules, office, language, domain,
corpus validation) is plain code.

```mermaid
flowchart TB
    subgraph Gateway["server/"]
        UI[ui.html<br/>web UI] <--> SV[server.py<br/>tokens · queue · traces · /v1 API]
        WD[watchdog.py] -. restarts .-> SV
    end
    subgraph Pipeline["assistant/"]
        PL[pipeline.py<br/>handle_query] --> MEM[memory.py]
        PL --> RU[rules.py]
        PL --> AG[agents.py<br/>diagnose · coordinate · answer · supervise]
        PL --> RE[retrieval.py<br/>BM25 + embeddings, RRF]
        PL --> SC[schedule.py]
        AG --> LLM[llm.py]
        RE --> LLM
        RE --> CO[corpus.py]
        CF[config.py<br/>E4 / E5 switches] -.-> PL
    end
    SV --> PL
    LLM --> OL[(Ollama)]
    CO --> DC[(data/corpus/*.md)]
```

## Modules

| Module | Responsibility |
|---|---|
| `assistant/pipeline.py` | The fixed graph (`handle_query`) and the trace of every query |
| `assistant/rules.py` | Deterministic rules: adversarial patterns, personal-data masking, explicit human requests, language detection |
| `assistant/agents.py` | Diagnosis (LLM, JSON schema), rule-based coordinator, FAQ, deadline tool, answering agent, supervisor, escalation table and ticket text |
| `assistant/retrieval.py` | Hybrid index: own BM25 plus embedding cosine, fused with reciprocal rank fusion; validity, domain and profile filters; embedding cache in `data/.cache/` |
| `assistant/corpus.py` | Reads `data/corpus/*.md`: header metadata and one fragment per `##` section (optionally split into ~150-word chunks) |
| `assistant/schedule.py` | Schedule mode: reads the study plan and the timetables (header `kind`, `degree`, `term`), chooses the term from the date and the subjects from what the student passed or their course, and checks every group combination |
| `assistant/memory.py` | Memory of supervisor-approved answers; invalidated when a source changes, 30-day expiry, never stores personal data |
| `assistant/config.py` | The E4 and E5 settings as switches (`ASSISTANT_CONFIG`, `RULES`, `RAG_K`, `CHUNK_WORDS`, ...) |
| `assistant/llm.py` | Single access layer to the model: Ollama, OpenAI-compatible API or deterministic mock |
| `server/server.py` | HTTP gateway (standard library): hashed tokens, single-worker queue, history, traces, document viewer, consent |
| `server/watchdog.py` | Starts the gateway and restarts it on crash, hang or stuck query; logs outages for the availability metric |
| `bench/` | Extended test bench: retrieval, diagnosis, supervisor, full pipeline and ablations |

## Design decisions

- **Validity first.** Retrieval filters out fragments that are not valid on the query date before ranking, so an expired calendar can never be cited.
- **The supervisor decides, not the agent.** If the sources do not back a claim, the query is escalated; an unverified answer is never shown as verified.
- **Escalation without sending.** The assistant offers a ticket draft and the student sends it; the assistant takes no administrative action.
- **Minimal personal data.** Profile is declared or taken from the account only with consent; no academic record; personal data in queries is masked before the model sees it.
- **Schedules: deduce what is safe, ask the rest.** The model only extracts what the student says; the code picks the term (next enrolment period) and the subjects. If the student says what they passed or their course, the earlier quadrimesters are assumed passed and the answer says so, citing the regulation that requires failed compulsory subjects to be enrolled again. Anything else that is missing (subjects, degree, which ones when there are more than they want) is asked with a fixed question, and the reply is sent with the original question.
- **Rules are switchable.** Every rule can be turned off on its own (`RULES=-plazos`), which is how the test bench measures each one's effect.

## Configuration presets

| Setting | `e4` (as measured on 24/11/2026) | `e5` (final) |
|---|---|---|
| Deterministic rules | none | all |
| Diagnosis prompt | E4 | E5 |
| Fragment size | whole `##` section | ~150 words |
| Fragments to the agent (`RAG_K`) | 5 | 3 |
| Supervisor checks | all retrieved fragments | cited fragments only |
| Answer length | free | ≤ 150 words |

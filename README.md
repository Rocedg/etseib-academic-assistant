<div align="center">

# ETSEIB Solve

**Your academic question, answered from the official regulations.
And when it can't be answered, you're taken to the people who can.**

A local, agentic AI assistant for students of the ETSEIB (Universitat Politècnica de Catalunya):
it answers questions on enrolment, deadlines and mobility from the **current official documents**,
cites **every fact with its source**, and hands the case to the right office with a ticket draft when a human has to decide.

`100 % local AI` · `Every fact with its source` · `CA · ES · EN` · `Works from your phone`

</div>

---

## Table of contents

- [Why](#why)
- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Architecture](#architecture)
- [Results](#results)
- [Quick start](#quick-start)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [Team](#team)

## Why

Academic information at the ETSEIB is spread across the school website, UPC regulations, PDFs, the virtual campus and the
student office (SIAE). It is organised by how the university is structured, while a student's question cuts across all of it
and depends on their profile and on the date. Documents change during the year, and two years' calendars are often published at the same time.

> *"Until when can I drop a Q1 subject?"*
> Today the student has to find the right regulation across two websites, pick the **current** procedures calendar (last year's is still online),
> check whether their subject can be dropped, and, if in doubt, queue at the SIAE (**30+ min** of waiting, according to our interviews).

General-purpose chatbots give plausible answers with no official source and no notion of which version is current.
ETSEIB Solve only answers from the official, **current** documents for the student's profile, and says so when it can't.

## What it does

| | Feature | Detail |
|---|---|---|
| ❝ | **Every fact with its source** | Answers cite numbered fragments `[n]`. *Open document* shows the official text with the section highlighted, its validity period and a link to the official website. |
| ✓ | **Verified before it is shown** | A supervisor checks that every claim is backed by the cited sources. If it isn't, the query is escalated instead of answered. |
| 📅 | **Deadline-aware** | A deterministic tool computes whether each deadline is open, closed or not yet open on the date of the query. Expired documents are never used. |
| ↗ | **Ticket ready for the SIAE** | When a person must decide, the assistant names the competent office and offers an editable ticket draft. **It never sends anything itself.** |
| ▦ | **Schedule builder** | "I've just passed all of Q3, I need 6 subjects, mornings only": the code works out the next quadrimester from the study plan, picks the timetables for the coming term and checks every group combination for clashes and the credit limit. It asks only for what it can't deduce. |
| ⚡ | **Query memory** | A question already answered and approved is served again in under a second. It is invalidated as soon as a source changes. |
| 👤 | **Profile only when it matters** | Bachelor's, master's or mobility. Account data is used only with the student's consent; otherwise the profile is asked only when it changes the answer. |
| 🔒 | **100 % local** | The language model runs on the university's own machine (Ollama). No question leaves it and no academic record is accessed. |

<p align="center">
  <img src="docs/img/ui-answer.png" width="68%" alt="A verified answer with its official source">
  <img src="docs/img/ui-mobile.png" width="22%" alt="The same assistant on a phone">
</p>
<p align="center">
  <img src="docs/img/ui-ticket.png" width="45%" alt="Escalation with an editable ticket draft">
  <img src="docs/img/ui-schedule.png" width="45%" alt="Schedule proposal without clashes, deduced from the study plan">
</p>
<p align="center"><sub>Verified answer with its source · phone · escalation with ticket draft · schedule builder (rehearsal mode).
The <b>Technical view</b> switch shows stages, timings, simulated date and the full trace for demos: <a href="docs/img/ui-technical.png">screenshot</a>.</sub></p>

## How it works

Every query follows the same fixed graph. Deterministic rules run before and after the model, so the model only
interprets and writes, and every decision is recorded in a trace.

```mermaid
flowchart LR
    Q([Student question]) --> M{Query memory}
    M -- "same question,<br/>already verified" --> OUT
    M -- new --> R[Deterministic rules<br/>adversarial · personal data ·<br/>human request · language]
    R -- "blocked / wants a person" --> ESC
    R --> D[Diagnosis<br/><i>LLM</i><br/>domain · type · profile · missing data]
    D --> C{Coordinator<br/><i>rules</i>}
    C -- missing data --> CLA
    C -- schedule request --> S[Schedule solver<br/>all group combinations]
    C -- human support --> ESC
    C -- question --> RET[Hybrid retrieval<br/>BM25 + embeddings, RRF<br/>only current docs, for the profile]
    RET --> DL[Deadline tool<br/>open / closed / not yet open]
    DL --> A[Agent<br/><i>LLM</i><br/>answers only from fragments, cites n]
    S --> SUP
    A --> SUP{Supervisor<br/><i>rules + LLM</i><br/>is every claim backed?}
    SUP -- approved --> OUT
    SUP -- not backed --> ESC
    OUT([✓ Answer<br/>with sources])
    CLA([? Clarify<br/>ask the student])
    ESC([↗ Escalate<br/>office + ticket draft])

    classDef llm fill:#e0f2f1,stroke:#00897b,color:#004d40;
    classDef out fill:#0b1f3a,stroke:#0b1f3a,color:#fff;
    class D,A llm;
    class OUT,CLA,ESC out;
```

| Step | Module | LLM? | What it does |
|---|---|---|---|
| Memory | `assistant/memory.py` | No | Reuses an answer the supervisor approved for an equivalent question, same profile, same sources. |
| Rules | `assistant/rules.py` | No | Blocks known adversarial patterns, masks e-mail/DNI/phone, detects explicit requests for a person and the language. |
| Diagnosis | `agents.diagnose` | Yes | Classifies domain (enrolment, Learning Agreement, documents, schedule), type, profile and missing data, as schema-validated JSON. |
| Coordinator | `agents.coordinate` | No | Answers, asks for clarification or escalates. |
| Retrieval | `assistant/retrieval.py` | Embeddings only | Filters fragments that are **valid on the query date** and match the profile, ranks with BM25 + embeddings fused by RRF. |
| Deadline tool | `agents.annotate_deadlines` | No | Tags every date range as open (closes in N days), closed or not yet open. |
| Agent | `agents.answer` | Yes | Writes the answer **only** from the numbered fragments, with citations, next steps and warnings. |
| Supervisor | `agents.supervise` | Rules + LLM | Weak retrieval, invalid citations or unsupported claims send the query to a person. |
| Output | `assistant/pipeline.py` | No | `answer` (with sources and version), `clarify` or `escalate` (office + ticket draft). |

### What the student sees: three outcomes

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Thinking: question
    Thinking --> Answer: sources back every claim
    Thinking --> Clarify: the answer depends on missing data
    Thinking --> Escalate: needs a human decision
    Clarify --> Thinking: student replies
    Escalate --> Draft: "Yes, prepare the ticket"
    Draft --> [*]: student copies and sends it to the SIAE
    Answer --> [*]
```

## Architecture

The student only needs a browser. Each active machine receives queries through an encrypted tunnel, queues them,
runs the whole pipeline locally and keeps the trace. **Ollama is never exposed**: only the gateway talks to it.

```mermaid
flowchart LR
    subgraph Client["Any device"]
        B[Browser<br/>mobile or desktop]
    end
    subgraph Net["Internet"]
        T[Tailscale Funnel<br/>HTTPS]
    end
    subgraph Host["Active machine (local network)"]
        W[watchdog.py<br/>restarts on crash or hang]
        G[server.py · 127.0.0.1:8080<br/>tokens · queue · web UI · traces]
        P[assistant/ pipeline]
        O[Ollama · 127.0.0.1:11434<br/>qwen3:8b + qwen3-embedding:0.6b]
        K[(data/corpus<br/>20 official docs<br/>+ study plan, timetables)]
        TR[(traces · memory<br/>30 days)]
        W -. supervises .-> G
        G --> P --> O
        P --> K
        G --> TR
    end
    B -- "Bearer token" --> T --> G
```

For production the proposal is two active machines and one standby; the UI sends each query to the machine with the
shortest queue and falls back to the standby if one stops answering, so there is no central dispatcher to fail.
Any computer with Ollama can be set up as a **standby** in minutes with the same script ([docs/setup.md](docs/setup.md#standby-machine)).

### The corpus

`data/corpus/` holds **20 real ETSEIB/UPC documents** (enrolment, mobility, academic calendars, final projects,
credit recognition) converted to Markdown with a metadata header, plus the **GETI study plan** (real, from the UPC
website) and the **GETI timetables** for autumn and spring 2026-27. Every `##` section becomes a fragment with a version hash.

```markdown
---
title: Calendario de trámites académicos y administrativos de grado 2026-27
url: https://etseib.upc.edu/ca/curs-actual/calendaris-1/calendari-tramits-graus-2026-2027.pdf
domain: enrollment
language: es
valid_from: 2026-06-10
valid_until: 2027-07-31
profiles: grado
---
## Abandono de los estudios (grado, curso 2026-27)
...
```

The timetables are **examples**: groups and hours are fictitious, because loading the official timetables is offered
as an extension of the project (they are published as images). Replacing them only means rewriting two Markdown files
in the same format ([docs/setup.md](docs/setup.md#timetables-and-study-plan)).
Two traps are kept on purpose: last year's procedures calendar (expired) and an incoming-mobility factsheet (wrong profile).
`python validar_corpus.py data/corpus` checks the format before the server starts.

### Schedule mode

The model only reads the request (subjects named, subjects passed, course, how many, preferences). Everything else is
deterministic, so the same question always gets the same proposal and every step is cited.

```mermaid
flowchart TD
    Q([Schedule request]) --> X["Extract data<br/><i>LLM</i>, validated:<br/>only subjects actually named count"]
    X --> T["Term = next enrolment period<br/>Sep–Jan → spring · Feb–Aug → autumn"]
    T --> W{What does the student give?}
    W -- subjects --> S1[Those subjects<br/>other term if they are only taught there]
    W -- "subjects passed" --> S2["Next quadrimester after the last one passed<br/><b>assumes earlier ones are passed</b> and says so"]
    W -- course --> S3[Quadrimester of that course in the term]
    W -- nothing --> C1([? Ask: subjects or course, and degree])
    S2 --> N{Wants fewer subjects<br/>than the quadrimester has?}
    S3 --> N
    N -- yes --> C2([? Ask which ones])
    N -- no --> SOL
    S1 --> SOL[Solver: every group combination<br/>rank by free day, morning/afternoon, gaps]
    SOL --> V{Supervisor rule:<br/>re-check clashes in the source}
    V -- ok --> A(["✓ 3 options + credits vs the 36 ECTS limit<br/>cites timetable, study plan, regulations"])
    V -- fails --> E([↗ Escalate to the SIAE])
    classDef llm fill:#e0f2f1,stroke:#00897b,color:#004d40;
    classDef out fill:#0b1f3a,stroke:#0b1f3a,color:#fff;
    class X llm;
    class C1,C2,A,E out;
```

When the student answers a clarification, the web sends the answer together with the original question, so the
assistant needs no conversation memory.

## Results

Measured on the proof of concept with the real ETSEIB regulations (final report, Entrega 5):

| 84 % | 20 | 5.8 s | < 1 s | 99.96 % |
|:---:|:---:|:---:|:---:|:---:|
| correct answers | official documents | per query (GPU) | if already asked | expected availability |

- **Latency**: 1.4 s diagnosis + 3.7 s drafting + 1.2 s verification on a T4 GPU. On a laptop CPU the same query takes 1.5–3 min, which is why production specifies a GPU.
- **Availability**: with a standby machine and the watchdog's automatic restart (`python server/watchdog.py --report` measures uptime, MTTR and MTBF).
- **Extended test bench** (`bench/`): recall@k and MRR of retrieval, supervisor sensitivity and specificity with seeded errors, per-stage latency and tokens, and the effect of each deterministic rule. See [bench/README.md](bench/README.md).

## Quick start

### 1. Try it in 30 seconds (no model, any OS)

```bash
git clone https://github.com/Rocedg/etseib-academic-assistant.git
cd etseib-academic-assistant
python server/server.py --mock          # open http://127.0.0.1:8080/
```

Rehearsal mode: fake answers, no token, nothing written to disk. Python 3.10+ standard library only.

### 2. Run it for real (Windows server laptop)

```powershell
# Requirements: Git, Python 3.12, Ollama, Tailscale
powershell -ExecutionPolicy Bypass -File server\install_server.ps1
```

The script keeps Ollama on `127.0.0.1`, pulls the models, creates your token, registers the gateway and the watchdog as a
scheduled task and publishes the HTTPS URL. It is safe to run again. Full guide, Linux/macOS and standby set-up:
**[docs/setup.md](docs/setup.md)**.

### 3. From the command line

```bash
python main.py "¿Quién firma el Learning Agreement?" --profile movilidad_saliente --today 2026-10-01
python evaluate.py --today 2026-10-01      # small question bank (mock backend by default)
```

## Repository layout

```
assistant/          the pipeline
  pipeline.py         fixed graph: memory → rules → diagnosis → retrieval → agent → supervisor
  agents.py           diagnosis, coordinator, deadline tool, agent, supervisor, escalation table
  rules.py            deterministic rules (adversarial, personal data, human request, language)
  retrieval.py        hybrid BM25 + embeddings index with validity and profile filters
  schedule.py         study plan, term and subject pre-filter, schedule solver
  memory.py           memory of verified answers
  config.py           E4/E5 settings as switches (ASSISTANT_CONFIG, RULES, RAG_K, ...)
  llm.py              single access layer to the model (Ollama, OpenAI-compatible or mock)
server/             gateway, web UI, watchdog and Windows installer
data/corpus/        the 20 official documents
bench/              extended test bench and grading tools
docs/               setup, architecture, demo and classroom-test guides
validar_corpus.py   corpus format checker
```

## Documentation

| Guide | For |
|---|---|
| [docs/setup.md](docs/setup.md) | Installing a server or a standby machine, updating, tokens, troubleshooting |
| [docs/architecture.md](docs/architecture.md) | Modules, configuration switches and design decisions |
| [server/README.md](server/README.md) | Gateway API, profile and consent, ticket offer, query memory, watchdog |
| [bench/README.md](bench/README.md) | Running the extended test bench overnight and grading it |
| [docs/demo-guide.md](docs/demo-guide.md) | Running a live demo |

## Scope and limits

ETSEIB Solve **informs; it does not decide**. It does not access academic records, does not carry out procedures on the
student's behalf, does not give binding legal interpretations and never sends a ticket by itself. It complements the SIAE
and the Mobility Office; it does not replace them. Answers are guidance generated by AI and always link to the official source.

## Team

Project for the **Gestión de Proyectos** course, ETSEIB – Universitat Politècnica de Catalunya, autumn 2026.

Adrián Gamero Figueredo · Edgar Roca Planas · Pau Roqué Lobera · Aran Selga Pérez · Mario Vaquero Toribio · Marc Ventura Martínez

Lecturer: José Luis Eguia Gómez

<div align="center">

# Incident RCA Agents

**Multi-agent root-cause analysis that proves its answer before it gives one**

[![CI](https://github.com/junaedcse/incident-rca-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/junaedcse/incident-rca-agents/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-state%20machine-1C3C3C?logo=langchain&logoColor=white)
![LangSmith](https://img.shields.io/badge/LangSmith-tracing-F97316)
![MCP](https://img.shields.io/badge/MCP-read--only%20tools-7C3AED)
![Coverage](https://img.shields.io/badge/coverage-96%25-22C55E)
![mypy](https://img.shields.io/badge/mypy-strict-2A6DB2)
![License](https://img.shields.io/badge/license-MIT-64748B)

</div>

---

> [!IMPORTANT]
> **What this achieves.** Across 60 simulated production incidents in 6 fault classes, the verified agent pipeline names the **correct root cause in 98% of cases**, against 35% for the same agents without verification and 12–20% for common on-call heuristics. It **escalates the 8% it cannot prove** instead of guessing, so every auto-resolved RCA is correct (**precision 1.00**). All investigation runs through read-only tools: **10/10 write attempts were blocked** by the red-team suite and the data stayed intact.

## Headline results

| Strategy | Service localised | Root cause (service + type) | Escalated to human | Precision when auto-resolved | Tool calls / incident |
|---|:---:|:---:|:---:|:---:|:---:|
| Blame the noisiest service | 0.57 | 0.12 | — | 0.12 | 1.0 |
| Blame the latest change | 0.22 | 0.20 | — | 0.20 | 1.1 |
| Agents, **no** verification | **1.00** | 0.35 | — | 0.35 | 2.0 |
| **Agents + verification playbooks (default)** | **1.00** | **0.98** | 0.08 | **1.00** | 9.7 |

<p align="center"><img src="results/accuracy.png" width="88%" alt="Accuracy"/></p>

<details>
<summary><b>Accuracy by fault class</b></summary>

| Fault class | Noisiest service | Latest change | No verification | **Verified** |
|---|:---:|:---:|:---:|:---:|
| Bad deploy | 0.70 | 0.50 | 1.00 | **1.00** |
| Config change | 0.00 | 0.70 | 0.00 | **1.00** |
| DB saturation | 0.00 | 0.00 | 1.00 | **1.00** |
| Dependency outage | 0.00 | 0.00 | 0.10 | **0.90** |
| Certificate expiry | 0.00 | 0.00 | 0.00 | **1.00** |
| Memory leak | 0.00 | 0.00 | 0.00 | **1.00** |

<img src="results/by_cause.png" width="88%" alt="By cause"/>
</details>

**Takeaway:** topology-aware triage alone already finds the right *service* (1.00), but on its own that is only half an RCA. Verification is what turns it into the right *cause* (0.35 → 0.98), at the cost of about 8 extra read-only queries per incident.

## The problem this solves

LLM-assisted RCA tends to produce a fluent story that nobody checked. On-call heuristics fail in predictable ways too:

| Real-world trap (simulated here) | What goes wrong | How the agents handle it |
|---|---|---|
| **Retry storms**: callers show bigger error spikes than the culprit | "Noisiest service" blames the caller | Triage picks services with *no anomalous dependencies* (deepest in the blast radius) |
| **Coincident deploys** on a healthy neighbour | "Latest change" blames the wrong team | A deploy only counts if the *same* service also shows new exception logs |
| **Silent datastores**: a saturated DB emits few errors | Error-based triage never looks at it | Widening loop plus CPU and pool-exhaustion checks |
| **Background noise**: old timeouts and benign cert-rotation logs | Pattern matching "confirms" anything | **Log novelty**: only messages first seen around onset are evidence |
| **Log-pipeline gaps** (15% of incidents) | Nothing to verify | Best unverified hypothesis is reported **with an escalation flag** |
| Agent with database credentials | Accidental or prompted writes | SQL guard + `PRAGMA query_only` + audit log; red-team suite in CI |

## Architecture

```mermaid
flowchart LR
    S([Alert:<br/>incident id]):::input --> T[🔎 Triage agent<br/>anomalous services ·<br/>topology origins]:::agent
    T --> H[💡 Hypothesis agent<br/>cause priors per<br/>service type]:::agent
    H --> V[🧪 Verifier agent<br/>runs playbook checks<br/>via read-only tools]:::verify
    V -->|verified| R[📝 Reporter<br/>evidence · blast radius ·<br/>optional LLM narrative]:::agent
    V -->|nothing verified| W[↔ Widen<br/>remaining anomalous<br/>services]:::loop
    W --> H
    R --> O([RCA report<br/>or escalation]):::output

    subgraph Tools["Read-only toolkit (also served over MCP)"]
        direction TB
        M[(metrics)]:::store
        L[(logs)]:::store
        C[(changes / deploys)]:::store
    end
    V -.SELECT only.-> Tools
    T -.SELECT only.-> Tools

    classDef input fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A
    classDef agent fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95
    classDef verify fill:#FCE7F3,stroke:#DB2777,color:#831843
    classDef loop fill:#FEF3C7,stroke:#D97706,color:#78350F
    classDef store fill:#E0F2FE,stroke:#0284C7,color:#0C4A6E
    classDef output fill:#DCFCE7,stroke:#16A34A,color:#14532D
```

### Verification playbooks

| Hypothesis | Checks that must **all** pass |
|---|---|
| `bad_deploy` | Deploy on the service within 15 min before onset · **new** exception/panic logs |
| `config_change` | Config change on the service · **new** config/flag errors |
| `db_saturation` | CPU shift > 30 pts · connection-pool exhaustion warnings |
| `dependency_outage` | **New** timeout / unavailable / connection-refused errors |
| `cert_expiry` | **New** `x509` / "certificate expired" errors |
| `memory_leak` | Memory slope > 0.5 %/min · OOM-kill logs |

## Example output

```markdown
### INC-1000: bad_deploy on `payments`

**Confidence:** 0.83
**Blast radius:** api-gateway, checkout, edge-proxy

**Evidence**
- ✔ deploy 2.25.5 on payments at t=33
- ✔ ERROR logs on payments: 'NullPointerException in OrderMapper.map (v2.25.5)'
```

More in [`results/sample_reports.md`](results/sample_reports.md). The single miss is listed, with its escalation flag, in [`results/misses.jsonl`](results/misses.jsonl).

## Quickstart

```bash
git clone https://github.com/junaedcse/incident-rca-agents.git
cd incident-rca-agents
python -m venv .venv && source .venv/bin/activate
make install
make all          # lint → mypy --strict → tests → 60-incident benchmark
```

**Investigate in Python**

```python
import sqlite3
from rcagents.simulator import simulate
from rcagents.tools import ReadOnlyWarehouse, Toolkit
from rcagents.graph import investigate

conn = sqlite3.connect(":memory:")
truths = simulate(conn, n=10)
state = investigate(Toolkit(ReadOnlyWarehouse(conn), truths[0].incident_id))
print(state["root_cause"], state["root_service"], state["verified"], state["escalate"])
print(state["report"])
```

**Let an LLM write the narrative (it never picks the root cause)**

```python
from langchain_openai import ChatOpenAI
from rcagents.graph import build_rca_graph

graph = build_rca_graph(toolkit, narrator=ChatOpenAI(model="gpt-4o-mini", temperature=0))
graph.invoke({"incident": "INC-1000"})["report"]
```

**Serve the toolkit over MCP**

```bash
rca-mcp                       # simulated warehouse over stdio
rca-mcp --db telemetry.db     # your own SQLite export, opened read-only
```

| MCP tool | Purpose |
|---|---|
| `error_services(incident)` | Services whose error rate rose after onset |
| `recent_changes(incident, service?)` | Deploys and config changes before onset |
| `error_logs(incident, service)` | Distinct novel ERROR messages |
| `run_sql(query)` | Ad-hoc `SELECT`; writes are rejected with an error payload |
| `investigate_incident(incident)` | Full multi-agent RCA |

All tools carry `read_only_hint=true, idempotent_hint=true`.

## Evaluation methodology

* **Simulator** ([`simulator.py`](src/rcagents/simulator.py)): 15-service topology (gateway → domain services → datastores and an external provider). Each incident has 60 minutes of per-minute metrics (error rate, p95 latency, memory, CPU), logs and change events. One root cause is injected and symptoms propagate to every upstream caller.
* **Adversarial conditions:** 30% retry storms, 60% coincident deploys on healthy services, 15% log-pipeline gaps, a latency red herring in every incident, and background ERROR/WARN noise throughout.
* **Ground truth** is returned to the harness only; it is never written to the warehouse the agents query (asserted by a test).
* **Baselines** use the same toolkit and data.

## Design decisions

| Decision | Why |
|---|---|
| Agents share **state**, not chat transcripts | Each node is a pure function of state: unit-testable, replayable, cheap |
| The LLM is a **narrator**, not the decision-maker | The decision needs evidence; the language model adds readability, not risk |
| **Escalate** when nothing verifies | A wrong auto-RCA costs more than a page; precision when auto-resolved is the metric that matters |
| Typed tools before free-form SQL | Smaller attack surface, auditable intent; `run_sql` exists but is guarded |
| Defence in depth for read-only access | Statement guard **and** `PRAGMA query_only` **and** a read-only URI for file databases |

## Project layout

```text
src/rcagents/
├── topology.py      # service graph, blast radius
├── simulator.py     # seeded incident + telemetry generator
├── tools.py         # read-only warehouse, audit log, typed queries, log novelty
├── hypotheses.py    # cause priors + verification playbooks
├── graph.py         # LangGraph: triage → hypothesize → verify ⇄ widen → report
└── mcp_server.py    # MCP server exposing the same read-only tools
harness/run.py       # baselines, metrics, red team, charts
results/             # metrics.json, charts, sample reports, misses
```

## Quality gates

```text
ruff ✔   mypy --strict ✔   pytest ✔ 18 passed (96% coverage)   red-team ✔ 10/10 blocked
```

## Limitations & next steps

- [ ] Multi-root incidents (two concurrent faults) and cascading-failure ordering
- [ ] Learn cause priors from historical incident records instead of fixed values
- [ ] Connectors for real backends (Prometheus, Loki, GitLab, BigQuery) behind the same toolkit interface
- [ ] LLM hypothesizer node that proposes causes outside the six known classes, still gated by verification

## License

MIT © Md Junaedur Rahman

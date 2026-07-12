# ArcVault — AI Intake & Triage Pipeline

Take-home submission for the Valsoft AI Engineer assessment. An end-to-end agentic workflow
that ingests unstructured customer messages and **classifies → enriches → routes → outputs
structured JSON → flags escalations**, built on free/open-source tooling (**n8n + an
OpenAI-compatible LLM**).

## What's here

| Path | Deliverable |
|---|---|
| `workflow/arcvault_triage.n8n.json` | The importable n8n workflow (§4.1) |
| `output/arcvault_output.json` | Structured records for all 5 samples (§4.2) |
| `prompts/PROMPTS.md` | The LLM prompt + rationale and tradeoffs (§4.3) |
| `docs/ARCHITECTURE.md` | System design, routing, escalation, prod/Phase-2 (§4.4) |
| `reference/run_pipeline.py` | Runnable reference implementation mirroring the workflow |

## The workflow at a glance

```
Trigger (Webhook OR Manual/samples)
  → Build Prompt  → LLM: Classify & Enrich (1 LLM call, JSON mode)
  → Parse, Route & Escalate (deterministic code)
  → { POST to Webhook.site  +  write arcvault_output.json }
```

- **Classification** (category / priority / confidence) and **enrichment** (core issue,
  identifiers, urgency, summary) come from one structured LLM call.
- **Routing** and **escalation** are deterministic code — auditable and testable, not left
  to the LLM. See `docs/ARCHITECTURE.md` for the full rationale.

## Run it

### Option A — n8n (the primary deliverable)
1. Start n8n (`npx n8n` or Docker) and **import** `workflow/arcvault_triage.n8n.json`.
2. Create a **Header Auth** credential named `OpenRouter API (Header Auth)`:
   `Name = Authorization`, `Value = Bearer <your_api_key>` (free key from openrouter.ai).
   Attach it to the **LLM: Classify & Enrich** node.
3. (Optional) Put your unique URL in the **POST to Webhook.site** node.
4. Click **Execute Workflow** on the Manual Trigger to process all 5 samples, or POST a message
   to the webhook: `{ "source": "Email", "message": "..." }`.

### Option B — reference script (quick verification from a terminal)
```bash
cp .env.example .env          # then paste your key into .env (LLM_API_KEY=...)
python3 reference/run_pipeline.py            # regenerates output/arcvault_output.json + report.html
python3 reference/run_pipeline.py --dry-run  # no API key needed; lists the samples
```
The pipeline is **provider-agnostic** — it targets any OpenAI-compatible endpoint via
`LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` (OpenRouter, Groq, Gemini, Ollama, …). The
records below were generated with **OpenRouter** (`openai/gpt-oss-20b:free`). A human-readable
view of the results is written to `output/report.html` — open it in a browser.

## Results summary

| # | Source | Category | Priority | Conf | Final queue | Escalated |
|---|---|---|---|---|---|---|
| 1 | Email | Bug Report | High | 0.95 | Engineering | — |
| 2 | Web Form | Feature Request | Low | 0.95 | Product | — |
| 3 | Support Portal | Billing Issue | Medium | 0.95 | Billing | — |
| 4 | Email | Technical Question | Medium | 0.95 | IT/Security | — |
| 5 | Web Form | Incident/Outage | High | 0.99 | Human Review (Escalation) | incident + keywords |

Model: `openai/gpt-oss-20b:free` (OpenRouter) · `temperature: 0` · JSON mode.

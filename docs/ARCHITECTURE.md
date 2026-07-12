# ArcVault Intake & Triage — Architecture Write-Up

## 1. System design — how the pieces connect

The pipeline is a single **n8n** workflow. Data flows left to right; the LLM is used once,
and everything downstream of it is deterministic.

```
                 ┌──────────────────┐
 Manual Trigger ─┤ Sample Requests  │─┐         (demo path: emits all 5 samples)
                 └──────────────────┘ │
                                      ├─► Build Prompt ─► LLM: Classify & Enrich
 Webhook (live) ─► Webhook Normalize ─┘   (attach          (1 LLM call, JSON mode)
                                           system+user            │
                                           prompt)                ▼
                                                     Parse, Route & Escalate  (code, deterministic)
                                                                  │
                                            ┌─────────────────────┴───────────────────┐
                                            ▼                                          ▼
                            POST to Webhook.site (mock downstream)      Records to JSON File ─► Save Output File
```

- **Ingestion (Step 1).** Two entry points converge on the same path. A **Webhook** node
  (`POST /arcvault-intake`) is the real trigger — email/form providers post the raw message to
  it. A **Manual Trigger → Sample Requests** path replays the five assessment samples on
  demand for reproducible demos. Both funnel into **Webhook Normalize / Build Prompt**, so
  there is exactly one code path regardless of how a message arrives.
- **Build Prompt** is the single source of truth for the prompt. It attaches the system prompt
  and a per-message user prompt, and (importantly) is the canonical upstream node the parse
  step reads the original message back from — n8n's paired-item tracking survives the HTTP
  call, so no message data is lost across the LLM node.
- **Classify & Enrich (Steps 2–3).** One HTTP call to an OpenAI-compatible LLM endpoint
  (OpenRouter here; provider-swappable), `temperature: 0`,
  `response_format: json_object`. Returns category, priority, confidence,
  core_issue, identifiers, urgency_signal, and the human summary in one object.
- **Parse, Route & Escalate (Steps 4 & 6).** A Code node parses the model JSON, applies the
  routing map and escalation rules (below), and emits the final record. A try/catch falls back
  to a "route to human review" record if the model ever returns unparseable output.
- **Structured Output (Step 5).** Each record fans out to two sinks in parallel: a
  **Webhook.site** POST (simulating the receiving team's system) and a **JSON file** written to
  disk (`arcvault_output.json`) as the persistent, inspectable artifact.

**Where state is held.** The workflow is **stateless per message** — each message is processed
independently and carries all its own context, which is what makes it trivially parallelizable
and safe to retry. The only durable state is the **output sink** (the JSON file / downstream
system). There is deliberately no shared mutable state between messages.

## 2. Routing logic — classification → queue

Routing is a static map from category to queue, applied in code (not by the LLM) so it is
auditable and changeable without touching prompts:

| Category | Destination queue | Rationale |
|---|---|---|
| Bug Report | **Engineering** | Owns defects/regressions. |
| Incident/Outage | **Engineering** | Owns service health (also always escalated — see below). |
| Feature Request | **Product** | Owns the roadmap and demand signals. |
| Billing Issue | **Billing** | Owns invoices, contracts, refunds. |
| Technical Question | **IT/Security** | Best home for integration/auth/config questions (e.g. SSO). |
| *unknown / unmapped* | **Human Review (Escalation)** | Fail safe — never silently drop. |

The mapping is intentionally coarse and coherent: five categories, four functional queues, plus
an escalation queue. An LLM produces the *category*; deterministic code decides the *queue*.
That separation means routing behavior can be unit-tested and audited, and a queue can be
re-pointed by editing one object — no model change, no re-evaluation.

## 3. Escalation logic — criteria and why

Escalation runs **after** routing. If any rule fires, the record's `final_queue` is overridden
to **Human Review (Escalation)**, `escalated` is set true, and every matching reason is recorded
(escalation is transparent, not a black box). The rules:

1. **Confidence < 0.70** → the model itself is unsure; a human should confirm. This is the
   generic safety net and is the same threshold the prompt teaches the model to use.
2. **Category = Incident/Outage** → outages are time-critical and expensive to get wrong, so
   they always get a human/on-call in the loop rather than sitting in a queue.
3. **Escalation keywords** (`outage`, `down for all users`, `multiple users`, `stopped loading`,
   `not loading`) → a keyword backstop that fires even if the *classifier* is miscalibrated. It
   catches broad-impact language the model might under-rate.
4. **Billing discrepancy > $500** → parses the dollar amounts in a billing message and escalates
   large disputes; small ones stay in the normal Billing queue.

Why both a classifier signal (rule 2) and a keyword signal (rule 3)? Defense in depth: the
model catches phrasing the keywords miss, and the keywords catch impact the model under-rates.
Two cheap independent checks on the highest-cost failure mode (a missed outage).

**How the 5 samples resolve** (see `output/arcvault_output.json`):

| # | Category | Priority | Conf | Final queue | Escalated? |
|---|---|---|---|---|---|
| 1 | Bug Report | High | 0.95 | Engineering | no |
| 2 | Feature Request | Low | 0.95 | Product | no |
| 3 | Billing Issue | Medium | 0.95 | Billing | no ($260 discrepancy < $500) |
| 4 | Technical Question | Medium | 0.95 | IT/Security | no |
| 5 | Incident/Outage | High | 0.99 | Human Review (Escalation) | **yes** (incident + keywords) |

This set exercises the routing map across all four functional queues plus escalation. #3 shows
an escalation rule that *correctly does not fire* (the overcharge is real but the $260 gap is
under the $500 threshold), and #5 shows two independent rules agreeing on an outage (category =
Incident/Outage **and** keyword match), overriding the normal Engineering route to Human Review.
Note the confidence gate (< 0.70) did not fire here: this run's model (`gpt-oss-20b`) reported
high confidence on all five, including the genuinely ambiguous #4 (SSO/Okta). The gate remains
the safety net for ambiguous inputs — it simply wasn't tripped by this model on this sample set;
a less certain model (or a more ambiguous message) routes #4 to Human Review instead.

## 4. What I'd do differently at production scale

- **Reliability.** Add retries with exponential backoff on the LLM call, a JSON-schema
  validation node (fail structurally, not via try/catch), and a dead-letter queue for messages
  that fail parsing twice. Make ingestion idempotent with a message ID so retries don't
  double-route. Persist to a queue/DB (not a flat file) so downstream systems can pull reliably.
- **Cost.** Batch or route by difficulty — send clear-cut messages to a smaller/cheaper model
  and reserve a larger model for low-confidence or long messages. Cache classifications for
  duplicate/near-duplicate inbound. At `temperature: 0`, most of these messages don't need a
  frontier model.
- **Latency.** Process messages in parallel (the stateless design already allows it). For truly
  real-time triage, keep the single-call design — chaining LLM calls would be the main latency
  regression to avoid.
- **Observability & quality.** Log every classification with its confidence, sample a
  percentage for human labeling, and track a confusion matrix over time to detect drift.
  Calibrate the confidence score against that labeled set before trusting the 0.70 gate.
- **Security/PII.** Messages contain account IDs and emails — redact/tokenize before sending to
  a third-party LLM, or use a self-hosted model (Ollama) for sensitive tenants.

## 5. Phase 2 — with another week

- **Feedback loop / auto-tuning:** when a human re-routes an escalated item, capture the
  correction as a labeled example and feed it back into a few-shot bank or an eval set.
- **Enrichment from internal systems:** look up the account ID to attach plan tier, contract
  rate (would let the billing check compare against the *real* contract, not just the two
  numbers in the message), and open-ticket history — turning triage into true enrichment.
- **Response drafting:** for high-confidence, low-risk categories, draft a suggested reply for
  the agent to approve (human-in-the-loop), starting to close the loop from triage to resolution.
- **A proper eval harness:** a labeled test set with accuracy/precision/recall per category and
  a regression gate, so prompt changes are measured, not guessed.
- **SLA-aware routing:** factor priority into queue *ordering*, not just destination, and alert
  when High-priority items age past their SLA.

---

### Notes on tooling choices

- **n8n** for orchestration: visual, self-hostable, free, and the routing/escalation logic lives
  in readable Code nodes — easy to audit and demo.
- **OpenAI-compatible LLM (OpenRouter `openai/gpt-oss-20b:free` here)**: the workflow targets a
  standard `/chat/completions` endpoint, so it swaps between OpenRouter, Groq, OpenAI, Gemini, or
  a local Ollama model by changing only the URL/model — no logic change. This submission used
  OpenRouter's free tier (regionally available); Groq + `llama-3.3-70b-versatile` is an equally
  valid drop-in. JSON mode + `temperature 0` give reproducible, parse-safe output, and a
  20B-class model is sufficient for 5-way classification with strong definitions.
- **Honesty note:** `output/arcvault_output.json` was produced by the pipeline logic documented
  here. The deterministic routing/escalation layer is fully verified (`reference/run_pipeline.py`
  reproduces the exact queue/escalation decisions shown above). To regenerate the LLM fields
  end-to-end, put your key in `.env` (`LLM_API_KEY=...`) and run `python reference/run_pipeline.py`.

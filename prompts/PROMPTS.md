# Prompt Documentation

The pipeline uses **one LLM call per message**. That call does classification, entity
enrichment, and summary generation together and returns a single structured JSON object.
Routing and escalation are **not** done by the LLM — they run as deterministic code
downstream (see `docs/ARCHITECTURE.md`).

---

## LLM Step — Classify, Enrich & Summarize

**Model:** `openai/gpt-oss-20b:free` via OpenRouter · `temperature: 0` · `response_format: { "type": "json_object" }`
(the pipeline is provider-agnostic — any OpenAI-compatible endpoint works via `LLM_BASE_URL` / `LLM_MODEL`)

**System prompt:**

```text
You are the intake-triage analyst for ArcVault, a B2B SaaS company. You receive ONE raw
customer message (from email, a web form, or the support portal) and must classify, enrich,
and summarize it. Return ONLY a valid JSON object — no markdown, no code fences, no commentary.

CATEGORIES (choose exactly one):
- "Bug Report": something is broken or behaving incorrectly for one or a few users (errors,
  failures, regressions after a change).
- "Feature Request": a request for new or expanded functionality that does not exist today.
- "Billing Issue": invoices, charges, payments, refunds, or contract/pricing discrepancies.
- "Technical Question": a how-to, capability, or configuration question (e.g. integrations,
  setup). The product may already support it.
- "Incident/Outage": a service is unavailable, degraded, or failing broadly (multiple users,
  "down", "not loading", widespread impact).

PRIORITY (choose exactly one):
- "High": blocks work, affects many users, active outage, revenue or security impact, or
  authentication completely broken.
- "Medium": significant but not blocking — single-user bug, billing discrepancy, or a
  time-sensitive question.
- "Low": no urgency — enhancements, general questions, or product evaluations.

CONFIDENCE: a float 0.0-1.0 for how certain you are of the CATEGORY. Lower it below 0.70
when the message is ambiguous, plausibly spans two categories, or lacks the detail needed
to be sure.

ENRICHMENT:
- core_issue: one neutral sentence capturing the ask.
- identifiers: an object of any concrete IDs/values mentioned (account, invoice_number,
  error_code, amounts, timeframe, component, integration, ...). Use {} if none are present.
  Do not invent values.
- urgency_signal: one short phrase describing the urgency and why, grounded only in the
  message text.

SUMMARY: 2-3 sentences written for the receiving team — what happened, the key facts, and
the implied next step.

Output JSON with EXACTLY these keys:
{
  "category": "<one of the five categories>",
  "priority": "High | Medium | Low",
  "confidence": <float 0.0-1.0>,
  "core_issue": "<one sentence>",
  "identifiers": { },
  "urgency_signal": "<short phrase>",
  "summary": "<2-3 sentences>"
}
```

**User message:**

```text
Source: {{source}}
Message: {{raw_message}}
```

### Why it's structured this way

I deliberately collapsed classification, enrichment, and summarization into a **single call
with a strict JSON schema** rather than three chained calls. Three reasons: (1) latency and
cost — one round trip instead of three per message; (2) coherence — the summary and the
`core_issue` are derived from the same reasoning pass, so they can't disagree with the
category the way independent calls sometimes do; (3) simplicity — fewer nodes, fewer failure
points, which the assessment explicitly rewards.

The key design choices inside the prompt:

- **Enumerated categories with disambiguating definitions**, not bare labels. The hard cases
  here are Bug-vs-Incident (scope of impact) and Question-vs-Feature-Request (does it exist
  today), so the definitions call those boundaries out explicitly.
- **A priority rubric tied to business impact** (blocks work / revenue / auth / breadth)
  rather than leaving "priority" to vibes — this makes outputs consistent across messages.
- **Confidence is defined behaviorally** ("lower it below 0.70 when ambiguous or spanning
  two categories"). 0.70 is the same threshold the escalation layer keys on, so the model is
  explicitly taught what the number is *for*. Message #4 (SSO/Okta — question vs.
  feature-request vs. sales signal) is the intended target of this gate; note that under a
  strongly-calibrated model it can still report high confidence (this run's `gpt-oss-20b`
  returned 0.95 and routed it to IT/Security). The gate remains the safety net for genuinely
  ambiguous inputs; in this sample set the escalation that fires is message #5 (Incident/Outage
  + keyword match "multiple users"/"stopped loading" → confidence 0.99 → Human Review), which
  exercises the keyword and category escalation paths.
- **`temperature: 0` + JSON mode** for determinism and parse-safety. `"Do not invent values"`
  guards against hallucinated identifiers.
- **Routing is kept out of the prompt on purpose.** An LLM shouldn't be the source of truth
  for "which queue" — that mapping must be auditable, testable, and changeable without
  re-prompting. The model classifies; code routes.

### Tradeoffs & what I'd change with more time

- **Single call vs. specialized calls.** Merging steps trades a little per-field accuracy for
  speed/cost/coherence. At higher volume or with a smaller model I'd consider splitting
  classification (cheap, high-accuracy model) from summarization (can tolerate a cheaper model).
- **No few-shot examples yet.** For a 70B model on these categories, zero-shot with strong
  definitions is enough. If I saw drift on edge cases in production I'd add 2-3 curated
  few-shot examples (especially Bug-vs-Incident) — the highest-leverage next change.
- **Confidence is self-reported**, which is only loosely calibrated. I'd validate it against a
  labeled set and, if needed, replace it with a calibrated signal (e.g. logprob-based or an
  agreement check across two samples) before trusting the 0.70 gate in production.
- **Schema enforcement is prompt-level.** I'd add a JSON-schema validator node (or use a
  tool/function-calling constrained decode) so malformed output is caught structurally, not
  just by the try/catch fallback.

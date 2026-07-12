#!/usr/bin/env python3
"""
ArcVault intake & triage — reference implementation.

This mirrors the n8n workflow one-for-one (same prompt, same deterministic
routing/escalation) so the pipeline can be run and verified from a terminal.

Usage:
    cp .env.example .env    # then set LLM_API_KEY (and LLM_BASE_URL / LLM_MODEL) in .env
    python reference/run_pipeline.py            # calls the LLM, writes output/arcvault_output.json + report.html
    python reference/run_pipeline.py --dry-run   # skips the LLM, prints the samples + routing scaffold

Provider-agnostic: targets any OpenAI-compatible /chat/completions endpoint
(OpenRouter, Groq, OpenAI, Gemini, Ollama) via LLM_BASE_URL / LLM_MODEL / LLM_API_KEY.
This submission's output was generated with OpenRouter (openai/gpt-oss-20b:free).
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone


def load_dotenv():
    """Load KEY=VALUE lines from a .env file (project root) into os.environ.

    Zero-dependency; real environment variables always win over .env values.
    """
    path = os.path.join(os.path.dirname(__file__), "..", ".env")
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip('"').strip("'")
            os.environ.setdefault(key, val)


load_dotenv()

BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1")
MODEL = os.environ.get("LLM_MODEL", "openai/gpt-oss-20b:free")

SYSTEM_PROMPT = """You are the intake-triage analyst for ArcVault, a B2B SaaS company. You receive ONE raw customer message (from email, a web form, or the support portal) and must classify, enrich, and summarize it. Return ONLY a valid JSON object — no markdown, no code fences, no commentary.

CATEGORIES (choose exactly one):
- "Bug Report": something is broken or behaving incorrectly for one or a few users (errors, failures, regressions after a change).
- "Feature Request": a request for new or expanded functionality that does not exist today.
- "Billing Issue": invoices, charges, payments, refunds, or contract/pricing discrepancies.
- "Technical Question": a how-to, capability, or configuration question (e.g. integrations, setup). The product may already support it.
- "Incident/Outage": a service is unavailable, degraded, or failing broadly (multiple users, "down", "not loading", widespread impact).

PRIORITY (choose exactly one):
- "High": blocks work, affects many users, active outage, revenue or security impact, or authentication completely broken.
- "Medium": significant but not blocking — single-user bug, billing discrepancy, or a time-sensitive question.
- "Low": no urgency — enhancements, general questions, or product evaluations.

CONFIDENCE: a float 0.0-1.0 for how certain you are of the CATEGORY. Lower it below 0.70 when the message is ambiguous, plausibly spans two categories, or lacks the detail needed to be sure.

ENRICHMENT:
- core_issue: one neutral sentence capturing the ask.
- identifiers: an object of any concrete IDs/values mentioned (account, invoice_number, error_code, amounts, timeframe, component, integration, ...). Use {} if none are present. Do not invent values.
- urgency_signal: one short phrase describing the urgency and why, grounded only in the message text.

SUMMARY: 2-3 sentences written for the receiving team — what happened, the key facts, and the implied next step.

Output JSON with EXACTLY these keys:
{
  "category": "<one of the five categories>",
  "priority": "High | Medium | Low",
  "confidence": <float 0.0-1.0>,
  "core_issue": "<one sentence>",
  "identifiers": { },
  "urgency_signal": "<short phrase>",
  "summary": "<2-3 sentences>"
}"""

SAMPLES = [
    {"id": 1, "source": "Email", "raw_message": "Hi, I tried logging in this morning and keep getting a 403 error. My account is arcvault.io/user/jsmith. This started after your update last Tuesday."},
    {"id": 2, "source": "Web Form", "raw_message": "We'd love to see a bulk export feature for our audit logs. We're a compliance-heavy org and this would save us hours every month."},
    {"id": 3, "source": "Support Portal", "raw_message": "Invoice #8821 shows a charge of $1,240 but our contract rate is $980/month. Can someone look into this?"},
    {"id": 4, "source": "Email", "raw_message": "I'm not sure if this is the right place to ask, but is there a way to set up SSO with Okta? We're evaluating switching our auth provider."},
    {"id": 5, "source": "Web Form", "raw_message": "Your dashboard stopped loading for us around 2pm EST. Checked our end — it's definitely on yours. Multiple users affected."},
]

QUEUE_MAP = {
    "Bug Report": "Engineering",
    "Incident/Outage": "Engineering",
    "Feature Request": "Product",
    "Billing Issue": "Billing",
    "Technical Question": "IT/Security",
}
ESCALATION_QUEUE = "Human Review (Escalation)"
KEYWORDS = ["outage", "down for all users", "multiple users", "stopped loading", "not loading"]


def classify_and_enrich(msg):
    """Single structured LLM call (classification + enrichment + summary)."""
    api_key = os.environ.get("LLM_API_KEY") or os.environ.get("GROQ_API_KEY")
    if not api_key or api_key.startswith(("PASTE_", "sk-or-...")) or api_key == "your_key_here":
        sys.exit(
            "No valid API key found. Put your key in .env as LLM_API_KEY=..., "
            "or run with --dry-run."
        )

    payload = {
        "model": MODEL,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Source: {msg['source']}\nMessage: {msg['raw_message']}"},
        ],
    }
    req = urllib.request.Request(
        f"{BASE_URL}/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    # Retry transient rate-limit / server errors (common on free tiers).
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.load(resp)
            break
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            if e.code in (429, 500, 502, 503) and attempt < 4:
                wait = 2 ** attempt
                print(f"  (HTTP {e.code}, retrying in {wait}s...)", file=sys.stderr)
                time.sleep(wait)
                continue
            sys.exit(f"LLM request failed (HTTP {e.code}) to {BASE_URL}:\n{detail}")
    return json.loads(body["choices"][0]["message"]["content"])


def route_and_escalate(msg, a):
    """Deterministic routing + escalation — no LLM, fully auditable."""
    original = QUEUE_MAP.get(a.get("category"), ESCALATION_QUEUE)
    reasons = []

    conf = float(a.get("confidence") or 0)
    if conf < 0.70:
        reasons.append(f"Low confidence ({conf:.2f} < 0.70)")
    if a.get("category") == "Incident/Outage":
        reasons.append("Classified as Incident/Outage")

    text = (msg["raw_message"] or "").lower()
    hits = [k for k in KEYWORDS if k in text]
    if hits:
        reasons.append(f"Escalation keyword(s): {', '.join(hits)}")

    if a.get("category") == "Billing Issue":
        nums = [float(n.replace(",", "").replace("$", "")) for n in re.findall(r"\$\s?[\d,]+(?:\.\d+)?", msg["raw_message"])]
        if len(nums) >= 2:
            disc = abs(max(nums) - min(nums))
            if disc > 500:
                reasons.append(f"Billing discrepancy ${disc:g} > $500")

    escalated = bool(reasons)
    final = ESCALATION_QUEUE if escalated else original
    return {"original_queue": original, "final_queue": final, "escalated": escalated, "escalation_reasons": reasons}


def build_record(msg, a):
    return {
        "id": msg["id"],
        "source": msg["source"],
        "raw_message": msg["raw_message"],
        "classification": {"category": a.get("category"), "priority": a.get("priority"), "confidence": float(a.get("confidence") or 0)},
        "enrichment": {"core_issue": a.get("core_issue"), "identifiers": a.get("identifiers") or {}, "urgency_signal": a.get("urgency_signal")},
        "routing": route_and_escalate(msg, a),
        "summary": a.get("summary"),
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Skip the LLM; just show inputs + routing scaffold.")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "output", "arcvault_output.json"))
    args = ap.parse_args()

    records = []
    for msg in SAMPLES:
        if args.dry_run:
            print(f"[{msg['id']}] {msg['source']}: {msg['raw_message'][:70]}...")
            continue
        analysis = classify_and_enrich(msg)
        rec = build_record(msg, analysis)
        records.append(rec)
        r = rec["routing"]
        flag = f"  ESCALATED -> {r['final_queue']} ({'; '.join(r['escalation_reasons'])})" if r["escalated"] else f"  -> {r['final_queue']}"
        print(f"[{msg['id']}] {rec['classification']['category']:18} P={rec['classification']['priority']:6} conf={rec['classification']['confidence']:.2f}{flag}")

    if not args.dry_run:
        with open(args.out, "w") as f:
            json.dump(records, f, indent=2, ensure_ascii=False)
        print(f"\nWrote {len(records)} records to {os.path.abspath(args.out)}")

        # Also refresh the HTML dashboard so results can be viewed in a browser.
        try:
            import render_report
            report_path = os.path.join(os.path.dirname(args.out), "report.html")
            with open(report_path, "w") as f:
                f.write(render_report.render(records))
            print(f"Wrote report to {os.path.abspath(report_path)}")
        except Exception as e:
            print(f"(report not generated: {e})", file=sys.stderr)


if __name__ == "__main__":
    main()

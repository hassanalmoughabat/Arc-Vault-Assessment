#!/usr/bin/env python3
"""Render output/arcvault_output.json into a self-contained HTML dashboard.

Usage:
    python3 reference/render_report.py            # reads/writes the default paths
    python3 reference/render_report.py in.json out.html

Produces a single .html file (no external assets, no server needed) — just
open it in a browser. Called automatically at the end of run_pipeline.py.
"""
import html
import json
import os
import sys

CAT_COLORS = {
    "Bug Report": "#e11d48",
    "Incident/Outage": "#b91c1c",
    "Feature Request": "#7c3aed",
    "Billing Issue": "#c2410c",
    "Technical Question": "#0369a1",
}
PRIO_COLORS = {"High": "#dc2626", "Medium": "#d97706", "Low": "#059669"}


def esc(x):
    return html.escape(str(x))


def card(r):
    c = r.get("classification", {})
    e = r.get("enrichment", {})
    rt = r.get("routing", {})
    cat = c.get("category", "—")
    prio = c.get("priority", "—")
    conf = float(c.get("confidence") or 0)
    cat_color = CAT_COLORS.get(cat, "#475569")
    prio_color = PRIO_COLORS.get(prio, "#475569")
    escalated = rt.get("escalated")

    ids = e.get("identifiers") or {}
    ids_html = "".join(
        f'<span class="chip"><b>{esc(k)}</b>: {esc(v)}</span>' for k, v in ids.items()
    ) or '<span class="muted">none</span>'

    reasons = rt.get("escalation_reasons") or []
    escalation_html = ""
    if escalated:
        items = "".join(f"<li>{esc(x)}</li>" for x in reasons)
        escalation_html = (
            f'<div class="escalation"><b>⚠ Escalated to {esc(rt.get("final_queue"))}</b>'
            f'<ul>{items}</ul></div>'
        )

    return f"""
    <article class="card {'esc-card' if escalated else ''}">
      <header>
        <span class="id">#{esc(r.get('id'))}</span>
        <span class="source">{esc(r.get('source'))}</span>
        <span class="badge" style="background:{cat_color}">{esc(cat)}</span>
        <span class="badge" style="background:{prio_color}">{esc(prio)}</span>
        <span class="conf">conf {conf:.2f}</span>
      </header>
      <p class="raw">“{esc(r.get('raw_message'))}”</p>
      <div class="grid">
        <div><span class="label">Core issue</span>{esc(e.get('core_issue'))}</div>
        <div><span class="label">Urgency</span>{esc(e.get('urgency_signal'))}</div>
        <div><span class="label">Identifiers</span>{ids_html}</div>
        <div><span class="label">Routed to</span><b>{esc(rt.get('final_queue'))}</b></div>
      </div>
      <div class="summary"><span class="label">Summary</span>{esc(r.get('summary'))}</div>
      {escalation_html}
    </article>"""


def render(records):
    total = len(records)
    escalated = sum(1 for r in records if r.get("routing", {}).get("escalated"))
    rows = "".join(
        f"<tr><td>{esc(r.get('id'))}</td><td>{esc(r.get('source'))}</td>"
        f"<td>{esc(r.get('classification', {}).get('category'))}</td>"
        f"<td>{esc(r.get('classification', {}).get('priority'))}</td>"
        f"<td>{float(r.get('classification', {}).get('confidence') or 0):.2f}</td>"
        f"<td>{esc(r.get('routing', {}).get('final_queue'))}</td>"
        f"<td>{'⚠ yes' if r.get('routing', {}).get('escalated') else '—'}</td></tr>"
        for r in records
    )
    cards = "".join(card(r) for r in records)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ArcVault — Triage Results</title>
<style>
  :root {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #0f172a; color: #e2e8f0; padding: 32px 20px; }}
  .wrap {{ max-width: 900px; margin: 0 auto; }}
  h1 {{ font-size: 1.6rem; margin: 0 0 4px; }}
  .sub {{ color: #94a3b8; margin: 0 0 24px; }}
  .stats {{ display: flex; gap: 12px; margin-bottom: 24px; flex-wrap: wrap; }}
  .stat {{ background: #1e293b; border-radius: 10px; padding: 12px 18px; }}
  .stat b {{ font-size: 1.5rem; display: block; }}
  .stat span {{ color: #94a3b8; font-size: .8rem; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 32px; font-size: .9rem; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #334155; }}
  th {{ color: #94a3b8; font-weight: 600; }}
  .card {{ background: #1e293b; border-radius: 12px; padding: 18px; margin-bottom: 16px; border-left: 4px solid #334155; }}
  .esc-card {{ border-left-color: #dc2626; }}
  .card header {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }}
  .id {{ font-weight: 700; color: #64748b; }}
  .source {{ color: #94a3b8; font-size: .85rem; }}
  .badge {{ color: #fff; padding: 2px 10px; border-radius: 999px; font-size: .75rem; font-weight: 600; }}
  .conf {{ margin-left: auto; color: #94a3b8; font-size: .8rem; }}
  .raw {{ font-style: italic; color: #cbd5e1; background: #0f172a; padding: 10px 12px; border-radius: 8px; margin: 0 0 12px; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px 20px; margin-bottom: 12px; }}
  @media (max-width: 560px) {{ .grid {{ grid-template-columns: 1fr; }} }}
  .label {{ display: block; color: #64748b; font-size: .7rem; text-transform: uppercase; letter-spacing: .04em; margin-bottom: 2px; }}
  .chip {{ display: inline-block; background: #0f172a; border-radius: 6px; padding: 2px 8px; margin: 2px 4px 2px 0; font-size: .8rem; }}
  .muted {{ color: #64748b; }}
  .summary {{ font-size: .9rem; line-height: 1.5; }}
  .escalation {{ margin-top: 12px; background: #450a0a; border-radius: 8px; padding: 10px 12px; font-size: .85rem; }}
  .escalation ul {{ margin: 6px 0 0; padding-left: 18px; }}
</style></head>
<body><div class="wrap">
  <h1>ArcVault — Triage Results</h1>
  <p class="sub">Structured output from the intake &amp; triage pipeline.</p>
  <div class="stats">
    <div class="stat"><b>{total}</b><span>messages processed</span></div>
    <div class="stat"><b>{escalated}</b><span>escalated to human review</span></div>
    <div class="stat"><b>{total - escalated}</b><span>auto-routed</span></div>
  </div>
  <table>
    <thead><tr><th>#</th><th>Source</th><th>Category</th><th>Priority</th><th>Conf</th><th>Final queue</th><th>Escalated</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
  {cards}
</div></body></html>"""


def main():
    base = os.path.join(os.path.dirname(__file__), "..", "output")
    in_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(base, "arcvault_output.json")
    out_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(base, "report.html")
    with open(in_path) as f:
        records = json.load(f)
    with open(out_path, "w") as f:
        f.write(render(records))
    print(f"Wrote report to {os.path.abspath(out_path)}")


if __name__ == "__main__":
    main()

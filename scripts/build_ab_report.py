"""
build_ab_report.py — A/B Experiment Performance Summary

Reads live experiment metrics from gtm.db and renders:
  reports/ab_testing_summary.html

Run standalone:
    python3 scripts/build_ab_report.py
"""

import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.experiment_analysis import analyze_experiments, MIN_IMPRESSIONS, CVR_LIFT_THRESHOLD

DB_PATH  = "gtm.db"
OUT_HTML = Path("reports/ab_testing_summary.html")


# ── Rendering helpers ──────────────────────────────────────────────────────

def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _bar(value: float, max_val: float, color: str, height: int = 10) -> str:
    pct = (value / max_val * 100) if max_val > 0 else 0
    return (
        f'<div style="display:inline-block;background:#f1f5f9;border-radius:4px;'
        f'height:{height}px;width:120px;vertical-align:middle">'
        f'<div style="background:{color};border-radius:4px;height:{height}px;'
        f'width:{min(pct,100):.1f}%"></div></div>'
    )


def _variant_color(variant: str, winner: str | None) -> str:
    if winner is None:
        return "#2563eb" if variant == "A" else "#7c3aed"
    if variant == winner:
        return "#059669"
    return "#9ca3af"


def render_experiment_card(exp: dict) -> str:
    eid      = exp["experiment_id"]
    name     = exp["name"]
    target   = exp["target"]
    status   = exp["status"]
    winner   = exp["winner"]
    metrics  = exp["metrics"]
    page_type = exp["page_type"].replace("_", " ").title()

    a = metrics["A"]
    b = metrics["B"]

    max_imp = max(a["impressions"], b["impressions"], 1)
    max_ctr = max(a["ctr"], b["ctr"], 0.001)
    max_cvr = max(a["cvr"], b["cvr"], 0.001)

    if status == "concluded":
        badge = (
            f'<span style="background:#dcfce7;color:#166534;font-size:11px;font-weight:700;'
            f'padding:3px 10px;border-radius:999px;letter-spacing:.06em">WINNER: {winner}</span>'
        )
    else:
        imp_min = min(a["impressions"], b["impressions"])
        still_need = max(0, MIN_IMPRESSIONS - imp_min)
        badge = (
            f'<span style="background:#fef9c3;color:#854d0e;font-size:11px;font-weight:700;'
            f'padding:3px 10px;border-radius:999px;letter-spacing:.06em">'
            f'RUNNING{(" · need " + str(still_need) + " more/variant") if still_need else ""}</span>'
        )

    def variant_row(label: str, m: dict, is_winner: bool) -> str:
        color     = "#059669" if is_winner else "#2563eb" if label == "A" else "#7c3aed"
        check     = " ✓" if is_winner else ""
        row_style = "background:#f0fdf4" if is_winner else ""
        return f"""\
<tr style="{row_style}">
  <td><strong style="color:{color}">Variant {label}{check}</strong></td>
  <td>{m['impressions']:,}</td>
  <td>{m['clicks']:,} &nbsp; {_bar(m['ctr'], max_ctr, color, 8)} &nbsp;
      <span style="font-size:11px;color:#6b7280">{_pct(m['ctr'])}</span></td>
  <td>{m['claims']:,} &nbsp; {_bar(m['cvr'], max_cvr, color, 8)} &nbsp;
      <span style="font-size:11px;color:#6b7280">{_pct(m['cvr'])}</span></td>
</tr>"""

    a_row = variant_row("A", a, status == "concluded" and winner == "A")
    b_row = variant_row("B", b, status == "concluded" and winner == "B")

    return f"""\
<div class="exp-card">
  <div class="exp-header">
    <div>
      <span class="page-badge">{page_type}</span>
      <span class="exp-name">{name}</span>
      <span class="exp-target">· {target.replace("_", " ")}</span>
    </div>
    <div>{badge}</div>
  </div>
  <div style="font-size:11px;color:#9ca3af;margin-bottom:12px">
    Experiment ID: <code>{eid}</code> &nbsp;·&nbsp;
    Min sample: {MIN_IMPRESSIONS}/variant &nbsp;·&nbsp;
    CVR lift threshold: {CVR_LIFT_THRESHOLD*100:.0f}%
  </div>
  <table class="metrics-table">
    <thead>
      <tr>
        <th>Variant</th>
        <th>Impressions</th>
        <th>CTA Clicks (CTR)</th>
        <th>Claims (CVR)</th>
      </tr>
    </thead>
    <tbody>
      {a_row}
      {b_row}
    </tbody>
  </table>
</div>"""


def render_ab_report(results: list[dict], generated_at: str) -> str:
    running   = sum(1 for r in results if r["status"] == "running")
    concluded = sum(1 for r in results if r["status"] == "concluded")
    total_imp = sum(
        r["metrics"]["A"]["impressions"] + r["metrics"]["B"]["impressions"]
        for r in results
    )

    if results:
        cards_html = "\n".join(render_experiment_card(r) for r in results)
    else:
        cards_html = """\
<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;
            padding:20px 24px;font-size:13px;color:#92400e;margin-bottom:32px">
  <strong>No experiment data yet.</strong> To start collecting data:
  <ol style="margin:10px 0 0 20px;line-height:2">
    <li>Run <code>python3 build_all.py</code> to seed experiments</li>
    <li>Start the server: <code>uvicorn app.server:app --port 8787 --reload</code></li>
    <li>Open <code>reports/doctor_index.html</code> and click around</li>
    <li>Re-run this report: <code>python3 scripts/build_ab_report.py</code></li>
  </ol>
</div>"""

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>OpenEvidence · A/B Test Report</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
           background: #f4f6f9; color: #1a1a2e; }}
    .topbar {{ background: #0f1f40; color: #fff; padding: 14px 32px;
               display: flex; align-items: center; justify-content: space-between; }}
    .logo {{ font-size: 16px; font-weight: 700; letter-spacing: .03em; color: #7ecfff; }}
    .topbar-links a {{ color: #94a3b8; font-size: 13px; text-decoration: none; margin-left: 20px; }}
    .topbar-links a:hover {{ color: #fff; }}
    .hero {{ background: linear-gradient(140deg, #0f1f40 0%, #1a3a6e 100%);
             color: #fff; padding: 36px 32px 32px; }}
    .hero h1 {{ font-size: 22px; font-weight: 800; margin-bottom: 4px; }}
    .hero p  {{ color: #94a3b8; font-size: 13px; }}
    .summary-bar {{ max-width: 1000px; margin: 24px auto 0; padding: 0 24px;
                    display: flex; gap: 16px; flex-wrap: wrap; }}
    .stat-pill {{ background: #fff; border-radius: 10px; padding: 14px 20px;
                  box-shadow: 0 1px 5px rgba(0,0,0,.06); min-width: 140px; }}
    .stat-n {{ font-size: 28px; font-weight: 800; color: #2563eb; }}
    .stat-l {{ font-size: 12px; color: #6b7280; margin-top: 2px; font-weight: 600; }}
    .main {{ max-width: 1000px; margin: 28px auto 80px; padding: 0 24px; }}
    .section-title {{ font-size: 13px; font-weight: 700; text-transform: uppercase;
                      letter-spacing: .09em; color: #6b7280; margin-bottom: 20px;
                      padding-bottom: 8px; border-bottom: 1px solid #e5e7eb; }}
    .exp-card {{ background: #fff; border-radius: 14px; padding: 22px 26px;
                 margin-bottom: 24px; box-shadow: 0 1px 6px rgba(0,0,0,.06); }}
    .exp-header {{ display: flex; align-items: flex-start; justify-content: space-between;
                   gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }}
    .page-badge {{ display: inline-block; font-size: 10px; font-weight: 700;
                   background: #eff6ff; color: #2563eb; padding: 2px 8px;
                   border-radius: 999px; text-transform: uppercase; letter-spacing: .06em;
                   margin-right: 6px; }}
    .exp-name {{ font-size: 15px; font-weight: 700; color: #0f1f40; }}
    .exp-target {{ font-size: 13px; color: #9ca3af; }}
    .metrics-table {{ width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 8px; }}
    .metrics-table th {{ background: #f8fafc; text-align: left; padding: 8px 12px;
                         font-size: 11px; font-weight: 700; text-transform: uppercase;
                         letter-spacing: .07em; color: #6b7280;
                         border-bottom: 2px solid #e5e7eb; }}
    .metrics-table td {{ padding: 10px 12px; border-bottom: 1px solid #f3f4f6;
                         vertical-align: middle; }}
    .metrics-table tr:last-child td {{ border-bottom: none; }}
    code {{ background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 11px; }}
    .how-it-works {{ background: #fff; border-radius: 12px; padding: 20px 24px;
                     margin-bottom: 28px; font-size: 13px; color: #374151; line-height: 1.7;
                     border-left: 4px solid #2563eb; }}
    .page-footer {{ text-align: right; font-size: 11px; color: #9ca3af;
                    padding: 12px 24px; }}
  </style>
</head>
<body>
  <div class="topbar">
    <span class="logo">OpenEvidence GTM</span>
    <div class="topbar-links">
      <a href="gtm_dashboard.html">Dashboard</a>
      <a href="doctor_index.html">Doctor Index</a>
    </div>
  </div>
  <div class="hero">
    <h1>A/B Test Performance</h1>
    <p>Experiment metrics &amp; winner selection · Generated {generated_at}</p>
  </div>

  <div class="summary-bar">
    <div class="stat-pill">
      <div class="stat-n">{len(results)}</div>
      <div class="stat-l">Experiments</div>
    </div>
    <div class="stat-pill">
      <div class="stat-n" style="color:#d97706">{running}</div>
      <div class="stat-l">Running</div>
    </div>
    <div class="stat-pill">
      <div class="stat-n" style="color:#059669">{concluded}</div>
      <div class="stat-l">Concluded</div>
    </div>
    <div class="stat-pill">
      <div class="stat-n">{total_imp:,}</div>
      <div class="stat-l">Total Impressions</div>
    </div>
  </div>

  <div class="main">
    <div class="how-it-works">
      <strong>How winner selection works:</strong>
      Each variant needs ≥ {MIN_IMPRESSIONS} impressions.
      The variant with a ≥ {CVR_LIFT_THRESHOLD*100:.0f}% relative CVR lift is declared winner.
      Once concluded, <em>all visitors automatically see the winner variant</em>
      via the <code>/assign_variant</code> endpoint —
      no rebuild required. Re-run <code>python3 scripts/experiment_analysis.py</code>
      to check for new winners, or <code>python3 build_all.py</code> to rebuild all pages
      with the winner variant pre-rendered (marked "Optimized").
    </div>

    <p class="section-title">Experiments ({len(results)})</p>
    {cards_html}
  </div>

  <p class="page-footer">
    OpenEvidence GTM Intelligence · Internal use only · {generated_at}
  </p>
</body>
</html>"""


def main(db_path: str = DB_PATH) -> None:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    results      = analyze_experiments(db_path, verbose=False)
    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    html = render_ab_report(results, generated_at)
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"  → {OUT_HTML}  ({len(results)} experiment(s))")


if __name__ == "__main__":
    main()

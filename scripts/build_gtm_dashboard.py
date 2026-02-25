"""
build_gtm_dashboard.py — GTM Funnel & Conversion Dashboard

Reads events and leads from gtm.db and renders:
  • Total page views / CTA click-through rate / claim conversion rate
  • Conversion breakdown by specialty
  • Top UTM campaigns
  • Recent leads table
  • Events by day (last 14 days)

Output: reports/gtm_dashboard.html

Run standalone:
    python3 scripts/build_gtm_dashboard.py
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from scripts.experiment_analysis import analyze_experiments
    _AB_ENABLED = True
except ImportError:
    _AB_ENABLED = False
    def analyze_experiments(*a, **kw): return []  # noqa: E301

DB_PATH  = "gtm.db"
OUT_HTML = Path("reports/gtm_dashboard.html")

_ACCENT_MAP = {
    "Internal Medicine":  "#2563eb",
    "Cardiology":         "#dc2626",
    "Emergency Medicine": "#d97706",
    "Oncology":           "#7c3aed",
}


# ── Query helpers ──────────────────────────────────────────────────────────

def _query(sql: str, params: tuple = (), db_path: str = DB_PATH) -> list[dict]:
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, params).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _scalar(sql: str, params: tuple = (), db_path: str = DB_PATH, default=0):
    try:
        conn = sqlite3.connect(db_path)
        row = conn.execute(sql, params).fetchone()
        conn.close()
        return row[0] if row and row[0] is not None else default
    except Exception:
        return default


# ── HTML helpers ───────────────────────────────────────────────────────────

def _pct(n: int, d: int) -> str:
    return f"{(n / d * 100):.1f}%" if d > 0 else "0%"


def _bar(value: float, max_val: float, accent: str = "#2563eb", width: int = 180) -> str:
    pct = (value / max_val * 100) if max_val > 0 else 0
    return (
        f'<div style="background:#f1f5f9;border-radius:4px;height:8px;width:{width}px;'
        f'margin-top:4px">'
        f'<div style="background:{accent};border-radius:4px;height:8px;'
        f'width:{min(pct,100):.1f}%"></div></div>'
    )


# ── Page rendering ─────────────────────────────────────────────────────────

def render_dashboard(db_path: str = DB_PATH) -> str:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    # ── Funnel metrics ─────────────────────────────────────────────────────
    total_views  = _scalar("SELECT COUNT(*) FROM events WHERE event_type='page_view'", db_path=db_path)
    total_clicks = _scalar("SELECT COUNT(*) FROM events WHERE event_type='cta_click'",  db_path=db_path)
    total_claims = _scalar("SELECT COUNT(*) FROM leads", db_path=db_path)

    ctr = (total_clicks / total_views  * 100) if total_views  > 0 else 0.0
    cvr = (total_claims / total_views  * 100) if total_views  > 0 else 0.0

    # ── Conversion by specialty ────────────────────────────────────────────
    by_spec = _query("""
        SELECT
            coalesce(p.specialty, d.specialty, 'Unknown') AS specialty,
            COUNT(DISTINCT e.doctor_id)                    AS viewers,
            COUNT(DISTINCT l.doctor_id)                    AS claimers
        FROM events e
        LEFT JOIN pages   p ON e.page_id   = p.page_id
        LEFT JOIN doctors d ON e.doctor_id = d.doctor_id
        LEFT JOIN leads   l ON e.doctor_id = l.doctor_id
        WHERE e.event_type = 'page_view'
          AND coalesce(p.specialty, d.specialty) IS NOT NULL
        GROUP BY 1
        ORDER BY viewers DESC
    """, db_path=db_path)

    # ── Top UTM campaigns ──────────────────────────────────────────────────
    top_campaigns = _query("""
        SELECT utm_campaign AS campaign, COUNT(*) AS n
        FROM events
        WHERE utm_campaign IS NOT NULL AND utm_campaign != ''
        GROUP BY utm_campaign
        ORDER BY n DESC
        LIMIT 10
    """, db_path=db_path)

    # ── Recent leads ───────────────────────────────────────────────────────
    recent_leads = _query("""
        SELECT
            l.email,
            coalesce(d.specialty, 'Unknown') AS specialty,
            coalesce(d.display_name, l.doctor_id, '') AS doctor,
            l.intent_score,
            l.claimed_at,
            coalesce(l.source, 'web') AS source
        FROM leads l
        LEFT JOIN doctors d ON l.doctor_id = d.doctor_id
        ORDER BY l.claimed_at DESC
        LIMIT 20
    """, db_path=db_path)

    # ── Events by day (last 14 days) ───────────────────────────────────────
    events_by_day = _query("""
        SELECT date(ts) AS day, COUNT(*) AS n
        FROM events
        GROUP BY date(ts)
        ORDER BY day DESC
        LIMIT 14
    """, db_path=db_path)

    # ── A/B experiment summary ─────────────────────────────────────────────
    ab_results = analyze_experiments(db_path, verbose=False) if _AB_ENABLED else []

    # ─────────────────────────────────────────────────────────────────────
    # Build HTML sections
    # ─────────────────────────────────────────────────────────────────────

    # Funnel hero cards
    funnel_html = f"""\
<div class="metric-grid">
  <div class="metric-card">
    <div class="metric-n">{total_views:,}</div>
    <div class="metric-lbl">Page Views</div>
  </div>
  <div class="metric-card">
    <div class="metric-n">{total_clicks:,}</div>
    <div class="metric-lbl">CTA Clicks</div>
    <div class="metric-sub">CTR {ctr:.1f}%</div>
  </div>
  <div class="metric-card" style="border-color:#059669">
    <div class="metric-n" style="color:#059669">{total_claims:,}</div>
    <div class="metric-lbl">Leads Captured</div>
    <div class="metric-sub">CVR {cvr:.1f}%</div>
  </div>
</div>"""

    # Specialty breakdown table
    if by_spec:
        max_v = max((r["viewers"] for r in by_spec), default=1)
        spec_rows = ""
        for row in by_spec:
            spec     = row["specialty"]
            accent   = _ACCENT_MAP.get(spec, "#6b7280")
            viewers  = row["viewers"]
            claimers = row["claimers"]
            bar_html = _bar(viewers, max_v, accent)
            spec_rows += f"""\
<tr>
  <td><span class="spec-badge" style="background:{accent}20;color:{accent}">{spec}</span></td>
  <td style="width:200px">{viewers}<br>{bar_html}</td>
  <td>{claimers}</td>
  <td>{_pct(claimers, viewers)}</td>
</tr>"""
        spec_table = f"""\
<table class="data-table">
  <thead><tr>
    <th>Specialty</th><th>Unique Viewers</th>
    <th>Claims</th><th>CVR</th>
  </tr></thead>
  <tbody>{spec_rows}</tbody>
</table>"""
    else:
        spec_table = "<p class='empty-state'>No specialty data yet — visit some doctor pages with the server running.</p>"

    # UTM campaigns table
    if top_campaigns:
        max_n = max(r["n"] for r in top_campaigns)
        utm_rows = "".join(
            f"<tr><td>{r['campaign']}</td>"
            f"<td>{r['n']}"
            f"{_bar(r['n'], max_n)}</td></tr>"
            for r in top_campaigns
        )
        utm_table = f"""\
<table class="data-table">
  <thead><tr><th>Campaign</th><th>Events</th></tr></thead>
  <tbody>{utm_rows}</tbody>
</table>"""
    else:
        utm_table = "<p class='empty-state'>No UTM campaign data yet.</p>"

    # Recent leads table
    if recent_leads:
        lead_rows = ""
        for r in recent_leads:
            score_color = "#059669" if r["intent_score"] >= 5 else "#d97706" if r["intent_score"] >= 2 else "#9ca3af"
            lead_rows += (
                f"<tr>"
                f"<td>{r['email']}</td>"
                f"<td>{r['doctor']}</td>"
                f"<td><span class='spec-badge' style='background:{_ACCENT_MAP.get(r['specialty'],'#6b7280')}20;"
                f"color:{_ACCENT_MAP.get(r['specialty'],'#6b7280')}'>{r['specialty']}</span></td>"
                f"<td><strong style='color:{score_color}'>{r['intent_score']}</strong>/10</td>"
                f"<td style='font-size:11px;color:#9ca3af'>{(r['claimed_at'] or '')[:19]}</td>"
                f"<td style='font-size:11px'>{r['source']}</td>"
                f"</tr>"
            )
        leads_table = f"""\
<table class="data-table">
  <thead><tr>
    <th>Email</th><th>Doctor</th><th>Specialty</th>
    <th>Score</th><th>Claimed At</th><th>Source</th>
  </tr></thead>
  <tbody>{lead_rows}</tbody>
</table>"""
    else:
        leads_table = "<p class='empty-state'>No leads yet — submit a claim form to generate the first lead.</p>"

    # ── A/B test summary table ─────────────────────────────────────────────
    if ab_results:
        ab_rows = ""
        for r in ab_results:
            eid     = r["experiment_id"]
            status  = r["status"]
            winner  = r["winner"] or "—"
            ma      = r["metrics"]["A"]
            mb      = r["metrics"]["B"]
            if status == "concluded":
                sb = (f'<span style="background:#dcfce7;color:#166534;font-size:10px;'
                      f'font-weight:700;padding:2px 7px;border-radius:999px">WINNER: {winner}</span>')
            else:
                sb = ('<span style="background:#fef9c3;color:#854d0e;font-size:10px;'
                      'font-weight:700;padding:2px 7px;border-radius:999px">RUNNING</span>')
            def _fp(v): return f"{v*100:.1f}%"  # float ratio → percent string
            ab_rows += (
                f"<tr>"
                f"<td style='font-size:12px'><code>{eid}</code></td>"
                f"<td style='font-size:12px'>{r['target'].replace('_',' ')}</td>"
                f"<td>A: {_fp(ma['ctr'])} CTR / {_fp(ma['cvr'])} CVR<br>"
                f"   B: {_fp(mb['ctr'])} CTR / {_fp(mb['cvr'])} CVR</td>"
                f"<td>A: {ma['impressions']:,} &nbsp; B: {mb['impressions']:,}</td>"
                f"<td>{sb}</td>"
                f"</tr>"
            )
        ab_section = f"""\
<table class="data-table">
  <thead><tr>
    <th>Experiment</th><th>Target</th><th>CTR / CVR</th>
    <th>Impressions</th><th>Status</th>
  </tr></thead>
  <tbody>{ab_rows}</tbody>
</table>
<p style="font-size:12px;color:#9ca3af;margin-top:10px">
  Full report: <a href="ab_testing_summary.html" style="color:#2563eb">ab_testing_summary.html</a>
</p>"""
    else:
        ab_section = "<p class='empty-state'>No experiments yet — run the build pipeline to seed them.</p>"

    # Events by day chart (simple CSS bars)
    if events_by_day:
        max_day = max(r["n"] for r in events_by_day)
        day_bars = ""
        for r in reversed(events_by_day):
            h = max(4, int(r["n"] / max_day * 80))
            day_bars += (
                f'<div class="day-bar-wrap" title="{r["day"]}: {r["n"]} events">'
                f'<div class="day-bar" style="height:{h}px"></div>'
                f'<div class="day-label">{r["day"][5:]}</div>'
                f'</div>'
            )
        activity_html = f'<div class="day-chart">{day_bars}</div>'
    else:
        activity_html = "<p class='empty-state'>No event data yet.</p>"

    # ── Assemble page ──────────────────────────────────────────────────────
    zero_state_banner = ""
    if total_views == 0:
        zero_state_banner = """\
<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;
            padding:16px 20px;max-width:900px;margin:0 auto 24px;font-size:13px;color:#92400e">
  <strong>No data yet.</strong> Start capturing events by:
  <ol style="margin:8px 0 0 18px;line-height:1.9">
    <li>Running <code>uvicorn app.server:app --port 8787 --reload</code></li>
    <li>Opening <code>reports/doctor_index.html</code> in your browser</li>
    <li>Clicking any doctor card and the "Claim your profile" button</li>
  </ol>
</div>"""

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>OpenEvidence · GTM Dashboard</title>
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
    .main {{ max-width: 1080px; margin: 0 auto; padding: 28px 24px 80px; }}
    .section {{ margin-bottom: 40px; }}
    .section-title {{ font-size: 13px; font-weight: 700; text-transform: uppercase;
                      letter-spacing: .09em; color: #6b7280; margin-bottom: 16px;
                      padding-bottom: 8px; border-bottom: 1px solid #e5e7eb; }}
    .metric-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }}
    @media (max-width: 640px) {{ .metric-grid {{ grid-template-columns: 1fr; }} }}
    .metric-card {{ background: #fff; border-radius: 12px; padding: 20px 24px;
                    box-shadow: 0 1px 6px rgba(0,0,0,.06); border-top: 3px solid #2563eb; }}
    .metric-n   {{ font-size: 36px; font-weight: 800; color: #2563eb; line-height: 1.1; }}
    .metric-lbl {{ font-size: 13px; color: #374151; font-weight: 600; margin-top: 4px; }}
    .metric-sub {{ font-size: 12px; color: #9ca3af; margin-top: 2px; }}
    .data-table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    .data-table th {{ background: #f8fafc; text-align: left; padding: 10px 14px;
                      font-size: 11px; font-weight: 700; text-transform: uppercase;
                      letter-spacing: .07em; color: #6b7280; border-bottom: 2px solid #e5e7eb; }}
    .data-table td {{ padding: 10px 14px; border-bottom: 1px solid #f3f4f6;
                      vertical-align: middle; }}
    .data-table tr:last-child td {{ border-bottom: none; }}
    .data-table tbody tr:hover {{ background: #f8fafc; }}
    .spec-badge {{ display: inline-block; font-size: 11px; font-weight: 600;
                   padding: 2px 8px; border-radius: 999px; }}
    .empty-state {{ color: #9ca3af; font-size: 13px; font-style: italic;
                    padding: 20px 0; }}
    .day-chart {{ display: flex; align-items: flex-end; gap: 6px; height: 100px;
                  padding: 8px 0; }}
    .day-bar-wrap {{ display: flex; flex-direction: column; align-items: center; gap: 4px; }}
    .day-bar {{ width: 20px; background: #2563eb; border-radius: 3px 3px 0 0;
                min-height: 4px; }}
    .day-label {{ font-size: 9px; color: #9ca3af; }}
    code {{ background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 12px; }}
    .page-footer {{ text-align: right; font-size: 11px; color: #9ca3af;
                    padding: 12px 24px; }}
  </style>
</head>
<body>
  <div class="topbar">
    <span class="logo">OpenEvidence GTM</span>
    <div class="topbar-links">
      <a href="doctor_index.html">Doctor Index</a>
      <a href="campaigns_doctor_summary.html">Campaigns</a>
      <a href="ab_testing_summary.html">A/B Tests</a>
    </div>
  </div>
  <div class="hero">
    <h1>GTM Dashboard</h1>
    <p>Funnel metrics &amp; lead intelligence · Generated {generated_at} · Source: {DB_PATH}</p>
  </div>
  <div class="main">

    {zero_state_banner}

    <div class="section">
      <p class="section-title">Funnel Overview</p>
      {funnel_html}
    </div>

    <div class="section">
      <p class="section-title">Event Activity (Last 14 Days)</p>
      {activity_html}
    </div>

    <div class="section">
      <p class="section-title">Conversion by Specialty</p>
      {spec_table}
    </div>

    <div class="section">
      <p class="section-title">Top UTM Campaigns</p>
      {utm_table}
    </div>

    <div class="section">
      <p class="section-title">Recent Leads</p>
      {leads_table}
    </div>

    <div class="section">
      <p class="section-title">A/B Test Performance</p>
      {ab_section}
    </div>

  </div>
  <p class="page-footer">
    OpenEvidence GTM Intelligence · Internal use only · {generated_at}
  </p>
</body>
</html>"""


def main(db_path: str = DB_PATH) -> None:
    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    html = render_dashboard(db_path)
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"  → {OUT_HTML}")


if __name__ == "__main__":
    main()

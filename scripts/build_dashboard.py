import os
import sqlite3
from datetime import datetime

DB_PATH = "data/demandmap.db"
OUT_PATH = "reports/demandmap_dashboard.html"

def main():
    os.makedirs("reports", exist_ok=True)

    if not os.path.exists(DB_PATH):
        raise FileNotFoundError(
            f"SQLite DB not found at {DB_PATH}. Run: python3 scripts/save_to_sqlite.py"
        )

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("""
        select id, cluster_label, keywords, n_questions, top_specialties
        from clusters
        order by n_questions desc
    """)
    clusters = cur.fetchall()

    examples_by_cluster = {}
    for (cid, _, _, _, _) in clusters:
        cur.execute("""
            select question_text, source, specialty
            from examples
            where cluster_id=?
            limit 6
        """, (cid,))
        examples_by_cluster[cid] = cur.fetchall()

    conn.close()

    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    html = []
    html.append("<!doctype html>")
    html.append("<html><head><meta charset='utf-8'>")
    html.append("<meta name='viewport' content='width=device-width, initial-scale=1'>")
    html.append("<title>OpenEvidence Demand Map</title>")
    html.append("""
    <style>
      body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; margin: 24px; }
      .meta { color:#555; font-size:14px; margin-bottom: 12px; }
      .card { border:1px solid #ddd; border-radius:14px; padding:16px; margin:16px 0; }
      .k { display:inline-block; background:#f3f3f3; border-radius:999px; padding:4px 10px; margin:4px 6px 0 0; font-size:13px; }
      .q { margin:10px 0; }
      h1 { margin-bottom: 6px; }
      h2 { margin: 0 0 6px 0; font-size: 18px; }
      h3 { margin: 14px 0 8px 0; font-size: 15px; }
      .small { color:#666; font-size: 13px; margin-top: 4px; }
    </style>
    """)
    html.append("</head><body>")

    html.append("<h1>OpenEvidence Demand Map</h1>")
    html.append(f"<div class='meta'>Generated: {ts} • Source: signals.csv • Local clustering (TF-IDF + KMeans)</div>")

    if not clusters:
        html.append("<div class='card'>No clusters found. Run: python3 scripts/save_to_sqlite.py</div>")
    else:
        for (cid, label, keywords, n, specs) in clusters:
            html.append("<div class='card'>")
            html.append(f"<h2>{label}</h2>")
            html.append(f"<div class='meta'>n={n} • specialties: {specs}</div>")

            for kw in (keywords or "").split(",")[:12]:
                kw = kw.strip()
                if kw:
                    html.append(f"<span class='k'>{kw}</span>")

            html.append("<h3>Example questions</h3>")
            ex = examples_by_cluster.get(cid, [])
            if not ex:
                html.append("<div class='small'>No examples stored for this cluster.</div>")
            else:
                for (qt, src, sp) in ex:
                    html.append(f"<div class='q'>• {qt}<div class='small'>{sp} • {src}</div></div>")

            html.append("</div>")

    html.append("</body></html>")

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(html))

    print("Wrote dashboard:", OUT_PATH)
    print("Open it with: open reports/demandmap_dashboard.html")

if __name__ == "__main__":
    main()

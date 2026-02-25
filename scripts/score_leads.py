"""
score_leads.py — Recompute intent scores for all leads in the GTM database.

Intent Score (0–10)
-------------------
+3   claim submitted
+2   visited doctor page more than once  (+0.5 for single visit)
+1   clicked CTA on any page
+1   high-urgency cluster domain in metadata
+1   utm_source indicates outbound campaign (email / linkedin)

Run standalone:
    python3 scripts/score_leads.py
"""

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.gtm_db import DEFAULT_DB, get_conn

_HIGH_URGENCY = frozenset({
    "sepsis_ed", "chest_pain_ed", "irae_management",
    "immunotherapy_sequencing", "cancer_thrombosis",
})
_OUTBOUND_SOURCES = frozenset({"email", "linkedin", "outbound"})


def compute_intent(doctor_id: str, conn) -> float:
    score = 0.0

    # +3 if claim already submitted
    if conn.execute(
        "SELECT 1 FROM leads WHERE doctor_id=? LIMIT 1", (doctor_id,)
    ).fetchone():
        score += 3.0

    # +2 repeat page view, +0.5 single view
    views = conn.execute(
        "SELECT COUNT(*) FROM events WHERE doctor_id=? AND event_type='page_view'",
        (doctor_id,),
    ).fetchone()[0]
    if views > 1:
        score += 2.0
    elif views == 1:
        score += 0.5

    # +1 CTA click
    if conn.execute(
        "SELECT 1 FROM events WHERE doctor_id=? AND event_type='cta_click' LIMIT 1",
        (doctor_id,),
    ).fetchone():
        score += 1.0

    # +1 high-urgency domain
    for row in conn.execute(
        "SELECT metadata_json FROM events "
        "WHERE doctor_id=? AND metadata_json IS NOT NULL",
        (doctor_id,),
    ):
        try:
            meta = json.loads(row[0] or "{}")
            if meta.get("domain") in _HIGH_URGENCY:
                score += 1.0
                break
        except Exception:
            pass

    # +1 outbound UTM source
    if conn.execute(
        "SELECT 1 FROM events "
        "WHERE doctor_id=? "
        "AND lower(coalesce(utm_source,'')) IN ('email','linkedin','outbound') LIMIT 1",
        (doctor_id,),
    ).fetchone():
        score += 1.0

    return min(round(score, 2), 10.0)


def main(db_path: str = DEFAULT_DB) -> None:
    conn = get_conn(db_path)
    doctor_ids = [
        row[0] for row in conn.execute(
            "SELECT DISTINCT doctor_id FROM leads WHERE doctor_id IS NOT NULL"
        ).fetchall()
    ]
    updated = 0
    for did in doctor_ids:
        score = compute_intent(did, conn)
        conn.execute(
            "UPDATE leads SET intent_score=? WHERE doctor_id=?", (score, did)
        )
        updated += 1
    conn.commit()
    conn.close()
    print(f"  Scored {updated} lead(s) in {db_path}")


if __name__ == "__main__":
    main()

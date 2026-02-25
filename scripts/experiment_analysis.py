"""
experiment_analysis.py — Compute per-variant metrics and auto-select winners.

Metrics (per experiment, per variant)
--------------------------------------
  impressions  = experiment_view events
  clicks       = experiment_click events
  claims       = experiment_claim events
  CTR          = clicks / impressions
  CVR          = claims / impressions

Winner selection (automatic)
-----------------------------
  Requirements:
    • Both variants have >= MIN_IMPRESSIONS impressions
    • Relative CVR lift >= CVR_LIFT_THRESHOLD (20%)
    • i.e. (better_cvr - worse_cvr) / max(better_cvr, ε) >= 0.20

  When a winner is found:
    • experiments.status  → "concluded"
    • experiments.winner  → "A" | "B"
    • All subsequent /assign_variant calls return the winner variant

Run standalone:
    python3 scripts/experiment_analysis.py
"""

import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.gtm_db import DEFAULT_DB, get_conn

MIN_IMPRESSIONS   = 50      # per variant
CVR_LIFT_THRESHOLD = 0.20   # 20% relative lift required


# ── Metrics query ──────────────────────────────────────────────────────────

def get_experiment_metrics(experiment_id: str, db_path: str = DEFAULT_DB) -> dict:
    """
    Return per-variant metrics for one experiment.

    Shape:
      {
        "A": {"impressions": int, "clicks": int, "claims": int, "ctr": float, "cvr": float},
        "B": { ... },
      }
    """
    conn = get_conn(db_path)
    rows = conn.execute(
        """SELECT
               variant,
               SUM(CASE WHEN event_type='experiment_view'  THEN 1 ELSE 0 END) AS impressions,
               SUM(CASE WHEN event_type='experiment_click' THEN 1 ELSE 0 END) AS clicks,
               SUM(CASE WHEN event_type='experiment_claim' THEN 1 ELSE 0 END) AS claims
           FROM events
           WHERE experiment_id=? AND variant IS NOT NULL
           GROUP BY variant""",
        (experiment_id,),
    ).fetchall()
    conn.close()

    metrics: dict[str, dict] = {}
    for row in rows:
        v    = row[0]
        imp  = row[1] or 0
        clk  = row[2] or 0
        clm  = row[3] or 0
        metrics[v] = {
            "impressions": imp,
            "clicks":      clk,
            "claims":      clm,
            "ctr":         round(clk / imp, 4) if imp > 0 else 0.0,
            "cvr":         round(clm / imp, 4) if imp > 0 else 0.0,
        }

    # Ensure both variants present (even if zero data)
    for v in ("A", "B"):
        if v not in metrics:
            metrics[v] = {"impressions": 0, "clicks": 0, "claims": 0, "ctr": 0.0, "cvr": 0.0}

    return metrics


def select_winner(metrics: dict) -> str | None:
    """
    Return "A", "B", or None (insufficient data / no clear winner).

    Uses relative CVR lift with a minimum sample requirement.
    Falls back to CTR if no conversions have been recorded yet.
    """
    a = metrics.get("A", {})
    b = metrics.get("B", {})

    imp_a = a.get("impressions", 0)
    imp_b = b.get("impressions", 0)

    if imp_a < MIN_IMPRESSIONS or imp_b < MIN_IMPRESSIONS:
        return None

    cvr_a = a.get("cvr", 0.0)
    cvr_b = b.get("cvr", 0.0)

    # Primary signal: CVR
    max_cvr = max(cvr_a, cvr_b)
    if max_cvr >= 0.001:
        lift = abs(cvr_a - cvr_b) / max_cvr
        if lift >= CVR_LIFT_THRESHOLD:
            return "A" if cvr_a >= cvr_b else "B"

    # Secondary signal: CTR (when zero claims but enough clicks)
    ctr_a = a.get("ctr", 0.0)
    ctr_b = b.get("ctr", 0.0)
    max_ctr = max(ctr_a, ctr_b)
    if max_ctr >= 0.001:
        lift = abs(ctr_a - ctr_b) / max_ctr
        if lift >= CVR_LIFT_THRESHOLD:
            return "A" if ctr_a >= ctr_b else "B"

    return None  # no winner yet


# ── Analysis runner ────────────────────────────────────────────────────────

def analyze_experiments(db_path: str = DEFAULT_DB, verbose: bool = True) -> list[dict]:
    """
    Analyse all running experiments; mark winners where criteria are met.

    Returns a list of result dicts (one per experiment) with full metrics
    and winner status — useful for the reporting layer.
    """
    conn = get_conn(db_path)
    experiments = [
        dict(row)
        for row in conn.execute(
            "SELECT experiment_id, name, page_type, target, status, winner "
            "FROM experiments ORDER BY created_at"
        ).fetchall()
    ]
    conn.close()

    if not experiments:
        if verbose:
            print("  No experiments in DB. Run the build pipeline first.")
        return []

    results = []

    for exp in experiments:
        eid    = exp["experiment_id"]
        status = exp["status"]
        winner = exp["winner"]

        metrics = get_experiment_metrics(eid, db_path)
        result  = {
            "experiment_id": eid,
            "name":          exp["name"],
            "page_type":     exp["page_type"],
            "target":        exp["target"],
            "status":        status,
            "winner":        winner,
            "metrics":       metrics,
        }

        # Auto-select winner for running experiments
        if status == "running":
            candidate = select_winner(metrics)
            if candidate:
                conn = get_conn(db_path)
                conn.execute(
                    "UPDATE experiments SET status='concluded', winner=? "
                    "WHERE experiment_id=?",
                    (candidate, eid),
                )
                conn.commit()
                conn.close()
                result["status"] = "concluded"
                result["winner"] = candidate
                if verbose:
                    imp_a = metrics["A"]["impressions"]
                    imp_b = metrics["B"]["impressions"]
                    print(
                        f"  ✓ WINNER SELECTED  [{eid}]  "
                        f"variant {candidate}  "
                        f"(n_A={imp_a}, n_B={imp_b})"
                    )
            else:
                imp_a = metrics["A"]["impressions"]
                imp_b = metrics["B"]["impressions"]
                needed = max(0, MIN_IMPRESSIONS - min(imp_a, imp_b))
                if verbose:
                    print(
                        f"  ∿ still running   [{eid}]  "
                        f"n_A={imp_a}, n_B={imp_b}"
                        + (f"  (need {needed} more per variant)" if needed > 0 else "")
                    )
        else:
            if verbose:
                print(f"  ✓ concluded        [{eid}]  winner={winner}")

        results.append(result)

    return results


def main(db_path: str = DEFAULT_DB) -> None:
    print(f"\n  Experiment Analysis  ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
    print(f"  {'─' * 58}")
    analyze_experiments(db_path, verbose=True)
    print()


if __name__ == "__main__":
    main()

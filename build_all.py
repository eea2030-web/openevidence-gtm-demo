"""
build_all.py  —  OpenEvidence GTM Intelligence Pipeline
--------------------------------------------------------
Stage order
───────────
  Part 0  Source Ingestion       (optional — runs only when
             data/source_packets.jsonl exists and is non-empty)
             Appends provenance-grounded questions to signals.csv.
             To add sources: populate data/source_packets.jsonl
             and run:  python3 scripts/ingest_sources.py

  Part 1  Demand Intelligence    (global clustering → JSON)
  Part 2  Doctor Claim Pages     (per-specialty clustering → HTML)
             ↑ INDEPENDENT of Part 1: reads signals.csv directly.
             Each page is built from ONLY that specialty's questions.
             Hard assertions abort the build on any contamination.
  Part 3  Campaign Generator     (email / DM / headlines → JSON + HTML)
  Part 4  QA / Repair Assets     (question matching, grammar, titles)
  Part 5  Doctor Pages           (per-doctor HTML + DB seeding + tracking)
  Part 6  Doctor Campaigns       (per-doctor multi-channel copy → JSON + HTML)
  Part 7  GTM Dashboard          (funnel metrics → HTML)

Usage (from repo root):
  python build_all.py

Then start the local tracking server:
  uvicorn app.server:app --port 8787 --reload
"""

import os
import sys
import time
import subprocess


def _ensure_deps() -> None:
    """
    Auto-install packages that are hard dependencies of the pipeline scripts
    but might be missing from the active environment.  Runs silently when all
    packages are already present; prints a one-line notice when it installs.
    """
    checks = [
        ("numpy",       "numpy"),
        ("pandas",      "pandas"),
        ("sklearn",     "scikit-learn"),
        ("dotenv",      "python-dotenv"),
        ("fastapi",     "fastapi"),
        ("uvicorn",     "uvicorn"),
    ]
    missing = []
    for mod, pkg in checks:
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)

    if missing:
        print(f"\n  [auto-install] Missing packages: {missing}")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "-q"] + missing,
            stdout=subprocess.DEVNULL,
        )
        print(f"  [auto-install] Done.\n")

# Optional pre-stage: ingest source packets into signals.csv
INGEST_SCRIPT  = "scripts/ingest_sources.py"
PACKETS_PATH   = "data/source_packets.jsonl"

STAGES = [
    ("Part 1  Demand Intelligence",  "scripts/demand_intelligence.py"),
    ("Part 2  Doctor Claim Pages",   "scripts/build_claim_pages.py"),
    ("Part 3  Campaign Generator",   "scripts/campaign_generator.py"),
    ("Part 4  QA / Repair Assets",   "scripts/repair_assets.py"),
    ("Part 5  Doctor Pages",         "scripts/build_doctor_pages.py"),
    ("Part 6  Doctor Campaigns",     "scripts/build_campaigns_doctor.py"),
    ("Part 7  GTM Dashboard",        "scripts/build_gtm_dashboard.py"),
    ("Part 8  Experiment Analysis",  "scripts/experiment_analysis.py"),
    ("Part 9  A/B Report",           "scripts/build_ab_report.py"),
]

OUTPUTS = [
    "gtm.db",
    "reports/demand_intelligence.json",
    "reports/campaigns.json",
    "reports/campaigns_summary.html",
    "reports/claim_pages/",
    "reports/doctor_index.html",
    "reports/doctor_pages/",
    "reports/campaigns_doctor.json",
    "reports/campaigns_doctor_summary.html",
    "reports/gtm_dashboard.html",
    "reports/ab_testing_summary.html",
]

LINE = "─" * 62


def run_stage(label: str, script: str) -> None:
    print(f"\n{LINE}")
    print(f"  {label}")
    print(f"  python {script}")
    print(LINE)

    t0     = time.time()
    result = subprocess.run([sys.executable, script])
    elapsed = time.time() - t0

    if result.returncode != 0:
        print(f"\n  ✗  FAILED  (exit code {result.returncode})")
        sys.exit(result.returncode)

    print(f"  ✓  Complete  ({elapsed:.1f}s)")


def main() -> None:
    _ensure_deps()

    print(f"\n{'═' * 62}")
    print("  OpenEvidence GTM Intelligence Pipeline")
    print(f"{'═' * 62}")

    os.makedirs("reports/claim_pages", exist_ok=True)

    # ── Initialise GTM SQLite DB (idempotent) ──────────────────────────────
    print(f"\n{LINE}")
    print("  DB Init  gtm.db")
    print(LINE)
    try:
        sys.path.insert(0, os.getcwd())
        from scripts.gtm_db import init_db
        init_db()
        print("  ✓  Complete")
    except Exception as exc:
        print(f"  ⚠  Could not initialise gtm.db: {exc}")

    # ── Part 0: optional source ingestion ─────────────────────────────────
    if os.path.exists(PACKETS_PATH) and os.path.getsize(PACKETS_PATH) > 0:
        run_stage("Part 0  Source Ingestion (optional)", INGEST_SCRIPT)
    else:
        print(f"\n  (Part 0 skipped — {PACKETS_PATH} not found or empty)")

    for label, script in STAGES:
        run_stage(label, script)

    print(f"\n{'═' * 62}")
    print("  Pipeline complete. Outputs:\n")
    for path in OUTPUTS:
        print(f"    {path}")

    print(f"\n  Open in browser:")
    print(f"    open reports/campaigns_summary.html")
    print(f"    open reports/claim_pages/")
    print(f"    open reports/doctor_index.html")
    print(f"    open reports/doctor_pages/")
    print(f"    open reports/campaigns_doctor_summary.html")
    print(f"    open reports/gtm_dashboard.html")
    print(f"    open reports/ab_testing_summary.html")

    print(f"\n  Start the local tracking server (in a separate terminal):")
    print(f"    uvicorn app.server:app --port 8787 --reload")
    print(f"\n  Then reload any doctor page in your browser to capture the")
    print(f"  first page_view event.  Click 'Claim your profile' to submit")
    print(f"  a lead.  Rebuild reports anytime:")
    print(f"    python3 scripts/build_gtm_dashboard.py")
    print(f"    python3 scripts/experiment_analysis.py   # check for winners")
    print(f"    python3 scripts/build_ab_report.py        # rebuild A/B report")
    print(f"{'═' * 62}\n")


if __name__ == "__main__":
    main()

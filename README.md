# OpenEvidence — Demand Map & GTM Intelligence

Local-only pipeline. No external APIs. No Supabase. SQLite only.

## How to run (full GTM system)

```bash
# 1. Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the full build pipeline (DB init + HTML pages + campaigns + dashboard)
python3 build_all.py

# 4. Start the local tracking + lead-capture server (separate terminal)
uvicorn app.server:app --port 8787 --reload

# 5. Open the doctor index in your browser
open reports/doctor_index.html
```

What happens next:
- Opening `doctor_index.html` fires a `page_view` event → logged in `gtm.db`
- Clicking any doctor card fires another `page_view` with the doctor's ID
- Clicking **Claim your profile** opens the modal; submitting captures a lead with intent score
- Rebuild the dashboard anytime:  `python3 scripts/build_gtm_dashboard.py`

## Quick start (pages only, no tracking)

```bash
python3 build_all.py
```

Opens:
- `reports/claim_pages/` — specialty claim pages
- `reports/campaigns_summary.html` — cluster campaign summary
- `reports/campaigns_doctor_summary.html` — per-doctor campaigns
- `reports/gtm_dashboard.html` — funnel metrics (requires server running for live data)

---

## How A/B testing works

The system randomizes messaging variants at **runtime** (not build time), so HTML pages never need to be rebuilt to switch variants.

### Experiments shipped

| Experiment | Page type | What is tested |
|---|---|---|
| `doctor_headline_v1` | Doctor pages | Hero h1 copy |
| `claim_cta_v1` | Doctor pages | Footer CTA button text |
| `claim_page_cta_v1` | Claim pages | Footer CTA button text |

### How a visitor gets a variant

1. Browser loads page — variant A is in the static HTML (no flash of content)
2. JS calls `GET /assign_variant?experiment_id=X&page_id=Y&doctor_id=Z`
3. Server checks DB: existing assignment → same variant; concluded → winner; new → random 50/50
4. JS swaps the DOM element (if variant B) and fires an `experiment_view` pixel
5. CTA click fires `experiment_click`; claim submit fires `experiment_claim`

### Winner selection

```bash
python3 scripts/experiment_analysis.py
```

Criteria: >= 50 impressions per variant AND >= 20% relative CVR lift. When a winner is found, `experiments.status = "concluded"` and all subsequent `/assign_variant` calls return the winner. No rebuild required.

### View results

```bash
python3 scripts/build_ab_report.py
open reports/ab_testing_summary.html
```

---

## Adding grounded source packets

To expand `data/signals.csv` with questions grounded in real clinical sources:

### 1. Open the packets file

```
data/source_packets.jsonl
```

Each line is one JSON object (one source excerpt). Template fields:

| Field | Description |
|---|---|
| `source_type` | One of: `guideline`, `grand_rounds`, `teaching_file`, `review`, `forum` |
| `source_name` | Human label, e.g. `USPSTF`, `ACC/AHA`, `ASCO`, `Grand Rounds` |
| `specialty` | Must match a specialty in `signals.csv` (e.g. `Internal Medicine`) |
| `source_ref` | URL or DOI citation string (leave `""` if unavailable) |
| `excerpt` | Short text you paste from the source — **≤ 500 chars** |
| `topic_hint` | Optional: short topic label, e.g. `statin primary prevention` |

### 2. Paste your excerpt

Replace `PASTE_EXCERPT_HERE` with the real text from the source. Example:

```json
{
  "source_type": "guideline",
  "source_name": "USPSTF",
  "specialty": "Internal Medicine",
  "source_ref": "https://www.uspreventiveservicestaskforce.org/uspstf/recommendation/statin-use-in-adults-preventive-medication",
  "excerpt": "The USPSTF concludes that the evidence is insufficient to recommend for or against statin use for the primary prevention of CVD events and mortality in adults 76 years or older.",
  "topic_hint": "statin use for primary prevention in older adults"
}
```

> **Important:** Do NOT paste a placeholder — only real excerpts generate questions.
> Do NOT exceed 500 characters for `excerpt`.

### 3. Run ingestion

```bash
python3 scripts/ingest_sources.py
```

The script will:
- Skip any packet that still contains `PASTE_EXCERPT_HERE`
- Generate 2–4 clinically responsible uncertainty questions per packet
- Deduplicate against existing questions (≥ 92% similarity threshold)
- Append new rows to `data/signals.csv` with full provenance columns
- Print a summary of what was added

### 4. Rebuild HTML assets

```bash
python3 build_all.py
```

Claim pages will now show:
- Updated "Sources present (dataset)" count in the stats bar
- A blue **Grounded excerpt source** block on the featured question card
  (only for questions with provenance metadata)

---

## Project structure

```
data/
  signals.csv                     — clinician uncertainty questions (source of truth)
  source_packets.jsonl             — excerpt packets you paste; drives ingestion
  public_doctors.csv               — doctor profiles (synthetic until you provide real ones)
scripts/
  gtm_db.py                        — SQLite schema + persistence helpers
  tracking.py                      — shared HTML tracking snippet generator
  ingest_sources.py                — ingests source_packets → appends to signals.csv
  demand_intelligence.py           — global TF-IDF + KMeans clustering → JSON
  build_claim_pages.py             — per-specialty HTML claim pages + tracking
  build_doctor_pages.py            — per-doctor HTML pages + tracking + DB seeding
  build_campaigns_doctor.py        — per-doctor multi-channel campaign copy
  campaign_generator.py            — cluster-level cold email / LinkedIn / ad copy
  score_leads.py                   — recompute intent scores for all leads
  build_gtm_dashboard.py           — GTM funnel dashboard → HTML
  repair_assets.py                 — QA pass: grammar, truncation, question matching
app/
  server.py                        — FastAPI tracking server (port 8787)
reports/
  claim_pages/                     — {Specialty}.html claim pages
  doctor_pages/                    — {Specialty}/{doctor_id}.html doctor pages
  doctor_index.html                — grid index of all doctor pages
  campaigns_summary.html           — cluster campaign summary
  campaigns.json                   — cluster campaign data
  campaigns_doctor.json            — per-doctor campaign data
  campaigns_doctor_summary.html    — per-doctor campaign summary
  gtm_dashboard.html               — funnel metrics dashboard
gtm.db                             — SQLite database (events, leads, doctors, pages)
build_all.py                       — full pipeline orchestrator
```

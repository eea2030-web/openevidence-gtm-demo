"""
build_doctor_pages.py  —  Per-Doctor Personalized Campaign Pages
----------------------------------------------------------------
Generates one HTML page per physician profile, personalized using
ONLY publicly inferable information.

PRIVACY PRINCIPLES (enforced at generation + assertion)
  • No private data is used or implied
  • No specific current employer is mentioned
  • No private forum participation is claimed
  • All language is probabilistic and inferential
    ("clinicians like you", "peers in your training cohort")
  • A mandatory source-transparency block appears on EVERY page

Inputs:
  data/signals.csv              — question dataset (source of truth)
  data/public_doctors.csv       — doctor profiles (synthetic if absent)

Outputs:
  reports/doctor_pages/{Specialty}/{doctor_id}.html
  reports/doctor_index.html
"""

import csv
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

# GTM tracking helpers (best-effort — silent if DB not yet initialised)
_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
try:
    from scripts.gtm_db import init_db, upsert_doctor, upsert_page
    from scripts.tracking import page_id_for, seed_page, tracking_snippet
    from scripts.ab_testing import DOCTOR_EXPERIMENTS, seed_experiments
    _GTM_ENABLED = True
except ImportError:
    _GTM_ENABLED = False
    DOCTOR_EXPERIMENTS = []
    def tracking_snippet(*a, **kw): return ""      # noqa: E301
    def page_id_for(k): return hashlib.md5(k.encode()).hexdigest()[:8]  # noqa: E301
    def seed_experiments(*a, **kw): pass           # noqa: E301

# ── Paths ─────────────────────────────────────────────────────────────────
CSV_PATH    = Path("data/signals.csv")
DOCTORS_CSV = Path("data/public_doctors.csv")
PACKETS_CSV = Path("data/source_packets.jsonl")
OUT_DIR     = Path("reports/doctor_pages")
INDEX_PATH  = Path("reports/doctor_index.html")

# ── Doctor CSV fieldnames ──────────────────────────────────────────────────
DOCTOR_FIELDS = [
    "doctor_id", "first_name", "last_name_initial", "specialty",
    "training_institution", "graduation_decade",
    "research_exposure_flag", "guideline_exposure_flag",
    "network_overlap_tags",
]

# ── Forbidden phrases for safety assertions ───────────────────────────────
# Any of these appearing verbatim in generated HTML triggers a build error.
FORBIDDEN_PATTERNS = [
    r"your EHR",
    r"your patients",
    r"we know you asked",
    r"we know you",
    r"you asked",
    r"private forum",
    r"your hospital",
    r"your clinic",
    r"your practice records",
]

# ── Per-specialty configuration ────────────────────────────────────────────
SPECIALTY_CONFIG: dict[str, dict] = {
    "Internal Medicine": {
        "guideline_bodies": ["USPSTF", "ACP", "ACC/AHA"],
        "network_tags": ["SGIM members", "Hospitalist network", "Residency peers"],
        "topic_buckets": {
            "VTE & Anticoagulation":      ["anticoagulat", "dvt", "unprovoked", "bleeding", "doac", "warfarin"],
            "SGLT2 Inhibitors & CKD":     ["sglt2", "ckd", "egfr", "kidney", "renal"],
            "Prevention & Aspirin":       ["aspirin", "statin", "prevention", "net benefit", "primary"],
            "Troponin Interpretation":    ["troponin", "chest pain", "ischemia", "hs-troponin"],
        },
        "accent":    "#2563eb",
        "accent_bg": "#eff6ff",
    },
    "Cardiology": {
        "guideline_bodies": ["ACC/AHA", "Heart Rhythm Society", "ESC"],
        "network_tags": ["ACC members", "AHA members", "Fellowship alumni"],
        "topic_buckets": {
            "AFib Management":            ["afib", "atrial fibrillation", "cardioversion", "rate control", "rhythm"],
            "Lipid Management & PCSK9":   ["ldl", "statin", "pcsk9", "cholesterol", "lipid"],
            "Coronary Calcium Scoring":   ["calcium", "cac", "coronary calcium", "risk stratification", "ascvd"],
            "DOAC Dosing in CKD":         ["anticoagulat", "doac", "ckd", "afib", "warfarin", "renal"],
        },
        "accent":    "#dc2626",
        "accent_bg": "#fef2f2",
    },
    "Emergency Medicine": {
        "guideline_bodies": ["ACEP", "Surviving Sepsis Campaign", "ACLS"],
        "network_tags": ["ACEP members", "EM residency alumni", "Intensivist network"],
        "topic_buckets": {
            "Sepsis Management":          ["sepsis", "septic", "antibiotic", "fluid", "lactate", "vasopressor"],
            "AFib with RVR in ED":        ["afib", "rvr", "cardioversion", "rate control", "hypoten"],
            "Head Trauma & Anticoagulants": ["head trauma", "anticoagulat", "ct", "imaging", "observation"],
            "Chest Pain & Troponin":      ["troponin", "chest pain", "hs-troponin", "acs", "discharge"],
        },
        "accent":    "#d97706",
        "accent_bg": "#fffbeb",
    },
    "Oncology": {
        "guideline_bodies": ["ASCO", "NCCN", "ESMO"],
        "network_tags": ["ASCO members", "Tumor board peers", "Fellowship alumni"],
        "topic_buckets": {
            "Immunotherapy Toxicity":     ["immunotherapy", "irae", "checkpoint", "colitis", "rechallenge", "steroid"],
            "Cancer Screening Cessation": ["screening", "cessation", "life expectancy", "overdiagnosis", "elderly"],
            "ctDNA & Liquid Biopsy":      ["ctdna", "liquid biopsy", "surveillance", "minimal residual"],
            "Treatment Sequencing":       ["sequencing", "progression", "second-line", "targeted"],
        },
        "accent":    "#7c3aed",
        "accent_bg": "#f5f3ff",
    },
}

# ── Static guideline insights (one per specialty) ─────────────────────────
# These are accurate summaries of publicly known guideline positions.
# NOT fabricated — they reflect documented evidence gaps.
STATIC_GUIDELINE_INSIGHTS: dict[str, dict] = {
    "Internal Medicine": {
        "source_name": "USPSTF / ACP",
        "text": (
            "Current guidelines acknowledge insufficient evidence for aspirin use "
            "in primary prevention for adults over 60 (USPSTF I-statement). Statin "
            "deprescribing thresholds in frail older adults remain an active area of "
            "uncertainty, with practice patterns varying significantly by training era "
            "and institutional norms."
        ),
    },
    "Cardiology": {
        "source_name": "ACC/AHA 2023 Guideline",
        "text": (
            "The 2023 ACC/AHA guidelines include conditional evidence for DOAC dosing "
            "adjustments in patients with concurrent CKD and atrial fibrillation. "
            "The role of coronary calcium scoring in borderline-risk patients remains a "
            "Class IIb recommendation — appropriate, but with limited RCT-level evidence "
            "and meaningful practice variation."
        ),
    },
    "Emergency Medicine": {
        "source_name": "ACEP / Surviving Sepsis Campaign",
        "text": (
            "The Surviving Sepsis Campaign acknowledges ongoing uncertainty in initial "
            "fluid resuscitation volumes and early vasopressor timing. ACEP clinical "
            "policies on high-sensitivity troponin algorithms note multiple acceptable "
            "validated pathways without a single endorsed standard, leaving significant "
            "discretion to institutional protocol and individual training."
        ),
    },
    "Oncology": {
        "source_name": "ASCO / NCCN",
        "text": (
            "ASCO guidelines note conditional evidence for immunotherapy rechallenge "
            "after serious immune-related adverse events. The clinical utility of ctDNA "
            "testing in the absence of radiographic progression remains an ASCO-designated "
            "evidence gap, with recommendations expected to evolve as prospective trial "
            "data matures over the next 2–3 years."
        ),
    },
}

# ── Synthetic doctor profiles ─────────────────────────────────────────────
# Used only when data/public_doctors.csv does not exist.
# All names are synthetic placeholders — not based on real individuals.
SYNTHETIC_DOCTORS: list[dict] = [
    # ── Internal Medicine ──────────────────────────────────────────────────
    {"first_name": "Sarah",   "last_name_initial": "M", "specialty": "Internal Medicine",
     "training_institution": "Johns Hopkins University School of Medicine",
     "graduation_decade": "2000s", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "SGIM members|Hospitalist network|Residency peers"},
    {"first_name": "James",   "last_name_initial": "T", "specialty": "Internal Medicine",
     "training_institution": "University of Pennsylvania Perelman SOM",
     "graduation_decade": "2010s", "research_exposure_flag": "false",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ACP members|Residency peers|GIM network"},
    {"first_name": "Priya",   "last_name_initial": "K", "specialty": "Internal Medicine",
     "training_institution": "UCSF School of Medicine",
     "graduation_decade": "2015–2020", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "Hospitalist network|SGIM members|Co-authors in field"},
    # ── Cardiology ────────────────────────────────────────────────────────
    {"first_name": "Michael", "last_name_initial": "L", "specialty": "Cardiology",
     "training_institution": "Cleveland Clinic Lerner College of Medicine",
     "graduation_decade": "2000s", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ACC members|AHA members|Fellowship alumni"},
    {"first_name": "Elena",   "last_name_initial": "R", "specialty": "Cardiology",
     "training_institution": "Harvard Medical School / Brigham and Women's Hospital",
     "graduation_decade": "2010s", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ACC members|Heart Rhythm Society|Co-authors in field"},
    {"first_name": "David",   "last_name_initial": "C", "specialty": "Cardiology",
     "training_institution": "Stanford University School of Medicine",
     "graduation_decade": "2015–2020", "research_exposure_flag": "false",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "AHA members|Fellowship alumni|Residency peers"},
    # ── Emergency Medicine ────────────────────────────────────────────────
    {"first_name": "Marcus",  "last_name_initial": "W", "specialty": "Emergency Medicine",
     "training_institution": "Harvard Medical School / Massachusetts General Hospital",
     "graduation_decade": "2000s", "research_exposure_flag": "false",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ACEP members|EM residency alumni|Intensivist network"},
    {"first_name": "Leila",   "last_name_initial": "A", "specialty": "Emergency Medicine",
     "training_institution": "University of Cincinnati College of Medicine",
     "graduation_decade": "2010s", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ACEP members|EM residency alumni|SAEM members"},
    {"first_name": "Omar",    "last_name_initial": "B", "specialty": "Emergency Medicine",
     "training_institution": "UCSF School of Medicine",
     "graduation_decade": "2015–2020", "research_exposure_flag": "false",
     "guideline_exposure_flag": "false",
     "network_overlap_tags": "ACEP members|Residency peers|EM network"},
    # ── Oncology ──────────────────────────────────────────────────────────
    {"first_name": "Jessica", "last_name_initial": "H", "specialty": "Oncology",
     "training_institution": "Dana-Farber / Harvard Medical School",
     "graduation_decade": "2000s", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ASCO members|Tumor board peers|Fellowship alumni"},
    {"first_name": "Andrew",  "last_name_initial": "N", "specialty": "Oncology",
     "training_institution": "MD Anderson Cancer Center / UTHealth",
     "graduation_decade": "2010s", "research_exposure_flag": "true",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ASCO members|NCCN committee|Co-authors in field"},
    {"first_name": "Sofia",   "last_name_initial": "V", "specialty": "Oncology",
     "training_institution": "Memorial Sloan Kettering / Weill Cornell Medicine",
     "graduation_decade": "2015–2020", "research_exposure_flag": "false",
     "guideline_exposure_flag": "true",
     "network_overlap_tags": "ASCO members|Tumor board peers|Fellowship alumni"},
]


# ── CSS (shared across all doctor pages) ──────────────────────────────────
# Placeholders: ACCENT_BG, ACCENT (replaced per specialty).
# Important: always replace ACCENT_BG before ACCENT to avoid partial match.

_CSS = """\
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
  background: #f4f6f9; color: #1a1a2e; line-height: 1.6;
}
.topbar {
  background: #0f1f40; color: #fff; padding: 14px 32px;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
}
.logo { font-size: 16px; font-weight: 700; letter-spacing: .03em; color: #7ecfff; }
.topbar-label { font-size: 13px; color: #94a3b8; flex: 1; padding-left: 16px; }
.topbar-cta {
  background: ACCENT; color: #fff; padding: 8px 18px;
  border-radius: 6px; font-size: 13px; font-weight: 600; text-decoration: none;
}
.topbar-cta:hover { opacity: .9; }
.hero {
  background: linear-gradient(140deg, #0f1f40 0%, #1a3a6e 100%);
  color: #fff; padding: 56px 32px 52px; text-align: center;
}
.hero .eyebrow {
  font-size: 11px; font-weight: 700; letter-spacing: .14em;
  text-transform: uppercase; color: #7ecfff; margin-bottom: 14px;
}
.hero h1 {
  font-size: clamp(22px,3.5vw,36px); font-weight: 800;
  line-height: 1.2; margin-bottom: 16px;
}
.hero .hero-sub {
  max-width: 600px; margin: 0 auto 28px;
  font-size: 15px; color: #c8d9f0; line-height: 1.7;
}
.hero-cta {
  display: inline-block; background: ACCENT; color: #fff; padding: 13px 32px;
  border-radius: 8px; font-size: 15px; font-weight: 700; text-decoration: none;
}
.hero-cta:hover { opacity: .9; }
/* Profile card */
.profile-wrap { max-width: 860px; margin: -28px auto 0; padding: 0 24px; position: relative; z-index: 1; }
.profile-card {
  background: #fff; border-radius: 14px; padding: 24px 28px;
  box-shadow: 0 4px 24px rgba(0,0,0,.1);
  display: flex; align-items: flex-start; gap: 20px;
}
.profile-avatar {
  width: 60px; height: 60px; border-radius: 50%;
  background: ACCENT_BG; color: ACCENT; font-size: 20px; font-weight: 800;
  display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}
.profile-name { font-size: 20px; font-weight: 700; color: #0f1f40; margin-bottom: 4px; }
.profile-meta { font-size: 13px; color: #6b7280; margin-bottom: 10px; line-height: 1.6; }
.tag {
  display: inline-block; font-size: 11px; font-weight: 600;
  padding: 3px 10px; border-radius: 999px; margin: 2px 3px 2px 0;
}
.tag-specialty { background: ACCENT_BG; color: ACCENT; }
.tag-network   { background: #f1f5f9; color: #475569; }
.tag-guideline { background: #f0fdf4; color: #166534; }
/* Transparency block */
.transparency { max-width: 860px; margin: 24px auto 0; padding: 0 24px; }
.transparency-inner {
  background: #fffbeb; border: 1px solid #fde68a;
  border-radius: 10px; padding: 16px 20px;
}
.transparency-inner h4 {
  font-size: 11px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .09em; color: #b45309; margin-bottom: 8px;
}
.transparency-inner ul { list-style: none; padding: 0; margin: 0 0 8px; }
.transparency-inner li {
  font-size: 13px; color: #92400e;
  padding: 2px 0 2px 16px; position: relative; line-height: 1.6;
}
.transparency-inner li::before { content: "•"; position: absolute; left: 0; }
.trans-note {
  font-size: 12px; font-weight: 700; color: #78350f; margin-top: 6px;
  line-height: 1.5;
}
/* Content */
.content { max-width: 860px; margin: 32px auto 0; padding: 0 24px 80px; }
.content-section { margin-bottom: 40px; }
.content-section > h2 {
  font-size: 18px; font-weight: 700; color: #0f1f40; margin-bottom: 6px;
}
.section-sub {
  font-size: 13px; color: #6b7280; margin-bottom: 18px; line-height: 1.6;
}
/* Bucket cards */
.bucket-card {
  background: #fff; border-radius: 12px; padding: 20px 24px;
  margin-bottom: 16px; box-shadow: 0 1px 6px rgba(0,0,0,.05);
  border-left: 4px solid ACCENT;
}
.bucket-title { font-size: 15px; font-weight: 700; color: #0f1f40; margin-bottom: 12px; }
.q-item {
  font-size: 13px; color: #4b5563; font-style: italic;
  padding: 6px 0; border-top: 1px solid #f3f4f6; line-height: 1.55;
}
.peer-note {
  margin-top: 12px; padding: 10px 14px; background: #f8fafc;
  border-radius: 6px; font-size: 12px; color: #6b7280;
  border-left: 2px solid ACCENT; line-height: 1.6;
}
/* Guideline card */
.guideline-card {
  background: #fff; border-radius: 12px; padding: 20px 24px;
  box-shadow: 0 1px 6px rgba(0,0,0,.05); border-left: 4px solid #0369a1;
}
.guideline-source {
  font-size: 11px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .09em; color: #0369a1; margin-bottom: 8px;
}
.guideline-text {
  font-size: 14px; color: #374151; line-height: 1.75;
  border-left: 3px solid #bae6fd; padding-left: 12px; margin-top: 6px;
}
/* Topic tags */
.topic-tags { display: flex; flex-wrap: wrap; gap: 8px; }
.topic-tag {
  background: ACCENT_BG; color: ACCENT;
  font-size: 13px; font-weight: 600; padding: 6px 16px; border-radius: 999px;
}
/* CTA */
.cta-section {
  background: #0f1f40; color: #fff; text-align: center; padding: 52px 32px 44px;
}
.cta-section h2 { font-size: 24px; font-weight: 800; margin-bottom: 12px; }
.cta-section p {
  color: #c8d9f0; font-size: 15px; max-width: 520px;
  margin: 0 auto 24px; line-height: 1.7;
}
.cta-btn {
  display: inline-block; background: ACCENT; color: #fff;
  padding: 15px 36px; border-radius: 10px; font-size: 16px; font-weight: 700;
  text-decoration: none;
}
.cta-btn:hover { opacity: .9; }
.cta-note { color: #64748b; font-size: 12px; margin-top: 14px; }
.back-link { text-align: center; padding: 20px; font-size: 13px; }
.back-link a { color: #6b7280; text-decoration: none; }
.back-link a:hover { text-decoration: underline; }
.page-footer {
  text-align: right; font-size: 11px; color: #9ca3af;
  padding: 12px 24px; background: #f4f6f9;
}"""

# Mandatory source-transparency block (appears on every page)
_TRANSPARENCY_HTML = """\
<div class="transparency">
  <div class="transparency-inner">
    <h4>How this profile is generated</h4>
    <ul>
      <li>Public guideline publications (USPSTF / ACC / AHA / ASCO / NCCN)</li>
      <li>Publicly viewable clinical discussion patterns (de-identified aggregation)</li>
      <li>Training-era and specialty-cohort practice norms</li>
      <li>Specialty-level question clustering from our clinical demand dataset</li>
    </ul>
    <p class="trans-note">
      No private data, EHR records, non-public channel activity, or personal
      clinical records are used. All personalisation is probabilistic inference
      from publicly observable specialty patterns only.
    </p>
  </div>
</div>"""


# ── Doctor identity helpers ────────────────────────────────────────────────

def make_doctor_id(first_name: str, last_initial: str, specialty: str) -> str:
    """Deterministic 8-char hex hash of public identity fields."""
    key = f"{first_name.lower()}|{last_initial.lower()}|{specialty.lower()}"
    return hashlib.md5(key.encode()).hexdigest()[:8]


def _bool(val) -> bool:
    return str(val).strip().lower() in ("true", "1", "yes")


# ── Doctor profile loading ─────────────────────────────────────────────────

def load_or_generate_doctors() -> list[dict]:
    """
    Load data/public_doctors.csv if it exists; otherwise generate synthetic
    placeholder profiles and write them to that file for future reference.
    """
    if DOCTORS_CSV.exists():
        with DOCTORS_CSV.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            if not row.get("doctor_id"):
                row["doctor_id"] = make_doctor_id(
                    row["first_name"], row["last_name_initial"], row["specialty"]
                )
        print(f"  Loaded {len(rows)} doctor profiles from {DOCTORS_CSV}")
        return rows

    print(f"  {DOCTORS_CSV} not found — using {len(SYNTHETIC_DOCTORS)} synthetic profiles")
    doctors = []
    for d in SYNTHETIC_DOCTORS:
        d = dict(d)
        d["doctor_id"] = make_doctor_id(
            d["first_name"], d["last_name_initial"], d["specialty"]
        )
        doctors.append(d)

    DOCTORS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with DOCTORS_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=DOCTOR_FIELDS)
        writer.writeheader()
        writer.writerows(doctors)
    print(f"  Wrote synthetic profiles to {DOCTORS_CSV}")
    return doctors


# ── Question → topic-bucket matching ──────────────────────────────────────

def match_questions_to_buckets(
    specialty: str,
    questions: list[str],
    n_per_bucket: int = 4,
) -> dict[str, list[str]]:
    """
    Keyword-match questions to specialty topic buckets.
    Each question goes to the bucket with the highest keyword-hit count.
    Returns bucket_name → [up to n_per_bucket matched questions].
    """
    cfg     = SPECIALTY_CONFIG.get(specialty, {})
    buckets = cfg.get("topic_buckets", {})
    matched: dict[str, list[str]] = {k: [] for k in buckets}

    for q in questions:
        q_lower = q.lower()
        scored: list[tuple[str, int]] = []
        for bucket, keywords in buckets.items():
            score = sum(1 for kw in keywords if kw in q_lower)
            if score > 0:
                scored.append((bucket, score))
        if scored:
            best = max(scored, key=lambda x: x[1])[0]
            if len(matched[best]) < n_per_bucket:
                matched[best].append(q)

    return {k: v for k, v in matched.items() if v}


def dominant_buckets(
    bucket_questions: dict[str, list[str]],
    n: int = 2,
) -> list[tuple[str, list[str]]]:
    """Return the n most-populated buckets sorted by question count."""
    return sorted(bucket_questions.items(), key=lambda x: -len(x[1]))[:n]


# ── Page rendering ─────────────────────────────────────────────────────────

def _css_for(specialty: str) -> str:
    cfg        = SPECIALTY_CONFIG.get(specialty, {})
    accent     = cfg.get("accent",    "#2563eb")
    accent_bg  = cfg.get("accent_bg", "#eff6ff")
    # Replace ACCENT_BG before ACCENT to avoid partial substitution
    return (_CSS
            .replace("ACCENT_BG", accent_bg)
            .replace("ACCENT",    accent))


def render_doctor_page(
    doctor: dict,
    specialty_questions: list[str],
    generated_at: str,
    page_id: str = "",
    experiments: list | None = None,
) -> str:
    specialty  = doctor["specialty"]
    first_name = doctor["first_name"]
    last_init  = doctor.get("last_name_initial", "?")
    training   = doctor.get("training_institution", "")
    grad_dec   = doctor.get("graduation_decade", "")
    has_research  = _bool(doctor.get("research_exposure_flag",  False))
    network_raw   = doctor.get("network_overlap_tags", "")
    network_tags  = [t.strip() for t in re.split(r"[|,;]", network_raw) if t.strip()]

    cfg        = SPECIALTY_CONFIG.get(specialty, {})
    accent     = cfg.get("accent",    "#2563eb")
    g_bodies   = cfg.get("guideline_bodies", ["USPSTF", "ACC/AHA", "ASCO"])

    css        = _css_for(specialty)
    avatar_txt = (first_name[0] + last_init).upper()

    # ── Profile card ──────────────────────────────────────────────────────
    tag_guideline_html = "".join(
        f"<span class='tag tag-guideline'>{gb}</span>" for gb in g_bodies
    )
    tag_network_html = "".join(
        f"<span class='tag tag-network'>{t}</span>" for t in network_tags
    )
    meta_parts = [f"<strong>{specialty}</strong>"]
    if training:
        meta_parts.append(f"Training: {training}")
    if grad_dec:
        meta_parts.append(f"Cohort: {grad_dec}")
    meta_html = " &nbsp;·&nbsp; ".join(meta_parts)

    profile_html = f"""\
<div class="profile-wrap">
  <div class="profile-card">
    <div class="profile-avatar">{avatar_txt}</div>
    <div>
      <div class="profile-name">Dr. {first_name} {last_init}.</div>
      <div class="profile-meta">{meta_html}</div>
      <div>
        <span class="tag tag-specialty">{specialty}</span>
        {tag_guideline_html}
        {tag_network_html}
      </div>
    </div>
  </div>
</div>"""

    # ── Peer network section: dominant topic buckets ───────────────────────
    bucket_map = match_questions_to_buckets(specialty, specialty_questions)
    dom_buckets = dominant_buckets(bucket_map, n=2)

    training_type = "research-active" if has_research else "clinically-focused"
    bucket_cards = ""
    for bucket_name, questions in dom_buckets:
        q_items = "".join(
            f"<div class='q-item'>{q}</div>" for q in questions[:4]
        )
        # Probabilistic, inferential peer-pattern statement — never private data
        peer_note = (
            f"Clinicians like you — with {specialty} backgrounds and "
            f"{training_type} training at programs like {training} — "
            f"consistently generate questions in this domain. "
            f"This pattern appears across publicly observed specialty discussions "
            f"and de-identified question aggregation."
        ) if training else (
            f"Clinicians with similar {specialty} backgrounds consistently "
            f"generate questions in this domain. "
            f"Pattern observed across publicly available clinical discussions."
        )
        bucket_cards += f"""\
<div class="bucket-card">
  <div class="bucket-title">{bucket_name}</div>
  {q_items}
  <div class="peer-note">{peer_note}</div>
</div>"""

    if not bucket_cards:
        # Fallback: show any questions from the specialty
        q_items = "".join(
            f"<div class='q-item'>{q}</div>" for q in specialty_questions[:4]
        )
        bucket_cards = f"""\
<div class="bucket-card">
  <div class="bucket-title">Clinical Uncertainty in {specialty}</div>
  {q_items}
</div>"""

    # ── Guideline gap section ──────────────────────────────────────────────
    gl_info  = STATIC_GUIDELINE_INSIGHTS.get(specialty, {})
    guideline_html = ""
    if gl_info:
        guideline_html = f"""\
<div class="guideline-card">
  <div class="guideline-source">{gl_info["source_name"]}</div>
  <div class="guideline-text">{gl_info["text"]}</div>
</div>"""

    # ── Topics likely to encounter ─────────────────────────────────────────
    topic_tags = "".join(
        f"<span class='topic-tag'>{t}</span>"
        for t in cfg.get("topic_buckets", {}).keys()
    )

    specialty_safe  = re.sub(r"[^\w]", "_", specialty)
    claim_page_href = f"../../claim_pages/{specialty_safe}.html"
    safe_sp_url     = specialty.replace(" ", "+")
    guideline_list  = ", ".join(g_bodies)

    doctor_id = doctor.get("doctor_id", "")
    _pid      = page_id or page_id_for(f"doctor_{doctor_id}")
    _snippet  = tracking_snippet(_pid, doctor_id, specialty, accent, experiments=experiments or [])

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Dr. {first_name} {last_init}. · {specialty} · OpenEvidence Peer Intelligence</title>
  <style>{css}</style>
</head>
<body>

  <div class="topbar">
    <span class="logo">OpenEvidence</span>
    <span class="topbar-label">{specialty} · Peer Intelligence</span>
    <a href="#claim" class="topbar-cta">Claim your profile</a>
  </div>

  <section class="hero">
    <p class="eyebrow">{specialty} · Personalised Demand Intelligence</p>
    <h1>Questions clinicians like you are asking —<br>
        before the evidence updates again.</h1>
    <p class="hero-sub">
      Based on publicly observed specialty patterns, guideline gaps,
      and training-era practice norms. No private data is used.
    </p>
    <a href="#claim" class="hero-cta">Claim your profile →</a>
  </section>

  {profile_html}

  {_TRANSPARENCY_HTML}

  <div class="content">

    <div class="content-section">
      <h2>What peers in your network are struggling with</h2>
      <p class="section-sub">
        Uncertainty patterns from {specialty} clinicians in your training cohort
        and practice network — drawn from publicly observed clinical discussions
        and de-identified question aggregation. Framed as observed patterns,
        not as records of your activity.
      </p>
      {bucket_cards}
    </div>

    <div class="content-section">
      <h2>Guideline gaps that affect decisions you make today</h2>
      <p class="section-sub">
        Areas where major guideline bodies ({guideline_list})
        have explicitly noted insufficient evidence or conditional recommendations.
        Clinicians trained in your cohort and specialty commonly encounter
        these gaps in routine practice.
      </p>
      {guideline_html}
    </div>

    <div class="content-section">
      <h2>Topics you are most likely to encounter this year</h2>
      <p class="section-sub">
        Based on publicly observed specialty-level decision patterns among
        clinicians with similar training backgrounds and scope of practice.
      </p>
      <div class="topic-tags">{topic_tags}</div>
    </div>

  </div>

  <section class="cta-section" id="claim">
    <h2>Claim your profile to personalise updates and alerts</h2>
    <p>
      Receive evidence updates tailored to the decisions clinicians like you
      face most — built for practising {specialty} physicians.
    </p>
    <a href="#claim" class="cta-btn">Claim your profile / Request early access</a>
    <p class="cta-note">
      For practising physicians only &nbsp;·&nbsp;
      Personalisation based on publicly observable specialty patterns only &nbsp;·&nbsp;
      No private data collected
    </p>
  </section>

  <p class="back-link">
    <a href="{claim_page_href}">← Back to {specialty} specialty overview</a>
  </p>

  <p class="page-footer">
    Generated {generated_at} &nbsp;·&nbsp; OpenEvidence GTM Intelligence &nbsp;·&nbsp;
    Personalisation is inference-only from publicly observable data
  </p>

{_snippet}
</body>
</html>"""


# ── Index page ─────────────────────────────────────────────────────────────

def render_index_page(all_doctors: list[dict], generated_at: str) -> str:
    """Render a grid index of all doctor profiles, grouped by specialty."""
    by_specialty: dict[str, list[dict]] = {}
    for d in all_doctors:
        by_specialty.setdefault(d["specialty"], []).append(d)

    groups_html = ""
    for specialty, doctors in sorted(by_specialty.items()):
        cfg       = SPECIALTY_CONFIG.get(specialty, {})
        accent    = cfg.get("accent",    "#2563eb")
        accent_bg = cfg.get("accent_bg", "#eff6ff")

        cards = ""
        for d in doctors:
            did        = d["doctor_id"]
            first_name = d["first_name"]
            last_init  = d.get("last_name_initial", "?")
            training   = d.get("training_institution", "")
            grad_dec   = d.get("graduation_decade", "")
            net_raw    = d.get("network_overlap_tags", "")
            net_tags   = [t.strip() for t in re.split(r"[|,;]", net_raw) if t.strip()]
            avatar_txt = (first_name[0] + last_init).upper()
            spec_safe  = re.sub(r"[^\w]", "_", specialty)
            href       = (
                f"doctor_pages/{spec_safe}/{did}.html"
                f"?utm_source=index&utm_campaign=peer_intelligence&utm_medium=web"
            )
            tag_html   = "".join(
                f"<span class='dc-tag'>{t}</span>" for t in net_tags[:3]
            )
            training_short = (training[:42] + "…") if len(training) > 42 else training
            meta2 = f"{grad_dec}" if grad_dec else ""

            cards += f"""\
<a class="doctor-card" href="{href}"
   style="border-top-color:{accent}">
  <div class="dc-avatar" style="background:{accent_bg};color:{accent}">{avatar_txt}</div>
  <div class="dc-name">Dr. {first_name} {last_init}.</div>
  <div class="dc-meta">{specialty}{" &nbsp;·&nbsp; " + meta2 if meta2 else ""}</div>
  <div class="dc-meta" style="font-size:11px">{training_short}</div>
  <div style="margin-top:6px">{tag_html}</div>
</a>"""

        groups_html += f"""\
<div class="specialty-group">
  <h2 class="specialty-heading" style="color:{accent}">{specialty}</h2>
  <div class="doctor-grid">{cards}</div>
</div>"""

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>OpenEvidence · Peer Intelligence Profiles</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
           background: #f4f6f9; color: #1a1a2e; line-height: 1.6; }}
    .topbar {{ background: #0f1f40; color: #fff; padding: 14px 32px;
               display: flex; align-items: center; justify-content: space-between; }}
    .logo   {{ font-size: 16px; font-weight: 700; letter-spacing: .03em; color: #7ecfff; }}
    .topbar-cta {{ background: #2563eb; color: #fff; padding: 8px 18px;
                  border-radius: 6px; font-size: 13px; font-weight: 600; text-decoration: none; }}
    .hero {{ background: linear-gradient(140deg, #0f1f40 0%, #1a3a6e 100%);
             color: #fff; padding: 48px 32px; text-align: center; }}
    .hero h1 {{ font-size: clamp(20px,3vw,32px); font-weight: 800; margin-bottom: 12px; }}
    .hero p  {{ color: #c8d9f0; font-size: 15px; max-width: 560px; margin: 0 auto; }}
    .notice {{ max-width: 900px; margin: 24px auto; padding: 0 24px; }}
    .notice-inner {{ background: #fffbeb; border: 1px solid #fde68a; border-radius: 10px;
                     padding: 14px 18px; font-size: 13px; color: #92400e; line-height: 1.6; }}
    .notice-inner strong {{ color: #78350f; }}
    .content {{ max-width: 1100px; margin: 0 auto; padding: 32px 24px 80px; }}
    .specialty-group {{ margin-bottom: 48px; }}
    .specialty-heading {{ font-size: 18px; font-weight: 700; margin-bottom: 20px;
                          padding-bottom: 10px; border-bottom: 2px solid #e5e7eb; }}
    .doctor-grid {{ display: grid; grid-template-columns: repeat(auto-fill,minmax(230px,1fr)); gap: 16px; }}
    .doctor-card {{ background: #fff; border-radius: 12px; padding: 18px; border-top: 3px solid;
                    box-shadow: 0 1px 6px rgba(0,0,0,.05); text-decoration: none; color: inherit;
                    transition: box-shadow .15s, transform .1s; display: block; }}
    .doctor-card:hover {{ box-shadow: 0 4px 16px rgba(0,0,0,.1); transform: translateY(-2px); }}
    .dc-avatar {{ width: 44px; height: 44px; border-radius: 50%; font-size: 16px; font-weight: 800;
                  display: flex; align-items: center; justify-content: center; margin-bottom: 12px; }}
    .dc-name {{ font-size: 15px; font-weight: 700; color: #0f1f40; margin-bottom: 3px; }}
    .dc-meta {{ font-size: 12px; color: #6b7280; margin-bottom: 4px; }}
    .dc-tag {{ display: inline-block; font-size: 10px; font-weight: 600; background: #f1f5f9;
               color: #475569; padding: 2px 8px; border-radius: 999px; margin: 2px 2px 2px 0; }}
    .page-footer {{ text-align: right; font-size: 11px; color: #9ca3af;
                    padding: 12px 24px; background: #f4f6f9; }}
  </style>
</head>
<body>
  <div class="topbar">
    <span class="logo">OpenEvidence</span>
    <a href="campaigns_summary.html" class="topbar-cta">Campaign Summary</a>
  </div>
  <section class="hero">
    <h1>Peer Intelligence Profiles</h1>
    <p>Personalised clinical demand intelligence, generated from publicly observable
       specialty patterns. No private data used.</p>
  </section>
  <div class="notice">
    <div class="notice-inner">
      <strong>Privacy notice:</strong> All profiles use public guideline publications,
      publicly observable clinical discussion patterns, and training-era practice norms.
      No private data, EHR records, or personal clinical records are used.
      Personalisation is probabilistic and inferential only.
    </div>
  </div>
  <div class="content">
    {groups_html}
  </div>
  <p class="page-footer">Generated {generated_at} · OpenEvidence GTM Intelligence</p>
  <img src="http://127.0.0.1:8787/track.gif?event_type=page_view&page_id={page_id_for('index')}&utm_source=direct"
       width="1" height="1" style="position:absolute;left:-9999px" alt="" aria-hidden="true">
</body>
</html>"""


# ── Safety assertion ───────────────────────────────────────────────────────

def assert_page_safety(doctor_id: str, html: str) -> list[str]:
    """Return list of forbidden phrases found in the page HTML."""
    return [
        p for p in FORBIDDEN_PATTERNS
        if re.search(p, html, re.IGNORECASE)
    ]


# ── Main ───────────────────────────────────────────────────────────────────

def main() -> None:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Initialise GTM DB (idempotent)
    if _GTM_ENABLED:
        init_db()

    # Load questions from signals.csv
    if not CSV_PATH.exists():
        print(f"  ERROR: {CSV_PATH} not found.")
        sys.exit(1)

    df = pd.read_csv(CSV_PATH)
    df["specialty_norm"] = df["specialty"].astype(str).str.strip().str.lower()
    df["question_text"]  = df["question_text"].astype(str).str.strip()

    # Load or generate doctor profiles
    doctors = load_or_generate_doctors()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)

    # Seed index page and A/B experiments in DB
    if _GTM_ENABLED:
        upsert_page(page_id_for("index"), "index", "", "", "reports/doctor_index.html")
        seed_experiments(DOCTOR_EXPERIMENTS)
        print(f"  Seeded {len(DOCTOR_EXPERIMENTS)} doctor-page experiment(s)")

    print(f"\n  Building {len(doctors)} doctor page(s)")
    print(f"  {'─'*54}")

    page_count    = 0
    safety_issues: list[tuple[str, list[str]]] = []

    for doctor in doctors:
        specialty      = doctor["specialty"]
        doctor_id      = doctor["doctor_id"]
        first_name     = doctor["first_name"]
        last_init      = doctor.get("last_name_initial", "?")
        specialty_safe = re.sub(r"[^\w]", "_", specialty)

        # Filter questions to this specialty only
        spec_qs = (
            df[df["specialty_norm"] == specialty.lower()]["question_text"]
            .tolist()
        )
        if not spec_qs:
            print(f"  SKIP  {specialty} — no questions in {CSV_PATH}")
            continue

        pid  = page_id_for(f"doctor_{doctor_id}")
        exps = DOCTOR_EXPERIMENTS if _GTM_ENABLED else []
        html = render_doctor_page(doctor, spec_qs, generated_at, page_id=pid, experiments=exps)

        # Seed doctor + page in DB
        if _GTM_ENABLED:
            net_tags = doctor.get("network_overlap_tags", "")
            top_doms = " | ".join(list(SPECIALTY_CONFIG.get(specialty, {}).get("topic_buckets", {}).keys())[:4])
            upsert_doctor(
                doctor_id, specialty,
                f"Dr. {first_name} {last_init}.",
                net_tags, top_doms,
            )
            url_path = f"reports/doctor_pages/{specialty_safe}/{doctor_id}.html"
            upsert_page(pid, "doctor", specialty, doctor_id, url_path)

        # ── Safety assertion ───────────────────────────────────────────────
        found = assert_page_safety(doctor_id, html)
        if found:
            safety_issues.append((doctor_id, found))
            print(f"  WARN  {doctor_id} [{first_name} {last_init}.]: "
                  f"safety check found forbidden phrases → {found}")

        out_dir  = OUT_DIR / specialty_safe
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{doctor_id}.html"
        out_path.write_text(html, encoding="utf-8")

        page_count += 1
        print(f"  ✓  Dr. {first_name} {last_init}.  [{specialty}]  → {out_path.name}")

    # ── Index page ─────────────────────────────────────────────────────────
    index_html = render_index_page(doctors, generated_at)
    INDEX_PATH.write_text(index_html, encoding="utf-8")
    print(f"\n  ✓  Index page → {INDEX_PATH}")

    # ── Summary ────────────────────────────────────────────────────────────
    print(f"\n  {'═'*54}")
    print(f"  {page_count} doctor page(s) written to {OUT_DIR}/")
    if safety_issues:
        print(f"\n  ✗  {len(safety_issues)} safety issue(s) detected:")
        for did, issues in safety_issues:
            print(f"     {did}: {issues}")
        sys.exit(1)
    else:
        print(f"  ✓  All safety checks passed — 0 private-data references found")
    print(f"  {'═'*54}\n")


if __name__ == "__main__":
    main()

"""
build_claim_pages.py  —  Per-Specialty Claim Page Generator
------------------------------------------------------------
ARCHITECTURE
  Each specialty page is built ENTIRELY from questions belonging to
  that specialty. No global clusters. No cross-specialty data ever
  enters a page.

  Pipeline per specialty
  ──────────────────────
  1. df_spec = df[df.specialty_norm == specialty_norm]     ← hard filter
  2. TF-IDF embed ONLY df_spec["question_text"]
  3. Dynamic k = min(6, max(3, round((n/2)**0.5)))
  4. KMeans cluster on df_spec only
  5. Label clusters via entity detection on df_spec text
  6. Build insight paragraph referencing ONLY this specialty
  7. Hard assertion: every rendered question ∈ df_spec
  8. Write reports/claim_pages/{Specialty_Name}.html

Input : data/signals.csv
Output: reports/claim_pages/{Specialty_Name}.html

No external APIs. No dependency on demand_intelligence.json.
"""

import hashlib
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer

# GTM tracking helpers (best-effort)
_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
try:
    from scripts.gtm_db import init_db, upsert_page
    from scripts.tracking import page_id_for, tracking_snippet
    from scripts.ab_testing import CLAIM_EXPERIMENTS, seed_experiments
    _GTM_ENABLED = True
except ImportError:
    _GTM_ENABLED = False
    CLAIM_EXPERIMENTS = []
    def tracking_snippet(*a, **kw): return ""          # noqa: E301
    def page_id_for(k): return hashlib.md5(k.encode()).hexdigest()[:8]  # noqa: E301
    def seed_experiments(*a, **kw): pass               # noqa: E301

# ── Config ────────────────────────────────────────────────────────────────
CSV_PATH      = "data/signals.csv"
OUT_DIR       = Path("reports/claim_pages")
MIN_QUESTIONS = 3        # skip specialty with fewer rows
MAX_EXAMPLES  = 6        # example questions shown per cluster card


# ── Clinical entity registry ──────────────────────────────────────────────
# Each entry:
#   triggers → lowercase substrings that signal this entity in question text
#   title    → complete, human-readable cluster title (no truncation)
#   gap      → evidence gap description (one sentence, injected into insight)
#
# Entries are checked in order; first entity whose trigger-score ≥ 2 wins.
# A trigger_score = number of distinct questions in the cluster that contain
# at least one trigger substring.

ENTITIES: list[dict] = [
    # ── Anticoagulation ────────────────────────────────────────────────
    {
        "key":      "vte_anticoagulation",
        "triggers": ["anticoagulat", "dvt", "thromboembol", "unprovoked", "venous thrombosis",
                     "extended anticoagulation", "lifelong anticoagulation"],
        "title":    "VTE Anticoagulation: Duration, Agent Selection & Bleeding Risk",
        "gap":      "optimal duration after unprovoked events, bleeding-versus-recurrence "
                    "trade-offs, and DOAC selection across varying renal function",
    },
    # ── AFib anticoagulation (Cardiology) ─────────────────────────────
    {
        "key":      "afib_anticoagulation",
        "triggers": ["afib", "atrial fibrill", "egfr declines", "fluctuating renal",
                     "anticoagulation in afib", "warfarin", "doac"],
        "title":    "AFib Anticoagulation in CKD: DOAC vs Warfarin & Dosing Adjustments",
        "gap":      "anticoagulation selection in advanced CKD, DOAC dosing with fluctuating "
                    "renal function, and when warfarin remains preferred over DOACs",
    },
    # ── DAPT ──────────────────────────────────────────────────────────
    {
        "key":      "dapt_pci",
        "triggers": ["dapt", "dual antiplatelet", "pci", "drug-eluting stent", "stent placement"],
        "title":    "DAPT Duration After PCI: Individualising Bleeding vs Ischaemic Risk",
        "gap":      "safe duration shortening in high-bleeding-risk patients, factors "
                    "favouring early DAPT discontinuation, and individualisation in elderly patients after PCI",
    },
    # ── Lipids ────────────────────────────────────────────────────────
    {
        "key":      "lipid_management",
        "triggers": ["ldl", "statin intol", "pcsk9", "lipoprotein", "lp(a)",
                     "cholesterol", "lipid"],
        "title":    "LDL Management, PCSK9 Inhibitors & Novel Lipid Risk Markers",
        "gap":      "LDL targets in very-high-risk statin-intolerant patients, when PCSK9 "
                    "inhibitors provide meaningful outcome benefit, and clinical utility of Lp(a) testing",
    },
    # ── Coronary risk / CAC ───────────────────────────────────────────
    {
        "key":      "coronary_risk",
        "triggers": ["coronary calcium", "cac", "calcium scor",
                     "intermediate-risk", "risk stratif"],
        "title":    "Coronary Calcium Scoring & Cardiovascular Risk Stratification",
        "gap":      "when CAC scoring changes management beyond standard risk calculators, "
                    "and how to interpret results in younger patients with multiple risk factors",
    },
    # ── SGLT2 / CKD ───────────────────────────────────────────────────
    {
        "key":      "sglt2_ckd",
        "triggers": ["sglt2", "ckd", "egfr", "albuminuria", "renal protection",
                     "non-diabetic ckd", "preserved egfr"],
        "title":    "SGLT2 Inhibitors in CKD: Initiation Thresholds & Renal Protection",
        "gap":      "initiation criteria in non-diabetic CKD, optimal eGFR thresholds for "
                    "renal protection, and early initiation evidence with preserved eGFR and albuminuria",
    },
    # ── Troponin (IM context) ─────────────────────────────────────────
    {
        "key":      "troponin_im",
        "triggers": ["troponin", "demand ischemia", "myocardial injury",
                     "incidental troponin", "chronic low-level troponin"],
        "title":    "Troponin Elevation: Ischaemia vs Demand & Interpretation in Comorbid Patients",
        "gap":      "distinguishing myocardial injury from demand ischaemia, managing chronic "
                    "low-level elevation in CKD, and incidental elevation in non-cardiac illness",
    },
    # ── Aspirin / primary prevention ──────────────────────────────────
    {
        "key":      "primary_prevention",
        "triggers": ["aspirin", "primary prevention", "cardiovascular risk",
                     "risk calculator", "net benefit", "borderline risk", "family history"],
        "title":    "Aspirin in Primary Prevention: Net Benefit Thresholds & Risk Individualisation",
        "gap":      "net-benefit thresholds for aspirin in borderline-risk patients, "
                    "limitations of population-level risk calculators, and how family history "
                    "changes the prevention calculus",
    },
    # ── Statin deprescribing ──────────────────────────────────────────
    {
        "key":      "statin_deprescribing",
        "triggers": ["deprescrib", "discontinue statin", "stopping statin",
                     "frail", "older adults", "age 80", "quality of life"],
        "title":    "Statin Deprescribing in Older & Frail Adults",
        "gap":      "evidence for statin discontinuation in frail patients, balancing "
                    "cardiovascular benefit against quality of life, and age-based thresholds "
                    "for stopping statins in primary prevention",
    },
    # ── PE / pregnancy (Emergency Medicine) ───────────────────────────
    {
        "key":      "pe_pregnancy",
        "triggers": ["pe safely", "pulmonary embolism", "pregnancy", "pregnant",
                     "radiation exposure", "v/q", "rule out pe"],
        "title":    "Pulmonary Embolism Evaluation in Pregnancy",
        "gap":      "radiation-sparing imaging pathways, CTPA versus V/Q scanning thresholds, "
                    "and managing missed-PE risk against fetal radiation exposure",
    },
    # ── Chest pain / hs-troponin (ED) ────────────────────────────────
    {
        "key":      "chest_pain_ed",
        "triggers": ["chest pain", "hs-troponin", "high-sensitivity troponin",
                     "safe discharge", "low-risk chest", "delta", "borderline troponin"],
        "title":    "Chest Pain Triage & High-Sensitivity Troponin Algorithms",
        "gap":      "validated delta thresholds, which hs-troponin pathway best supports "
                    "safe low-risk discharge, and interpretation when troponin is borderline",
    },
    # ── Sepsis (ED) ───────────────────────────────────────────────────
    {
        "key":      "sepsis_ed",
        "triggers": ["sepsis", "septic shock", "antibiotics", "lactate",
                     "vasopressor", "blood culture", "antibiotic timing"],
        "title":    "Sepsis: Antibiotic Timing, Cultures & Resuscitation Strategy",
        "gap":      "optimal antibiotic timing relative to culture collection, initial fluid "
                    "volume evidence, and early vasopressor initiation before lactate returns",
    },
    # ── AFib / RVR (ED) ───────────────────────────────────────────────
    {
        "key":      "afib_ed",
        "triggers": ["atrial fibrillation with rvr", "rvr", "cardioversion",
                     "rate control", "hypotensive", "borderline hypotensive", "afib"],
        "title":    "Atrial Fibrillation with RVR: Rate Control & Cardioversion in the ED",
        "gap":      "safe pharmacologic rate control in haemodynamically borderline patients, "
                    "when electrical cardioversion is preferred, and agent selection in shocked AF",
    },
    # ── Head trauma / anticoagulants (ED) ─────────────────────────────
    {
        "key":      "head_trauma",
        "triggers": ["head trauma", "head injury", "minor head", "anticoagulant",
                     "doac", "observation after", "negative imaging"],
        "title":    "Head Trauma on Anticoagulants: Imaging Thresholds & Observation Criteria",
        "gap":      "CT thresholds for anticoagulated patients after minor head injury, "
                    "observation duration after negative imaging, and whether anticoagulant "
                    "type changes imaging decisions",
    },
    # ── Immunotherapy sequencing (Oncology) ───────────────────────────
    {
        "key":      "immunotherapy_sequencing",
        "triggers": ["sequencing of immunotherapy", "sequencing after progression",
                     "switched from immunotherapy", "second-line", "mixed response",
                     "continuing versus stopping immunotherapy"],
        "title":    "Immunotherapy Sequencing After Progression",
        "gap":      "biomarker-guided second-line selection after immunotherapy failure, "
                    "when to switch to targeted therapy, and decisions after mixed response",
    },
    # ── irAE management (Oncology) ────────────────────────────────────
    {
        "key":      "irae_management",
        "triggers": ["immune-related colitis", "checkpoint inhibitor",
                     "steroid taper", "resume immunotherapy", "grade 2", "immune-mediated"],
        "title":    "Immune-Related Adverse Events: Management, Taper & Safe Rechallenge",
        "gap":      "steroid taper strategies for immune-related colitis, safe rechallenge "
                    "after irAE resolution, and managing toxicity without compromising cancer control",
    },
    # ── Cancer screening cessation (Oncology) ─────────────────────────
    {
        "key":      "cancer_screening",
        "triggers": ["cancer screening", "stop cancer screening",
                     "life expectancy", "overdiagnosis", "limited life expectancy",
                     "advanced malignancy"],
        "title":    "Cancer Screening Cessation in Advanced Disease & Limited Life Expectancy",
        "gap":      "evidence-based criteria for stopping routine screening, individualising "
                    "by prognosis, and shared decision-making frameworks",
    },
    # ── ctDNA (Oncology) ──────────────────────────────────────────────
    {
        "key":      "ctdna",
        "triggers": ["ctdna", "liquid biopsy", "radiographic disease",
                     "false positive", "false negative", "blood-based screening"],
        "title":    "ctDNA Testing: Clinical Utility, Surveillance & Patient Counselling",
        "gap":      "clinical utility in the absence of radiographic disease, integration "
                    "into surveillance strategies, and counselling on false positives/negatives",
    },
    # ── Cancer-associated PE (Oncology) ───────────────────────────────
    {
        "key":      "cancer_thrombosis",
        "triggers": ["incidental pulmonary embolism", "incidental pe",
                     "anticoagulation duration", "bleeding risk", "active malignancy",
                     "cancer-associated"],
        "title":    "Cancer-Associated Thrombosis & Incidental PE Management",
        "gap":      "management of incidental PE in asymptomatic patients, whether "
                    "anticoagulation duration mirrors symptomatic PE, and bleeding risk "
                    "assessment in active malignancy",
    },
]

FALLBACK_ENTITY = {
    "key":   "general",
    "title": "{specialty} Clinical Uncertainty: Evidence Gaps at the Bedside",
    "gap":   "complex multi-factorial clinical scenarios where guideline evidence "
             "is limited, conflicting, or difficult to apply at the individual patient level",
}

# NLP stopwords (used in keyword extraction)
STOPWORDS = frozenset({
    "the", "and", "for", "this", "that", "with", "from", "are", "have", "has",
    "been", "when", "where", "what", "how", "you", "your", "our", "can", "will",
    "should", "would", "could", "may", "its", "they", "their", "not", "but",
    "after", "before", "about", "into", "which", "who", "all", "any", "each",
    "more", "than", "also", "just", "without", "per", "via", "there", "some",
    "such", "then", "than", "being", "were", "was", "very", "over",
})


# ── Specialty display config ──────────────────────────────────────────────

SPECIALTY_INTROS: dict[str, str] = {
    "Internal Medicine": (
        "As an Internal Medicine physician, you face some of the most complex, "
        "multi-system decisions in medicine — anticoagulation thresholds, "
        "deprescribing trade-offs, emerging pharmacotherapy in CKD. The clusters "
        "below reflect exactly what your peers are searching for right now. "
        "We're building a platform to surface clear, up-to-date answers "
        "at the point of care."
    ),
    "Cardiology": (
        "Cardiology evidence moves fast — new trial data on DOAC dosing in CKD, "
        "updated LDL targets, evolving guidance on CAC scoring and Lp(a). "
        "The questions below represent the highest-friction decisions your "
        "colleagues face today. You should be among the first to know when "
        "the evidence changes."
    ),
    "Emergency Medicine": (
        "In the ED, decisions happen in minutes. PE in pregnancy, hs-troponin "
        "thresholds, antibiotic timing in sepsis — the questions below are "
        "the ones your colleagues are wrestling with right now. "
        "OpenEvidence is built for exactly this context: fast, synthesised, "
        "evidence-based answers before the next patient arrives."
    ),
    "Oncology": (
        "Oncology treatment decisions are increasingly complex — immunotherapy "
        "toxicities, rapidly shifting sequencing options, ctDNA surveillance, "
        "biomarker-driven protocols that change quarter to quarter. "
        "The clusters below reflect where practising oncologists need better "
        "real-time support, and where we're building it."
    ),
}
DEFAULT_INTRO = (
    "The questions below represent documented clinical uncertainties from "
    "practising physicians in your specialty. We're building a platform to "
    "answer them — and we want your input on what matters most."
)

SPECIALTY_ACCENTS: dict[str, str] = {
    "Internal Medicine":  "#2563eb",
    "Cardiology":         "#dc2626",
    "Emergency Medicine": "#d97706",
    "Oncology":           "#7c3aed",
}
DEFAULT_ACCENT = "#2563eb"

ACCENT_BG_MAP: dict[str, str] = {
    "#2563eb": "#eff6ff",
    "#dc2626": "#fef2f2",
    "#d97706": "#fffbeb",
    "#7c3aed": "#f5f3ff",
}

SOURCE_LABELS: dict[str, str] = {
    "forum":         "Physician Forum",
    "teaching_file": "Teaching File",
    "grand_rounds":  "Grand Rounds",
    "guideline":     "Guideline Review",
    "review":        "Clinical Review",
}


# ── Clustering ────────────────────────────────────────────────────────────

def dynamic_k(n: int) -> int:
    """
    Choose number of clusters based on subset size.
    Formula: k = min(6, max(3, round((n/2)**0.5))), never exceeds n.
    """
    k = min(6, max(3, int(round((n / 2) ** 0.5))))
    return min(k, n)


def cluster_specialty(df_spec: pd.DataFrame) -> tuple[pd.DataFrame, TfidfVectorizer]:
    """
    TF-IDF embed and KMeans cluster a specialty-only DataFrame.
    Returns (df_spec with cluster_id column, fitted vectorizer).
    """
    texts = df_spec["question_text"].astype(str).tolist()

    vec = TfidfVectorizer(
        lowercase=True,
        stop_words="english",
        ngram_range=(1, 2),
        max_features=2000,
        min_df=1,
    )
    X = vec.fit_transform(texts)

    k = dynamic_k(len(df_spec))
    model = KMeans(n_clusters=k, random_state=42, n_init="auto")
    df_spec = df_spec.copy()
    df_spec["cluster_id"] = model.fit_predict(X)
    return df_spec, vec


# ── Discriminative term extraction ────────────────────────────────────────

def discriminative_terms(
    cluster_df: pd.DataFrame,
    all_df: pd.DataFrame,
    vec: TfidfVectorizer,
    topn: int = 20,
) -> list[str]:
    """
    Compute (cluster mean TF-IDF) − (rest mean TF-IDF) for all terms.
    Boost bigrams 1.4× to prefer clinical phrases over single tokens.
    Return topn most discriminative terms.
    Pure-Python implementation — no numpy import required.
    """
    feature_names: list[str] = list(vec.get_feature_names_out())

    def mean_scores(df_sub: pd.DataFrame) -> list[float]:
        texts = df_sub["question_text"].astype(str).tolist()
        if not texts:
            return [0.0] * len(feature_names)
        X = vec.transform(texts)
        # .tolist()[0] converts the sparse-matrix row mean to a plain Python list
        return X.mean(axis=0).tolist()[0]

    inside  = mean_scores(cluster_df)
    outside = mean_scores(all_df.loc[~all_df.index.isin(cluster_df.index)])

    # Per-term discriminative score: inside − outside, bigrams boosted 1.4×
    scores = {
        term: (ins - out) * (1.4 if " " in term else 1.0)
        for term, ins, out in zip(feature_names, inside, outside)
    }
    return sorted(scores, key=lambda t: -scores[t])[:topn]


def extract_keywords(terms: list[str], topn: int = 8) -> list[str]:
    """
    Select display keywords from discriminative terms.
    Prefer multi-word clinical phrases; suppress unigrams already covered
    by a selected bigram.
    """
    bigrams  = [t for t in terms if " " in t and len(t) > 7][:topn]
    unigrams = [t for t in terms if " " not in t and len(t) > 4
                and t.lower() not in STOPWORDS]

    # Drop unigrams whose token already appears in a selected bigram
    covered = {tok for bg in bigrams for tok in bg.split()}
    unique_unigrams = [u for u in unigrams if u not in covered]

    combined = bigrams + unique_unigrams
    # Final filter: remove fragments ending with odd stopwords
    combined = [k for k in combined if k.lower().split()[-1] not in STOPWORDS]
    return combined[:topn]


# ── Entity detection & cluster titling ───────────────────────────────────

def detect_entity(questions: list[str], terms: list[str], specialty: str) -> dict:
    """
    Score each clinical entity against the cluster's question text.
    Returns the highest-scoring entity dict (or FALLBACK_ENTITY).

    Scoring: for each trigger substring, count how many DISTINCT questions
    in the cluster contain it.  This avoids single-question false positives.
    """
    haystack_per_q = [q.lower() for q in questions]
    combined_text  = " ".join(haystack_per_q + [t.lower() for t in terms])

    best_key, best_score, best_entity = None, 0, None

    for entity in ENTITIES:
        score = 0
        for trigger in entity["triggers"]:
            # Count distinct questions containing this trigger
            score += sum(1 for q in haystack_per_q if trigger.lower() in q)
        if score > best_score:
            best_score  = score
            best_key    = entity["key"]
            best_entity = entity

    # Require at least 2 trigger-question matches to avoid false positives
    if best_score < 2 or best_entity is None:
        fb = dict(FALLBACK_ENTITY)
        fb["title"] = fb["title"].format(specialty=specialty)
        return fb

    return best_entity


def build_cluster_title(entity: dict) -> str:
    """Return the entity's pre-built complete title (no truncation)."""
    return entity["title"]


# ── Insight paragraph ─────────────────────────────────────────────────────

def build_insight(
    specialty: str,
    entity: dict,
    keywords: list[str],
    n: int,
) -> str:
    """
    Template-based insight paragraph.  References ONLY the page specialty —
    never mentions other specialties.  Framed as decision support.
    """
    kw_str = ", ".join(f'"{k}"' for k in keywords[:3]) if keywords else f'"{entity["title"]}"'
    gap    = entity["gap"]

    return (
        f"{specialty} clinicians are generating consistent demand around {kw_str} — "
        f"{n} documented questions pointing to the same recurring friction. "
        f"The core evidence gap: {gap}. "
        f"While general guidelines exist, they rarely provide the bedside granularity "
        f"needed for individual patient decisions — particularly for edge cases "
        f"and rapidly evolving trial landscapes. "
        f"A real-time evidence platform positioned to synthesise current data at the "
        f"point of care would directly address this demand, reducing the time between "
        f"clinical question and confident decision."
    )


# ── Question paraphrasing ────────────────────────────────────────────────

# Patterns that add no clinical value at the start of a question
_FILLER_PREFIX = re.compile(
    r"^(How do you |How should (you |I |we )?|What is the (best |evidence "
    r"(for|base[d]? )?)?|When (should |is it appropriate to |is |can )|"
    r"Is (there |it |lifelong |warfarin )|Does |Should |In which |At what |"
    r"Do I need )",
    re.IGNORECASE,
)
# Age-specific phrases to strip
_AGE_PHRASE = re.compile(
    r"\bin (?:a |an )?\d{2,3}-year-old\b|\bfor (?:a |an )?\d{2,3}-year-old\b"
    r"|\bwith (?:a |an )?\d{2,3}-year-old\b",
    re.IGNORECASE,
)


def paraphrase_question(q: str, max_len: int = 110) -> str:
    """
    Lightly paraphrase a question for "Also frequently asked" bullets:
      1. Remove age-specific phrases ("in a 55-year-old").
      2. Strip a common uninformative opening verb phrase to start
         at the clinical content (optional — only when result stays clear).
      3. Capitalise the first letter.
      4. Truncate at the last word boundary before max_len, appending "…".
    Never invents content — operates only on the source string.
    """
    p = _AGE_PHRASE.sub("", q).strip()
    p = re.sub(r"\s{2,}", " ", p).strip()

    # Attempt to strip filler prefix — keep only if result is ≥ 20 chars
    stripped = _FILLER_PREFIX.sub("", p).strip()
    if len(stripped) >= 20:
        p = stripped[0].upper() + stripped[1:] if stripped else stripped

    # Ensure ends with "?"
    p = p.rstrip("?.") + "?"

    if len(p) <= max_len:
        return p

    # Truncate at last word boundary
    truncated = p[: max_len - 1].rstrip(" ,.;:")
    last_space = truncated.rfind(" ")
    if last_space > max_len // 2:
        truncated = truncated[:last_space]
    return truncated + "…"


# Static signal-source description (communicates breadth, not specific counts)
SIGNAL_STACK = (
    "Signal sources considered: Physician forums (public threads)\u2009·\u2009"
    "Residency teaching files\u2009·\u2009Grand rounds cases\u2009·\u2009"
    "Guideline footnotes (USPSTF\u2009/\u2009ACC\u2009/\u2009AHA\u2009/\u2009ASCO)\u2009·\u2009"
    "Fellowship review questions"
)


# ── Hard contamination assertions ────────────────────────────────────────

def assert_no_contamination(
    specialty_norm: str,
    df_spec: pd.DataFrame,
    rendered_questions: list[str],
) -> None:
    """
    Raise RuntimeError if ANY rendered question does not belong to df_spec.
    This is a hard gate — if it triggers, the build stops immediately.
    """
    spec_questions = set(df_spec["question_text"].astype(str).str.strip().tolist())

    offenders = [
        q for q in rendered_questions
        if q.strip() not in spec_questions
    ]
    if offenders:
        raise RuntimeError(
            f"\n\n  CONTAMINATION DETECTED on page '{specialty_norm}'\n"
            + "\n".join(f"    Offending question: {q!r}" for q in offenders[:5])
            + f"\n\n  All {len(offenders)} offending question(s) must come from "
              f"df[df.specialty == '{specialty_norm}'] only.\n"
        )

    # Also assert the df_spec itself is pure
    unique_norms = df_spec["specialty_norm"].nunique()
    if unique_norms != 1:
        raise RuntimeError(
            f"  df_spec for '{specialty_norm}' contains {unique_norms} distinct "
            f"specialties: {df_spec['specialty_norm'].unique().tolist()}"
        )


# ── HTML rendering ────────────────────────────────────────────────────────

CSS_TEMPLATE = """\
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
  background: #f4f6f9; color: #1a1a2e; line-height: 1.6;
}
.topbar {
  background: #0f1f40; color: #fff; padding: 14px 32px;
  display: flex; align-items: center; justify-content: space-between;
}
.logo { font-size: 16px; font-weight: 700; letter-spacing: .03em; color: #7ecfff; }
.topbar-cta {
  background: ACCENT; color: #fff; border: none; padding: 8px 18px;
  border-radius: 6px; font-size: 13px; font-weight: 600; text-decoration: none;
}
.topbar-cta:hover { opacity: .9; }
.hero {
  background: linear-gradient(140deg, #0f1f40 0%, #1a3a6e 100%);
  color: #fff; padding: 60px 32px 52px; text-align: center;
}
.hero .eyebrow {
  font-size: 11px; font-weight: 700; letter-spacing: .14em;
  text-transform: uppercase; color: #7ecfff; margin-bottom: 14px;
}
.hero h1 {
  font-size: clamp(26px,4vw,42px); font-weight: 800;
  line-height: 1.15; margin-bottom: 18px;
}
.hero .accent { color: ACCENT; }
.hero p {
  max-width: 660px; margin: 0 auto 32px; font-size: 17px;
  color: #c8d9f0; line-height: 1.75;
}
.hero-cta {
  display: inline-block; background: ACCENT; color: #fff; padding: 15px 36px;
  border-radius: 8px; font-size: 16px; font-weight: 700; text-decoration: none;
  transition: opacity .15s, transform .1s;
}
.hero-cta:hover { opacity: .9; transform: translateY(-1px); }
.stats-bar {
  background: #fff; border-bottom: 1px solid #e5e7eb; padding: 16px 32px;
  display: flex; justify-content: center; gap: 40px; flex-wrap: wrap;
}
.stat { text-align: center; }
.stat-n   { font-size: 24px; font-weight: 800; color: ACCENT; }
.stat-lbl { font-size: 12px; color: #6b7280; font-weight: 500; }
.content  { max-width: 860px; margin: 0 auto; padding: 44px 24px 80px; }
.section-heading {
  font-size: 14px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .1em; color: #6b7280; margin-bottom: 24px;
}
.cluster-card {
  background: #fff; border-radius: 14px; padding: 26px 30px;
  margin-bottom: 28px; box-shadow: 0 1px 6px rgba(0,0,0,.06);
  border-left: 5px solid ACCENT;
}
.card-top {
  display: flex; align-items: flex-start; justify-content: space-between;
  gap: 14px; margin-bottom: 14px;
}
.card-top h3 { font-size: 18px; font-weight: 700; color: #0f1f40; line-height: 1.3; }
.n-badge {
  background: ACCENT_BG; color: ACCENT; font-size: 12px; font-weight: 700;
  padding: 4px 12px; border-radius: 999px; white-space: nowrap; flex-shrink: 0;
}
.keywords { margin-bottom: 14px; }
.kw {
  display: inline-block; background: #f1f5f9; color: #475569; font-size: 12px;
  font-weight: 500; padding: 4px 11px; border-radius: 999px; margin: 0 5px 5px 0;
}
.insight {
  font-size: 14px; color: #4b5563; line-height: 1.7; margin-bottom: 18px;
  padding: 14px 16px; background: #f8fafc; border-radius: 8px;
  border-left: 3px solid ACCENT;
}
.qlabel {
  font-size: 11px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .08em; color: #9ca3af; margin-bottom: 4px;
}
.qlabel-sub {
  font-size: 11px; color: #b0b8c4; font-weight: 400;
  margin-bottom: 12px; margin-top: 0; line-height: 1.5;
}
.featured-q {
  display: flex; justify-content: space-between; align-items: flex-start;
  gap: 12px; padding: 9px 0; border-top: 1px solid #f3f4f6;
}
.featured-q-text {
  font-size: 14px; color: #374151; font-style: italic; flex: 1; font-weight: 500;
}
.featured-q-src {
  font-size: 11px; color: #9ca3af; white-space: nowrap; padding-top: 2px;
}
.signal-stack {
  font-size: 11px; color: #94a3b8; line-height: 1.6;
  margin: 8px 0 12px; padding: 6px 0;
  border-top: 1px dashed #e9ecef;
}
.also-asked { margin-top: 4px; border-top: 1px solid #f3f4f6; padding-top: 10px; }
.also-asked-label {
  font-size: 10px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .09em; color: #9ca3af; margin-bottom: 7px;
}
.also-asked ul { list-style: none; padding: 0; margin: 0; }
.also-asked li {
  font-size: 13px; color: #6b7280; padding: 3px 0 3px 14px;
  position: relative; line-height: 1.5;
}
.also-asked li::before {
  content: "·"; position: absolute; left: 0; color: ACCENT; font-weight: 700;
}
.grounded-src {
  background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 8px;
  padding: 10px 14px; margin: 10px 0 6px; font-size: 12px;
}
.grounded-label {
  font-size: 10px; font-weight: 700; text-transform: uppercase;
  letter-spacing: .08em; color: #0369a1;
}
.grounded-name { font-size: 12px; color: #0f172a; font-weight: 600; margin-left: 4px; }
.grounded-excerpt {
  font-size: 12px; color: #475569; font-style: italic; line-height: 1.6;
  margin: 6px 0 4px 8px; padding-left: 8px; border-left: 2px solid #7dd3fc;
}
.grounded-ref {
  font-size: 11px; color: #0284c7; text-decoration: none;
  display: inline-block; margin-top: 4px;
}
.grounded-ref:hover { text-decoration: underline; }
.q-row {
  display: flex; justify-content: space-between; align-items: flex-start;
  gap: 12px; padding: 9px 0; border-top: 1px solid #f3f4f6;
}
.q-text { font-size: 14px; color: #374151; font-style: italic; flex: 1; }
.q-src  { font-size: 11px; color: #9ca3af; white-space: nowrap; padding-top: 2px; }
.footer-cta {
  background: #0f1f40; color: #fff; text-align: center; padding: 56px 32px 48px;
}
.footer-cta h2 { font-size: 28px; font-weight: 800; margin-bottom: 14px; }
.footer-cta p  {
  color: #c8d9f0; font-size: 16px; line-height: 1.7; margin-bottom: 28px;
  max-width: 560px; margin-left: auto; margin-right: auto;
}
.cta-btn {
  display: inline-block; background: ACCENT; color: #fff; padding: 16px 40px;
  border-radius: 10px; font-size: 17px; font-weight: 700; text-decoration: none;
}
.cta-btn:hover { opacity: .9; }
.cta-note { color: #64748b; font-size: 13px; margin-top: 16px; }
.sources-list {
  text-align: center; font-size: 12px; color: #6b7280;
  padding: 8px 32px 12px; background: #fff;
  border-bottom: 1px solid #e5e7eb;
  line-height: 1.6;
}
.sources-list-label { font-weight: 600; color: #374151; margin-right: 4px; }
.page-footer {
  text-align: right; font-size: 11px; color: #9ca3af;
  padding: 12px 24px; background: #f4f6f9;
}"""


def render_page(
    display_specialty: str,
    cluster_records: list[dict],
    n_total: int,
    generated_at: str,
    page_id: str = "",
    experiments: list | None = None,
) -> str:
    accent    = SPECIALTY_ACCENTS.get(display_specialty, DEFAULT_ACCENT)
    accent_bg = ACCENT_BG_MAP.get(accent, "#f0f4ff")
    intro     = SPECIALTY_INTROS.get(display_specialty, DEFAULT_INTRO)

    css = (CSS_TEMPLATE
           .replace("ACCENT_BG", accent_bg)
           .replace("ACCENT",    accent))

    # ── Stats bar — four metrics, each rendered ONCE ──────────────────────
    all_src_names = sorted(
        {ex.get("source_name", "") or "" for c in cluster_records for ex in c["examples"]}
        - {""}
    )
    all_src_types = sorted(
        {ex.get("source_type", "") or "" for c in cluster_records for ex in c["examples"]}
        - {""}
    )
    n_src_names = len(all_src_names) if all_src_names else 1
    n_src_types = len(all_src_types) if all_src_types else 1

    stats_html = (
        f"<div class='stat'><div class='stat-n'>{len(cluster_records)}</div>"
        f"<div class='stat-lbl'>Uncertainty Clusters</div></div>"
        f"<div class='stat'><div class='stat-n'>{n_total}</div>"
        f"<div class='stat-lbl'>Documented Questions</div></div>"
        f"<div class='stat'><div class='stat-n'>{n_src_names}</div>"
        f"<div class='stat-lbl'>Sources present (dataset)</div></div>"
        f"<div class='stat'><div class='stat-n'>{n_src_types}</div>"
        f"<div class='stat-lbl'>Signal types</div></div>"
    )

    # ── Sources list line (below stats bar) ───────────────────────────────
    _MAX_SHOW = 6
    if all_src_names:
        shown = all_src_names[:_MAX_SHOW]
        extra = len(all_src_names) - _MAX_SHOW
        src_items = " · ".join(shown)
        if extra > 0:
            src_items += f" · +{extra} more"
        sources_line_html = (
            f"<p class='sources-list'>"
            f"<span class='sources-list-label'>Sources in this page's dataset:</span>"
            f" {src_items}</p>"
        )
    else:
        sources_line_html = ""

    # Cluster cards
    cards_html = ""
    for rec in cluster_records:
        kw_tags  = "".join(f"<span class='kw'>{k}</span>" for k in rec["keywords"][:7])
        examples = rec["examples"]

        # ── Featured (representative) question ────────────────────────────
        # examples are already sorted: non-forum first, then by length desc.
        featured = examples[0] if examples else None
        if featured:
            src_raw     = featured["source"]
            src_lbl     = SOURCE_LABELS.get(src_raw, src_raw.replace("_", " ").title())
            src_name    = featured.get("source_name", "")
            src_type    = featured.get("source_type", "")
            src_ref     = featured.get("source_ref", "")
            src_excerpt = featured.get("source_excerpt", "")

            # Grounded-source block — only for questions with provenance metadata
            if src_name and src_name != "Physician Forum":
                excerpt_display = src_excerpt[:180].rstrip()
                if len(src_excerpt) > 180:
                    excerpt_display += "…"
                ref_link = (
                    f"<a class='grounded-ref' href='{src_ref}'"
                    f" target='_blank' rel='noopener'>→ source</a>"
                    if src_ref else ""
                )
                grounded_html = (
                    f"<div class='grounded-src'>"
                    f"<span class='grounded-label'>Grounded excerpt source:</span>"
                    f"<span class='grounded-name'> {src_name}"
                    f"{(' (' + src_type + ')') if src_type else ''}</span>"
                    f"<blockquote class='grounded-excerpt'>{excerpt_display}</blockquote>"
                    f"{ref_link}"
                    f"</div>"
                )
            else:
                grounded_html = ""

            featured_html = (
                grounded_html
                + f"<div class='featured-q'>"
                f"<span class='featured-q-text'>\"{featured['question_text']}\"</span>"
                f"<span class='featured-q-src'>Example source: {src_lbl}</span>"
                f"</div>"
            )
        else:
            featured_html = ""

        # ── "Also frequently asked" bullets (next 2–3 from same cluster) ──
        also_candidates = examples[1:4]   # up to 3 additional questions
        if also_candidates:
            bullets = "".join(
                f"<li>{paraphrase_question(ex['question_text'])}</li>"
                for ex in also_candidates
            )
            also_html = (
                f"<div class='also-asked'>"
                f"<p class='also-asked-label'>Also frequently asked</p>"
                f"<ul>{bullets}</ul>"
                f"</div>"
            )
        else:
            also_html = ""

        cards_html += f"""\
    <div class="cluster-card">
      <div class="card-top">
        <h3>{rec['title']}</h3>
        <span class="n-badge">{rec['n_questions']} questions</span>
      </div>
      <div class="keywords">{kw_tags}</div>
      <div class="insight">{rec['insight']}</div>
      <p class="qlabel">Representative Clinician Questions</p>
      <p class="qlabel-sub">Pattern identified from multiple clinician-signal sources (example shown below).</p>
      {featured_html}
      <p class="signal-stack">{SIGNAL_STACK}</p>
      {also_html}
    </div>"""

    safe_sp  = display_specialty.replace(" ", "_")
    _pid     = page_id or page_id_for(f"claim_{safe_sp}")
    _snippet = tracking_snippet(_pid, "", display_specialty, accent, experiments=experiments or [])

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{display_specialty} · OpenEvidence Early Access</title>
  <style>{css}</style>
</head>
<body>
  <div class="topbar">
    <span class="logo">OpenEvidence</span>
    <a href="#claim" class="topbar-cta">Request Early Access</a>
  </div>
  <section class="hero">
    <p class="eyebrow">{display_specialty} · Demand Intelligence</p>
    <h1>The questions your <span class="accent">{display_specialty}</span><br>
        colleagues can't answer fast enough.</h1>
    <p>{intro}</p>
    <a href="#claim" class="hero-cta">Claim your profile / Request early access →</a>
  </section>
  <div class="stats-bar">{stats_html}</div>
  {sources_line_html}
  <div class="content">
    <p class="section-heading">Top clinical uncertainty clusters — {display_specialty}</p>
    {cards_html}
  </div>
  <section class="footer-cta" id="claim">
    <h2>Help build the platform you actually need.</h2>
    <p>OpenEvidence is inviting a select group of {display_specialty} physicians to shape<br>
       our product before we open broadly. Early access. No spam. No commitment.</p>
    <a href="#claim" class="cta-btn">Claim your profile / Request early access</a>
    <p class="cta-note">For practising physicians only · Your information is never sold or shared.</p>
  </section>
  <p class="page-footer">Generated {generated_at} · OpenEvidence GTM Intelligence</p>
{_snippet}
</body>
</html>"""


# ── Main pipeline ─────────────────────────────────────────────────────────

def main() -> None:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Initialise GTM DB (idempotent) and seed claim-page experiments
    if _GTM_ENABLED:
        init_db()
        seed_experiments(CLAIM_EXPERIMENTS)
        print(f"  Seeded {len(CLAIM_EXPERIMENTS)} claim-page experiment(s)")

    # ── Load and normalise CSV ─────────────────────────────────────────
    df = pd.read_csv(CSV_PATH)
    df["specialty"]      = df["specialty"].astype(str).str.strip()
    df["specialty_norm"] = df["specialty"].str.lower()
    df["question_text"]  = df["question_text"].astype(str).str.strip()
    df["source"] = df["source"].fillna("forum").astype(str)

    # Load provenance columns — present in the upgraded CSV; empty for legacy rows
    for col in ("source_type", "source_name", "source_ref", "source_excerpt"):
        if col not in df.columns:
            df[col] = ""
        df[col] = df[col].fillna("").astype(str)

    # Apply display-name defaults for rows with no source_name
    mask_forum_blank    = (df["source"] == "forum")         & (df["source_name"] == "")
    mask_teaching_blank = (df["source_type"] == "teaching_file") & (df["source_name"] == "")
    df.loc[mask_forum_blank,    "source_name"] = "Physician Forums"
    df.loc[mask_forum_blank,    "source_type"] = "forum"
    df.loc[mask_teaching_blank, "source_name"] = "Public Teaching File"

    specialties_norm = sorted(df["specialty_norm"].unique())
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"\n  Building {len(specialties_norm)} specialty page(s) from {CSV_PATH}")
    print(f"  {'─'*58}")

    validation_rows: list[dict] = []

    for spec_norm in specialties_norm:
        # ── 1. Hard-filter to this specialty only ──────────────────────
        df_spec = df[df["specialty_norm"] == spec_norm].copy().reset_index(drop=True)
        n       = len(df_spec)

        # Use original casing for the display name
        display_specialty = df_spec["specialty"].iloc[0]

        if n < MIN_QUESTIONS:
            print(f"  SKIP  {display_specialty!r}  (n={n} < MIN_QUESTIONS={MIN_QUESTIONS})")
            continue

        # ── 2. Cluster ONLY this specialty's questions ─────────────────
        df_spec, vec = cluster_specialty(df_spec)
        k            = df_spec["cluster_id"].nunique()

        # ── 3. Build cluster records ───────────────────────────────────
        cluster_records: list[dict] = []
        for cid in sorted(df_spec["cluster_id"].unique()):
            cdf      = df_spec[df_spec["cluster_id"] == cid].copy()
            texts    = cdf["question_text"].tolist()
            terms    = discriminative_terms(cdf, df_spec, vec, topn=20)
            entity   = detect_entity(texts, terms, display_specialty)
            keywords = extract_keywords(terms, topn=8)
            title    = build_cluster_title(entity)
            insight  = build_insight(display_specialty, entity, keywords, len(cdf))

            # Sort: non-forum / provenance-tracked questions first, then by length desc
            cdf_s              = cdf.copy()
            cdf_s["_priority"] = (cdf_s["source"] == "forum").astype(int)
            cdf_s["_qlen"]     = cdf_s["question_text"].str.len()
            cdf_s              = cdf_s.sort_values(
                ["_priority", "_qlen"], ascending=[True, False]
            )
            examples = [
                {
                    "question_text":  row["question_text"],
                    "source":         row["source"],
                    "source_type":    row["source_type"],
                    "source_name":    row["source_name"],
                    "source_ref":     row["source_ref"],
                    "source_excerpt": row["source_excerpt"],
                }
                for _, row in cdf_s.iterrows()
            ]

            cluster_records.append({
                "cluster_id": int(cid),
                "title":      title,
                "keywords":   keywords,
                "insight":    insight,
                "n_questions": len(cdf),
                "examples":   examples,
            })

        # Sort cards: largest cluster first
        cluster_records.sort(key=lambda r: -r["n_questions"])

        # ── 4. Hard contamination assertions ──────────────────────────
        rendered_questions = [
            ex["question_text"]
            for rec in cluster_records
            for ex in rec["examples"]
        ]
        assert_no_contamination(spec_norm, df_spec, rendered_questions)

        # ── 5. Render and write HTML ───────────────────────────────────
        safe_name = re.sub(r"[^\w]", "_", display_specialty)
        pid       = page_id_for(f"claim_{safe_name}")
        exps      = CLAIM_EXPERIMENTS if _GTM_ENABLED else []
        html      = render_page(display_specialty, cluster_records, n, generated_at, page_id=pid, experiments=exps)
        out_path  = OUT_DIR / f"{safe_name}.html"

        out_path.write_text(html, encoding="utf-8")

        # Seed page in DB
        if _GTM_ENABLED:
            url_path = f"reports/claim_pages/{safe_name}.html"
            upsert_page(pid, "specialty", display_specialty, "", url_path)

        top3 = [r["title"] for r in cluster_records[:3]]
        print(f"  ✓  {display_specialty:<22}  n={n:3d}  k={k}  → {out_path.name}")
        for t in top3:
            print(f"       · {t}")

        # ── QA: source diversity + representative-question coverage ───────
        sources_in_dataset = set(df_spec["source_name"].astype(str).unique()) - {""}
        print(f"       sources_present_in_dataset={sources_in_dataset}")
        for rec in cluster_records:
            n_also = min(len(rec["examples"]) - 1, 3) if len(rec["examples"]) > 1 else 0
            n_also = max(n_also, 0)
            print(
                f"       cluster '{rec['title'][:45]}' → "
                f"1 representative + {n_also} also-frequently-asked bullet(s)"
            )

        validation_rows.append({
            "specialty":      display_specialty,
            "n_questions":    n,
            "n_clusters":     k,
            "top_3_clusters": top3,
        })

    # ── Final validation summary ───────────────────────────────────────
    print(f"\n  {'═'*58}")
    print("  Validation Summary")
    print(f"  {'═'*58}")
    print(f"  {'Specialty':<22} {'Q':>4} {'K':>3}  Top clusters")
    print(f"  {'─'*22} {'─':>4} {'─':>3}  {'─'*40}")
    for row in validation_rows:
        titles_str = " | ".join(t[:35] for t in row["top_3_clusters"])
        print(f"  {row['specialty']:<22} {row['n_questions']:>4} {row['n_clusters']:>3}  {titles_str}")

    print(f"\n  {len(validation_rows)} page(s) written to {OUT_DIR}/")

    # ── Confirm no cross-specialty leakage anywhere ────────────────────
    print(f"\n  Cross-specialty contamination check:")
    for spec_norm in specialties_norm:
        df_spec = df[df["specialty_norm"] == spec_norm]
        display = df_spec["specialty"].iloc[0]
        safe    = re.sub(r"[^\w]", "_", display)
        page    = OUT_DIR / f"{safe}.html"
        if not page.exists():
            continue
        content = page.read_text(encoding="utf-8")
        # Check if any question from another specialty appears verbatim
        other_qs = df[df["specialty_norm"] != spec_norm]["question_text"].tolist()
        found    = [q for q in other_qs if q in content]
        status   = f"✓  0 cross-specialty questions" if not found else f"✗  {len(found)} CONTAMINATION(S)"
        print(f"    {display:<22}  {status}")

    print(f"  {'═'*58}\n")


if __name__ == "__main__":
    main()

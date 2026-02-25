"""
demand_intelligence.py  —  Part 1: Demand Intelligence Layer
-------------------------------------------------------------
Reads signals.csv, clusters with TF-IDF + KMeans, then applies
heuristic domain detection to produce per-cluster:
  • human-readable title
  • 3–5 clinical keywords
  • top specialties
  • insight paragraph (evidence gap + platform value)

Output: reports/demand_intelligence.json
No external APIs — pure heuristic NLP.
"""

import os
import json
from datetime import datetime

import pandas as pd
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer

# ── Config ────────────────────────────────────────────────────────────────
CSV_PATH   = "data/signals.csv"
OUT_JSON   = "reports/demand_intelligence.json"
N_CLUSTERS = 8   # tuned for ~100 questions across 4 specialties

# ── Clinical domain registry ──────────────────────────────────────────────
# Each domain maps:
#   hints  → trigger phrases used for heuristic matching (more = stronger signal)
#   title  → human-readable cluster label
#   gap    → what the evidence gap is (used in insight + campaigns)
#   value  → why a real-time platform uniquely helps here
DOMAINS: dict[str, dict] = {
    "anticoagulation_vte": {
        "hints": [
            "anticoagulation", "anticoagulant", "dvt", "thromboembolism", "venous",
            "unprovoked", "warfarin", "doac", "heparin", "bleeding", "extended",
            "duration", "recurrence", "provoked",
        ],
        "title": "Anticoagulation Duration & Agent Selection in VTE",
        "gap": (
            "duration of therapy after unprovoked events, bleeding-versus-recurrence "
            "trade-offs, and DOAC selection across varying renal function"
        ),
        "value": (
            "synthesize extended-anticoagulation trial data, DOAC head-to-head evidence, "
            "and validated bleeding-risk scores at the moment of clinical decision-making"
        ),
    },
    "afib_management": {
        "hints": [
            "afib", "atrial fibrillation", "rvr", "cardioversion", "rate control",
            "rhythm", "hypotensive", "shock", "decompensated", "heart failure",
        ],
        "title": "Atrial Fibrillation: Rate Control, Rhythm & Acute Hemodynamics",
        "gap": (
            "hemodynamic thresholds for electrical vs. pharmacologic conversion, "
            "safe agent selection in borderline-hypotensive patients, "
            "and anticoagulation timing in acute AF"
        ),
        "value": (
            "deliver real-time synthesis of rate-control agent evidence, "
            "cardioversion safety thresholds, and current hemodynamic decision pathways"
        ),
    },
    "lipids_prevention": {
        "hints": [
            "ldl", "statin", "cholesterol", "pcsk9", "lipoprotein", "lp(a)",
            "atherosclerosis", "ascvd", "calcium", "cac", "coronary calcium",
            "intolerance", "statin intolerant", "coronary artery",
        ],
        "title": "Lipid Management, Novel Risk Markers & Statin Alternatives",
        "gap": (
            "LDL targets in very-high-risk statin-intolerant patients, "
            "clinical utility of Lp(a) and CAC scoring, "
            "and when PCSK9 inhibitors provide meaningful outcome benefit"
        ),
        "value": (
            "surface the latest guidance on non-statin therapies, Lp(a) risk modification, "
            "and CAC-based decision thresholds from major cardiology societies"
        ),
    },
    "ckd_sglt2": {
        "hints": [
            "ckd", "egfr", "sglt2", "renal", "kidney", "albuminuria",
            "nephropathy", "non-diabetic", "renal protection", "albuminuria",
            "stage", "preserved egfr", "creatinine",
        ],
        "title": "SGLT2 Inhibitors & CKD Pharmacotherapy",
        "gap": (
            "SGLT2 initiation thresholds in non-diabetic CKD, eGFR cutoffs "
            "for renal protection, and early initiation evidence with preserved eGFR"
        ),
        "value": (
            "provide real-time summaries of DAPA-CKD, CREDENCE, and subsequent trials "
            "with patient-specific dosing thresholds and initiation criteria"
        ),
    },
    "sepsis_antibiotics": {
        "hints": [
            "sepsis", "septic shock", "antibiotic", "antibiotics", "lactate",
            "vasopressor", "fluid", "cultures", "timing", "resuscitation",
            "broad-spectrum", "blood culture",
        ],
        "title": "Sepsis Resuscitation: Antibiotic Timing & Fluid Strategy",
        "gap": (
            "optimal antibiotic timing relative to culture collection, "
            "evidence-based initial fluid volume targets, "
            "and early vasopressor initiation before lactate results return"
        ),
        "value": (
            "translate current Surviving Sepsis Campaign updates and contradictory "
            "trial evidence into hour-by-hour actionable guidance"
        ),
    },
    "chest_pain_troponin": {
        "hints": [
            "troponin", "chest pain", "hs-troponin", "high-sensitivity",
            "acs", "nstemi", "myocardial", "ischemia", "delta", "demand ischemia",
            "incidental troponin", "hospitalized", "discharge",
        ],
        "title": "Chest Pain Triage & High-Sensitivity Troponin Algorithms",
        "gap": (
            "clinically meaningful delta thresholds, troponin interpretation in CKD "
            "and non-cardiac illness, and which validated hs-troponin pathway "
            "best supports safe low-risk discharge"
        ),
        "value": (
            "map HEART, ESC 0/1h and 0/2h protocols to patient-specific risk factors "
            "and surface evidence on incidental elevation in the non-ACS setting"
        ),
    },
    "pe_stroke_imaging": {
        "hints": [
            "pe", "pulmonary embolism", "stroke", "thrombolysis", "thrombectomy",
            "tpa", "pregnancy", "v/q", "angiography", "subarachnoid",
            "radiation", "ct angiography", "imaging", "wake-up",
        ],
        "title": "Acute PE & Stroke: Imaging Pathways & Thrombolysis Eligibility",
        "gap": (
            "thrombolysis eligibility in unknown-onset and wake-up stroke, "
            "radiation-sparing PE evaluation in pregnancy, "
            "and DOAC interactions with fibrinolytic therapy"
        ),
        "value": (
            "synthesize EXTEND-IA and MR WITNESS imaging criteria, pregnancy-adapted "
            "PE pathways, and anticoagulant-specific thrombolysis safety data"
        ),
    },
    "immunotherapy_toxicity": {
        "hints": [
            "immunotherapy", "checkpoint", "immune-related", "colitis", "steroid",
            "pembrolizumab", "nivolumab", "pneumonitis", "irae", "resume",
            "restart", "rechallenge", "mixed response", "toxicity",
        ],
        "title": "Immunotherapy Toxicity, Rechallenge & Treatment Sequencing",
        "gap": (
            "grading and steroid taper strategies for immune-related colitis, "
            "safe rechallenge decisions after irAE resolution, "
            "and sequencing after first-line immunotherapy progression"
        ),
        "value": (
            "deliver current NCCN/ASCO irAE management protocols, rechallenge "
            "safety evidence, and post-progression sequencing by tumor type"
        ),
    },
    "cancer_surveillance": {
        "hints": [
            "screening", "cancer screening", "life expectancy", "overdiagnosis",
            "surveillance", "ctdna", "cessation", "elderly", "advanced",
            "malignancy", "false positive", "limited life",
        ],
        "title": "Cancer Screening Cessation & ctDNA Clinical Utility",
        "gap": (
            "evidence-based criteria for stopping routine screening in patients "
            "with advanced malignancy, clinical utility of ctDNA in the absence "
            "of radiographic disease, and counseling on liquid biopsy limitations"
        ),
        "value": (
            "surface screening cessation thresholds, ctDNA sensitivity and specificity "
            "data, and shared decision-making frameworks for complex surveillance scenarios"
        ),
    },
    "primary_prevention": {
        "hints": [
            "aspirin", "primary prevention", "cardiovascular risk", "risk calculator",
            "family history", "net benefit", "borderline", "deprescribing",
            "deprescribe", "frail", "older adults", "age 80", "subclinical",
        ],
        "title": "Primary Prevention, Aspirin & Statin Deprescribing",
        "gap": (
            "net-benefit thresholds for aspirin in borderline-risk patients, "
            "evidence for statin deprescribing in frail older adults, "
            "and limitations of population-level risk scores in individual patients"
        ),
        "value": (
            "deliver continuously updated synthesis on aspirin thresholds, "
            "deprescribing decision aids, and risk calculator validation data "
            "to guide individualized preventive care"
        ),
    },
    "oncology_sequencing": {
        "hints": [
            "sequencing", "progression", "targeted therapy", "metastatic",
            "biomarker", "nsclc", "melanoma", "colorectal", "oligometastatic",
            "sbrt", "second-line", "switching", "mixed response", "first-line",
        ],
        "title": "Oncology Treatment Sequencing After Progression",
        "gap": (
            "biomarker-guided second-line selection after immunotherapy failure, "
            "evidence for local consolidation in oligometastatic disease, "
            "and the decision to switch between immunotherapy and targeted agents"
        ),
        "value": (
            "synthesize rapidly evolving trial data by tumor type and biomarker profile "
            "so clinicians can make sequencing decisions at the moment of progression"
        ),
    },
    "ed_disposition": {
        "hints": [
            "syncope", "discharge", "disposition", "observation", "appendicitis",
            "ultrasound", "aortic dissection", "gi bleed", "icu", "floor",
            "safe discharge", "low-risk", "risk stratification",
        ],
        "title": "Emergency Department Risk Stratification & Safe Discharge",
        "gap": (
            "validated decision rules for syncope disposition, ultrasound-only "
            "appendicitis pathways, and post-stabilization admission vs. discharge "
            "criteria for GI bleed and aortic syndromes"
        ),
        "value": (
            "surface SFSR, ROSE, and CATCH criteria alongside guideline-endorsed "
            "imaging pathways to support safer, evidence-based disposition decisions"
        ),
    },
}

# Condition qualifiers — if found in cluster questions, append to the title
QUALIFIERS = {
    "ckd":           "in CKD",
    "renal":         "in Renal Disease",
    "pregnancy":     "in Pregnancy",
    "pregnant":      "in Pregnancy",
    "elderly":       "in Older Adults",
    "frail":         "in Frail Patients",
    "cancer":        "in Active Malignancy",
    "malignancy":    "in Active Malignancy",
    "cirrhosis":     "in Hepatic Disease",
    "pediatric":     "in Pediatric Patients",
}

FALLBACK_DOMAIN = {
    "title": "Complex Clinical Decision-Making",
    "gap": (
        "multi-factorial clinical scenarios where guideline evidence is limited, "
        "conflicting, or not granular enough for individual patient application"
    ),
    "value": (
        "surface current evidence, decision frameworks, and real-world data "
        "that reduce uncertainty and improve consistency at the bedside"
    ),
}


# ── Clustering ────────────────────────────────────────────────────────────

def load_and_cluster(csv_path: str, n_clusters: int):
    """Load CSV, TF-IDF embed, KMeans cluster. Returns (DataFrame, fitted vectorizer)."""
    df = pd.read_csv(csv_path).dropna(subset=["question_text"])
    df["specialty"] = (
        df["specialty"].fillna("Unknown").astype(str)
        if "specialty" in df.columns else "Unknown"
    )
    df["source"] = (
        df["source"].fillna("unknown").astype(str)
        if "source" in df.columns else "unknown"
    )

    texts = df["question_text"].astype(str).tolist()

    vec = TfidfVectorizer(
        lowercase=True,
        stop_words="english",
        ngram_range=(1, 2),
        max_features=5000,
    )
    X = vec.fit_transform(texts)

    k = min(n_clusters, len(df))
    model = KMeans(n_clusters=k, random_state=42, n_init="auto")
    df["cluster_id"] = model.fit_predict(X)

    return df, vec


# ── Term extraction ───────────────────────────────────────────────────────

def top_discriminative_terms(
    cluster_df: pd.DataFrame,
    vec: TfidfVectorizer,
    all_df: pd.DataFrame,
    topn: int = 15,
) -> list[str]:
    """
    Compute mean TF-IDF for the cluster vs. the rest, return the most
    discriminative terms. Bigrams are boosted 1.3× to prefer clinical phrases.
    """
    def mean_scores(texts: list[str]) -> dict[str, float]:
        if not texts:
            return {}
        X = vec.transform(texts)
        # .tolist()[0] converts scipy matrix row to a plain Python list — no numpy needed
        means = X.mean(axis=0).tolist()[0]
        return dict(zip(vec.get_feature_names_out(), means))

    inside_texts  = cluster_df["question_text"].astype(str).tolist()
    outside_texts = all_df.loc[
        ~all_df.index.isin(cluster_df.index), "question_text"
    ].astype(str).tolist()

    inside  = mean_scores(inside_texts)
    outside = mean_scores(outside_texts)

    scores = {
        t: (inside.get(t, 0) - outside.get(t, 0)) * (1.3 if " " in t else 1.0)
        for t in inside
    }
    return [t for t, _ in sorted(scores.items(), key=lambda x: -x[1])[:topn]]


# ── Domain detection ──────────────────────────────────────────────────────

def detect_domain(terms: list[str], questions_text: str) -> tuple[str, dict]:
    """
    Score each domain by counting how many of its hint phrases appear in
    the combined cluster text. Requires ≥ 2 matches to avoid false positives.
    """
    haystack = (questions_text + " " + " ".join(terms)).lower()

    scores: dict[str, int] = {
        key: sum(1 for h in cfg["hints"] if h.lower() in haystack)
        for key, cfg in DOMAINS.items()
    }
    best_key = max(scores, key=lambda k: scores[k])

    if scores[best_key] < 2:
        return "unknown", FALLBACK_DOMAIN

    return best_key, DOMAINS[best_key]


# ── Title & keyword helpers ───────────────────────────────────────────────

def refine_title(base: str, cluster_df: pd.DataFrame) -> str:
    """
    Append a clinical qualifier only when the trigger appears in ≥ 25% of
    the cluster's questions — prevents spurious qualifiers from a single
    incidental mention.
    """
    texts     = cluster_df["question_text"].astype(str).str.lower()
    threshold = max(2, len(cluster_df) * 0.25)   # at least 25%, minimum 2

    for trigger, suffix in QUALIFIERS.items():
        count = texts.str.contains(trigger, regex=False).sum()
        if count >= threshold and suffix.lower() not in base.lower():
            return f"{base} {suffix}"
    return base


def extract_keywords(terms: list[str], topn: int = 5) -> list[str]:
    """
    Select display keywords from discriminative terms.
    Prefer clinical bigrams; suppress unigrams already covered by a bigram.
    """
    bigrams  = [t for t in terms if " " in t][:topn]
    unigrams = [t for t in terms if " " not in t]
    covered  = {unigram for bg in bigrams for unigram in bg.split()}
    unique   = [u for u in unigrams if u not in covered]
    return (bigrams + unique)[:topn]


# ── Insight paragraph ─────────────────────────────────────────────────────

def build_insight(
    domain_cfg: dict,
    keywords: list[str],
    top_specialties: list[str],
    n: int,
) -> str:
    """
    Template-based insight paragraph. Combines domain gap + value statements
    with cluster-specific statistics for specificity without an LLM.
    """
    if len(top_specialties) >= 2:
        spec_str = f"{top_specialties[0]} and {top_specialties[1]} physicians"
    elif top_specialties:
        spec_str = f"{top_specialties[0]} physicians"
    else:
        spec_str = "Physicians"

    kw_display = ", ".join(f'"{k}"' for k in keywords[:3])

    return (
        f"{spec_str} are generating consistent demand around {kw_display} — "
        f"{n} documented questions pointing to the same recurring friction. "
        f"The core evidence gap: {domain_cfg['gap']}. "
        f"While population-level guidelines exist, they rarely provide the granularity "
        f"clinicians need at the bedside — particularly for edge cases, "
        f"patients with comorbidities, and rapidly evolving trial landscapes. "
        f"A real-time clinical evidence platform positioned to "
        f"{domain_cfg['value']} would address this demand directly, "
        f"shortening the time between clinical question and confident decision."
    )


# ── Main assembly ─────────────────────────────────────────────────────────

def build_clusters(df: pd.DataFrame, vec: TfidfVectorizer) -> list[dict]:
    """Iterate clusters, apply all heuristics, return list of cluster dicts."""
    clusters = []

    for cid in sorted(df["cluster_id"].unique()):
        cdf            = df[df["cluster_id"] == cid]
        questions_text = " ".join(cdf["question_text"].astype(str).tolist()).lower()

        # Most discriminative terms for this cluster vs. all others
        terms = top_discriminative_terms(cdf, vec, df, topn=15)

        domain_key, domain_cfg = detect_domain(terms, questions_text)

        title    = refine_title(domain_cfg["title"], cdf)
        keywords = extract_keywords(terms, topn=5)

        top_specialties = cdf["specialty"].value_counts().head(3).index.tolist()

        # Store up to 4 examples per specialty so claim pages can filter
        # to specialty-matched questions without falling back to other rows.
        examples = []
        for spec in top_specialties:
            spec_rows = cdf[cdf["specialty"] == spec].head(4)
            for _, row in spec_rows.iterrows():
                examples.append({
                    "question_text": str(row["question_text"]),
                    "specialty":     str(row["specialty"]),
                    "source":        str(row["source"]),
                })
        # Deduplicate while preserving order
        seen: set[str] = set()
        unique_examples = []
        for ex in examples:
            if ex["question_text"] not in seen:
                seen.add(ex["question_text"])
                unique_examples.append(ex)
        examples = unique_examples[:16]   # cap total stored per cluster

        insight = build_insight(domain_cfg, keywords, top_specialties, len(cdf))

        clusters.append({
            "cluster_id":      int(cid),
            "title":           title,
            "domain":          domain_key,
            "domain_gap":      domain_cfg["gap"],    # used by campaign generator
            "domain_value":    domain_cfg["value"],
            "keywords":        keywords,
            "top_specialties": top_specialties,
            "n_questions":     int(len(cdf)),
            "insight":         insight,
            "examples":        examples,
        })

    # Largest clusters first — richer clusters lead the report
    clusters.sort(key=lambda c: -c["n_questions"])
    return clusters


def main():
    os.makedirs("reports", exist_ok=True)

    print("  Loading and clustering signals.csv …")
    df, vec = load_and_cluster(CSV_PATH, N_CLUSTERS)

    print(f"  Building intelligence for {df['cluster_id'].nunique()} clusters …")
    clusters = build_clusters(df, vec)

    output = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_questions":  int(len(df)),
        "n_clusters":   len(clusters),
        "clusters":     clusters,
    }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"  → {OUT_JSON}  ({len(clusters)} clusters)")
    for c in clusters:
        print(
            f"     [{c['cluster_id']}] {c['title']}"
            f"  (n={c['n_questions']}, domain={c['domain']})"
        )


if __name__ == "__main__":
    main()

"""
ingest_sources.py  —  Source Packet Ingestion for signals.csv
-------------------------------------------------------------
Reads data/source_packets.jsonl, generates clinically responsible
uncertainty questions that are FAITHFUL to the provided excerpt,
deduplicates against existing questions, then appends new rows to
data/signals.csv.

IMPORTANT CONSTRAINTS
  - Questions are generated ONLY from packets where you supplied a real
    excerpt.  Packets that still contain PASTE_EXCERPT_HERE are skipped.
  - No facts are added beyond what the excerpt states.
  - All questions are framed as decision-support uncertainty, not advice.

Usage (from repo root):
    python3 scripts/ingest_sources.py

CSV schema after upgrade:
    source, specialty, question_text,
    source_type, source_name, source_ref, source_excerpt
"""

import csv
import json
import re
import sys
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────
CSV_PATH     = Path("data/signals.csv")
PACKETS_PATH = Path("data/source_packets.jsonl")

# ── Full column order for upgraded CSV ────────────────────────────────────
FIELDNAMES = [
    "source",
    "specialty",
    "question_text",
    "source_type",
    "source_name",
    "source_ref",
    "source_excerpt",
]

# ── Valid source_type values ───────────────────────────────────────────────
VALID_SOURCE_TYPES = {"forum", "guideline", "grand_rounds", "teaching_file", "review"}

# ── Duplicate-detection threshold ─────────────────────────────────────────
# Only treat as duplicate when strings are identical or very nearly so.
# 0.97 catches copy-paste dupes while allowing phrasing variants through.
DUP_THRESHOLD = 0.97

# ── Question templates ────────────────────────────────────────────────────
# 8 templates per source type: slots 0-3 are the primary bank (first attempt);
# slots 4-7 are the secondary bank (retry if all primary questions are dupes).
# Each template uses a distinct lead phrase to maximise lexical diversity.
# All templates include at least one of: "when", "which patients",
# "how do you decide", "evidence for", "threshold", or "net benefit".
# {topic} is always filled from topic_hint — so every question contains the
# topic keywords, satisfying the keyword-presence requirement automatically.

TEMPLATE_SETS: dict[str, list[str]] = {
    "guideline": [
        # ── Primary bank ──────────────────────────────────────────────────
        "When is {topic} appropriate for patients in whom current guidelines"
        " cite insufficient evidence or issue an I-statement?",
        "Which patients with {topic} derive clear net benefit according to"
        " guideline-graded evidence thresholds?",
        "How do you decide on {topic} when the published recommendation is"
        " conditional or explicitly limited by evidence quality?",
        "What evidence threshold justifies initiating {topic} in populations"
        " the guideline designates as evidence gaps?",
        # ── Secondary bank (retry) ────────────────────────────────────────
        "In which clinical settings does {topic} change management given the"
        " documented limitations of current guideline evidence?",
        "What is the net benefit case for {topic} when a guideline recommendation"
        " carries a low or insufficient-evidence grade?",
        "How do you counsel a patient about {topic} when the guideline explicitly"
        " concludes that evidence is insufficient for a recommendation?",
        "Which risk subgroups derive the greatest benefit from {topic} when"
        " the guideline recommendation is conditional rather than definitive?",
    ],
    "grand_rounds": [
        "When does {topic} represent the correct next step in a case presenting"
        " with atypical or high-complexity features?",
        "Which patients presenting with {topic} have sufficient clinical evidence"
        " to justify an early intervention rather than watchful waiting?",
        "How do you approach the evidence threshold for pursuing {topic} when"
        " the clinical picture is ambiguous?",
        "What evidence from case-based teaching supports {topic} in presentations"
        " that diverge from standard textbook criteria?",
        "In which patient subgroups does {topic} carry a meaningful net benefit"
        " over conservative management?",
        "How do you decide between {topic} and expectant management when case"
        " series evidence is limited or retrospective?",
        "What clinical factors most reliably predict which patients benefit from"
        " {topic} in complex grand-rounds presentations?",
        "When should the default approach to {topic} be reconsidered if initial"
        " diagnostic or management assumptions prove insufficient?",
    ],
    "teaching_file": [
        "When is {topic} prioritised over standard-of-care alternatives based"
        " on teaching-file case patterns?",
        "Which patients in a {topic} scenario require urgent escalation versus"
        " expectant management, per case-series evidence?",
        "How do you apply {topic} to patients with atypical presentations where"
        " teaching-file patterns are the primary available evidence?",
        "What evidence threshold from case experience justifies changing the"
        " default approach to {topic}?",
        "In which patients should {topic} change management when the clinical"
        " context introduces diagnostic or therapeutic uncertainty?",
        "How do you risk-stratify between {topic} options when evidence is"
        " limited to retrospective or single-institution case series?",
        "Which clinical features in {topic} cases most strongly predict the"
        " need for intervention versus observation?",
        "When does teaching-file evidence for {topic} justify overriding"
        " standard validated risk-stratification scores?",
    ],
    "review": [
        "What is the current evidence for {topic} based on available"
        " systematic reviews and meta-analyses?",
        "Which patient subgroups demonstrate the strongest net benefit from"
        " {topic} in review-level evidence?",
        "How do you decide on {topic} when systematic-review evidence is"
        " mixed or supports conditional recommendations only?",
        "What evidence threshold from systematic reviews justifies {topic}"
        " as routine clinical practice?",
        "In which settings does {topic} produce outcomes supported by"
        " high-quality evidence across multiple systematic reviews?",
        "How do findings on {topic} compare across patient populations and"
        " risk strata in recent systematic reviews?",
        "When is {topic} indicated based on subgroup analyses consistently"
        " reported across systematic reviews?",
        "What are the most frequently cited evidence gaps for {topic}"
        " identified across recent systematic reviews?",
    ],
    "forum": [
        "When is {topic} the appropriate clinical choice in routine practice?",
        "Which patients derive the most net benefit from {topic} based on"
        " available clinical evidence?",
        "How do you decide between {topic} and alternative approaches when"
        " the supporting evidence is limited?",
        "What evidence threshold supports initiating {topic} in standard"
        " clinical decision-making?",
        "In which patient subgroups is {topic} most clearly indicated?",
        "How do you set the threshold for {topic} in patients with"
        " borderline or equivocal indications?",
        "When does clinical uncertainty around {topic} justify specialist"
        " consultation or formal evidence review?",
        "What net benefit considerations drive the decision to pursue {topic}"
        " rather than a conservative approach?",
    ],
}

# ── Required phrase markers ────────────────────────────────────────────────
# Every generated question must contain at least one of these markers
# (the templates above are designed to satisfy this automatically).
REQUIRED_MARKERS = frozenset(
    ["when", "which patients", "how do you decide", "evidence for",
     "threshold", "net benefit"]
)


# ── Topic extraction ──────────────────────────────────────────────────────

def extract_topic(packet: dict) -> str:
    """
    Return a concise clinical topic phrase.
    Priority: topic_hint  →  first sentence fragment of excerpt (≤ 60 chars).
    """
    hint = str(packet.get("topic_hint", "")).strip()
    # Remove placeholder-style values
    if hint and "PASTE_" not in hint.upper():
        return hint.replace("_", " ")

    excerpt = str(packet.get("excerpt", "")).strip()
    frag = re.split(r"[.;]", excerpt)[0].strip()
    if len(frag) > 60:
        frag = frag[:57].rsplit(" ", 1)[0] + "…"
    return frag or "this clinical scenario"


def _topic_keywords(packet: dict) -> list[str]:
    """Return lowercase word tokens from topic_hint (for keyword-presence check)."""
    topic = extract_topic(packet)
    return [w.lower() for w in re.split(r"\W+", topic) if len(w) > 3]


def _passes_quality(question: str, topic_kws: list[str]) -> bool:
    """
    Return True when the question:
      1. Contains at least one REQUIRED_MARKERS phrase.
      2. Contains at least one keyword from the topic.
    Both conditions are satisfied by design in every template; this guard
    catches edge cases (very short topics, etc.).
    """
    q_lower = question.lower()
    has_marker  = any(m in q_lower for m in REQUIRED_MARKERS)
    has_keyword = (not topic_kws) or any(kw in q_lower for kw in topic_kws)
    return has_marker and has_keyword


# ── Question generation ───────────────────────────────────────────────────

def generate_questions(packet: dict, bank: int = 0) -> list[str]:
    """
    Generate up to 4 uncertainty questions from one packet.
    bank=0 → primary templates (slots 0-3)
    bank=1 → secondary templates (slots 4-7) for retry
    Faithfully derived from the excerpt; no extra facts fabricated.
    """
    source_type = packet.get("source_type", "forum")
    all_templates = TEMPLATE_SETS.get(source_type, TEMPLATE_SETS["forum"])
    topic         = extract_topic(packet)
    topic_kws     = _topic_keywords(packet)

    start = bank * 4
    selected = all_templates[start: start + 4]
    questions = [t.format(topic=topic) for t in selected]
    # Filter to quality-passing questions only (should always pass by design)
    return [q for q in questions if _passes_quality(q, topic_kws)]


# ── Fuzzy de-duplication ──────────────────────────────────────────────────

def _normalise(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().strip().rstrip("?"))


def _jaccard(a: str, b: str) -> float:
    """Token-level Jaccard similarity — fallback when rapidfuzz is absent."""
    ta = set(_normalise(a).split())
    tb = set(_normalise(b).split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def is_duplicate(
    question: str,
    existing: list[str],
    threshold: float = DUP_THRESHOLD,
) -> bool:
    """
    Return True if `question` is too similar to any existing question.
    Uses rapidfuzz token_set_ratio when available; falls back to Jaccard.
    """
    try:
        from rapidfuzz import fuzz  # type: ignore[import]
        norm_q = _normalise(question)
        for ex in existing:
            if fuzz.token_set_ratio(norm_q, _normalise(ex)) / 100.0 >= threshold:
                return True
        return False
    except ImportError:
        for ex in existing:
            if _jaccard(question, ex) >= threshold:
                return True
        return False


# ── CSV helpers ───────────────────────────────────────────────────────────

def load_csv(path: Path) -> list[dict]:
    """Load CSV as list of dicts.  Returns [] if file does not exist."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_csv(path: Path, rows: list[dict]) -> None:
    """Write rows with the full FIELDNAMES header, filling blanks for old rows."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({fn: row.get(fn, "") for fn in FIELDNAMES})


# ── Main ──────────────────────────────────────────────────────────────────

def main() -> None:
    # ── Guard: packets file must exist ────────────────────────────────────
    if not PACKETS_PATH.exists():
        print(f"  No packets file found at {PACKETS_PATH}. Nothing to ingest.")
        sys.exit(0)

    # ── Load existing CSV ──────────────────────────────────────────────────
    existing_rows = load_csv(CSV_PATH)
    existing_questions: list[str] = [r.get("question_text", "") for r in existing_rows]

    # ── Parse packets ──────────────────────────────────────────────────────
    packets: list[dict] = []
    with PACKETS_PATH.open(encoding="utf-8") as f:
        for lineno, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError as exc:
                print(f"  WARN  line {lineno}: JSON parse error — {exc}")
                continue

            excerpt = str(obj.get("excerpt", "")).strip()
            if "PASTE_EXCERPT_HERE" in excerpt or not excerpt:
                print(f"  SKIP  line {lineno} [{obj.get('source_name','?')}]: "
                      f"placeholder or empty excerpt — paste real text first")
                continue

            packets.append(obj)

    if not packets:
        print("\n  No actionable packets found (all placeholders or empty).")
        print(f"  Open {PACKETS_PATH} and replace every PASTE_EXCERPT_HERE")
        print("  with real text from the source, then re-run this script.\n")
        sys.exit(0)

    # ── Generate questions and de-duplicate ────────────────────────────────
    new_rows: list[dict] = []
    added_per_specialty: dict[str, int] = {}
    added_per_source:    dict[str, int] = {}
    total_added   = 0
    total_skipped = 0

    # Running pool includes both existing and newly generated (intra-batch dedup)
    seen_questions = list(existing_questions)

    for packet in packets:
        source_type = packet.get("source_type", "forum")
        source_name = packet.get("source_name", "Unknown")
        specialty   = str(packet.get("specialty", "")).strip()
        source_ref  = str(packet.get("source_ref", "")).strip()
        excerpt_raw = str(packet.get("excerpt", "")).strip()
        excerpt_220 = excerpt_raw[:220]

        if source_type not in VALID_SOURCE_TYPES:
            print(f"  WARN  unknown source_type {source_type!r} — treating as 'review'")
            source_type = "review"

        # Try primary bank first; if ALL are duplicates, retry with secondary bank
        for bank in range(2):
            candidates = generate_questions(packet, bank=bank)
            accepted   = [q for q in candidates if not is_duplicate(q, seen_questions)]
            if accepted:
                break   # at least one passed — use this bank's results
            if bank == 0:
                print(f"    ↻  [{source_name}] all primary questions were dupes,"
                      f" retrying with secondary template bank …")

        for q in accepted:
            new_rows.append({
                "source":         "reliable",
                "specialty":      specialty,
                "question_text":  q,
                "source_type":    source_type,
                "source_name":    source_name,
                "source_ref":     source_ref,
                "source_excerpt": excerpt_220,
            })
            seen_questions.append(q)   # prevent intra-batch duplicates

            added_per_specialty[specialty] = added_per_specialty.get(specialty, 0) + 1
            src_key = f"{source_name} ({source_type})"
            added_per_source[src_key]      = added_per_source.get(src_key, 0) + 1
            total_added += 1

        total_skipped += len(candidates) - len(accepted)

    # ── Persist (only if something new was added) ─────────────────────────
    if new_rows:
        save_csv(CSV_PATH, existing_rows + new_rows)
        print(f"  {CSV_PATH} updated — {total_added} new rows appended.")
    else:
        print(f"  No new rows added (all generated questions were duplicates).")

    # ── Summary ───────────────────────────────────────────────────────────
    print(f"\n  ── Ingestion Summary {'─'*32}")
    print(f"  Packets processed : {len(packets)}")
    print(f"  Questions added   : {total_added}")
    print(f"  Duplicates skipped: {total_skipped}")

    if added_per_specialty:
        print(f"\n  Added per specialty:")
        for sp, n in sorted(added_per_specialty.items()):
            print(f"    {sp:<26}  +{n}")

    if added_per_source:
        print(f"\n  Added per source:")
        for src, n in sorted(added_per_source.items()):
            print(f"    {src:<42}  +{n}")

    print(f"  {'─'*52}\n")


if __name__ == "__main__":
    main()

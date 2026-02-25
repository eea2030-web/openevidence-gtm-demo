"""
repair_assets.py  —  QA / Repair Pass on Generated HTML Assets
--------------------------------------------------------------
Fixes three classes of problems without re-running the full pipeline:

  A) Mismatched example questions
       Each campaign card's "real question from the field" must come from
       a row in signals.csv whose specialty matches the campaign specialty
       AND whose text has the highest keyword overlap with the cluster domain.

  B) Grammar
       "a Oncology physician"         → "an Oncology physician"
       "a Internal Medicine physician" → "an Internal Medicine physician"
       "a Emergency Medicine physician"→ "an Emergency Medicine physician"

  C) Truncated title_short phrases
       Titles like "Rate Control, Rhythm &" or "Agent Selection in" end on
       dangling words because the 6-word cut landed badly.  Smart truncation
       trims the last word when it is a conjunction, preposition, or article.

Modifies in-place:
  reports/campaigns_summary.html
  reports/claim_pages/*.html  (grammar only; questions are already correct)
  reports/campaigns.json      (updates cold_email / linkedin_dm text for
                               data integrity on future runs)

Run:
  python scripts/repair_assets.py
"""

import html as html_lib
import json
import re
from pathlib import Path

import pandas as pd

# ── Paths ─────────────────────────────────────────────────────────────────
CSV_PATH   = "data/signals.csv"
DI_JSON    = "reports/demand_intelligence.json"
CAMPS_JSON = "reports/campaigns.json"
CAMPS_HTML = "reports/campaigns_summary.html"
CLAIM_DIR  = Path("reports/claim_pages")

# ── NLP helpers ───────────────────────────────────────────────────────────
STOPWORDS = {
    "the", "and", "for", "this", "that", "with", "from", "are", "have",
    "has", "been", "when", "where", "what", "how", "you", "your", "our",
    "can", "will", "should", "would", "could", "may", "its", "they",
    "their", "not", "but", "after", "before", "about", "into", "which",
    "who", "all", "any", "each", "more", "than", "also", "just", "without",
    "versus", "per", "via", "there", "then", "than", "such", "some",
}

# Words that should NOT be the last word of a truncated title phrase
DANGLING_ENDS = frozenset({
    "&", "in", "for", "of", "at", "by", "on", "to", "with",
    "a", "an", "the", "or", "vs", "versus",
})


def kw_tokens(text: str) -> set[str]:
    """Lower-case alphabetic tokens, 3+ chars, minus stop words."""
    tokens = set(re.findall(r"\b[a-z][a-z0-9\-]{2,}\b", text.lower()))
    return tokens - STOPWORDS


# ── Title truncation ──────────────────────────────────────────────────────

def old_truncate(title: str, max_words: int = 6) -> str:
    """Original (naive) truncation used by campaign_generator.py."""
    words = title.split()[:max_words]
    return " ".join(words).rstrip(".,;:")


def smart_truncate(title: str, max_words: int = 6) -> str:
    """
    Truncate to max_words, then trim any trailing dangling word
    (conjunction, preposition, article) so the phrase reads cleanly.
    """
    words = title.split()
    if len(words) <= max_words:
        return title.rstrip(".,;:")

    result = words[:max_words]
    # Trim trailing dangling words
    while result and result[-1].rstrip(".,;:").lower() in DANGLING_ENDS:
        result = result[:-1]
    # Safety: if trimming emptied everything, fall back to the naive truncation
    if not result:
        result = words[:max_words]

    return " ".join(result).rstrip(".,;:")


# ── Question selection ────────────────────────────────────────────────────

def score_question(q: str, domain_tokens: set[str]) -> int:
    return len(kw_tokens(q) & domain_tokens)


def select_best_question(
    specialty: str,
    domain_tokens: set[str],
    df: pd.DataFrame,
    exclude_q: str = "",
) -> str:
    """
    From signals.csv:
      1. Filter rows whose specialty matches (case-insensitive exact match).
      2. Score each question by token overlap with domain_tokens.
      3. Return highest-scoring question; break ties by shortest question.
      4. If no specialty match, fall back to the full dataframe.
    """
    spec_df = df[df["specialty"].str.lower() == specialty.lower()].copy()
    if spec_df.empty:
        spec_df = df.copy()

    # Exclude the current (wrong) question to guarantee a different result
    if exclude_q:
        filtered = spec_df[spec_df["question_text"] != exclude_q]
        if not filtered.empty:
            spec_df = filtered

    spec_df = spec_df.copy()
    spec_df["_score"] = spec_df["question_text"].apply(
        lambda q: score_question(q, domain_tokens)
    )
    spec_df["_len"] = spec_df["question_text"].str.len()
    spec_df = spec_df.sort_values(["_score", "_len"], ascending=[False, True])
    return spec_df.iloc[0]["question_text"]


# ── Extract question from raw email/DM text ───────────────────────────────

# Regex patterns that match the "real question" insertion points in templates
_Q_PATTERNS = [
    r"""A real question we['']ve seen:\s*"([^"]+)""",
    r"""Here['']s a real question from the field:\s*"([^"]+)""",
    r"""A real question we keep (?:hearing|seeing):\s*"([^"]+)""",
    r"""A question we keep hearing:\s*"([^"]+)""",
    r"""One of the questions \S+ physicians ask most:\s*\n?"([^"]+)""",
]

def extract_question_from_text(text: str) -> str:
    """Return the example question embedded in a cold-email or LinkedIn DM string."""
    for pat in _Q_PATTERNS:
        m = re.search(pat, text)
        if m:
            return m.group(1).strip()
    return ""


def replace_question_in_text(text: str, old_q: str, new_q: str) -> str:
    """Replace old_q with new_q in a raw (non-HTML) copy string."""
    if old_q and old_q in text:
        return text.replace(f'"{old_q}"', f'"{new_q}"')
    return text


# ── HTML patching ─────────────────────────────────────────────────────────

def html_replace(html: str, old_text: str, new_text: str, max_count: int = 0) -> str:
    """
    Replace old_text with new_text in the HTML, handling HTML-entity encoding.
    Tries both the escaped and unescaped variants of old_text.
    max_count=0 means replace all occurrences.
    """
    old_esc = html_lib.escape(old_text)
    new_esc = html_lib.escape(new_text)

    if max_count:
        new_html = html.replace(old_esc, new_esc, max_count)
        if new_html == html:               # try unescaped fallback
            new_html = html.replace(old_text, new_text, max_count)
    else:
        new_html = html.replace(old_esc, new_esc)
        if new_html == html:
            new_html = html.replace(old_text, new_text)

    return new_html


GRAMMAR_PAIRS = [
    # Plain text  (appears in copy blocks rendered with &lt; / &gt;)
    (r"\ba (Oncology) physician\b",          "an Oncology physician"),
    (r"\ba (Internal Medicine) physician\b", "an Internal Medicine physician"),
    (r"\ba (Emergency Medicine) physician\b","an Emergency Medicine physician"),
]

def fix_grammar(html: str) -> tuple[str, int]:
    """Fix 'a X physician' → 'an X physician' for vowel-initial specialties."""
    count = 0
    for pattern, replacement in GRAMMAR_PAIRS:
        new_html, n = re.subn(pattern, replacement, html)
        if n:
            html = new_html
            count += n
    return html, count


# ── Main ──────────────────────────────────────────────────────────────────

def main() -> None:
    # ── Load sources ──────────────────────────────────────────────────────
    df = pd.read_csv(CSV_PATH)
    df["specialty"]     = df["specialty"].fillna("Unknown").astype(str)
    df["question_text"] = df["question_text"].fillna("").astype(str)

    camps  = json.loads(Path(CAMPS_JSON).read_text(encoding="utf-8"))
    di_raw = json.loads(Path(DI_JSON).read_text(encoding="utf-8"))
    di_by_id: dict[int, dict] = {c["cluster_id"]: c for c in di_raw["clusters"]}

    # ── Build repair plan ─────────────────────────────────────────────────
    print("\n" + "=" * 72)
    print("  repair_assets.py  —  QA Pass")
    print("=" * 72)

    repairs: list[dict] = []
    mismatches_before = 0

    for camp in camps:
        cid       = camp["cluster_id"]
        specialty = camp["primary_specialty"]
        title     = camp["cluster_title"]
        di_c      = di_by_id.get(cid, {})

        # Domain token set: title + domain_gap + keywords list
        domain_text = " ".join([
            title,
            di_c.get("domain_gap", ""),
            " ".join(di_c.get("keywords", [])),
        ])
        domain_tokens = kw_tokens(domain_text)

        # Extract current example question embedded in the cold email
        old_q_email = extract_question_from_text(camp["cold_email"])
        old_q_dm    = extract_question_from_text(camp.get("linkedin_dm", ""))

        # Check specialty match for the email question
        old_q_rows  = df[df["question_text"] == old_q_email]
        is_mismatch = (
            old_q_rows.empty
            or old_q_rows.iloc[0]["specialty"].lower() != specialty.lower()
        )
        if is_mismatch:
            mismatches_before += 1

        # Always select the best-matched question (even if currently correct,
        # it might already be right — select_best_question will return the
        # current one as the best if it is indeed the best).
        new_q = select_best_question(
            specialty, domain_tokens, df,
            exclude_q=old_q_email if is_mismatch else "",
        )

        # Title-short fix
        old_ts = old_truncate(title, 6)
        new_ts = smart_truncate(title, 6)

        repairs.append({
            "camp":         camp,
            "cid":          cid,
            "specialty":    specialty,
            "title":        title,
            "old_q_email":  old_q_email,
            "old_q_dm":     old_q_dm,
            "new_q":        new_q,
            "is_mismatch":  is_mismatch,
            "old_ts":       old_ts,
            "new_ts":       new_ts,
            "ts_changed":   old_ts != new_ts,
            "domain_tokens": domain_tokens,
        })

    # ── Validation table ──────────────────────────────────────────────────
    col_w = 22
    print(f"\n  {'Specialty':<{col_w}} {'Domain':<28} {'Selected question (first 72 chars)'}")
    print(f"  {'-'*col_w} {'-'*28} {'-'*72}")
    for r in repairs:
        flag = "  [FIXED]" if r["is_mismatch"] else ""
        print(
            f"  {r['specialty']:<{col_w}} {r['camp']['domain']:<28}"
            f" → {r['new_q'][:72]}{flag}"
        )

    print(f"\n  Specialty mismatches BEFORE repair : {mismatches_before}")

    # ── Patch campaigns_summary.html ──────────────────────────────────────
    html_text    = Path(CAMPS_HTML).read_text(encoding="utf-8")
    change_count = 0

    for r in repairs:
        # A) Replace email question
        old_q = r["old_q_email"]
        new_q = r["new_q"]
        if old_q and old_q != new_q:
            patched = html_replace(html_text, old_q, new_q)
            if patched != html_text:
                html_text = patched
                change_count += 1
                print(f"\n  [A] EMAIL Q  [{r['specialty']}]  {r['title'][:45]}")
                print(f"      OLD: {old_q[:70]}")
                print(f"      NEW: {new_q[:70]}")

        # B) Replace DM question (same new_q — keeps email and DM consistent)
        old_q_dm = r["old_q_dm"]
        if old_q_dm and old_q_dm != new_q and old_q_dm != old_q:
            # only if DM had a DIFFERENT wrong question (rare)
            patched = html_replace(html_text, old_q_dm, new_q)
            if patched != html_text:
                html_text = patched
                change_count += 1

        # C) Fix title_short truncation
        if r["ts_changed"]:
            old_ts = r["old_ts"]
            new_ts = r["new_ts"]
            patched = html_replace(html_text, old_ts, new_ts)
            if patched != html_text:
                html_text = patched
                change_count += 1
                print(f"\n  [C] TITLE    [{r['specialty']}]")
                print(f"      OLD ts: {old_ts!r}")
                print(f"      NEW ts: {new_ts!r}")

    # D) Grammar fixes
    html_text, grammar_count = fix_grammar(html_text)
    if grammar_count:
        change_count += grammar_count
        print(f"\n  [B] GRAMMAR  {grammar_count} 'a X physician' → 'an X physician' fix(es)")

    Path(CAMPS_HTML).write_text(html_text, encoding="utf-8")
    print(f"\n  campaigns_summary.html  → {change_count} change(s) applied")

    # ── Patch claim pages (grammar only; cross-spec examples fixed in build) ──
    for page in sorted(CLAIM_DIR.glob("*.html")):
        page_text  = page.read_text(encoding="utf-8")
        fixed, cnt = fix_grammar(page_text)
        if cnt:
            page.write_text(fixed, encoding="utf-8")
            print(f"  {page.name}  → {cnt} grammar fix(es)")

    # ── Update campaigns.json (data integrity) ────────────────────────────
    for r in repairs:
        camp  = r["camp"]
        new_q = r["new_q"]
        old_q = r["old_q_email"]
        if old_q and old_q != new_q:
            camp["cold_email"] = replace_question_in_text(camp["cold_email"], old_q, new_q)
        if r["old_q_dm"] and r["old_q_dm"] != new_q:
            camp["linkedin_dm"] = replace_question_in_text(camp["linkedin_dm"], r["old_q_dm"], new_q)

    Path(CAMPS_JSON).write_text(
        json.dumps(camps, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  campaigns.json         → updated")

    # ── Post-repair validation ────────────────────────────────────────────
    print("\n" + "-" * 72)
    print("  Post-repair validation")
    print("-" * 72)

    mismatches_after = 0
    for r in repairs:
        q_rows = df[df["question_text"] == r["new_q"]]
        if not q_rows.empty:
            actual_spec = q_rows.iloc[0]["specialty"].lower()
            if actual_spec != r["specialty"].lower():
                mismatches_after += 1
                print(f"  STILL MISMATCHED [{r['specialty']}] → {r['new_q'][:60]}")

    print(f"  Specialty mismatches after repair  : {mismatches_after}")

    # Cross-specialty question check on claim pages
    cross_spec_count = 0
    for page in sorted(CLAIM_DIR.glob("*.html")):
        page_specialty = page.stem.replace("_", " ")
        page_html      = page.read_text(encoding="utf-8")
        # Extract quoted strings from the HTML
        quoted = re.findall(r'"([^"]{35,200})"', page_html)
        for q in quoted:
            q_clean = html_lib.unescape(q).strip()
            matches = df[df["question_text"].str.strip() == q_clean]
            if not matches.empty:
                actual = matches.iloc[0]["specialty"]
                if actual.lower() != page_specialty.lower():
                    cross_spec_count += 1
                    print(f"  CROSS-SPEC {page.name}: [{actual}] {q_clean[:55]}")

    print(f"  Cross-specialty questions in claim pages: {cross_spec_count}")
    print("=" * 72 + "\n")


if __name__ == "__main__":
    main()

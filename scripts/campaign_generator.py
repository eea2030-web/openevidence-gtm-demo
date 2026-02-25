"""
campaign_generator.py  —  Part 3: Campaign Generator
------------------------------------------------------
For each cluster in demand_intelligence.json, generates:
  • cold email (100–150 words, personalisation-ready)
  • LinkedIn DM (3–5 lines)
  • landing page headline + subheadline

All copy is template-based (no LLM), clinically responsible,
and framed as decision support — never as treatment advice.

Outputs:
  reports/campaigns.json
  reports/campaigns_summary.html
"""

import os
import json
import re
import textwrap

IN_JSON  = "reports/demand_intelligence.json"
OUT_JSON = "reports/campaigns.json"
OUT_HTML = "reports/campaigns_summary.html"

# ── Copy templates ────────────────────────────────────────────────────────
# Placeholders use {key} Python format strings.
# Designed to stay within 100-150 words for cold emails when filled.

# Three cold email variants — rotated by cluster_id % 3 for variety
COLD_EMAIL_TEMPLATES = [
    """\
Subject: How {specialty} physicians are navigating {title_short} right now

Hi Dr. [Name],

Quick question: when a case hinges on {title_short}, \
where do you go for the most current evidence?

We've been mapping real clinical questions from {specialty} \
physicians across the country. One of the highest-friction areas: \
{gap_short}.

A real question we keep seeing: "{example_q}"

OpenEvidence is being built to surface synthesized, up-to-date \
evidence for exactly this kind of decision — fast, at the \
point of care, without the noise of a generic search.

We're inviting a small group of {specialty} physicians to shape \
the product before we open broadly. No spam, no commitment — \
just early access and a voice in what we build.

Worth 15 minutes?

[Your name]
OpenEvidence · early@openevidence.com""",

    """\
Subject: A clinical question your colleagues keep asking about {title_short}

Hi Dr. [Name],

We've been analysing where {specialty} physicians face the \
most clinical uncertainty. One theme keeps surfacing: {gap_short}.

Here's a real question from the field: "{example_q}"

Most physicians we've spoken to reach for a search engine — \
and leave more uncertain than when they started.

OpenEvidence is building a point-of-care evidence layer that \
synthesises current trial data, guidelines, and edge-case \
scenarios into a single trusted answer.

We're in early access and looking for {specialty} clinicians \
who want to help shape it. Honest feedback, no strings attached.

Interested in a 15-minute conversation?

[Your name]
OpenEvidence · early@openevidence.com""",

    """\
Subject: Real-time evidence for {title_short} — early access invite

Hi Dr. [Name],

One of the questions {specialty} physicians ask most: \
"{example_q}"

Guideline answers exist — but they rarely account for \
{gap_short}. The result is inconsistency, delays, and \
sub-optimal decisions at the bedside.

We're building OpenEvidence to fix that: a real-time \
clinical evidence platform that gives you a trusted, \
synthesised answer in the time it takes to unlock your phone.

We're hand-selecting {specialty} physicians for early access \
and product input. No commitment, no spam — just an \
invitation to shape something that could genuinely \
improve how you work.

Interested?

[Your name]
OpenEvidence · early@openevidence.com""",
]

# Three LinkedIn DM variants — rotated by cluster_id % 3
LINKEDIN_DM_TEMPLATES = [
    """\
Hi Dr. [Name] — I came across your {specialty} work and wanted to reach out directly.

We're mapping where clinicians face the most evidence gaps. \
One of the highest-signal areas in {specialty} right now: {title_short}.

A question we keep hearing: "{example_q}"

We're building point-of-care decision support for exactly this — \
and looking for {specialty} physicians to give early feedback.

Would you be open to a 15-minute call?""",

    """\
Hi Dr. [Name] — quick question for {article} {specialty} physician.

How do you currently handle clinical uncertainty around {title_short}? \
It's one of the top friction points we're hearing about.

We're building OpenEvidence to give clinicians a fast, \
synthesised answer when guidelines aren't enough.

Would love 15 minutes to show you what we're building \
and get your input.""",

    """\
Hi Dr. [Name],

Saw your {specialty} background — relevant to something we're working on.

We've documented {n_questions} clinical questions around {title_short} \
with no reliable real-time answer source.

OpenEvidence is being built to change that. Early access, \
physician-shaped product.

Worth a quick call this week?""",
]

# ── Doctor-page deep-link campaign copy ──────────────────────────────────
# These are training-era-framed subject lines and CTAs designed to link to
# doctor-level personalized pages (reports/doctor_pages/{Spec}/{id}.html).
# {specialty}, {title_short}, and {article} are the only filled placeholders.
# All copy is probabilistic / inferential — never claims personal activity.

DOCTOR_EMAIL_SUBJECTS = [
    "Colleagues from your training era are revisiting {title_short}",
    "A pattern in {specialty} practice that peers in your cohort are navigating",
    "Evidence update for {specialty} clinicians — decisions around {title_short}",
]

DOCTOR_PAGE_CTAS = [
    "View your peer-informed profile →",
    "See what clinicians like you are asking →",
    "Explore your personalised evidence brief →",
]

# Three landing page variants — rotated by cluster_id % 3
LANDING_PAGE_TEMPLATES = [
    {
        "headline":    "The evidence you need — when {title_short} can't wait.",
        "subheadline": (
            "OpenEvidence gives {specialty} physicians real-time, synthesised guidance on "
            "{gap_short}. No search noise. No outdated guidelines. Just the answer."
        ),
    },
    {
        "headline":    "{n_questions} clinical questions. One platform built to answer them.",
        "subheadline": (
            "Across {specialty}, clinicians are asking about {title_short} — and not finding "
            "reliable, up-to-date answers. OpenEvidence is changing that."
        ),
    },
    {
        "headline":    "Real-time clinical evidence for {specialty} decisions that matter.",
        "subheadline": (
            "From {title_short} to complex edge cases — OpenEvidence synthesises "
            "current trial data and guidelines into point-of-care decision support."
        ),
    },
]


# ── Helper functions ──────────────────────────────────────────────────────

_DANGLING = frozenset({"&", "in", "for", "of", "at", "by", "on", "to", "with", "a", "an", "the", "or"})

def truncate(text: str, max_words: int) -> str:
    """
    Return first max_words words, strip trailing punctuation, and trim any
    dangling conjunction/preposition so the phrase reads as a complete unit.
    """
    words = text.split()
    if len(words) <= max_words:
        return text.rstrip(".,;:")
    result = words[:max_words]
    while result and result[-1].rstrip(".,;:").lower() in _DANGLING:
        result = result[:-1]
    if not result:
        result = words[:max_words]
    return " ".join(result).rstrip(".,;:")


def best_example(cluster: dict) -> str:
    """
    Pick the most illustrative example question:
      1. Prefer questions whose specialty matches the cluster's primary_specialty.
      2. Within matching questions, prefer those ≥ 40 chars.
      3. Fall back to any example if no specialty match exists.
    """
    primary_spec = (cluster["top_specialties"][0] if cluster["top_specialties"] else "").lower()

    # First pass: specialty-matched examples
    for ex in cluster["examples"]:
        if ex.get("specialty", "").lower() == primary_spec:
            q = ex["question_text"].strip()
            if len(q) >= 40:
                return q

    # Second pass: any example with enough length
    for ex in cluster["examples"]:
        q = ex["question_text"].strip()
        if len(q) >= 40:
            return q

    return cluster["examples"][0]["question_text"] if cluster["examples"] else "this clinical scenario"


def article(word: str) -> str:
    """Return 'an' if word starts with a vowel sound, else 'a'."""
    return "an" if word and word[0].lower() in "aeiou" else "a"


def cap_question(text: str, max_words: int = 22) -> str:
    """Cap example question length to keep email within word budget."""
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]) + "…"


def fill_template(template: str, **kwargs) -> str:
    """Fill a template string, silently ignoring unused keys."""
    try:
        return template.format(**kwargs)
    except KeyError as e:
        # Fallback: replace only the keys we have
        result = template
        for k, v in kwargs.items():
            result = result.replace(f"{{{k}}}", str(v))
        return result


# ── Campaign builders ─────────────────────────────────────────────────────

def build_cold_email(cluster: dict, variant: int) -> str:
    specialty   = cluster["top_specialties"][0] if cluster["top_specialties"] else "Internal Medicine"
    title_short = truncate(cluster["title"], 6)
    gap_short   = truncate(cluster["domain_gap"], 10)
    example_q   = cap_question(best_example(cluster), max_words=20)

    tpl = COLD_EMAIL_TEMPLATES[variant % len(COLD_EMAIL_TEMPLATES)]
    return fill_template(
        tpl,
        specialty=specialty,
        title_short=title_short,
        gap_short=gap_short,
        example_q=example_q,
        n_questions=cluster["n_questions"],
    )


def build_linkedin_dm(cluster: dict, variant: int) -> str:
    specialty   = cluster["top_specialties"][0] if cluster["top_specialties"] else "Internal Medicine"
    title_short = truncate(cluster["title"], 6)
    example_q   = cap_question(best_example(cluster), max_words=18)

    tpl = LINKEDIN_DM_TEMPLATES[variant % len(LINKEDIN_DM_TEMPLATES)]
    return fill_template(
        tpl,
        specialty=specialty,
        title_short=title_short,
        example_q=example_q,
        n_questions=cluster["n_questions"],
        article=article(specialty),
    )


def build_doctor_campaign(cluster: dict, variant: int) -> dict[str, str]:
    """
    Generate training-era-framed email subject + CTA copy for doctor-page targeting.
    Deep-link URL uses a placeholder {doctor_id} that gets filled at send time.
    All copy is inferential — never claims access to private data.
    """
    specialty   = cluster["top_specialties"][0] if cluster["top_specialties"] else "your specialty"
    title_short = truncate(cluster["title"], 6)
    idx         = variant % len(DOCTOR_EMAIL_SUBJECTS)
    subject     = fill_template(
        DOCTOR_EMAIL_SUBJECTS[idx],
        specialty=specialty, title_short=title_short, article=article(specialty),
    )
    cta_text    = DOCTOR_PAGE_CTAS[idx]
    spec_safe   = re.sub(r"[^\w]", "_", specialty)
    cta_url     = f"reports/doctor_pages/{spec_safe}/{{doctor_id}}.html"

    return {
        "subject":  subject,
        "cta_text": cta_text,
        "cta_url":  cta_url,
    }


def build_landing_page(cluster: dict, variant: int) -> dict[str, str]:
    specialty   = cluster["top_specialties"][0] if cluster["top_specialties"] else "clinicians"
    title_short = truncate(cluster["title"], 6)
    gap_short   = truncate(cluster["domain_gap"], 10)

    tpl = LANDING_PAGE_TEMPLATES[variant % len(LANDING_PAGE_TEMPLATES)]
    return {
        "headline":    fill_template(tpl["headline"],    specialty=specialty, title_short=title_short, gap_short=gap_short, n_questions=cluster["n_questions"]),
        "subheadline": fill_template(tpl["subheadline"], specialty=specialty, title_short=title_short, gap_short=gap_short, n_questions=cluster["n_questions"]),
    }


# ── HTML summary renderer ─────────────────────────────────────────────────

ACCENT_BY_SPECIALTY = {
    "Internal Medicine":  "#2563eb",
    "Cardiology":         "#dc2626",
    "Emergency Medicine": "#d97706",
    "Oncology":           "#7c3aed",
}

def specialty_accent(spec: str) -> str:
    return ACCENT_BY_SPECIALTY.get(spec, "#2563eb")


def render_summary_html(campaigns: list[dict], generated_at: str) -> str:
    cards = ""
    for camp in campaigns:
        accent = specialty_accent(camp["primary_specialty"])
        # Escape HTML in copy blocks, preserve newlines
        def esc(text: str) -> str:
            return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")

        cards += f"""\
  <div class="card" style="border-top: 4px solid {accent}">
    <div class="card-header">
      <span class="spec-pill" style="background:{accent}20; color:{accent}">{camp["primary_specialty"]}</span>
      <h3>{camp["cluster_title"]}</h3>
      <p class="meta-line">{camp["n_questions"]} questions &nbsp;·&nbsp; domain: {camp["domain"]}</p>
    </div>

    <div class="two-col">
      <div>
        <p class="block-label" style="color:{accent}">Cold Email</p>
        <div class="copy-box" style="border-left-color:{accent}">{esc(camp["cold_email"])}</div>
      </div>
      <div>
        <p class="block-label" style="color:{accent}">LinkedIn DM</p>
        <div class="copy-box" style="border-left-color:{accent}">{esc(camp["linkedin_dm"])}</div>
      </div>
    </div>

    <div class="lp-box">
      <p class="block-label" style="color:{accent}">Landing Page Copy</p>
      <p class="lp-headline">"{camp["landing_page"]["headline"]}"</p>
      <p class="lp-sub">{camp["landing_page"]["subheadline"]}</p>
    </div>

    <div class="dr-box">
      <p class="block-label" style="color:#0369a1">Doctor-Page Deep-Link Campaign</p>
      <p class="dr-subject"><strong>Subject:</strong> {camp["doctor_campaign"]["subject"]}</p>
      <p class="dr-cta"><strong>CTA:</strong> {camp["doctor_campaign"]["cta_text"]}</p>
      <p class="dr-url" style="font-size:11px;color:#94a3b8">
        URL pattern: <code>{camp["doctor_campaign"]["cta_url"]}</code>
        &nbsp;(replace {{doctor_id}} at send time)
      </p>
    </div>
  </div>"""

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>OpenEvidence · Campaign Summary</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
      background: #f4f6f9;
      color: #1a1a2e;
      padding: 36px 24px 60px;
    }}
    .page-header {{
      max-width: 980px;
      margin: 0 auto 36px;
      padding-bottom: 18px;
      border-bottom: 2px solid #e2e8f0;
    }}
    .page-header h1 {{ font-size: 26px; font-weight: 800; color: #0f1f40; }}
    .page-header p  {{ color: #6b7280; margin-top: 6px; font-size: 13px; }}

    .card {{
      background: #fff;
      border-radius: 14px;
      padding: 28px 30px;
      margin: 0 auto 28px;
      max-width: 980px;
      box-shadow: 0 1px 6px rgba(0,0,0,.07);
    }}
    .card-header {{ margin-bottom: 22px; }}
    .spec-pill {{
      display: inline-block;
      font-size: 11px;
      font-weight: 700;
      padding: 3px 11px;
      border-radius: 999px;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 10px;
    }}
    .card-header h3 {{ font-size: 19px; font-weight: 700; color: #0f1f40; margin-bottom: 4px; }}
    .meta-line {{ font-size: 12px; color: #9ca3af; }}

    .two-col {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 20px;
      margin-bottom: 20px;
    }}
    @media (max-width: 680px) {{ .two-col {{ grid-template-columns: 1fr; }} }}

    .block-label {{
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.09em;
      margin-bottom: 8px;
    }}
    .copy-box {{
      background: #f8fafc;
      border: 1px solid #e5e7eb;
      border-left: 3px solid;
      border-radius: 8px;
      padding: 14px 16px;
      font-size: 13px;
      line-height: 1.75;
      color: #374151;
      white-space: pre-wrap;
    }}
    .lp-box {{
      background: #f0f9ff;
      border: 1px solid #bae6fd;
      border-radius: 10px;
      padding: 18px 22px;
    }}
    .lp-headline {{
      font-size: 19px;
      font-weight: 800;
      color: #0f1f40;
      margin: 8px 0 8px;
      line-height: 1.3;
    }}
    .lp-sub {{ font-size: 14px; color: #4b5563; line-height: 1.65; }}
    .dr-box {{
      background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 10px;
      padding: 16px 22px; margin-top: 14px;
    }}
    .dr-subject {{ font-size: 14px; color: #0f172a; margin-bottom: 6px; }}
    .dr-cta     {{ font-size: 14px; color: #0f172a; margin-bottom: 6px; }}
    code {{ font-family: monospace; font-size: 11px; }}

    .page-footer {{ text-align: center; color: #9ca3af; font-size: 12px; margin-top: 12px; }}
  </style>
</head>
<body>

  <div class="page-header">
    <h1>OpenEvidence · GTM Campaign Summary</h1>
    <p>Generated {generated_at} · {len(campaigns)} campaign sets · For internal use only</p>
  </div>

  {cards}

  <p class="page-footer">OpenEvidence GTM Intelligence · Not for external distribution</p>

</body>
</html>"""


# ── Main ──────────────────────────────────────────────────────────────────

def main():
    with open(IN_JSON, encoding="utf-8") as f:
        data = json.load(f)

    campaigns = []
    for cluster in data["clusters"]:
        variant = cluster["cluster_id"] % 3   # rotate templates for variety

        campaigns.append({
            "cluster_id":        cluster["cluster_id"],
            "cluster_title":     cluster["title"],
            "domain":            cluster["domain"],
            "primary_specialty": cluster["top_specialties"][0] if cluster["top_specialties"] else "General",
            "n_questions":       cluster["n_questions"],
            "cold_email":        build_cold_email(cluster, variant),
            "linkedin_dm":       build_linkedin_dm(cluster, variant),
            "landing_page":      build_landing_page(cluster, variant),
            "doctor_campaign":   build_doctor_campaign(cluster, variant),
        })

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(campaigns, f, indent=2, ensure_ascii=False)
    print(f"  → {OUT_JSON}  ({len(campaigns)} campaigns)")

    html = render_summary_html(campaigns, data["generated_at"])
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  → {OUT_HTML}")


if __name__ == "__main__":
    main()

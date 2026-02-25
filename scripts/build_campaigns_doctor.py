"""
build_campaigns_doctor.py — Per-Doctor Multi-Channel Campaign Generator

For each doctor in data/public_doctors.csv, generates:
  • 3 email subject variants
  • Email body (120–180 words)
  • 2 LinkedIn DM variants
  • 1 ad copy block (headline + primary text + CTA)

All copy references:
  • "peer patterns" (aggregate, not individual)
  • "guideline uncertainty"
  • "new evidence moves fast"
  • Deep link with UTM parameters

Outputs
-------
  reports/campaigns_doctor.json
  reports/campaigns_doctor_summary.html

Run standalone:
    python3 scripts/build_campaigns_doctor.py
"""

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

DOCTORS_CSV = Path("data/public_doctors.csv")
OUT_JSON    = Path("reports/campaigns_doctor.json")
OUT_HTML    = Path("reports/campaigns_doctor_summary.html")

# ── Specialty knowledge ────────────────────────────────────────────────────

_DOMAINS = {
    "Internal Medicine":  [
        "VTE anticoagulation duration", "SGLT2 inhibitors in non-diabetic CKD",
        "aspirin in primary prevention", "troponin interpretation in non-cardiac illness",
    ],
    "Cardiology": [
        "AFib rate vs rhythm control in CKD", "PCSK9 inhibitor thresholds",
        "coronary calcium scoring in borderline-risk patients", "DOAC dosing with fluctuating eGFR",
    ],
    "Emergency Medicine": [
        "sepsis antibiotic timing relative to cultures", "hs-troponin delta thresholds",
        "AFib with RVR management in borderline-hemodynamic patients",
        "head trauma imaging in anticoagulated patients",
    ],
    "Oncology": [
        "immunotherapy rechallenge after grade 3 irAE", "ctDNA clinical utility vs radiographic surveillance",
        "cancer screening cessation in limited life expectancy", "treatment sequencing after immunotherapy failure",
    ],
}
_DEFAULT_DOMAINS = ["clinical evidence gaps", "guideline-acknowledged uncertainty"]

_GUIDELINE_BODIES = {
    "Internal Medicine":  "USPSTF / ACP",
    "Cardiology":         "ACC/AHA",
    "Emergency Medicine": "ACEP / Surviving Sepsis Campaign",
    "Oncology":           "ASCO / NCCN",
}

_GUIDELINE_NOTES = {
    "Internal Medicine": (
        "USPSTF and ACP guidelines acknowledge insufficient evidence or conditional "
        "recommendations in aspirin primary prevention (age >60), statin deprescribing "
        "in frail adults, and extended anticoagulation after unprovoked VTE — "
        "creating real bedside friction for internists across practice settings."
    ),
    "Cardiology": (
        "The 2023 ACC/AHA guidelines carry Class IIb recommendations for coronary calcium "
        "scoring in borderline-risk patients, and conditional evidence for DOAC dosing "
        "in CKD-AF. New evidence in these domains moves fast — and practice patterns "
        "diverge significantly by training era."
    ),
    "Emergency Medicine": (
        "ACEP clinical policies and the Surviving Sepsis Campaign both note multiple "
        "acceptable pathways for hs-troponin algorithms and early sepsis management — "
        "leaving significant discretion to institutional protocol and individual training. "
        "New evidence moves fast; the gap between trial publication and ED protocol "
        "update can span years."
    ),
    "Oncology": (
        "ASCO designates immunotherapy rechallenge after serious irAEs as a "
        "conditional-evidence area. ctDNA clinical utility in the absence of radiographic "
        "progression is an open ASCO evidence gap. These areas evolve quarter to quarter — "
        "a real-time synthesis platform changes decisions at the point of care."
    ),
}

_EXAMPLE_QUESTIONS = {
    "Internal Medicine":  "After an unprovoked DVT, how long should anticoagulation continue?",
    "Cardiology":         "When does coronary calcium scoring change management in borderline-risk patients?",
    "Emergency Medicine": "Which hs-troponin pathway best supports safe low-risk chest pain discharge?",
    "Oncology":           "When is immunotherapy rechallenge appropriate after grade 3 irAE resolution?",
}

_EMAIL_SUBJECTS = [
    "Colleagues from your cohort are navigating {domain_1} differently",
    "{specialty} physicians are asking: {example_q_short}",
    "New evidence on {domain_1} — what your {specialty} peers need to know",
]

_EMAIL_BODY = """\
Hi Dr. {last_init}.,

Clinicians like you — {specialty} physicians trained at programmes like {training} — \
are consistently generating questions around {domain_1} and {domain_2}.

{guideline_note}

A question your peers keep asking:
"{example_q}"

OpenEvidence maps where real clinical uncertainty lives — not what textbooks say, \
but where {specialty} clinicians are making decisions without reliable real-time evidence.

We're building a platform to surface exactly this: synthesised, guideline-aware \
answers at the point of care — because new evidence moves fast and practice patterns \
diverge.

[View your peer-informed profile →]
{profile_url}

We'd love your input. No spam. No commitment.

OpenEvidence · early@openevidence.com\
"""

_LINKEDIN_DMS = [
    (
        "Hi Dr. {last_init}. — your {specialty} background caught my eye. "
        "We've been mapping where clinicians in your cohort face the most clinical friction. "
        "{domain_1} is near the top. Would you be open to seeing your peer-informed profile? "
        "New evidence moves fast in this domain and we want your input on what matters most."
    ),
    (
        "Hi Dr. {last_init}. — quick note for a {specialty} physician. "
        "We're building real-time evidence support for decisions like {domain_1} and {domain_2} "
        "— exactly the gaps that {guideline} guidelines haven't fully resolved. "
        "We'd value 15 minutes to show you what we're seeing from your cohort's peer patterns."
    ),
]

_AD_COPY = {
    "headline":     "The {specialty} questions your peers can't answer fast enough",
    "primary_text": (
        "Clinicians like you are navigating evidence gaps in {domain_1} and {domain_2} — "
        "areas where {guideline} guidelines acknowledge uncertainty. "
        "New evidence moves fast. OpenEvidence brings synthesised, real-time answers "
        "to the point of care, grounded in the peer patterns of your specialty cohort."
    ),
    "cta": "View your peer-informed profile →",
}

_ACCENT_MAP = {
    "Internal Medicine":  "#2563eb",
    "Cardiology":         "#dc2626",
    "Emergency Medicine": "#d97706",
    "Oncology":           "#7c3aed",
}


# ── Campaign builder ───────────────────────────────────────────────────────

def _safe(s: str) -> str:
    return re.sub(r"[^\w]", "_", s)


def build_doctor_campaign(doctor: dict) -> dict:
    specialty  = doctor.get("specialty", "Medicine")
    last_init  = doctor.get("last_name_initial", "?")
    first_name = doctor.get("first_name", "Dr")
    doctor_id  = doctor.get("doctor_id", "unknown")
    training   = doctor.get("training_institution", "your institution")
    grad_dec   = doctor.get("graduation_decade", "your cohort")

    domains   = _DOMAINS.get(specialty, _DEFAULT_DOMAINS)
    domain_1  = domains[0] if domains else "clinical evidence gaps"
    domain_2  = domains[1] if len(domains) > 1 else "related decision points"
    guideline = _GUIDELINE_BODIES.get(specialty, "major guideline bodies")
    gl_note   = _GUIDELINE_NOTES.get(specialty, "")
    example_q = _EXAMPLE_QUESTIONS.get(specialty, "How do you navigate this evidence gap?")

    # Shorten example_q for subject line
    example_q_short = example_q[:60] + "…" if len(example_q) > 60 else example_q

    spec_safe   = _safe(specialty)
    profile_url = (
        f"reports/doctor_pages/{spec_safe}/{doctor_id}.html"
        f"?utm_source=email&utm_campaign=doctor_{doctor_id}&utm_medium=outbound"
    )

    subjects = [
        s.format(
            domain_1=domain_1, specialty=specialty,
            example_q_short=example_q_short,
        )
        for s in _EMAIL_SUBJECTS
    ]

    email_body = _EMAIL_BODY.format(
        last_init=last_init, specialty=specialty, training=training,
        domain_1=domain_1, domain_2=domain_2, guideline_note=gl_note,
        example_q=example_q, profile_url=profile_url,
    )

    linkedin_dms = [
        v.format(
            last_init=last_init, specialty=specialty,
            domain_1=domain_1, domain_2=domain_2, guideline=guideline,
        )
        for v in _LINKEDIN_DMS
    ]

    ad = {
        k: v.format(
            specialty=specialty, domain_1=domain_1,
            domain_2=domain_2, guideline=guideline,
        )
        for k, v in _AD_COPY.items()
    }

    return {
        "doctor_id":      doctor_id,
        "display_name":   f"Dr. {first_name} {last_init}.",
        "specialty":      specialty,
        "training":       training,
        "grad_decade":    grad_dec,
        "profile_url":    profile_url,
        "email_subjects": subjects,
        "email_body":     email_body,
        "linkedin_dms":   linkedin_dms,
        "ad_copy":        ad,
    }


# ── HTML summary ───────────────────────────────────────────────────────────

def _esc(t: str) -> str:
    return (
        t.replace("&", "&amp;")
         .replace("<", "&lt;")
         .replace(">", "&gt;")
         .replace("\n", "<br>")
    )


def render_summary_html(campaigns: list[dict], generated_at: str) -> str:
    rows_html = ""
    for c in campaigns:
        accent   = _ACCENT_MAP.get(c["specialty"], "#2563eb")
        subjects = "".join(
            f"<li style='margin:3px 0;font-size:13px'>{_esc(s)}</li>"
            for s in c["email_subjects"]
        )
        dms = "".join(
            f'<div class="copy-box" style="border-left-color:{accent};margin-bottom:10px">'
            f'{_esc(dm)}</div>'
            for dm in c["linkedin_dms"]
        )
        rows_html += f"""\
<div class="card" style="border-left:4px solid {accent}">
  <div class="card-header">
    <span class="spec-pill" style="background:{accent}20;color:{accent}">{c["specialty"]}</span>
    <span class="doc-name">{c["display_name"]}</span>
    <span class="doc-meta">{_esc(c["training"])} · {c["grad_decade"]}</span>
  </div>
  <a class="profile-link" href="{c["profile_url"]}">View doctor page →</a>
  <div class="two-col">
    <div>
      <p class="block-label" style="color:{accent}">Email Subjects (3 variants)</p>
      <ul style="padding-left:16px;margin:0">{subjects}</ul>
      <p class="block-label" style="color:{accent};margin-top:14px">Email Body</p>
      <div class="copy-box" style="border-left-color:{accent}">{_esc(c["email_body"])}</div>
    </div>
    <div>
      <p class="block-label" style="color:{accent}">LinkedIn DMs (2 variants)</p>
      {dms}
      <p class="block-label" style="color:{accent};margin-top:14px">Ad Copy</p>
      <div class="copy-box" style="border-left-color:{accent}">
        <strong>{_esc(c["ad_copy"]["headline"])}</strong><br><br>
        {_esc(c["ad_copy"]["primary_text"])}<br><br>
        <em style="color:{accent}">{_esc(c["ad_copy"]["cta"])}</em>
      </div>
    </div>
  </div>
</div>"""

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>OpenEvidence · Doctor Campaign Summary</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
           background: #f4f6f9; color: #1a1a2e; padding: 32px 20px 60px; }}
    .header {{ max-width: 980px; margin: 0 auto 32px; padding-bottom: 16px;
               border-bottom: 2px solid #e2e8f0; }}
    .header h1 {{ font-size: 24px; font-weight: 800; color: #0f1f40; }}
    .header p  {{ color: #6b7280; font-size: 13px; margin-top: 6px; }}
    .card {{ background: #fff; border-radius: 14px; padding: 24px 28px;
             margin: 0 auto 24px; max-width: 980px;
             box-shadow: 0 1px 6px rgba(0,0,0,.07); }}
    .card-header {{ margin-bottom: 14px; }}
    .spec-pill {{ display: inline-block; font-size: 11px; font-weight: 700;
                  padding: 3px 10px; border-radius: 999px; letter-spacing: .05em;
                  text-transform: uppercase; }}
    .doc-name  {{ font-size: 16px; font-weight: 700; color: #0f1f40;
                  display: block; margin: 6px 0 2px; }}
    .doc-meta  {{ font-size: 12px; color: #6b7280; display: block; }}
    .profile-link {{ display: inline-block; font-size: 12px; color: #2563eb;
                     margin-bottom: 14px; text-decoration: none; }}
    .profile-link:hover {{ text-decoration: underline; }}
    .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
    @media (max-width: 680px) {{ .two-col {{ grid-template-columns: 1fr; }} }}
    .block-label {{ font-size: 11px; font-weight: 700; text-transform: uppercase;
                    letter-spacing: .08em; margin-bottom: 6px; }}
    .copy-box {{ background: #f8fafc; border: 1px solid #e5e7eb; border-left: 3px solid;
                 border-radius: 8px; padding: 12px 14px; font-size: 13px;
                 line-height: 1.7; color: #374151; white-space: pre-wrap; }}
    .footer {{ text-align: center; color: #9ca3af; font-size: 12px; margin-top: 12px; }}
  </style>
</head>
<body>
  <div class="header">
    <h1>OpenEvidence · Doctor Campaign Summary</h1>
    <p>Generated {generated_at} · {len(campaigns)} doctor campaign(s) · Internal use only</p>
  </div>
  {rows_html}
  <p class="footer">OpenEvidence GTM Intelligence · Not for external distribution</p>
</body>
</html>"""


# ── Main ───────────────────────────────────────────────────────────────────

def main() -> None:
    if not DOCTORS_CSV.exists():
        print(f"  {DOCTORS_CSV} not found — run build_doctor_pages.py first.")
        return

    with DOCTORS_CSV.open(newline="", encoding="utf-8") as f:
        doctors = list(csv.DictReader(f))

    campaigns    = [build_doctor_campaign(d) for d in doctors]
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with OUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(campaigns, f, indent=2, ensure_ascii=False)
    print(f"  → {OUT_JSON}  ({len(campaigns)} doctor campaign(s))")

    with OUT_HTML.open("w", encoding="utf-8") as f:
        f.write(render_summary_html(campaigns, generated_at))
    print(f"  → {OUT_HTML}")


if __name__ == "__main__":
    main()

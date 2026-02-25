"""
ab_testing.py — A/B experiment definitions, variant assignment, and JS injection.

Experiments
-----------
Doctor pages
  doctor_headline_v1  Hero h1 copy
  claim_cta_v1        Footer CTA button text

Claim pages
  claim_page_cta_v1   Footer CTA button text

Variant A = default (already in rendered HTML).
Variant B = challenger (applied at runtime by the injected JS).

When an experiment is concluded (winner selected), all visitors
automatically receive the winner variant via the /assign_variant endpoint.
"""

import json
import random
import sys
import uuid
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.gtm_db import DEFAULT_DB, get_conn, upsert_experiment

GTM_SERVER = "http://127.0.0.1:8787"

# ── Experiment catalogue ───────────────────────────────────────────────────
#
# Each entry:
#   experiment_id   Stable key used in DB and JS
#   name            Human-readable display label
#   page_type       "doctor_page" | "claim_page"
#   target          Semantic description of what's tested
#   selectors       CSS selectors whose content is replaced in the DOM
#   replace_mode    "innerHTML" | "textContent"
#   variants        {"A": <default_text>, "B": <challenger_text>}
#
# Variant A MUST match the text already rendered in the static HTML so
# that reassigning A = no visible change.

DOCTOR_EXPERIMENTS: list[dict] = [
    {
        "experiment_id": "doctor_headline_v1",
        "name":          "Doctor Page — Hero Headline",
        "page_type":     "doctor_page",
        "target":        "hero_headline",
        "selectors":     [".hero h1"],
        "replace_mode":  "innerHTML",
        "variants": {
            "A": (
                "Questions clinicians like you are asking \u2014<br>"
                "before the evidence updates again."
            ),
            "B": "Peer clinicians are re-evaluating decisions you make every day.",
        },
    },
    {
        "experiment_id": "claim_cta_v1",
        "name":          "Doctor Page — CTA Button Text",
        "page_type":     "doctor_page",
        "target":        "cta_text",
        "selectors":     [".cta-btn"],
        "replace_mode":  "textContent",
        "variants": {
            "A": "Claim your profile / Request early access",
            "B": "See how peers are navigating this \u2192",
        },
    },
]

CLAIM_EXPERIMENTS: list[dict] = [
    {
        "experiment_id": "claim_page_cta_v1",
        "name":          "Claim Page — CTA Button Text",
        "page_type":     "claim_page",
        "target":        "cta_text",
        "selectors":     [".cta-btn"],
        "replace_mode":  "textContent",
        "variants": {
            "A": "Claim your profile / Request early access",
            "B": "Join clinicians already mapping evidence gaps \u2192",
        },
    },
]


# ── DB helpers ─────────────────────────────────────────────────────────────

def seed_experiments(
    experiments: list[dict],
    db_path: str = DEFAULT_DB,
) -> None:
    """Upsert experiment definitions into the DB (idempotent, safe to re-run)."""
    for exp in experiments:
        upsert_experiment(
            experiment_id = exp["experiment_id"],
            name          = exp["name"],
            page_type     = exp["page_type"],
            target        = exp["target"],
            variants_json = json.dumps(exp["variants"], ensure_ascii=False),
            db_path       = db_path,
        )


def assign_variant(
    experiment_id: str,
    page_id: str,
    doctor_id: str = "",
    db_path: str = DEFAULT_DB,
) -> str:
    """
    Return variant "A" or "B" for this (experiment, page, doctor) triple.

    Priority:
      1. Concluded experiment → return winner
      2. Existing assignment   → return stored variant (consistency)
      3. New assignment        → random 50/50, persist
    """
    conn = get_conn(db_path)

    # 1. Concluded experiment?
    exp_row = conn.execute(
        "SELECT status, winner FROM experiments WHERE experiment_id=?",
        (experiment_id,),
    ).fetchone()
    if exp_row and exp_row[0] == "concluded" and exp_row[1]:
        conn.close()
        return exp_row[1]

    # 2. Existing assignment?
    existing = conn.execute(
        """SELECT variant FROM experiment_assignments
           WHERE experiment_id=? AND page_id=? AND coalesce(doctor_id,'')=?""",
        (experiment_id, page_id, doctor_id or ""),
    ).fetchone()
    if existing:
        conn.close()
        return existing[0]

    # 3. New random assignment
    variant = random.choice(["A", "B"])
    conn.execute(
        """INSERT OR IGNORE INTO experiment_assignments
           (assignment_id, experiment_id, doctor_id, page_id, variant)
           VALUES (?, ?, ?, ?, ?)""",
        (uuid.uuid4().hex[:16], experiment_id, doctor_id or None, page_id, variant),
    )
    conn.commit()
    conn.close()
    return variant


# ── JS snippet ─────────────────────────────────────────────────────────────

_AB_JS_TEMPLATE = """\
<!-- ── OpenEvidence A/B Testing ──────────────────────────────── -->
<script>
(function () {
  'use strict';
  var SERVER     = '__SERVER__';
  var PAGE_ID    = '__PAGE_ID__';
  var DOC_ID     = '__DOC_ID__';
  var EXPERIMENTS = __EXPERIMENTS_JSON__;

  var _abVariants = {};
  window._abVariants = _abVariants;

  function _px(url) { new Image().src = url; }

  function trackExpEvent(type, expId, variant) {
    _px(SERVER + '/track.gif'
      + '?event_type='    + encodeURIComponent(type)
      + '&experiment_id=' + encodeURIComponent(expId)
      + '&variant='       + encodeURIComponent(variant)
      + '&page_id='       + encodeURIComponent(PAGE_ID)
      + '&doctor_id='     + encodeURIComponent(DOC_ID));
  }

  function applyVariant(exp, variant) {
    var text = exp.variants[variant];
    if (text === undefined || text === null) return;
    exp.selectors.forEach(function (sel) {
      document.querySelectorAll(sel).forEach(function (el) {
        if (exp.mode === 'innerHTML') {
          el.innerHTML = text;
        } else {
          el.textContent = text;
        }
        // Tag element so click handlers can read which variant was shown
        el.setAttribute('data-ab-exp',     expId);
        el.setAttribute('data-ab-variant', variant);
      });
    });
  }

  function initExperiment(exp) {
    var expId = exp.id;
    var url = SERVER + '/assign_variant'
      + '?experiment_id=' + encodeURIComponent(expId)
      + '&page_id='       + encodeURIComponent(PAGE_ID)
      + '&doctor_id='     + encodeURIComponent(DOC_ID);

    fetch(url, { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var v = data.variant || 'A';
        _abVariants[expId] = v;
        applyVariant(exp, v);
        trackExpEvent('experiment_view', expId, v);

        // Wire per-experiment click tracking onto CTA elements
        document.querySelectorAll('.cta-btn, .topbar-cta, .hero-cta').forEach(function (el) {
          el.addEventListener('click', function () {
            trackExpEvent('experiment_click', expId, v);
          });
        });
      })
      .catch(function () {
        // Server offline — keep variant A (default HTML content)
        _abVariants[expId] = 'A';
      });
  }

  document.addEventListener('DOMContentLoaded', function () {
    EXPERIMENTS.forEach(initExperiment);
  });

  // Called by tracking.py on successful claim submission
  window._trackExpClaim = function () {
    Object.keys(_abVariants).forEach(function (expId) {
      trackExpEvent('experiment_claim', expId, _abVariants[expId]);
    });
  };
}());
</script>
<!-- ── / OpenEvidence A/B Testing ────────────────────────────── -->"""


def ab_js_snippet(
    page_id: str,
    doctor_id: str,
    experiments: list[dict],
) -> str:
    """
    Generate a self-contained JS block for the given experiments.

    Returns empty string if experiments list is empty (nothing to inject).
    """
    if not experiments:
        return ""

    exp_data = json.dumps(
        [
            {
                "id":       e["experiment_id"],
                "selectors": e["selectors"],
                "mode":      e["replace_mode"],
                "variants":  e["variants"],
            }
            for e in experiments
        ],
        ensure_ascii=False,
    )

    return (
        _AB_JS_TEMPLATE
        .replace("__SERVER__",          GTM_SERVER)
        .replace("__PAGE_ID__",         page_id)
        .replace("__DOC_ID__",          doctor_id or "")
        .replace("__EXPERIMENTS_JSON__", exp_data)
    )

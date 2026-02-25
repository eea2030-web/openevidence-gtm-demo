"""
tracking.py — Shared GTM tracking + A/B test snippet for doctor and claim pages.

Generates a self-contained HTML block to inject before </body>:
  • 1×1 tracking pixel (page_view event → local server)
  • Claim modal (email capture, optional name + institution)
  • JS: modal control, CTA click tracking, claim submission, graceful fallback
  • Optional A/B experiment JS (variant assignment + DOM swap + event tracking)

Also exposes page_id_for() for deterministic stable page IDs,
and seed_page() to register a page in the SQLite DB.
"""

import hashlib
import sys
from pathlib import Path

_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

GTM_SERVER = "http://127.0.0.1:8787"


# ── Page ID ────────────────────────────────────────────────────────────────

def page_id_for(key: str) -> str:
    """Return a deterministic 8-char hex page ID for a given path/key."""
    return hashlib.md5(key.encode()).hexdigest()[:8]


# ── DB seeding (best-effort — silent if DB not initialised yet) ────────────

def seed_page(
    page_id: str,
    page_type: str,
    specialty: str,
    doctor_id: str,
    url_path: str,
    db_path: str = "gtm.db",
) -> None:
    try:
        from scripts.gtm_db import upsert_page
        upsert_page(page_id, page_type, specialty, doctor_id, url_path, db_path)
    except Exception:
        pass


# ── Tracking snippet ───────────────────────────────────────────────────────

def tracking_snippet(
    page_id: str,
    doctor_id: str = "",
    specialty: str = "",
    accent: str = "#2563eb",
    experiments: list | None = None,
) -> str:
    """
    Return an HTML snippet (pixel + modal + JS) to inject before </body>.

    All personalisation copy explicitly states it uses public inference only.
    """
    doc_js  = (doctor_id or "").replace("'", "\\'")
    spec_js = specialty.replace("'", "\\'").replace('"', '\\"')

    snippet = f"""\
<!-- ── OpenEvidence GTM Tracking ──────────────────────────────── -->
<img src="{GTM_SERVER}/track.gif?event_type=page_view&page_id={page_id}&doctor_id={doc_js}"
     width="1" height="1" style="position:absolute;left:-9999px;top:-9999px"
     alt="" aria-hidden="true">

<!-- Claim modal ─────────────────────────────────────────────────── -->
<div id="oe-overlay" aria-modal="true" role="dialog"
     style="display:none;position:fixed;inset:0;
            background:rgba(15,31,64,.6);z-index:9999;
            align-items:center;justify-content:center;padding:16px">
  <div style="background:#fff;border-radius:16px;padding:32px;max-width:420px;
              width:100%;box-shadow:0 12px 48px rgba(0,0,0,.22);position:relative">
    <button id="oe-close" aria-label="Close"
            style="position:absolute;top:14px;right:16px;background:none;border:none;
                   font-size:22px;cursor:pointer;color:#9ca3af;line-height:1">&#x2715;</button>
    <h3 style="font-size:18px;font-weight:700;color:#0f1f40;margin:0 0 6px">
      Claim your profile</h3>
    <p style="font-size:13px;color:#6b7280;margin:0 0 20px;line-height:1.55">
      Get personalised evidence updates for your specialty.
      No spam. No commitment.<br>
      <span style="font-size:11px;color:#9ca3af">
        Personalisation uses publicly observable specialty patterns only.
      </span>
    </p>
    <div id="oe-form-wrap">
      <input id="oe-email" type="email" required
             placeholder="your@email.com (required)"
             style="width:100%;padding:10px 14px;border:1.5px solid #e5e7eb;
                    border-radius:8px;font-size:14px;margin-bottom:10px;
                    box-sizing:border-box;outline:none">
      <input id="oe-name" type="text"
             placeholder="Name (optional)"
             style="width:100%;padding:10px 14px;border:1.5px solid #e5e7eb;
                    border-radius:8px;font-size:14px;margin-bottom:10px;
                    box-sizing:border-box;outline:none">
      <input id="oe-inst" type="text"
             placeholder="Institution (optional)"
             style="width:100%;padding:10px 14px;border:1.5px solid #e5e7eb;
                    border-radius:8px;font-size:14px;margin-bottom:16px;
                    box-sizing:border-box;outline:none">
      <button id="oe-submit"
              style="width:100%;padding:12px;background:{accent};color:#fff;
                     border:none;border-radius:8px;font-size:15px;font-weight:700;
                     cursor:pointer">
        Claim my profile &#x2192;
      </button>
      <p id="oe-err"
         style="color:#dc2626;font-size:12px;margin-top:8px;display:none"></p>
    </div>
    <div id="oe-success"
         style="display:none;text-align:center;padding:8px 0">
      <div style="font-size:40px;margin-bottom:12px">&#x2713;</div>
      <p style="font-weight:700;font-size:16px;color:#0f1f40;margin-bottom:8px">
        Profile claimed!</p>
      <p style="font-size:13px;color:#6b7280;margin-bottom:4px">
        Your intent score: <strong id="oe-score-val"
          style="color:{accent}">&#x2014;</strong> / 10
      </p>
      <p style="font-size:11px;color:#9ca3af;margin-bottom:16px">
        Score reflects publicly observable engagement signals only.
      </p>
      <a id="oe-invite-link"
         href="reports/doctor_index.html?utm_source=referral&amp;utm_medium=web"
         style="font-size:13px;font-weight:600;color:{accent};text-decoration:none">
        Invite a colleague &#x2192;
      </a>
    </div>
  </div>
</div>

<script>
(function () {{
  'use strict';
  var SERVER   = '{GTM_SERVER}';
  var DOC_ID   = '{doc_js}';
  var PAGE_ID  = '{page_id}';
  var SPECIALTY = '{spec_js}';

  function getUTM(key) {{
    try {{ return new URLSearchParams(location.search).get(key) || ''; }}
    catch(e) {{ return ''; }}
  }}

  function trackEvent(type, extra) {{
    var url = SERVER + '/track.gif'
      + '?event_type=' + encodeURIComponent(type)
      + '&page_id='    + encodeURIComponent(PAGE_ID)
      + '&doctor_id='  + encodeURIComponent(DOC_ID)
      + '&utm_source=' + encodeURIComponent(getUTM('utm_source'))
      + '&utm_campaign='+ encodeURIComponent(getUTM('utm_campaign'))
      + '&utm_medium=' + encodeURIComponent(getUTM('utm_medium'))
      + (extra ? '&' + extra : '');
    new Image().src = url;
  }}

  function openModal() {{
    trackEvent('cta_click');
    var overlay = document.getElementById('oe-overlay');
    if (overlay) overlay.style.display = 'flex';
  }}
  window.openClaimModal = openModal;

  document.addEventListener('DOMContentLoaded', function () {{
    // Wire all CTA elements to open the modal
    document.querySelectorAll('.cta-btn, .topbar-cta, .hero-cta').forEach(function (el) {{
      el.addEventListener('click', function (e) {{
        e.preventDefault();
        openModal();
      }});
    }});

    var closeBtn = document.getElementById('oe-close');
    if (closeBtn) {{
      closeBtn.addEventListener('click', function () {{
        document.getElementById('oe-overlay').style.display = 'none';
      }});
    }}

    // Close on backdrop click
    var overlay = document.getElementById('oe-overlay');
    if (overlay) {{
      overlay.addEventListener('click', function (e) {{
        if (e.target === overlay) overlay.style.display = 'none';
      }});
    }}
  }});

  // Submit handler
  document.addEventListener('DOMContentLoaded', function () {{
    var btn = document.getElementById('oe-submit');
    if (!btn) return;
    btn.addEventListener('click', function () {{
      var email = (document.getElementById('oe-email').value || '').trim();
      var name  = (document.getElementById('oe-name').value  || '').trim();
      var inst  = (document.getElementById('oe-inst').value  || '').trim();
      var errEl = document.getElementById('oe-err');

      if (!email || email.indexOf('@') < 1) {{
        errEl.textContent = 'Please enter a valid email address.';
        errEl.style.display = 'block';
        return;
      }}
      errEl.style.display = 'none';
      btn.textContent = 'Submitting\u2026';
      btn.disabled = true;

      fetch(SERVER + '/claim', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{
          doctor_id:   DOC_ID,
          email:       email,
          name:        name,
          institution: inst,
          specialty:   SPECIALTY,
          source:      getUTM('utm_source') || 'web',
          campaign:    getUTM('utm_campaign') || ''
        }})
      }})
      .then(function (r) {{ return r.json(); }})
      .then(function (data) {{
        if (data.ok) {{
          document.getElementById('oe-form-wrap').style.display = 'none';
          document.getElementById('oe-success').style.display   = 'block';
          var sv = document.getElementById('oe-score-val');
          if (sv) sv.textContent = data.intent_score;
          var il = document.getElementById('oe-invite-link');
          if (il && data.next_url)
            il.href = data.next_url + '&invited_by=' + encodeURIComponent(DOC_ID);
          // Notify A/B layer of conversion
          if (typeof window._trackExpClaim === 'function') window._trackExpClaim();
        }} else {{
          errEl.textContent = data.error || 'Something went wrong. Try again.';
          errEl.style.display = 'block';
          btn.textContent = 'Claim my profile \u2192';
          btn.disabled = false;
        }}
      }})
      .catch(function () {{
        errEl.innerHTML = 'Tracking server offline. Email us: '
          + '<a href="mailto:early@openevidence.com"'
          + ' style="color:{accent}">early@openevidence.com</a>';
        errEl.style.display = 'block';
        btn.textContent = 'Claim my profile \u2192';
        btn.disabled = false;
      }});
    }});
  }});
}})();
</script>
<!-- ── / OpenEvidence GTM Tracking ─────────────────────────────── -->"""

    # Append A/B testing block if experiments are provided
    if experiments:
        try:
            from scripts.ab_testing import ab_js_snippet
            snippet += "\n" + ab_js_snippet(page_id, doctor_id or "", experiments)
        except ImportError:
            pass

    return snippet

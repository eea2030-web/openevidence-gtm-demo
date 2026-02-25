"""
app/server.py — Local GTM tracking + lead-capture server

Run from repo root:
    uvicorn app.server:app --port 8787 --reload

Endpoints
---------
GET  /health
GET  /track.gif   — 1×1 tracking pixel, logs event to SQLite
POST /claim       — lead capture, returns intent_score
"""

import json
import sys
import uuid
from datetime import datetime
from pathlib import Path

# Allow "from scripts.gtm_db import ..." when run via uvicorn from repo root
_ROOT = Path(__file__).parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from scripts.gtm_db import DEFAULT_DB, get_conn, init_db
from scripts.ab_testing import assign_variant as _assign_variant

app = FastAPI(title="OpenEvidence GTM", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Minimal 1×1 transparent GIF (43 bytes, RFC-compliant)
_GIF = bytes([
    0x47, 0x49, 0x46, 0x38, 0x39, 0x61, 0x01, 0x00,
    0x01, 0x00, 0x80, 0x00, 0x00, 0xFF, 0xFF, 0xFF,
    0x00, 0x00, 0x00, 0x21, 0xF9, 0x04, 0x01, 0x00,
    0x00, 0x00, 0x00, 0x2C, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x01, 0x00, 0x00, 0x02, 0x02, 0x44,
    0x01, 0x00, 0x3B,
])

_HIGH_URGENCY = frozenset({
    "sepsis_ed", "chest_pain_ed", "irae_management",
    "immunotherapy_sequencing", "cancer_thrombosis",
})
_OUTBOUND_SOURCES = frozenset({"email", "linkedin", "outbound"})


# ── Startup ────────────────────────────────────────────────────────────────

@app.on_event("startup")
def startup() -> None:
    init_db(DEFAULT_DB)


# ── Helpers ────────────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def _compute_intent(doctor_id: str) -> float:
    """
    Compute intent score 0–10 from events + leads tables.

    Weights
    -------
    +3  claim submitted
    +2  visited doctor page > 1 time
    +1  clicked CTA
    +1  high-urgency cluster domain detected in metadata
    +1  utm_source indicates outbound campaign (email / linkedin)
    """
    if not doctor_id:
        return 0.0

    conn = get_conn(DEFAULT_DB)
    score = 0.0

    # +3 already claimed
    if conn.execute(
        "SELECT 1 FROM leads WHERE doctor_id=? LIMIT 1", (doctor_id,)
    ).fetchone():
        score += 3.0

    # page views
    views = conn.execute(
        "SELECT COUNT(*) FROM events WHERE doctor_id=? AND event_type='page_view'",
        (doctor_id,),
    ).fetchone()[0]
    if views > 1:
        score += 2.0
    elif views == 1:
        score += 0.5

    # CTA click
    if conn.execute(
        "SELECT 1 FROM events WHERE doctor_id=? AND event_type='cta_click' LIMIT 1",
        (doctor_id,),
    ).fetchone():
        score += 1.0

    # high-urgency domain in metadata
    for row in conn.execute(
        "SELECT metadata_json FROM events WHERE doctor_id=? AND metadata_json IS NOT NULL",
        (doctor_id,),
    ):
        try:
            meta = json.loads(row[0] or "{}")
            if meta.get("domain") in _HIGH_URGENCY:
                score += 1.0
                break
        except Exception:
            pass

    # outbound UTM source
    if conn.execute(
        "SELECT 1 FROM events "
        "WHERE doctor_id=? AND lower(coalesce(utm_source,'')) IN ('email','linkedin','outbound') LIMIT 1",
        (doctor_id,),
    ).fetchone():
        score += 1.0

    conn.close()
    return min(round(score, 2), 10.0)


# ── Routes ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "ts": _now()}


@app.get("/assign_variant")
def assign_variant_endpoint(
    experiment_id: str = Query(...),
    page_id:       str = Query(""),
    doctor_id:     str = Query(""),
):
    """
    Return a consistent variant assignment for a given experiment + page + doctor.

    Consistent per (experiment_id, page_id, doctor_id) triple:
      - Running experiment → random A/B on first call, same value thereafter
      - Concluded experiment → always returns the winner
    """
    variant = _assign_variant(
        experiment_id=experiment_id,
        page_id=page_id,
        doctor_id=doctor_id,
        db_path=DEFAULT_DB,
    )
    return JSONResponse(
        {"variant": variant, "experiment_id": experiment_id},
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/track.gif")
def track_gif(
    event_type:    str = Query("page_view"),
    page_id:       str = Query(None),
    doctor_id:     str = Query(None),
    utm_source:    str = Query(None),
    utm_campaign:  str = Query(None),
    utm_medium:    str = Query(None),
    referrer:      str = Query(None),
    domain:        str = Query(None),
    experiment_id: str = Query(None),
    variant:       str = Query(None),
    request: Request = None,
):
    event_id  = uuid.uuid4().hex[:16]
    meta_json = json.dumps({"domain": domain}) if domain else "{}"

    conn = get_conn(DEFAULT_DB)
    conn.execute(
        """INSERT OR IGNORE INTO events
           (event_id, ts, event_type, page_id, doctor_id,
            utm_source, utm_campaign, utm_medium, referrer,
            metadata_json, experiment_id, variant)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            event_id, _now(), event_type,
            page_id or None, doctor_id or None,
            utm_source or None, utm_campaign or None,
            utm_medium or None, referrer or None,
            meta_json,
            experiment_id or None, variant or None,
        ),
    )
    conn.commit()
    conn.close()

    return Response(
        content=_GIF,
        media_type="image/gif",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.post("/claim")
async def claim(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "invalid JSON"}, status_code=400)

    doctor_id   = (body.get("doctor_id") or "").strip()
    email       = (body.get("email") or "").strip().lower()
    name        = (body.get("name") or "").strip()
    institution = (body.get("institution") or "").strip()
    source      = (body.get("source") or "web").strip()
    campaign    = (body.get("campaign") or "").strip()
    specialty   = (body.get("specialty") or "").strip()

    if not email or "@" not in email:
        return JSONResponse({"ok": False, "error": "valid email required"}, status_code=400)

    conn = get_conn(DEFAULT_DB)

    # Upsert: if same doctor_id + email combo exists, update; otherwise insert
    existing = conn.execute(
        "SELECT lead_id FROM leads WHERE doctor_id=? AND email=?",
        (doctor_id, email),
    ).fetchone()

    if existing:
        lead_id = existing[0]
        conn.execute(
            """UPDATE leads
               SET name=?, institution=?, source=?, campaign=?, claimed_at=?
               WHERE lead_id=?""",
            (name or None, institution or None, source, campaign, _now(), lead_id),
        )
    else:
        lead_id = uuid.uuid4().hex[:16]
        conn.execute(
            """INSERT INTO leads
               (lead_id, doctor_id, email, name, institution, source, campaign, claimed_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                lead_id, doctor_id, email,
                name or None, institution or None,
                source, campaign, _now(),
            ),
        )

    # Log claim_submit event
    conn.execute(
        """INSERT OR IGNORE INTO events
           (event_id, ts, event_type, page_id, doctor_id, utm_source, utm_campaign)
           VALUES (?,?,?,?,?,?,?)""",
        (uuid.uuid4().hex[:16], _now(), "claim_submit", None, doctor_id or None,
         source, campaign),
    )
    conn.commit()
    conn.close()

    intent_score = _compute_intent(doctor_id)

    # Persist computed score
    conn = get_conn(DEFAULT_DB)
    conn.execute(
        "UPDATE leads SET intent_score=? WHERE lead_id=?",
        (intent_score, lead_id),
    )
    conn.commit()
    conn.close()

    invite_url = (
        "reports/doctor_index.html"
        f"?utm_source=referral&utm_campaign=invite_{doctor_id}&utm_medium=web"
    )

    return JSONResponse({
        "ok":           True,
        "lead_id":      lead_id,
        "intent_score": intent_score,
        "next_url":     invite_url,
        "message":      "Profile claim recorded. All personalisation uses public inference only.",
    })

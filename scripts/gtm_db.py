"""
gtm_db.py — SQLite persistence layer for the OpenEvidence GTM system.

Tables
------
doctors   — doctor profiles seeded by build_doctor_pages
pages     — page registry seeded by build_* scripts
events    — page_view / cta_click / claim_submit events logged by the server
leads     — claim submissions with computed intent scores
"""

import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

DEFAULT_DB = "gtm.db"


# ── Connection ─────────────────────────────────────────────────────────────

def get_conn(db_path: str = DEFAULT_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


# ── Schema ─────────────────────────────────────────────────────────────────

def init_db(db_path: str = DEFAULT_DB) -> None:
    conn = get_conn(db_path)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS doctors (
        doctor_id    TEXT PRIMARY KEY,
        specialty    TEXT,
        display_name TEXT,
        persona_tags TEXT,
        top_domains  TEXT,
        created_at   TEXT DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS pages (
        page_id    TEXT PRIMARY KEY,
        page_type  TEXT,
        specialty  TEXT,
        doctor_id  TEXT,
        url_path   TEXT,
        created_at TEXT DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS events (
        event_id      TEXT PRIMARY KEY,
        ts            TEXT DEFAULT (datetime('now')),
        event_type    TEXT,
        page_id       TEXT,
        doctor_id     TEXT,
        utm_source    TEXT,
        utm_campaign  TEXT,
        utm_medium    TEXT,
        referrer      TEXT,
        metadata_json TEXT
    );

    CREATE TABLE IF NOT EXISTS leads (
        lead_id      TEXT PRIMARY KEY,
        doctor_id    TEXT,
        email        TEXT,
        name         TEXT,
        institution  TEXT,
        intent_score REAL DEFAULT 0,
        claimed_at   TEXT DEFAULT (datetime('now')),
        source       TEXT,
        campaign     TEXT,
        notes        TEXT
    );

    CREATE TABLE IF NOT EXISTS experiments (
        experiment_id  TEXT PRIMARY KEY,
        name           TEXT,
        page_type      TEXT,
        target         TEXT,
        variants_json  TEXT,
        status         TEXT DEFAULT 'running',
        winner         TEXT,
        created_at     TEXT DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS experiment_assignments (
        assignment_id  TEXT PRIMARY KEY,
        experiment_id  TEXT NOT NULL,
        doctor_id      TEXT,
        page_id        TEXT,
        variant        TEXT NOT NULL,
        assigned_at    TEXT DEFAULT (datetime('now'))
    );

    CREATE INDEX IF NOT EXISTS idx_events_doctor    ON events(doctor_id);
    CREATE INDEX IF NOT EXISTS idx_events_page      ON events(page_id);
    CREATE INDEX IF NOT EXISTS idx_events_type      ON events(event_type);
    CREATE INDEX IF NOT EXISTS idx_leads_doctor     ON leads(doctor_id);
    CREATE INDEX IF NOT EXISTS idx_ea_exp_page      ON experiment_assignments(experiment_id, page_id, doctor_id);
    """)

    # ── Migrate events table: add experiment columns if missing ────────────
    # Must run BEFORE creating indexes that reference these columns.
    existing = {row[1] for row in conn.execute("PRAGMA table_info(events)")}
    for col, typedef in [("experiment_id", "TEXT"), ("variant", "TEXT")]:
        if col not in existing:
            conn.execute(f"ALTER TABLE events ADD COLUMN {col} {typedef}")

    # ── Index on experiment_id (safe to create after column migration) ─────
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_exp ON events(experiment_id)"
    )

    conn.commit()
    conn.close()
    print(f"  DB ready: {db_path}")


# ── Upsert helpers ─────────────────────────────────────────────────────────

def upsert_doctor(
    doctor_id: str,
    specialty: str,
    display_name: str,
    persona_tags: str = "",
    top_domains: str = "",
    db_path: str = DEFAULT_DB,
) -> None:
    conn = get_conn(db_path)
    conn.execute(
        """INSERT OR REPLACE INTO doctors
           (doctor_id, specialty, display_name, persona_tags, top_domains)
           VALUES (?, ?, ?, ?, ?)""",
        (doctor_id, specialty, display_name, persona_tags, top_domains),
    )
    conn.commit()
    conn.close()


def upsert_page(
    page_id: str,
    page_type: str,
    specialty: str,
    doctor_id: str,
    url_path: str,
    db_path: str = DEFAULT_DB,
) -> None:
    conn = get_conn(db_path)
    conn.execute(
        """INSERT OR REPLACE INTO pages
           (page_id, page_type, specialty, doctor_id, url_path)
           VALUES (?, ?, ?, ?, ?)""",
        (page_id, page_type, specialty, doctor_id or "", url_path),
    )
    conn.commit()
    conn.close()


def upsert_experiment(
    experiment_id: str,
    name: str,
    page_type: str,
    target: str,
    variants_json: str,
    db_path: str = DEFAULT_DB,
) -> None:
    """Seed an experiment row; never overwrites a concluded experiment."""
    conn = get_conn(db_path)
    existing = conn.execute(
        "SELECT status FROM experiments WHERE experiment_id=?", (experiment_id,)
    ).fetchone()
    if existing and existing[0] == "concluded":
        conn.close()
        return  # never overwrite a concluded experiment
    conn.execute(
        """INSERT OR REPLACE INTO experiments
           (experiment_id, name, page_type, target, variants_json)
           VALUES (?, ?, ?, ?, ?)""",
        (experiment_id, name, page_type, target, variants_json),
    )
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()

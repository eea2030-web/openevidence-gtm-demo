"""
verify_supabase.py
------------------
Validates .env1 configuration and tests a live Supabase connection.
Run from the repo root:  python scripts/verify_supabase.py
"""
import os
import sys
import socket
from urllib.parse import quote_plus

from dotenv import load_dotenv

load_dotenv(".env1")

BOLD  = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED   = "\033[31m"
RESET = "\033[0m"

def ok(msg):   print(f"{GREEN}  ✓ {msg}{RESET}")
def warn(msg): print(f"{YELLOW}  ⚠ {msg}{RESET}")
def fail(msg): print(f"{RED}  ✗ {msg}{RESET}")
def hdr(msg):  print(f"\n{BOLD}{msg}{RESET}")

def main():
    errors = 0

    # ------------------------------------------------------------------
    # 1. Load and validate env vars
    # ------------------------------------------------------------------
    hdr("1. Checking .env1 variables")

    host = os.getenv("SUPABASE_DB_HOST", "")
    port = os.getenv("SUPABASE_DB_PORT", "")
    db   = os.getenv("SUPABASE_DB_NAME", "")
    user = os.getenv("SUPABASE_DB_USER", "")
    pw   = os.getenv("SUPABASE_DB_PASSWORD", "")

    missing = [k for k, v in {
        "SUPABASE_DB_HOST": host,
        "SUPABASE_DB_PORT": port,
        "SUPABASE_DB_NAME": db,
        "SUPABASE_DB_USER": user,
        "SUPABASE_DB_PASSWORD": pw,
    }.items() if not v]
    if missing:
        for m in missing:
            fail(f"{m} is not set in .env1")
        print(f"\n{RED}Fix the missing variables above, then re-run.{RESET}")
        sys.exit(1)

    ok("All required variables are set")

    # HOST must be a bare hostname — no scheme, no port suffix, no path
    bad_host = False
    if "://" in host:
        fail(f"SUPABASE_DB_HOST must not contain a scheme: {host!r}")
        fail("  Remove everything up to and including '://'")
        bad_host = True
    if ":" in host:
        fail(f"SUPABASE_DB_HOST must not contain a port: {host!r}")
        fail("  Put the port in SUPABASE_DB_PORT instead")
        bad_host = True
    if "/" in host:
        fail(f"SUPABASE_DB_HOST must not contain a path: {host!r}")
        fail("  Put the database name in SUPABASE_DB_NAME instead")
        bad_host = True
    if not bad_host:
        ok(f"SUPABASE_DB_HOST looks clean: {host}")

    # PORT must be a number
    try:
        port_int = int(port)
        ok(f"SUPABASE_DB_PORT = {port_int}")
    except ValueError:
        fail(f"SUPABASE_DB_PORT is not a number: {port!r}")
        bad_host = True

    if bad_host:
        errors += 1

    # Warn if pooler host but username doesn't include project ref
    is_pooler = "pooler.supabase.com" in host
    if is_pooler and "." not in user:
        warn(
            f"Pooler host detected but SUPABASE_DB_USER='{user}' looks like a direct-connection "
            "username.\n"
            "  For the Supabase session pooler the user must be: postgres.<project-ref>\n"
            "  e.g.  SUPABASE_DB_USER=postgres.abcdefghijklmnop"
        )
        errors += 1
    elif is_pooler:
        ok(f"Pooler username format looks correct: {user}")

    if errors:
        sys.exit(1)

    # ------------------------------------------------------------------
    # 2. DNS resolution
    # ------------------------------------------------------------------
    hdr("2. DNS resolution")
    try:
        results = socket.getaddrinfo(host, port_int, proto=socket.IPPROTO_TCP)
        ips = sorted({r[4][0] for r in results})
        ok(f"Resolved {host} → {', '.join(ips)}")
    except socket.gaierror as e:
        fail(f"DNS resolution failed for '{host}': {e}")
        fail("  This usually means your network is blocking Supabase DNS.")
        fail("  Try switching to a mobile hotspot, then re-run.")
        sys.exit(1)

    # ------------------------------------------------------------------
    # 3. TCP port reachability (fast check before full TLS handshake)
    # ------------------------------------------------------------------
    hdr("3. TCP reachability")
    try:
        with socket.create_connection((host, port_int), timeout=5):
            ok(f"TCP connection to {host}:{port_int} succeeded")
    except OSError as e:
        fail(f"Cannot reach {host}:{port_int} — {e}")
        fail("  Possible causes:")
        fail("    • Firewall / VPN blocking the port")
        fail("    • Wrong port (session pooler = 5432, transaction pooler = 6543)")
        fail("    • DNS resolved but host is down")
        sys.exit(1)

    # ------------------------------------------------------------------
    # 4. psycopg2 connection + SELECT 1
    # ------------------------------------------------------------------
    hdr("4. Database connection (psycopg2, sslmode=require)")
    try:
        import psycopg2
    except ImportError:
        fail("psycopg2 is not installed. Run:  pip install psycopg2-binary")
        sys.exit(1)

    dsn = (
        f"host={host} port={port_int} dbname={db} "
        f"user={user} password={pw} sslmode=require "
        "connect_timeout=10"
    )
    try:
        conn = psycopg2.connect(dsn)
        cur  = conn.cursor()
        cur.execute("SELECT 1")
        row = cur.fetchone()
        conn.close()
        if row and row[0] == 1:
            ok("SELECT 1 returned 1  — connection is healthy")
        else:
            warn(f"SELECT 1 returned unexpected result: {row}")
    except psycopg2.OperationalError as e:
        msg = str(e).lower()
        fail(f"Connection failed: {e}")
        if "password authentication" in msg or "authentication failed" in msg:
            fail("  → Wrong password or username. Check SUPABASE_DB_PASSWORD / SUPABASE_DB_USER.")
        elif "connection refused" in msg:
            fail("  → Port is reachable but connection was refused. Check SUPABASE_DB_PORT.")
        elif "no pg_hba.conf" in msg:
            fail("  → IP not allowed in pg_hba. Check Supabase network restrictions.")
        elif "ssl" in msg:
            fail("  → SSL handshake failed. The host may require a different sslmode.")
        elif "timeout" in msg or "timed out" in msg:
            fail("  → Connection timed out. DNS resolved but network is blocked.")
            fail("    Try switching to a mobile hotspot.")
        else:
            fail("  → Unknown connection error — see details above.")
        sys.exit(1)
    except Exception as e:
        fail(f"Unexpected error: {e}")
        sys.exit(1)

    print(f"\n{GREEN}{BOLD}All checks passed. Ready to run save_to_supabase.py{RESET}\n")


if __name__ == "__main__":
    main()

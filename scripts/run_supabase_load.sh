#!/usr/bin/env bash
# run_supabase_load.sh
# Usage (from repo root): bash scripts/run_supabase_load.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

VENV="$REPO_ROOT/.venv"
if [ ! -f "$VENV/bin/activate" ]; then
  echo "ERROR: .venv not found at $VENV"
  echo "  Create it with:  python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi

# shellcheck source=/dev/null
source "$VENV/bin/activate"

echo "=== Step 1: Verify Supabase connection ==="
python scripts/verify_supabase.py

echo ""
echo "=== Step 2: Load data into Supabase ==="
python scripts/save_to_supabase.py

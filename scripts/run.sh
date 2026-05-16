#!/usr/bin/env bash
# Cron entrypoint. Wires fetch -> classify -> summarize -> send, with logging.
#
# Cron starts with a minimal environment, so we:
#   1. Source ~/.paper-tracker.env for SMTP creds
#   2. Set PATH so `claude` and `python3` are findable
#   3. Run the four stages
set -euo pipefail

# --- Config ------------------------------------------------------------------
# Resolve repo root from this script's location: scripts/run.sh → ..
REPO_ROOT="${REPO_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
export REPO_ROOT
LOG_DIR="$REPO_ROOT/data/logs"
mkdir -p "$LOG_DIR"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
LOG="$LOG_DIR/run-$TS.log"

# Adjust PATH for cron: include common locations for `claude` and python3.
# If `which claude` returns something exotic (e.g. ~/.bun/bin), add it here.
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

# Make the package importable without `pip install -e .`. If you do install,
# this is harmless.
export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

# Load SMTP creds (chmod 600 this file!).
ENV_FILE="$HOME/.paper-tracker.env"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

# --- Run ---------------------------------------------------------------------
{
  echo "[$(date -Is)] paper-tracker run starting (REPO_ROOT=$REPO_ROOT)"

  PAPERS_JSON="$(python3 -m rl_paper_tracker.fetch_papers --lookback 2)"
  N=$(printf '%s' "$PAPERS_JSON" | python3 -c 'import sys,json; print(len(json.load(sys.stdin)))')
  echo "[$(date -Is)] fetched $N new papers"

  if [ "$N" -eq 0 ]; then
    echo "[$(date -Is)] nothing to do."
    exit 0
  fi

  CLASSIFIED="$(printf '%s' "$PAPERS_JSON" | python3 -m rl_paper_tracker.classify)"
  M=$(printf '%s' "$CLASSIFIED" | python3 -c 'import sys,json; print(len(json.load(sys.stdin)))')
  echo "[$(date -Is)] classifier kept $M / $N papers"

  if [ "$M" -eq 0 ]; then
    echo "[$(date -Is)] all papers classified 'skip'; nothing to email."
    exit 0
  fi

  DIGEST="$(printf '%s' "$CLASSIFIED" | bash "$REPO_ROOT/scripts/summarize.sh")"
  echo "[$(date -Is)] digest generated ($(printf '%s' "$DIGEST" | wc -c) chars)"

  printf '%s' "$DIGEST" | python3 -m rl_paper_tracker.send
  echo "[$(date -Is)] done."
} 2>&1 | tee -a "$LOG"

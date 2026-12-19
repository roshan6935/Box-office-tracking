#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/Users/roshans/box-office-tracker"
LOG_FILE="$APP_DIR/logs/cron_refresh.log"
LOCK_DIR="/tmp/box_office_tracker_refresh.lock"
PYTHON="$APP_DIR/.venv/bin/python"

mkdir -p "$APP_DIR/logs"

# Prevent overlapping runs if a previous pull is still running.
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] Skipping refresh: previous run still active." >> "$LOG_FILE"
  exit 0
fi
trap 'rmdir "$LOCK_DIR"' EXIT

FILM=""
if [[ $# -ge 1 ]]; then
  if [[ "$1" == "--film" && $# -ge 2 ]]; then
    FILM="$2"
  else
    FILM="$1"
  fi
fi

FILM_ARGS=()
if [[ -n "$FILM" ]]; then
  FILM_ARGS=(--film "$FILM")
fi

cd "$APP_DIR"
{
  echo "============================================================"
  if [[ -n "$FILM" ]]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] Starting box office refresh for: $FILM"
  else
    echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] Starting 30-min box office refresh"
  fi
  # Auto-discover newly released films on District when running a full refresh.
  if [[ -z "$FILM" ]]; then
    caffeinate -i "$PYTHON" cli.py discover-films
  fi
  # BoxOfficeIndia24 refreshes every ~15 min; re-pull today's BOI24 totals on every run.
  # bash 3.2 (macOS) + set -u treats an empty array expansion as unbound, so guard it.
  caffeinate -i "$PYTHON" cli.py fill-gaps --stale-minutes 15 ${FILM_ARGS[@]+"${FILM_ARGS[@]}"}
  caffeinate -i "$PYTHON" cli.py track ${FILM_ARGS[@]+"${FILM_ARGS[@]}"}
  echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] Refresh completed"
} >> "$LOG_FILE" 2>&1

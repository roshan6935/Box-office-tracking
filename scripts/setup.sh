#!/usr/bin/env bash
# Bring a fresh clone up to the same state as the machine it was built on:
# Python env, the latest database snapshot, and (on macOS) the 30-minute refresh job.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO="roshan6935/Box-office-tracking"
cd "$APP_DIR"

PY="$(command -v python3 || true)"
if [[ -z "$PY" ]]; then
  echo "python3 is required." >&2
  exit 1
fi

if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
  "$PY" -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

mkdir -p "$APP_DIR/data" "$APP_DIR/logs"
if [[ ! -f "$APP_DIR/data/box_office.db" ]]; then
  TMP="$(mktemp -d)"
  echo "Downloading the latest database snapshot..."
  curl -fsSL -o "$TMP/box_office.zip" \
    "https://github.com/${REPO}/releases/download/db-snapshot/box_office.zip"
  unzip -o -q "$TMP/box_office.zip" -d "$APP_DIR/data"
  rm -rf "$TMP"
  echo "Restored data/box_office.db"
else
  echo "data/box_office.db already exists; leaving it in place."
fi

if [[ "$(uname -s)" == "Darwin" ]]; then
  PLIST="$HOME/Library/LaunchAgents/com.boxofficetracker.refresh.plist"
  mkdir -p "$HOME/Library/LaunchAgents" "$APP_DIR/logs"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.boxofficetracker.refresh</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${APP_DIR}/scripts/refresh_all.sh</string>
  </array>
  <key>StartInterval</key>
  <integer>1800</integer>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>${APP_DIR}/logs/launchd_stdout.log</string>
  <key>StandardErrorPath</key>
  <string>${APP_DIR}/logs/launchd_stderr.log</string>
</dict>
</plist>
EOF
  launchctl bootout "gui/$(id -u)/com.boxofficetracker.refresh" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "30-minute refresh installed (runs while this Mac is awake)."
else
  echo "Not macOS. Add this cron line yourself:"
  echo "*/30 * * * * ${APP_DIR}/scripts/refresh_all.sh"
fi

echo
echo "Ready. Start the dashboard with:"
echo "  cd ${APP_DIR} && .venv/bin/python cli.py serve"

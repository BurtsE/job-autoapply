#!/usr/bin/env bash
# Assisted apply on the laptop: copy the server state down, fill the forms that show a captcha in a visible window
# (a person solves the captcha), and send the new application records back to the server.
# Usage: scripts/assist.sh [--limit N]
set -euo pipefail
cd "$(dirname "$0")/.."

SERVER="${ASSIST_SERVER:?set ASSIST_SERVER to the ssh host of the server}"
REMOTE_DIR=/opt/job-autoapply
SERVICE=job-autoapply.service
WORK_DIR=data/assist
EXPORT_FILE="$WORK_DIR/export.json"
REMOTE_EXPORT="/tmp/job-autoapply-assist-$$.json"

# 1. Never work on a copy while the server writes the original
state="$(ssh "$SERVER" systemctl is-active "$SERVICE" || true)"
if [ "$state" = active ] || [ "$state" = activating ]; then
  echo "The server run is active ($state). Try again when it has finished." >&2
  exit 1
fi

# 2. Copy the database and the application files down
mkdir -p "$WORK_DIR/applications"
rm -f "$EXPORT_FILE"
rsync -az "$SERVER:$REMOTE_DIR/data/state.sqlite3" "$WORK_DIR/state.sqlite3"
rsync -az "$SERVER:$REMOTE_DIR/data/applications/" "$WORK_DIR/applications/"

# 3. Fill the forms in a visible window. The state is in data/assist; the profile, CV and answers are in data.
if [ -f data/secrets.env ]; then
  set -a
  . data/secrets.env
  set +a
fi
unset VIRTUAL_ENV ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN ANTHROPIC_BASE_URL CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX
export PYTHONUNBUFFERED=1 DATA_DIR="$WORK_DIR" INPUTS_DIR=data
# 4. The command writes the records of this run to the export file, also after Ctrl-C
assist_status=0
uv run python -m job_autoapply assist --export "$EXPORT_FILE" "$@" || assist_status=$?

# 5. Send the records up; the import runs as the service user and can be repeated safely
if [ -s "$EXPORT_FILE" ]; then
  scp -q "$EXPORT_FILE" "$SERVER:$REMOTE_EXPORT"
  ssh "$SERVER" "chmod 644 '$REMOTE_EXPORT' && cd '$REMOTE_DIR' && trap \"rm -f '$REMOTE_EXPORT'\" EXIT && sudo -u jobs .venv/bin/python -m job_autoapply import-applications '$REMOTE_EXPORT'"
fi
exit "$assist_status"

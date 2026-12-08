#!/bin/bash
# West Edge watcher — one scheduled run.
#
# Emails immediately on a hit (new unit at/under the threshold).
# Sends a digest only on the run flagged --digest (once a day).
# Otherwise stays silent and just logs.

set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$HOME/.west-edge-watch"
LOG="$LOG_DIR/watch.log"
THRESHOLD="${WEST_EDGE_THRESHOLD:-3700}"
PY=/usr/bin/python3

mkdir -p "$LOG_DIR"

DIGEST=0
[[ "${1:-}" == "--digest" ]] && DIGEST=1

ts() { date "+%Y-%m-%d %H:%M:%S"; }

REPORT="$("$PY" -I "$DIR/west_edge_check.py" --threshold "$THRESHOLD" --commit 2>>"$LOG")"
RC=$?

if [[ $RC -ne 0 || -z "$REPORT" ]]; then
  echo "[$(ts)] FAILED rc=$RC" >>"$LOG"
  # Surface repeated failures, but don't spam: only on the digest run.
  if [[ $DIGEST -eq 1 && -n "$REPORT" ]]; then
    printf '%s' "$REPORT" | "$PY" -I "$DIR/notify.py" >>"$LOG" 2>&1
  fi
  exit $RC
fi

ALERT="$(printf '%s' "$REPORT" | "$PY" -I -c 'import json,sys; print(json.load(sys.stdin).get("alert"))')"

if [[ "$ALERT" == "True" ]]; then
  echo "[$(ts)] ALERT — emailing" >>"$LOG"
  printf '%s' "$REPORT" | "$PY" -I "$DIR/notify.py" >>"$LOG" 2>&1
  SEND_RC=$?

  # macOS only; absent on a CI runner. Must not decide this script's exit code.
  if command -v osascript >/dev/null 2>&1; then
    SUBJ="$(printf '%s' "$REPORT" | "$PY" -I -c 'import json,sys; print(json.load(sys.stdin)["subject"])')"
    osascript -e "display notification \"$SUBJ\" with title \"West Edge\" sound name \"Glass\"" >/dev/null 2>&1 || true
  fi

  [[ $SEND_RC -ne 0 ]] && echo "[$(ts)] ALERT EMAIL FAILED (rc=$SEND_RC)" >>"$LOG"
  exit $SEND_RC

elif [[ $DIGEST -eq 1 ]]; then
  echo "[$(ts)] digest — emailing" >>"$LOG"
  printf '%s' "$REPORT" | "$PY" -I "$DIR/notify.py" >>"$LOG" 2>&1
  SEND_RC=$?
  [[ $SEND_RC -ne 0 ]] && echo "[$(ts)] digest email FAILED (rc=$SEND_RC)" >>"$LOG"
  exit $SEND_RC

else
  N8="$(printf '%s' "$REPORT" | "$PY" -I -c 'import json,sys; print(len(json.load(sys.stdin).get("t08",[])))')"
  echo "[$(ts)] ok — no hit (${N8} T08 listed)" >>"$LOG"
  exit 0
fi

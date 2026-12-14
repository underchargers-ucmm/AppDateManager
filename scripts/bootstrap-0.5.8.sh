#!/bin/bash
# One-time bootstrap: install ADM 0.5.8 over 0.5.6 with the 0.5.8 crash-safe supervisor.
# 0.5.6 has no self-maintenance, so the owner runs this once in Terminal on the Mac.
# It does not enable Owner Host Access: that stays a local switch in Settings → MCP access.
#
# Usage: scripts/bootstrap-0.5.8.sh [branch] (set ADM_BOOTSTRAP_SHA to pin the exact commit)
set -euo pipefail
REPO=https://github.com/underchargers-ucmm/AppDateManager.git
REF=${1:-main}
[ "$(uname)" = Darwin ] || { echo "Run this on the Mac that has ADM installed."; exit 1; }
[ -d /Applications/AppDateManager.app ] || { echo "/Applications/AppDateManager.app not found."; exit 1; }

WORK=$(mktemp -d -t adm-bootstrap)
git clone --quiet --branch "$REF" "$REPO" "$WORK/src"
SHA=$(git -C "$WORK/src" rev-parse HEAD)
if [ -n "${ADM_BOOTSTRAP_SHA:-}" ] && [ "$SHA" != "$ADM_BOOTSTRAP_SHA" ]; then
  echo "Expected $ADM_BOOTSTRAP_SHA but $REF is at $SHA. Nothing was changed."; exit 1
fi
VERSION=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$WORK/src/package.json")
INSTALLED=$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' /Applications/AppDateManager.app/Contents/Info.plist)

# Same interpreter the login worker uses, so dependencies (mcp) match the installed ADM.
PY=$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:0' \
  "$HOME/Library/LaunchAgents/com.underchargers.appdatemanager.worker.plist" 2>/dev/null || command -v python3)

echo "Installed ADM $INSTALLED → ADM $VERSION from $REF ($SHA)."
echo "The supervisor tests and builds the source, backs up the app and database, swaps the bundle atomically,"
echo "checks worker, MCP and tunnel health, and rolls back automatically on failure. ADM quits during the swap."
read -r -p "Continue? [y/N] " answer
[ "$answer" = y ] || [ "$answer" = Y ] || { echo "Cancelled. Nothing was changed."; exit 1; }

PYTHONPATH="$WORK/src/worker" "$PY" -c '
import json, sys
import adm_self_update as u
print(json.dumps(u.start("owner", "update", sys.argv[1], local=True)))' "$REF"

STATUS="$HOME/Library/Application Support/com.underchargers.appdatemanager/self-maintain/status.json"
LOG="${STATUS%status.json}log.txt"
echo "Supervisor started. Log: $LOG"
while :; do
  STATE=$(/usr/bin/python3 -c 'import json,sys; s=json.load(open(sys.argv[1])); print(s.get("state",""), s.get("phase",""))' "$STATUS" 2>/dev/null || echo "starting")
  printf '\r%-60s' "$STATE"
  case "$STATE" in succeeded*|rolled_back*|failed*|recovery_failed*|interrupted*) break;; esac
  sleep 5
done
echo
case "$STATE" in
  succeeded*) echo "ADM $VERSION installed. Enable Owner Host Access locally in Settings → MCP access if you want it.";;
  *) echo "Install did not complete ($STATE). See $LOG. Recover with Settings → MCP access → Recover install."; exit 1;;
esac

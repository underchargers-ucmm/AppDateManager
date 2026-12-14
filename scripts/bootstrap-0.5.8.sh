#!/bin/bash
# One-time bootstrap: install ADM 0.5.8 over 0.5.6 with the 0.5.8 crash-safe supervisor.
# 0.5.6 has no self-maintenance, so the owner runs this once in Terminal on the Mac.
# Later updates go through ADM itself (Settings → MCP access → ADM maintenance, or start_adm_self_update).
#
# Usage: bash bootstrap-0.5.8.sh <full commit SHA on main>
#
# What it does: checks tools and disk space, verifies the pinned commit is on main, then runs the supervisor:
# worker tests, npm ci + build, native Tauri build, bundle + codesign + isolated worker smoke checks,
# verified backup of the app and database, atomic swap, service restart, health checks, automatic rollback.
# It does not enable Owner Host Access and never bypasses macOS prompts.
set -euo pipefail
REPO=https://github.com/underchargers-ucmm/AppDateManager.git
APP=/Applications/AppDateManager.app
STATE="$HOME/Library/Application Support/com.underchargers.appdatemanager"
SHA=${1:-${ADM_BOOTSTRAP_SHA:-}}
fail() { printf '\n✗ %s\n' "$1" >&2; exit 1; }
ok() { printf '✓ %s\n' "$1"; }

[[ $SHA =~ ^[0-9a-f]{40}$ ]] || fail "Pass the reviewed 40-character main commit: bash bootstrap-0.5.8.sh <sha>"
[ "$(uname)" = Darwin ] || fail "Run this on the Mac that has ADM installed."
[ -d "$APP" ] || fail "$APP not found."
INSTALLED=$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP/Contents/Info.plist")
ok "Installed ADM $INSTALLED"

# -- prerequisites (nothing is installed or changed here) --
missing=()
xcode-select -p >/dev/null 2>&1 || missing+=("Xcode command line tools: xcode-select --install")
for tool in git node npm cargo rustc; do command -v "$tool" >/dev/null || missing+=("$tool"); done
[ ${#missing[@]} -eq 0 ] || fail "Missing prerequisites: ${missing[*]}"
NODE_MAJOR=$(node -p 'process.versions.node.split(".")[0]')
[ "$NODE_MAJOR" -ge 18 ] || fail "Node 18 or newer is required (found $(node -v))."
ok "Tools: git $(git --version | cut -d' ' -f3), node $(node -v), $(cargo --version | cut -d' ' -f1-2), Xcode CLT"
FREE_GB=$(df -g "$HOME" | awk 'NR==2 {print $4}')
[ "$FREE_GB" -ge 10 ] || fail "At least 10 GB free disk space is needed for the build (found ${FREE_GB} GB)."
ok "Disk: ${FREE_GB} GB free"

# The login worker's interpreter runs the supervisor, so tests and the MCP probe use ADM's own dependencies.
PY=$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:0' \
  "$HOME/Library/LaunchAgents/com.underchargers.appdatemanager.worker.plist" 2>/dev/null || command -v python3)
"$PY" -c 'import sys; assert sys.version_info >= (3, 11)' 2>/dev/null || fail "$PY must be Python 3.11 or newer."
"$PY" -c 'import mcp' 2>/dev/null || fail "$PY lacks the MCP package. Install it with: \"$PY\" -m pip install 'mcp<2'"
ok "Worker Python: $PY ($("$PY" -V 2>&1))"
pgrep -f "self-maintain.*adm_self_update.py run" >/dev/null && fail "An ADM self-maintenance run is already active."

# -- source: exact reviewed commit, verified on main --
WORK=$(mktemp -d "${TMPDIR:-/tmp}/adm-bootstrap.XXXXXX")
git clone --quiet --branch main "$REPO" "$WORK/src" || fail "Could not clone $REPO."
git -C "$WORK/src" cat-file -e "$SHA^{commit}" 2>/dev/null || fail "Commit $SHA does not exist on GitHub main."
git -C "$WORK/src" merge-base --is-ancestor "$SHA" origin/main || fail "Commit $SHA is not on main."
git -C "$WORK/src" checkout --quiet --detach "$SHA"
git -C "$WORK/src" fsck --no-dangling --connectivity-only >/dev/null 2>&1 || fail "Repository integrity check failed."
VERSION=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$WORK/src/package.json")
ok "Source $SHA (ADM $VERSION), integrity verified"

cat <<EOF

Install ADM $VERSION over $INSTALLED.
  • Tests, builds and verifies the new app first. Nothing is replaced if any of that fails.
  • Waits for running jobs, stops the worker and tunnel services, and backs up the database and the app.
  • Swaps the app atomically, restarts the worker, tunnels and app, and checks that projects, permission
    profiles, tunnel grants and Owner Host Access are unchanged. Any failure after the swap rolls back automatically.
  • The database stays in place (schema 3, no migration), so device assignments and settings carry over.
  • ADM quits for a few minutes. The build itself takes 10–30 minutes.
EOF
read -r -p "Continue? [y/N] " answer
[[ $answer =~ ^[Yy]$ ]] || { echo "Cancelled. Nothing was changed."; exit 1; }

PYTHONPATH="$WORK/src/worker" "$PY" -c '
import json, sys
import adm_self_update as u
print(json.dumps(u.start("owner", "update", "main", local=True, commit=sys.argv[1])))' "$SHA" \
  || fail "The supervisor did not start. Nothing was changed."

STATUS="$STATE/self-maintain/status.json"
LOG="$STATE/self-maintain/log.txt"
echo "Supervisor running. Full log: $LOG"
while :; do
  STATE_LINE=$("$PY" -c 'import json,sys; s=json.load(open(sys.argv[1])); print(s.get("state",""), s.get("phase",""))' "$STATUS" 2>/dev/null || echo starting)
  printf '\r  %-60s' "$STATE_LINE"
  case "$STATE_LINE" in succeeded*|rolled_back*|failed*|recovery_failed*|interrupted*) break;; esac
  sleep 5
done
echo
case "$STATE_LINE" in
  succeeded*)
    ok "ADM $(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP/Contents/Info.plist") installed from $SHA."
    cat <<EOF

Next, in ADM: Settings → MCP access → Owner host access → Enable (local only), then Check Terminal permissions
and approve the macOS Automation prompt. Native acceptance: docs/NATIVE_ACCEPTANCE_0_5_8.md
EOF
    ;;
  rolled_back*)
    tail -n 30 "$LOG" >&2
    fail "The update failed after the swap and ADM $INSTALLED was restored automatically. Details: $LOG";;
  *)
    tail -n 30 "$LOG" >&2
    cat >&2 <<EOF

If the failure happened before the swap, nothing was changed and ADM $INSTALLED is still installed.
Otherwise the recovery watchdog retries every minute on its own. To run it now:
  "$PY" "$STATE/self-maintain/recover.py" manual
The previous app is kept in "$STATE/self-maintain/backups/" and the database backup in "$STATE/database-backups/".
EOF
    fail "The install did not complete ($STATE_LINE). Details: $LOG";;
esac

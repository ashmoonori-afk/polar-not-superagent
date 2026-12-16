#!/usr/bin/env bash
# Keep the voice loop running from login on macOS (a launchd agent that restarts it if it stops).
# Usage: launchd.sh install [run options]   e.g. launchd.sh install --brain api --wake 노바 --owner '민수 님'
#        launchd.sh stop | start | uninstall | status
# Log: $POLAR_VOICE_DIR/voice.log, default ~/.polar/voice/voice.log.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
label="local.polar-not-superagent.voice"
plist="$HOME/Library/LaunchAgents/$label.plist"
dir="${POLAR_VOICE_DIR:-$HOME/.polar/voice}"
target="gui/$(id -u)"

case "${1:-}" in
  install)
    shift
    (cd "$here" && uv sync -q)
    mkdir -p "$dir" "$(dirname "$plist")"
    "$here/.venv/bin/python" - "$plist" "$here" "$dir" "$label" "$PATH" "$@" <<'PY'
import plistlib, sys
plist, here, folder, label, path, *args = sys.argv[1:]
with open(plist, "wb") as f:
    plistlib.dump({
        "Label": label,
        "ProgramArguments": [f"{here}/.venv/bin/python", "-m", "polar_voice", "run", *args],
        "WorkingDirectory": here,
        "EnvironmentVariables": {"PATH": path, "POLAR_VOICE_DIR": folder, "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ProcessType": "Interactive",
        "StandardOutPath": f"{folder}/voice.log",
        "StandardErrorPath": f"{folder}/voice.log",
    }, f)
PY
    launchctl bootout "$target/$label" 2>/dev/null || true
    launchctl bootstrap "$target" "$plist"
    echo "voice: installed $plist; log $dir/voice.log"
    ;;
  stop) launchctl bootout "$target/$label" && echo "voice: stopped until the next login or start" ;;
  start) launchctl bootstrap "$target" "$plist" && echo "voice: started" ;;
  uninstall)
    launchctl bootout "$target/$label" 2>/dev/null || true
    rm -f "$plist"
    echo "voice: removed; $dir is kept"
    ;;
  status)
    launchctl print "$target/$label" 2>/dev/null | grep -E '^\s*(state|pid|last exit code) =' || echo "voice: not running"
    tail -n 5 "$dir/voice.log" 2>/dev/null || true
    ;;
  *) echo "usage: launchd.sh install [run options] | stop | start | uninstall | status" >&2; exit 2 ;;
esac

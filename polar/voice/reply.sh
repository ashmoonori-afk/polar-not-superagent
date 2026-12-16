#!/usr/bin/env bash
# The agent's side of a voice turn: hand the spoken answer back to the voice loop, which reads it aloud.
# Usage: reply.sh <turn> <answer text>      Folder: $POLAR_VOICE_DIR, default ~/.polar/voice.
set -euo pipefail

[ "$#" -ge 2 ] || { echo 'usage: reply.sh <turn> <answer text>' >&2; exit 2; }
turn="$1"
shift
# The turn id becomes a file name: only the loop's own hex ids pass.
case "$turn" in '' | *[!0-9a-f]*) echo "reply.sh: bad turn id: $turn" >&2; exit 2 ;; esac

dir="${POLAR_VOICE_DIR:-$HOME/.polar/voice}"
mkdir -p "$dir"
tmp="$(mktemp "$dir/.reply.XXXXXX")"
printf '%s\n' "$*" >"$tmp"
# The loop polls for the final name, so it never reads a half-written answer.
mv "$tmp" "$dir/reply-$turn.txt"

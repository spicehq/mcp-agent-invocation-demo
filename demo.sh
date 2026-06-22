#!/usr/bin/env bash
# Scripted driver: send a guest request to the Receptionist Hermes agent's
# OpenAI-compatible API server and print its reply. (The production-like entry
# is the Hermes portal at http://localhost:9119 — this script is the quick,
# non-browser path for testing.)
#
# The receptionist discovers and invokes the Housekeeping / Restaurant agents
# behind the scenes — all through Spice.
#
#   ./demo.sh                       # run the built-in scenarios
#   ./demo.sh "room 808 needs ..."  # send your own guest message
set -euo pipefail

RECEPTIONIST="${RECEPTIONIST_URL:-http://127.0.0.1:8201/v1/chat/completions}"
KEY="${HERMES_API_KEY:-hermes-demo-key-0123456789abcdef}"

ask() {
  local msg="$1"
  echo "──────────────────────────────────────────────────────────────────────"
  echo "GUEST → receptionist:"
  echo "  $msg"
  echo
  local resp
  resp=$(curl -sS --max-time 180 "$RECEPTIONIST" \
    -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg m "$msg" '{model:"receptionist",messages:[{role:"user",content:$m}],stream:false}')")
  echo "RECEPTIONIST → guest:"
  echo "$resp" | jq -r 'if .choices then "  " + (.choices[0].message.content // "(empty)") else "  ERROR: " + ((.error.message // (.|tostring))) end'
  echo
}

if [[ $# -ge 1 ]]; then
  ask "$*"
  exit 0
fi

ask "Hi, this is the guest in room 412. Could someone come clean my room and bring extra towels this afternoon?"
ask "This is room 305 — I'd like a margherita pizza and a sparkling water sent up. No garlic, please, I have an allergy."
ask "Room 511 here. Please have the room made up, and also send a pot of coffee and a fruit plate."

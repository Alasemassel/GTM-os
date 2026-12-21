#!/usr/bin/env bash
# Sign in once and save a short-lived API access token for Claude Code to work in the Wasat workspace.
# The password is read silently and never stored; the token goes to ~/.opengtm-session (mode 600). Delete it when done.
set -euo pipefail
BASE="${OPENGTM_URL:-http://localhost:3100}"
read -rp "Admin email or username: " user
read -rsp "Password: " pass; echo
access=$(curl -fsS -X POST "$BASE/auth/token" --data-urlencode "username=$user" --data-urlencode "password=$pass" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
unset pass
umask 077; printf '%s\n' "$access" > ~/.opengtm-session
echo "Saved to ~/.opengtm-session. Tell Claude it's ready; run 'rm ~/.opengtm-session' when the setup is done."

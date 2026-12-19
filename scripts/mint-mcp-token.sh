#!/usr/bin/env bash
# Mint an OpenGTM MCP token for Claude Code (records:read + workbooks:write, 30 days).
# The password is read silently and never stored; the token goes to ~/.opengtm-mcp-token (mode 600).
set -euo pipefail
BASE="${OPENGTM_URL:-http://localhost:3100}"
read -rp "Admin email: " user
read -rsp "Password: " pass; echo
access=$(curl -fsS -X POST "$BASE/auth/token" --data-urlencode "username=$user" --data-urlencode "password=$pass" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
unset pass
token=$(curl -fsS -X POST "$BASE/api/mcp/tokens" -H "Authorization: Bearer $access" -H 'content-type: application/json' \
  -d '{"name":"claude-code","capabilities":["records:read","leads:read","workbooks:write"],"ttl_days":30}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
umask 077; printf '%s\n' "$token" > ~/.opengtm-mcp-token
echo "Saved to ~/.opengtm-mcp-token. Add to your shell profile:"
echo '  export OPENGTM_MCP_TOKEN=$(cat ~/.opengtm-mcp-token) MCP_WRITE_ENABLED=1'

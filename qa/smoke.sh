#!/usr/bin/env bash
# Smoke test with chrome-agent: open a page headless, fail on JS errors,
# failed requests or 4xx/5xx responses. Evidence goes to qa/out/<step>/<time>/.
# Usage: qa/smoke.sh [url] [step-id]    e.g. qa/smoke.sh http://localhost:3100/login F1
set -euo pipefail

url="${1:-${OPENGTM_URL:-http://localhost:3100}}"
step="${2:-smoke}"
wait_s="${SMOKE_WAIT:-5}"
out="qa/out/$step/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"

name=$(chrome-agent launch --headless | jq -r .name)
watch=""
cleanup() {
  if [ -n "$watch" ]; then kill "$watch" 2>/dev/null || true; fi
  chrome-agent stop "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

chrome-agent attach "$name" +Runtime.exceptionThrown +Runtime.consoleAPICalled \
  +Network.loadingFailed +Network.responseReceived >"$out/events.jsonl" &
watch=$!
sleep 1

chrome-agent "$name" Page.navigate "$(jq -nc --arg u "$url" '{url: $u}')" >/dev/null
sleep "$wait_s"

chrome-agent "$name" Runtime.evaluate '{"expression": "document.title", "returnByValue": true}' |
  jq -r '.result.value' >"$out/title.txt"
chrome-agent "$name" Page.captureScreenshot '{"format": "png"}' | jq -r '.data' | base64 -d >"$out/page.png"

kill "$watch" 2>/dev/null || true
wait "$watch" 2>/dev/null || true
watch=""

# Problems: uncaught exceptions, console.error, failed loads, HTTP >= 400.
jq -c 'select(
    .method == "Runtime.exceptionThrown"
    or (.method == "Runtime.consoleAPICalled" and .params.type == "error")
    or .method == "Network.loadingFailed"
    or (.method == "Network.responseReceived" and .params.response.status >= 400)
  ) | {
    method,
    detail: (.params.exceptionDetails.exception.description
      // .params.exceptionDetails.text
      // ((.params.args // []) | map(.value // .description) | join(" "))
      // .params.errorText // ""),
    url: (.params.response.url // ""),
    status: (.params.response.status // null)
  }' \
  "$out/events.jsonl" >"$out/problems.jsonl"

problems=$(wc -l <"$out/problems.jsonl")
echo "page:     $url"
echo "title:    $(cat "$out/title.txt")"
echo "evidence: $out"
if [ "$problems" -gt 0 ]; then
  echo "FAIL: $problems problem(s)"
  cat "$out/problems.jsonl"
  exit 1
fi
echo "PASS: no JS errors, no failed requests"

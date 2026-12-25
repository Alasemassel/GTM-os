#!/usr/bin/env bash
# End-to-end check of the Agents tab with chrome-agent: sign in through the login page, open /hyko-agents, then
# assert what the page shows. Fails on JS errors, failed requests, 4xx/5xx responses or a failed assertion.
# Evidence (screenshots, events) goes to qa/out/<step>/<time>/.
# Usage: E2E_USER=... E2E_PASSWORD=... qa/e2e-agents.sh [base-url] [step-id] [extra-js-check]
#   extra-js-check: a JS expression run on the Agents page that returns "" when fine, else the failure text.
#   E2E_PAGES="path|text;path|text": more pages to open after the Agents tab, each expected to show its text.
#   E2E_HEADED=1: a visible Chrome window instead of a headless one.
set -euo pipefail

base="${1:-${OPENGTM_URL:-http://localhost:3000}}"
step="${2:-agents}"
extra="${3:-}"
: "${E2E_USER:?set E2E_USER}" "${E2E_PASSWORD:?set E2E_PASSWORD}"
out="qa/out/$step/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"

# E2E_HEADED=1 opens a visible Chrome window to watch the run; the default is headless.
if [ -n "${E2E_HEADED:-}" ]; then name=$(chrome-agent launch | jq -r .name); else name=$(chrome-agent launch --headless | jq -r .name); fi
watch=""
cleanup() {
  if [ -n "$watch" ]; then kill "$watch" 2>/dev/null || true; fi
  chrome-agent stop "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

js() { # js <expression> -> its value
  chrome-agent "$name" Runtime.evaluate "$(jq -nc --arg e "$1" '{expression: $e, returnByValue: true, awaitPromise: true}')" | jq -r '.result.value // empty'
}
shot() { chrome-agent "$name" Page.captureScreenshot '{"format": "png"}' | jq -r '.data' | base64 -d >"$out/$1.png"; }
wait_for() { # wait_for <js-condition> <seconds>
  for _ in $(seq 1 "$2"); do [ "$(js "$1")" = "true" ] && return 0; sleep 1; done
  return 1
}

chrome-agent attach "$name" +Runtime.exceptionThrown +Runtime.consoleAPICalled \
  +Network.loadingFailed +Network.responseReceived >"$out/events.jsonl" &
watch=$!
sleep 1

# 1. Sign in through the real form (React needs the native value setter plus an input event).
chrome-agent "$name" Page.navigate "$(jq -nc --arg u "$base/login" '{url: $u}')" >/dev/null
wait_for 'document.querySelector("#username") !== null' 20
js "(() => { const set = (id, v) => { const el = document.querySelector(id);
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v);
  el.dispatchEvent(new Event('input', {bubbles: true})) };
  set('#username', $(jq -nc --arg v "$E2E_USER" '$v')); set('#password', $(jq -nc --arg v "$E2E_PASSWORD" '$v'));
  [...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Sign in').click(); return 'ok' })()" >/dev/null
wait_for 'location.pathname !== "/login"' 20 || { shot login; echo "FAIL: sign-in did not leave /login"; exit 1; }

# 2. The Agents tab: every agent card, with a Run button.
chrome-agent "$name" Page.navigate "$(jq -nc --arg u "$base/hyko-agents" '{url: $u}')" >/dev/null
wait_for 'document.querySelectorAll("[aria-label=Agents] > li").length > 0' 30 || { shot agents; echo "FAIL: no agent cards"; exit 1; }
sleep 2
shot agents
cards=$(js '[...document.querySelectorAll("[aria-label=Agents] > li h2")].map(h => h.textContent.trim()).join(" | ")')
echo "agents:   $cards"
failures=()
[ "$(js 'document.querySelectorAll("[aria-label=Agents] > li").length')" -ge "${E2E_MIN_AGENTS:-5}" ] || failures+=("fewer than ${E2E_MIN_AGENTS:-5} agent cards")
grep -q "Run now" <<<"$(js 'document.body.innerText')" || failures+=("no Run now button")

# 3. Open the first agent's runs panel.
js '([...document.querySelectorAll("button")].find(b => /Runs & results|View progress/.test(b.textContent)) || {click(){}}).click(), "ok"' >/dev/null
sleep 3
shot runs-panel
grep -qiE "run|search" <<<"$(js 'document.body.innerText')" || failures+=("runs panel shows nothing")

if [ -n "$extra" ]; then
  msg=$(js "$extra")
  [ -z "$msg" ] || failures+=("$msg")
  shot extra
fi

# 4. More pages, each with the text it must show.
IFS=';' read -ra pages <<<"${E2E_PAGES:-}"
for entry in "${pages[@]}"; do
  [ -n "$entry" ] || continue
  path="${entry%%|*}" text="${entry#*|}"
  chrome-agent "$name" Page.navigate "$(jq -nc --arg u "$base$path" '{url: $u}')" >/dev/null
  if wait_for "document.body.innerText.includes($(jq -nc --arg t "$text" '$t'))" 30; then
    echo "page ok:  $path shows \"$text\""
  else
    failures+=("$path does not show \"$text\"")
  fi
  shot "page$(echo "$path" | tr '/?=&' '____')"
done

kill "$watch" 2>/dev/null || true
wait "$watch" 2>/dev/null || true
watch=""
jq -c 'select(
    .method == "Runtime.exceptionThrown"
    or (.method == "Runtime.consoleAPICalled" and .params.type == "error")
    or .method == "Network.loadingFailed"
    or (.method == "Network.responseReceived" and .params.response.status >= 400)
  ) | {method, detail: (.params.exceptionDetails.exception.description // .params.exceptionDetails.text
      // ((.params.args // []) | map(.value // .description) | join(" ")) // .params.errorText // ""),
    url: (.params.response.url // ""), status: (.params.response.status // null)}' \
  "$out/events.jsonl" >"$out/problems.jsonl"

echo "evidence: $out"
problems=$(wc -l <"$out/problems.jsonl" | tr -d ' ')
if [ "$problems" -gt 0 ]; then
  failures+=("$problems browser problem(s)")
  cat "$out/problems.jsonl"
fi
if [ "${#failures[@]}" -gt 0 ]; then
  printf 'FAIL: %s\n' "${failures[@]}"
  exit 1
fi
echo "PASS"

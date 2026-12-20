#!/usr/bin/env bash
# Tests for home/.local/bin/claude-secure, run against stub `op` and `claude`.
# Usage: tests/claude-secure.sh   (SUT=/path/to/claude-secure to test another copy)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SUT="${SUT:-$REPO/home/.local/bin/claude-secure}"
WORK="$(mktemp -d)"
trap 'rm -f -- "$WORK"/h/.claude/settings.json "$WORK"/h/.config/claude/secure-settings.json \
    "$WORK"/h/.config/claude/secure-keys.json "$WORK"/h/.config/op/claude-sa-token \
    "$WORK"/h/.cache/claude-secure/settings.json "$WORK"/bin/op "$WORK"/bin/claude "$WORK"/out \
    "$WORK"/items.json "$WORK"/missing "$WORK"/whoami-fail "$WORK"/before' EXIT

PASS=0; FAIL=0
pass() { PASS=$((PASS + 1)); printf '\e[32m ok\e[0m %s\n' "$1"; }
fail() { FAIL=$((FAIL + 1)); printf '\e[31mFAIL\e[0m %s\n%s\n' "$1" "$(cat "$WORK/out")"; }

mkdir -p "$WORK/bin" "$WORK/h/.claude" "$WORK/h/.config/claude" "$WORK/h/.config/op"

# Stub op:
#   whoami          fails if $OP_STUB_DIR/whoami-fail exists (its text is the error)
#   item list       prints a placeholder (the stub `item get -` ignores stdin)
#   item get -      prints $OP_STUB_DIR/items.json (one JSON object per item)
#   read REF        fails for refs listed in $OP_STUB_DIR/missing, else prints a fake secret
#   run ... -- CMD  records its args, then runs CMD
cat >"$WORK/bin/op" <<'STUB'
#!/usr/bin/env bash
case "$1 ${2:-}" in
    "whoami "*)
        if [[ -f "$OP_STUB_DIR/whoami-fail" ]]; then
            printf '[ERROR] 2026/12/19 21:56:52 %s\n' "$(<"$OP_STUB_DIR/whoami-fail")" >&2; exit 1
        fi
        echo "service account"; exit 0 ;;
    "item list") echo '[]'; exit 0 ;;
    "item get") cat >/dev/null; cat "$OP_STUB_DIR/items.json"; exit 0 ;;
    "read "*)
        ref="${*: -1}"
        if [[ -f "$OP_STUB_DIR/missing" ]] && grep -qxF -- "$ref" "$OP_STUB_DIR/missing"; then
            echo "[ERROR] 2026/12/19 21:56:52 could not find item" >&2; exit 1
        fi
        printf 'SECRETVALUE'; exit 0 ;;
esac
printf 'OP_ARGS=%s\nOP_TOKEN=%s\n' "$*" "${OP_SERVICE_ACCOUNT_TOKEN:-unset}"
while [[ $# -gt 0 && "$1" != "--" ]]; do shift; done
shift
exec "$@"
STUB
cat >"$WORK/bin/claude" <<'STUB'
#!/usr/bin/env bash
printf 'CLAUDE_ARGS=%s\nCLAUDE_TOKEN=%s\n' "$*" "${OP_SERVICE_ACCOUNT_TOKEN:-unset}"
env | grep '=op://' | sed 's/^/CLAUDE_ENV /' | sort
STUB
chmod +x "$WORK/bin/op" "$WORK/bin/claude"

SECURE="$WORK/h/.config/claude/secure-settings.json"
KEYS="$WORK/h/.config/claude/secure-keys.json"
GEN="$WORK/h/.cache/claude-secure/settings.json"
STATIC='{"sandbox":{"network":{"tlsTerminate":{}}},"keep":"me"}'

# One JSON object per item, the way `op item get - --format json` prints them.
item() {  # item ID TITLE FIELDS_JSON [URLS_JSON]
    printf '{"id":"%s","title":"%s","vault":{"id":"v1","name":"dev"},"fields":%s,"urls":%s}\n' \
        "$1" "$2" "$3" "${4:-[]}"
}
f() { printf '{"id":"%s","label":"%s","value":"%s"}' "$1" "$2" "$3"; }   # f ID LABEL VALUE

GOOD_ITEMS="$(
    item i1 github "[$(f credential credential SECRETVALUE),$(f u url https://github.com/settings),$(f un username '')]"
    item i2 router1 "[$(f username username SECRETVALUE),$(f credential credential SECRETVALUE)]"
    item i3 pypi "[$(f g graphdblite SECRETVALUE)]"
    item i4 urlonly "[$(f u url https://example.com)]"
)"
GOOD_MAP='{
  "github":  {"hosts": ["api.github.com", "github.com"], "env": ["GH_TOKEN"]},
  "router1": {"hosts": ["10.0.0.1"], "env": ["ROUTER_KEY:username"]},
  "pypi":    {"hosts": ["upload.pypi.org"]}
}'

reset() {
    printf '%s' "$STATIC" >"$SECURE"
    printf '%s' "$GOOD_MAP" >"$KEYS"
    printf '{}' >"$WORK/h/.claude/settings.json"
    printf '%s\n' "$GOOD_ITEMS" >"$WORK/items.json"
    printf 'fake-sa-token' >"$WORK/h/.config/op/claude-sa-token"
    chmod 600 "$WORK/h/.config/op/claude-sa-token"
    rm -f -- "$WORK/missing" "$WORK/whoami-fail" "$GEN"
}
with_items() { printf '%s\n' "$GOOD_ITEMS" "$@" >"$WORK/items.json"; }
with_map() { jq "$1" <<<"$GOOD_MAP" >"$KEYS"; }   # with_map JQ_FILTER (applied to GOOD_MAP)

ENVS=(HOME="$WORK/h" PATH="$WORK/bin:$PATH" OP_STUB_DIR="$WORK" XDG_CACHE_HOME='')
run() { env "${ENVS[@]}" "$SUT" "$@" </dev/null >"$WORK/out" 2>&1; }
# feed INPUT ARGS...: run with INPUT on stdin (not a terminal)
feed() { local in="$1"; shift; printf '%s' "$in" | env "${ENVS[@]}" "$SUT" "$@" >"$WORK/out" 2>&1; }
# tty INPUT ARGS...: run in a pseudo-terminal, typing INPUT
tty() {
    local in="$1" cmd; shift
    printf -v cmd '%q ' env "${ENVS[@]}" "$SUT" "$@"
    printf '%s' "$in" | script -qec "$cmd" /dev/null >"$WORK/out" 2>&1
}
clean() { sed 's/\x1b\[[0-9;]*m//g; s/\r$//' "$WORK/out"; }
map_is() { [[ "$(jq -cS "$1" "$KEYS")" == "$2" ]]; }   # map_is JQ_FILTER EXPECTED_JSON

# expect_ok NAME EXPECTED_LINE ARGS...: succeeds and prints the exact line
expect_ok() {
    local name="$1" want="$2"; shift 2
    if run "$@" && grep -qxF -- "$want" <(clean); then pass "$name"; else fail "$name"; fi
}
# expect_err NAME EXPECTED_SUBSTRING ARGS...: fails and prints the substring
expect_err() {
    local name="$1" want="$2"; shift 2
    if ! run "$@" && grep -qF -- "$want" <(clean); then pass "$name"; else fail "$name"; fi
}
# expect_no NAME UNWANTED_SUBSTRING ARGS...: succeeds and never prints the substring
expect_no() {
    local name="$1" bad="$2"; shift 2
    if run "$@" && ! grep -qF -- "$bad" <(clean); then pass "$name"; else fail "$name"; fi
}
# expect_gen NAME JQ_FILTER EXPECTED: after a launch, the generated settings match
expect_gen() {
    local name="$1" filter="$2" want="$3"
    if run && [[ "$(jq -c "$filter" "$GEN")" == "$want" ]]; then pass "$name"; else fail "$name"; fi
}

# --- Naming
reset; expect_ok "credential field becomes ITEM_TOKEN" "CLAUDE_ENV GITHUB_TOKEN=op://v1/i1/credential"
reset; expect_ok "env alias gets the same reference" "CLAUDE_ENV GH_TOKEN=op://v1/i1/credential"
reset; expect_ok "every filled field of an item is exported" "CLAUDE_ENV ROUTER1_USERNAME=op://v1/i2/username"
reset; expect_ok "second field of the same item" "CLAUDE_ENV ROUTER1_TOKEN=op://v1/i2/credential"
reset; expect_ok "alias NAME:field picks that field" "CLAUDE_ENV ROUTER_KEY=op://v1/i2/username"
reset; with_items "$(item i13 mixed "[$(f c Credential SECRETVALUE)]")"; with_map '. + {mixed: {hosts: ["x.example"]}}'
expect_ok "credential matched in any case" "CLAUDE_ENV MIXED_TOKEN=op://v1/i13/c"
reset; with_items "$(item i14 both "[$(f c credential SECRETVALUE),$(f t token SECRETVALUE)]")"; with_map '. + {both: {hosts: ["x.example"]}}'
expect_ok "credential and token fields in one item clash" "warning: both: BOTH_TOKEN is already defined by both, so it is skipped"
reset; expect_ok "custom field label is used as-is" "CLAUDE_ENV PYPI_GRAPHDBLITE=op://v1/i3/g"
reset; expect_no "url field not exported" "GITHUB_URL"
reset; expect_no "empty fields not exported" "GITHUB_USERNAME"
reset; expect_no "item with only settings fields exports nothing" "URLONLY"
reset; expect_no "item with only settings fields is not asked about" "urlonly" -c
reset; with_items "$(item i5 'my api-key' "[$(f c credential SECRETVALUE)]")"; with_map '. + {"my api-key": {hosts: ["x.example"]}}'
expect_ok "title punctuation becomes _" "CLAUDE_ENV MY_API_KEY_TOKEN=op://v1/i5/c"

# --- Launch
reset; expect_ok "token goes to op" "OP_TOKEN=fake-sa-token"
reset; expect_ok "claude never receives the token" "CLAUDE_TOKEN=unset"
reset; expect_ok "op run with no-masking, generated settings, args passed through" \
    "OP_ARGS=run --no-masking -- env -u OP_SERVICE_ACCOUNT_TOKEN claude --settings $GEN --resume x" --resume x
reset; expect_ok "launch lists the secrets" \
    " ok secrets: GITHUB_TOKEN,GH_TOKEN,ROUTER1_USERNAME,ROUTER1_TOKEN,ROUTER_KEY,PYPI_GRAPHDBLITE"
reset; expect_no "secret values never printed" "SECRETVALUE"
reset; expect_ok "help shows usage" "  -s, --setup   Ask again where every item's secrets may go, save, exit" -h

# --- Generated masks
reset; expect_gen "mask per secret with its item's hosts" \
    '.sandbox.credentials.envVars[] | select(.name=="GITHUB_TOKEN")' \
    '{"name":"GITHUB_TOKEN","mode":"mask","injectHosts":["api.github.com","github.com"]}'
reset; expect_gen "alias masked with the same hosts" \
    '.sandbox.credentials.envVars[] | select(.name=="GH_TOKEN") | .injectHosts' '["api.github.com","github.com"]'
reset; expect_gen "every exported name has a mask" '[.sandbox.credentials.envVars[].name] | length' '6'
reset; expect_gen "static settings kept" '[.keep, (.sandbox.network.tlsTerminate != null)]' '["me",true]'
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[{"name":"OLD","mode":"mask","injectHosts":["h"]}]}}}' >"$SECURE"
expect_gen "old hand-written masks replaced" '[.sandbox.credentials.envVars[].name | select(.=="OLD")]' '[]'
reset; run >/dev/null || true
if [[ "$(stat -c %a "$GEN")" == 600 ]]; then pass "generated settings are mode 600"; else fail "generated settings are mode 600"; fi

# --- Map: new, disabled and stale items
reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"
expect_ok "new item warned when not in a terminal" "warning: fresh: new item, not set up yet: run claude-secure -s"
reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"
expect_no "new item not exported" "FRESH_TOKEN="
reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"; cp "$KEYS" "$WORK/before"
if run && cmp -s "$KEYS" "$WORK/before"; then pass "no prompt and no map change without a terminal"; else fail "no prompt and no map change without a terminal"; fi
reset; with_map '.router1.hosts = []'
expect_no "disabled item not exported" "ROUTER1_"
reset; with_map '.router1.hosts = []'
expect_no "disabled item is not a warning" "warning"
reset; with_map '.router1.hosts = []'
expect_ok "check lists a disabled item" "  router1: disabled (no hosts)" -c
reset; rm "$KEYS"
expect_ok "no map yet: every item is new" "warning: github: new item, not set up yet: run claude-secure -s"
reset; with_map '. + {gone: {hosts: ["x.example"]}}'
expect_ok "map entry for a deleted item warned" "warning: gone: in the map but not in the vault: run claude-secure -s to remove it"
reset; with_map '.github.hosts = "api.github.com"'
expect_err "map with a string for hosts refused" "must map item titles to" -c
reset; printf '{not json' >"$KEYS"
expect_err "unparseable map refused" "must map item titles to" -c

# --- Problem items are skipped, never exposed
reset; with_items "$(item i7 multi "[$(f a a SECRETVALUE),$(f b b SECRETVALUE)]")"; with_map '. + {multi: {hosts: ["x.example"], env: ["X_ALIAS"]}}'
expect_ok "ambiguous alias warned" "warning: multi: env alias X_ALIAS must name its field (X_ALIAS:field) because the item has several"
reset; with_items "$(item i8 bad "[$(f a a SECRETVALUE)]")"; with_map '. + {bad: {hosts: ["x.example"], env: ["X_ALIAS:nope"]}}'
expect_ok "alias to unknown field warned" "warning: bad: env alias X_ALIAS names unknown field nope"
reset; with_items "$(item i9 other "[$(f c credential SECRETVALUE)]")"; with_map '. + {other: {hosts: ["x.example"], env: ["GH_TOKEN"]}}'
expect_ok "name collision warned" "warning: other: GH_TOKEN is already defined by github, so it is skipped"
reset; with_items "$(item i9 other "[$(f c credential SECRETVALUE)]")"; with_map '. + {other: {hosts: ["x.example"], env: ["GH_TOKEN"]}}'
expect_ok "first definition wins a collision" "CLAUDE_ENV GH_TOKEN=op://v1/i1/credential"
reset; with_items "$(item i10 1pass "[$(f c credential SECRETVALUE)]")"; with_map '. + {"1pass": {hosts: ["x.example"]}}'
expect_ok "name starting with a digit warned" "warning: 1pass: 1PASS_TOKEN is not a valid variable name, so it is skipped"
reset; with_items "$(item i11 lower "[$(f c credential SECRETVALUE)]")"; with_map '. + {lower: {hosts: ["x.example"], env: ["bad-name"]}}'
expect_ok "invalid alias warned" "warning: lower: bad-name is not a valid variable name, so it is skipped"

# --- Setup (-s): answers on stdin
# Items are asked in vault order: github, router1, pypi. Enter keeps the shown default.
reset
if feed $'\n\n\n\n\n\n' -s && map_is . "$(jq -cS . <<<"$GOOD_MAP" | jq -cS '.pypi.env = []')"; then
    pass "setup: Enter keeps every current value"; else fail "setup: Enter keeps every current value"; fi
reset
if feed $'\n\n-\n\n\n' -s && map_is .router1 '{"env":["ROUTER_KEY:username"],"hosts":[]}'; then
    pass "setup: - disables an item, keeping its aliases"; else fail "setup: - disables an item, keeping its aliases"; fi
reset
if feed $'-\n10.0.0.2, 10.0.0.3\n-\n\n\n' -s && map_is '[.github.hosts, .router1]' '[[],{"env":[],"hosts":["10.0.0.2","10.0.0.3"]}]'; then
    pass "setup: new hosts replace old ones, - clears aliases"; else fail "setup: new hosts replace old ones, - clears aliases"; fi
reset; with_map '. + {gone: {hosts: ["x.example"]}}'
if feed $'\n\n\n\n\n\n' -s && map_is 'has("gone")' 'false'; then
    pass "setup: drops map entries for deleted items"; else fail "setup: drops map entries for deleted items"; fi
reset; rm "$KEYS"
if feed $'\n\n\n\n' -s && map_is '[.github, .router1]' '[{"env":[],"hosts":["github.com"]},{"env":[],"hosts":[]}]'; then
    pass "setup: new item's hosts default to its URL host; no URL means disabled"
else fail "setup: new item's hosts default to its URL host; no URL means disabled"; fi
reset; rm "$KEYS"; with_items "$(item i12 web "[$(f c credential SECRETVALUE)]" '[{"href":"https://api.example.com:8443/v1"}]')"
if feed $'\n\n\n\n\n\n' -s && map_is '.web.hosts' '["api.example.com"]'; then
    pass "setup: URL host also read from the item's website list"; else fail "setup: URL host also read from the item's website list"; fi
reset
if feed $'bad host!\napi.github.com\n\n\n\n\n\n' -s && map_is '.github.hosts' '["api.github.com"]' \
    && grep -qF "warning: not valid: badhost!" <(clean); then
    pass "setup: invalid hosts asked again"; else fail "setup: invalid hosts asked again"; fi
reset
if feed $'\ngh_token\nGH_TOKEN\n\n\n\n\n' -s && map_is '.github.env' '["GH_TOKEN"]'; then
    pass "setup: invalid alias asked again"; else fail "setup: invalid alias asked again"; fi
reset; cp "$KEYS" "$WORK/before"
if ! feed $'-\n' -s && cmp -s "$KEYS" "$WORK/before" && grep -qF "input ended before setup was finished; nothing saved" <(clean); then
    pass "setup: input ending early saves nothing"; else fail "setup: input ending early saves nothing"; fi
reset; feed $'\n\n\n\n\n\n' -s || true
if [[ "$(stat -c %a "$KEYS")" == 600 ]]; then pass "setup: map saved mode 600"; else fail "setup: map saved mode 600"; fi
reset; feed $'\n\n\n\n\n\n' -s || true
if ! grep -qF "CLAUDE_ARGS" <(clean); then pass "setup does not launch"; else fail "setup does not launch"; fi
reset; echo "network unreachable" >"$WORK/whoami-fail"
if ! feed '' -s && grep -qF "cannot set up without the vault" <(clean); then
    pass "setup refuses without 1Password"; else fail "setup refuses without 1Password"; fi

# --- Launch in a terminal asks about new items only
if command -v script >/dev/null && grep -q util-linux <<<"$(script --version 2>/dev/null)"; then
    reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"
    if tty $'fresh.example\nFRESH_KEY\n' && map_is .fresh '{"env":["FRESH_KEY"],"hosts":["fresh.example"]}' \
        && grep -qxF "CLAUDE_ENV FRESH_KEY=op://v1/i6/c" <(clean); then
        pass "terminal launch: new item asked, saved and exported"
    else fail "terminal launch: new item asked, saved and exported"; fi
    reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"
    if tty $'fresh.example\n\n' && ! grep -qF "github" <(clean | grep -v '^ ok secrets'); then
        pass "terminal launch: known items not asked"; else fail "terminal launch: known items not asked"; fi
    reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"
    if tty $'-\n' && map_is .fresh '{"env":[],"hosts":[]}' && ! grep -qF "FRESH_TOKEN=" <(clean); then
        pass "terminal launch: declined item saved as disabled"; else fail "terminal launch: declined item saved as disabled"; fi
    reset; cp "$KEYS" "$WORK/before"
    if tty '' && cmp -s "$KEYS" "$WORK/before" && ! grep -qF "saved" <(clean); then
        pass "terminal launch: nothing new, map untouched"; else fail "terminal launch: nothing new, map untouched"; fi
else
    printf '\e[33mskip\e[0m terminal launch tests (need util-linux script)\n'
fi

# --- 1Password unavailable
reset; echo "(401) Unauthorized" >"$WORK/whoami-fail"
expect_ok "1Password down: reason shown" "warning: 1Password unavailable: (401) Unauthorized"
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_ok "1Password down: starts without secrets" "warning: starting Claude with no secrets"
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_no "1Password down: op run not used" "OP_ARGS="
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_no "1Password down: map entries not reported as deleted" "not in the vault"
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_gen "1Password down: no masks generated" '.sandbox.credentials.envVars' '[]'

# --- Check mode
reset; expect_ok "check lists a secret with hosts and item" "  GITHUB_TOKEN  ->  api.github.com,github.com  (github)" -c
reset; expect_ok "check reports the total" " ok setup valid: 6 secrets from vault dev" -c
reset; expect_no "check does not launch" "CLAUDE_ARGS" -c
reset; with_items "$(item i6 fresh "[$(f c credential SECRETVALUE)]")"
expect_err "check fails on a new item" "setup has problems" -c
reset; echo "op://v1/i3/g" >"$WORK/missing"
expect_err "check fails when a reference does not resolve" "PYPI_GRAPHDBLITE (op://v1/i3/g) does not resolve" -c
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_err "check fails when 1Password is down" "1Password unavailable: network unreachable" -c

# --- Preflight
reset; printf '{}' >"$SECURE"
expect_err "missing tlsTerminate refused" "sandbox.network.tlsTerminate is not set" -c
reset; printf '{"sandbox":{"network":{"tlsTerminate":{}}}}' >"$WORK/h/.claude/settings.json"; printf '{}' >"$SECURE"
expect_ok "tlsTerminate in user settings counts" " ok setup valid: 6 secrets from vault dev" -c
reset; printf '{not json' >"$SECURE"
expect_err "unparseable settings refused" "not valid JSON" -c
reset; rm "$SECURE"
expect_err "missing static settings refused" "missing $SECURE" -c
reset; chmod 644 "$WORK/h/.config/op/claude-sa-token"
expect_err "token readable by others refused" "must be mode 600" -c
reset; rm "$WORK/h/.config/op/claude-sa-token"
expect_err "missing token file" "missing $WORK/h/.config/op/claude-sa-token" -c

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
(( FAIL == 0 ))

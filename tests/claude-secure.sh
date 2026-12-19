#!/usr/bin/env bash
# Tests for home/.local/bin/claude-secure, run against stub `op` and `claude`.
# Usage: tests/claude-secure.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SUT="${SUT:-$REPO/home/.local/bin/claude-secure}"
WORK="$(mktemp -d)"
trap 'rm -f -- "$WORK"/h/.claude/settings.json "$WORK"/h/.config/claude/secure-settings.json "$WORK"/h/.config/claude/secrets.env "$WORK"/h/.config/op/claude-sa-token "$WORK"/bin/op "$WORK"/bin/claude "$WORK"/out "$WORK"/missing "$WORK"/whoami-fail' EXIT

PASS=0; FAIL=0
pass() { PASS=$((PASS + 1)); printf '\e[32m ok\e[0m %s\n' "$1"; }
fail() { FAIL=$((FAIL + 1)); printf '\e[31mFAIL\e[0m %s\n%s\n' "$1" "$(cat "$WORK/out")"; }

mkdir -p "$WORK/bin" "$WORK/h/.claude" "$WORK/h/.config/claude" "$WORK/h/.config/op"

# Stub op. whoami fails if $OP_STUB_DIR/whoami-fail exists (its text is the error);
# read fails for references listed in $OP_STUB_DIR/missing and otherwise prints a
# fake secret; run records its args, then runs the command after `--`.
cat >"$WORK/bin/op" <<'STUB'
#!/usr/bin/env bash
case "$1" in
    whoami)
        if [[ -f "$OP_STUB_DIR/whoami-fail" ]]; then
            printf '[ERROR] 2026/12/19 21:56:52 %s\n' "$(<"$OP_STUB_DIR/whoami-fail")" >&2; exit 1
        fi
        echo "service account"; exit 0 ;;
    read)
        ref="${*: -1}"
        if [[ -f "$OP_STUB_DIR/missing" ]] && grep -qxF -- "$ref" "$OP_STUB_DIR/missing"; then
            printf '[ERROR] 2026/12/19 21:56:52 could not resolve item UUID for item test: could not find item test in vault abc123\n' >&2
            exit 1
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
printf 'CLAUDE_TEST_USER=%s\nCLAUDE_TEST_PASS=%s\n' "${TEST_USER:-unset}" "${TEST_PASS:-unset}"
STUB
chmod +x "$WORK/bin/op" "$WORK/bin/claude"

GOOD_SETTINGS='{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":["httpbin.org"]}]}}}'
GOOD_ENV=$'# test item\n\nTEST_USER=op://dev/test/username\nTEST_PASS=op://dev/test/password\n'

SECURE="$WORK/h/.config/claude/secure-settings.json"

# Reset fixtures to a valid setup: masks in the untracked file, user settings empty.
reset() {
    printf '%s' "$GOOD_SETTINGS" >"$SECURE"
    printf '{}' >"$WORK/h/.claude/settings.json"
    printf '%s' "$GOOD_ENV" >"$WORK/h/.config/claude/secrets.env"
    printf 'fake-sa-token' >"$WORK/h/.config/op/claude-sa-token"
    chmod 600 "$WORK/h/.config/op/claude-sa-token"
    rm -f -- "$WORK/missing" "$WORK/whoami-fail"
}

run() { HOME="$WORK/h" PATH="$WORK/bin:$PATH" OP_STUB_DIR="$WORK" "$SUT" "$@" >"$WORK/out" 2>&1; }

# expect_ok NAME EXPECTED_OUTPUT_LINE ARGS...
expect_ok() {
    local name="$1" want="$2"; shift 2
    if run "$@" && grep -qxF -- "$want" <(sed 's/\x1b\[[0-9;]*m//g' "$WORK/out"); then pass "$name"; else fail "$name"; fi
}
# expect_err NAME EXPECTED_ERROR_SUBSTRING ARGS...
expect_err() {
    local name="$1" want="$2"; shift 2
    if ! run "$@" && grep -qF -- "$want" "$WORK/out"; then pass "$name"; else fail "$name"; fi
}

# Valid setup
reset; expect_ok "check passes and lists secrets" " ok setup valid: TEST_USER,TEST_PASS" -c
reset; expect_ok "launch passes token to op" "OP_TOKEN=fake-sa-token"
reset; expect_ok "op gets env file and no-masking" \
    "OP_ARGS=run --no-masking -- env -u OP_SERVICE_ACCOUNT_TOKEN claude --settings $SECURE --resume x" --resume x
reset; expect_ok "resolved references reach op run" "CLAUDE_TEST_PASS=op://dev/test/password"
reset; expect_ok "claude never receives the token" "CLAUDE_TOKEN=unset"
reset; expect_ok "claude args pass through after --" "CLAUDE_ARGS=--settings $SECURE -h" -- -h
reset; expect_ok "help shows usage" "  -c, --check   Validate the setup and exit without starting Claude" -h

# Secrets file
reset; printf 'TEST_PASS=hunter2\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "plaintext value rejected" "secrets.env:1: TEST_PASS is not an op:// reference" -c
reset; printf 'not a line\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "malformed line rejected" "secrets.env:1: expected NAME=op://..." -c
reset; printf '1BAD=op://dev/x/y\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "invalid variable name rejected" "secrets.env:1: expected NAME=op://..." -c
reset; printf 'TEST_USER=op://dev/test/username' >"$WORK/h/.config/claude/secrets.env"
expect_ok "last line without newline is read" " ok setup valid: TEST_USER" -c
reset; printf '# only a comment\n\n' >"$WORK/h/.config/claude/secrets.env"
expect_err "secrets file with no entries refused" "no secrets listed in" -c
reset; printf '%sTEST_PASS=hunter2\n' "$GOOD_ENV" >"$WORK/h/.config/claude/secrets.env"
expect_err "plaintext value after valid lines blocks launch" "secrets.env:5: TEST_PASS is not an op:// reference"
reset; rm "$WORK/h/.config/claude/secrets.env"
expect_err "missing secrets file" "missing $WORK/h/.config/claude/secrets.env" -c

# Masks
reset; printf '%s\nEXTRA=op://dev/x/y\n' "$GOOD_ENV" >"$WORK/h/.config/claude/secrets.env"
expect_err "unmasked secret refuses to start" "EXTRA has no mask entry with injectHosts" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":[]}]}}}' >"$SECURE"
expect_err "mask with empty injectHosts refused" "TEST_PASS has no mask entry with injectHosts" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"deny","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_err "deny entry is not a mask" "TEST_PASS has no mask entry with injectHosts" -c
reset; printf '%s' '{"sandbox":{"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_err "missing tlsTerminate refused" "sandbox.network.tlsTerminate is not set" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USERX","mode":"mask","injectHosts":["h"]},
  {"name":"TEST_PASS","mode":"mask","injectHosts":["h"]}]}}}' >"$SECURE"
expect_err "mask name must match exactly" "TEST_USER has no mask entry with injectHosts" -c

# Separate masks file
reset; rm "$SECURE"
expect_err "missing masks file refused" "missing $SECURE" -c
reset; printf '{not json' >"$SECURE"
expect_err "unparseable masks file refused" "cannot parse" -c
reset; printf '%s' "$GOOD_SETTINGS" >"$WORK/h/.claude/settings.json"; printf '{}' >"$SECURE"
expect_ok "masks in user settings still count" " ok setup valid: TEST_USER,TEST_PASS" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}},"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$WORK/h/.claude/settings.json"
printf '%s' '{"sandbox":{"credentials":{"envVars":[
  {"name":"TEST_PASS","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_ok "masks and tlsTerminate merge across both files" " ok setup valid: TEST_USER,TEST_PASS" -c
reset; printf '%s' '{"sandbox":{"network":{"tlsTerminate":{}}}}' >"$WORK/h/.claude/settings.json"
printf '%s' '{"sandbox":{"credentials":{"envVars":[
  {"name":"TEST_USER","mode":"mask","injectHosts":["httpbin.org"]}]}}}' >"$SECURE"
expect_err "secret masked in neither file refused" "TEST_PASS has no mask entry with injectHosts" -c

# Token file
reset; chmod 644 "$WORK/h/.config/op/claude-sa-token"
expect_err "token readable by others refused" "must be mode 600" -c
reset; chmod 700 "$WORK/h/.config/op/claude-sa-token"
expect_err "token mode 700 refused" "must be mode 600" -c
reset; rm "$WORK/h/.config/op/claude-sa-token"
expect_err "missing token file" "missing $WORK/h/.config/op/claude-sa-token" -c

# Unresolvable references (deleted item, typo, no access) and 1Password outages
# expect_no NAME UNWANTED_SUBSTRING ARGS...: succeeds and output lacks the substring
expect_no() {
    local name="$1" bad="$2"; shift 2
    if run "$@" && ! grep -qF -- "$bad" "$WORK/out"; then pass "$name"; else fail "$name"; fi
}
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_ok "missing item still launches" "CLAUDE_TEST_USER=op://dev/test/username"
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_ok "missing item is not passed to claude" "CLAUDE_TEST_PASS=unset"
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_ok "missing item named with op's reason" \
    "warning: TEST_PASS (op://dev/test/password): could not resolve item UUID for item test: could not find item test in vault abc123"
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_ok "warning says where to fix it" "warning: fix or remove the reference(s) above in $WORK/h/.config/claude/secrets.env"
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_ok "launch lists the secrets it kept" " ok secrets: TEST_USER"
reset; printf 'op://dev/test/username\nop://dev/test/password\n' >"$WORK/missing"
expect_ok "nothing resolves: starts without secrets" "warning: starting Claude with no secrets"
reset; printf 'op://dev/test/username\nop://dev/test/password\n' >"$WORK/missing"
expect_no "nothing resolves: op run not used" "OP_ARGS=" 
reset; printf 'op://dev/test/username\nop://dev/test/password\n' >"$WORK/missing"
expect_ok "nothing resolves: claude gets no token" "CLAUDE_TOKEN=unset"
reset; echo "(401) Unauthorized: You aren't authorized to perform this action." >"$WORK/whoami-fail"
expect_ok "1Password down: reason shown" "warning: 1Password unavailable: (401) Unauthorized: You aren't authorized to perform this action."
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_ok "1Password down: still starts" "warning: starting Claude with no secrets"
reset; expect_no "secret values never printed" "SECRETVALUE"
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_err "check fails on a missing item" "setup has problems" -c
reset; echo "op://dev/test/password" >"$WORK/missing"
expect_err "check names the missing secret" "TEST_PASS (op://dev/test/password)" -c
reset; echo "network unreachable" >"$WORK/whoami-fail"
expect_err "check fails when 1Password is down" "1Password unavailable: network unreachable" -c

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
(( FAIL == 0 ))

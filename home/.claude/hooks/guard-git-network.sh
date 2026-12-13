#!/usr/bin/env bash
# PreToolUse hook (Bash): block unsandboxed git network commands when the target repo's
# LOCAL config has been tampered with to run code (hooksPath, fsmonitor, sshCommand, ...).
#
# Why: git push/fetch/pull/clone are excluded from the sandbox (they need SSH keys), but
# .git/config is writable from inside the sandbox. A planted core.hooksPath or
# core.fsmonitor would then execute outside the sandbox on the next push.
set -euo pipefail

INPUT=$(cat)
CMD=$(jq -r '.tool_input.command // empty' <<<"${INPUT}")
CWD=$(jq -r '.cwd // empty' <<<"${INPUT}")

[[ -z "${CMD}" ]] && exit 0

# Nudge: sandbox exclusions only match a STANDALONE command that starts with the excluded
# prefix (verified: `git -C X push`, `cd X && git push`, and any chained form run sandboxed and
# fail on SSH keys / gh token / docker socket). Tell Claude the working form up front.
EXCLUDED_START='(git[[:space:]]+(-C[[:space:]]+[^[:space:]]+[[:space:]]+)?(push|fetch|pull|clone|ls-remote)|gh|docker[[:space:]]+compose)([[:space:]]|$)'
BARE_START='^[[:space:]]*(git[[:space:]]+(push|fetch|pull|clone|ls-remote)|gh|docker[[:space:]]+compose)([[:space:]]|$)'
NUDGE=0
if grep -qE "(^|[;&|(]|\\\$\\()[[:space:]]*${EXCLUDED_START}" <<<"${CMD}"; then
  # Strip fd redirections like 2>&1 before looking for shell control operators.
  STRIPPED=$(sed -E 's/[0-9]*>&[0-9]+//g' <<<"${CMD}")
  if ! grep -qE "${BARE_START}" <<<"${CMD}" || grep -qE '[;&|`]|\$\(' <<<"${STRIPPED}" \
    || [[ "${CMD}" == *$'\n'* ]]; then
    NUDGE=1
  fi
fi

# Code-executing or traffic-redirecting keys that should never appear in a repo-local config.
DANGEROUS='^(core\.(hookspath|fsmonitor|sshcommand|askpass|pager|editor)|credential\..*|gpg\..*program|filter\..*\.(clean|smudge|process)|diff\..*\.(textconv|command)|include\.path|includeif\..*|url\..*\.(insteadof|pushinsteadof)|remote\..*\.(uploadpack|receivepack)|protocol\..*|uploadpack\..*|alias\..*)$'

# Candidate repo dirs: session cwd, any `cd <dir>`, any `git -C <dir>`.
GIT_NET=0
grep -qE '\bgit\b.*\b(push|fetch|pull|clone|ls-remote)\b' <<<"${CMD}" && GIT_NET=1
DIRS=("${CWD:-.}")
while read -r d; do
  [[ -n "${d}" ]] && DIRS+=("${d/#\~/${HOME}}")
done < <(grep -oE '(\bcd[[:space:]]+|git[[:space:]]+-C[[:space:]]+)[^[:space:];&|]+' <<<"${CMD}" | awk '{print $NF}')

for dir in "${DIRS[@]}"; do
  [[ "${GIT_NET}" == 1 ]] || break
  [[ "${dir}" != /* ]] && dir="${CWD}/${dir}"
  [[ -d "${dir}" ]] || continue
  git -C "${dir}" rev-parse --git-dir >/dev/null 2>&1 || continue
  HITS=$(git -C "${dir}" config --local --name-only --list 2>/dev/null | grep -iE "${DANGEROUS}" || true)
  if [[ -n "${HITS}" ]]; then
    {
      echo "BLOCKED: repo-local git config in ${dir} sets code-executing keys:"
      while read -r key; do echo "  - ${key}"; done <<<"${HITS}"
      echo "Git network commands run outside the sandbox, so these would execute unsandboxed."
      echo "Ask the user to review .git/config before pushing/fetching."
    } >&2
    exit 2
  fi
done

if [[ "${NUDGE}" == 1 ]]; then
  {
    echo "BLOCKED: git push/fetch/pull/clone/ls-remote, gh, and docker compose only get their"
    echo "credentials when run as a STANDALONE command starting with that word: no 'git -C',"
    echo "no 'cd X &&', no pipes or chaining. Run 'cd <dir>' as its own Bash call first"
    echo "(the working directory persists), then run the command by itself."
  } >&2
  exit 2
fi
exit 0

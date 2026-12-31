#!/usr/bin/env bash
# PreToolUse hook (Bash): the merge side of the PR review gate (see ~/.claude/github.md).
#
# 1. Refuse `git push` to the default branch: work reaches main only through a reviewed PR.
# 2. Refuse `gh pr merge` unless the pr-reviewer GitHub App's check run on the PR's
#    CURRENT head commit is its newest and concluded `success`, and that run is not a pass
#    the user must merge (title HUMAN_TITLE). A PR labelled `needs-human` also needs the
#    title APPROVED_TITLE: the reviewer gives it once the user approved exactly that commit.
#    Titles can be trusted, labels cannot: only the reviewer app can write its check runs.
# 3. Refuse merges that bypass (1)/(2): `gh pr merge --auto` (merges later, unchecked) and
#    `gh api` calls to a pull request's merge endpoint.
#
# Fails closed: if the reviewer is not set up or GitHub cannot be asked, the merge is refused.
# The app id comes from ~/.ssh/pr-reviewer/config.toml, which agents can neither read nor write;
# this hook runs outside the sandbox, so it can.
set -euo pipefail

INPUT=$(cat)
CMD=$(jq -r '.tool_input.command // empty' <<<"${INPUT}")
CWD=$(jq -r '.cwd // empty' <<<"${INPUT}")
[[ -z "${CMD}" ]] && exit 0
[[ -n "${CWD}" && -d "${CWD}" ]] && cd "${CWD}"

CONFIG="${HOME}/.ssh/pr-reviewer/config.toml"
CHECK_NAME="pr-reviewer"
# The reviewer's title for a pass the user must merge (pr-reviewer render.HUMAN_MERGE_TITLE).
HUMAN_TITLE="Review passed: a human must merge"
# Its titles for a pass that waits for the user's approval, and for one that has it.
APPROVAL_TITLE="Review passed: waiting for the owner's approval"
APPROVED_TITLE="Review passed and approved by the owner"

block() {
  {
    echo "BLOCKED: $*"
    echo "Merges go through the PR review gate: add the 'review-requested' label, wait for the"
    echo "'${CHECK_NAME}' check to pass on the current head, then run 'gh pr merge --squash'."
  } >&2
  exit 2
}

# gh as the session sees it; if that fails (e.g. a placeholder token outside the sandbox),
# retry with the user's own gh login.
ghq() {
  gh "$@" 2>/dev/null || env -u GH_TOKEN -u GITHUB_TOKEN gh "$@" 2>/dev/null
}

default_branch() {
  local b
  b=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null || true)
  echo "${b#origin/}"
}

is_protected_branch() {
  local name="${1#+}" def
  name="${name#refs/heads/}"
  def=$(default_branch)
  [[ "${name}" == "main" || "${name}" == "master" || (-n "${def}" && "${name}" == "${def}") ]]
}

check_push() {
  local -a args
  read -r -a args <<<"${CMD}"
  local -a pos=()
  local a
  for a in "${args[@]:2}"; do
    case "${a}" in
      --all | --branches) block "'git push ${a}' would push the default branch." ;;
      -*) ;;
      *) pos+=("${a}") ;;
    esac
  done
  local cur
  cur=$(git branch --show-current 2>/dev/null || true)
  if ((${#pos[@]} <= 1)); then
    # No refspec: pushes the current branch.
    if is_protected_branch "${cur}"; then block "this pushes '${cur}', the default branch."; fi
    return 0
  fi
  local ref dst
  for ref in "${pos[@]:1}"; do
    if [[ "${ref}" == *:* ]]; then dst="${ref##*:}"; else dst="${ref}"; fi
    dst="${dst#+}"
    dst="${dst#refs/heads/}"
    [[ "${dst}" == "HEAD" ]] && dst="${cur}"
    if is_protected_branch "${dst}"; then block "this pushes to '${dst}', the default branch."; fi
  done
}

check_merge() {
  local -a args
  read -r -a args <<<"${CMD}"
  local -a pos=() repo=()
  local i a
  for ((i = 3; i < ${#args[@]}; i++)); do
    a="${args[i]}"
    case "${a}" in
      --auto) block "'--auto' merges later, after this check has run." ;;
      -R | --repo) repo=(-R "${args[i + 1]:-}"); ((i += 1)) ;;
      --repo=*) repo=(-R "${a#--repo=}") ;;
      -t | --subject | -b | --body | -F | --body-file | -A | --author-email | --match-head-commit) ((i += 1)) ;;
      -*) ;;
      *) pos+=("${a}") ;;
    esac
  done
  [[ -r "${CONFIG}" ]] || block "the reviewer is not set up (${CONFIG} missing)."
  local app_id
  app_id=$(sed -nE 's/^[[:space:]]*app_id[[:space:]]*=[[:space:]]*"?([0-9]+)"?.*/\1/p' "${CONFIG}" | head -1)
  [[ -n "${app_id}" ]] || block "no app_id in ${CONFIG}."

  local pr
  pr=$(ghq pr view "${pos[@]:0:1}" "${repo[@]}" --json number,headRefOid,labels,url) \
    || block "could not read the PR from GitHub."
  local sha url nwo labels
  sha=$(jq -r '.headRefOid' <<<"${pr}")
  url=$(jq -r '.url' <<<"${pr}")
  labels=$(jq -r '[.labels[].name] | join(",")' <<<"${pr}")
  nwo=$(sed -E 's#^https://github.com/([^/]+/[^/]+)/pull/.*#\1#' <<<"${url}")
  [[ "${sha}" =~ ^[0-9a-f]{40}$ && "${nwo}" == */* ]] || block "unexpected PR data from GitHub."

  local runs newest conclusion title
  runs=$(ghq api "repos/${nwo}/commits/${sha}/check-runs?check_name=${CHECK_NAME}&per_page=100") \
    || block "could not read check runs from GitHub."
  # The newest run, finished or not: an older pass says nothing once a new run was opened,
  # for example because the user took an approval back.
  newest=$(jq -c --argjson app "${app_id}" '
    [.check_runs[] | select(.app.id == $app)] | sort_by(.id) | last // {}' <<<"${runs}")
  conclusion=$(jq -r 'if .status == "completed" then .conclusion else .status end // "none"' <<<"${newest}")
  title=$(jq -r '.output.title // ""' <<<"${newest}")
  if [[ "${conclusion}" != "success" && "${title}" == "${APPROVAL_TITLE}" ]]; then
    block "the review passed, but the user has not approved head ${sha:0:12} on GitHub yet."
  fi
  if [[ "${conclusion}" != "success" ]]; then
    block "no passing '${CHECK_NAME}' check from the reviewer app on head ${sha:0:12} (found: ${conclusion})."
  fi
  if [[ "${title}" == "${HUMAN_TITLE}" ]]; then
    block "the review passed, but the reviewer says the user merges this PR (guard-rail or security change)."
  fi
  if [[ ",${labels}," == *",needs-human,"* && "${title}" != "${APPROVED_TITLE}" ]]; then
    block "the PR is labelled 'needs-human', and the check does not say that the user approved it."
  fi
}

if [[ "${CMD}" =~ ^[[:space:]]*git[[:space:]]+push([[:space:]]|$) ]]; then
  check_push
elif [[ "${CMD}" =~ ^[[:space:]]*gh[[:space:]]+pr[[:space:]]+merge([[:space:]]|$) ]]; then
  check_merge
elif [[ "${CMD}" =~ (^|[^[:alnum:]_])gh[[:space:]]+api([[:space:]]|$) && "${CMD}" =~ pulls/[0-9]+/merge ]]; then
  block "merging through 'gh api' skips the review gate."
fi
exit 0

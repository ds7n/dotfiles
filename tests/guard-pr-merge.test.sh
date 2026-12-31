#!/usr/bin/env bash
# Tests for guard-pr-merge.sh with a fake gh and a throwaway repo and HOME.
set -euo pipefail
HOOK="$1"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
export HOME="$T/home"
mkdir -p "$HOME/.ssh/pr-reviewer" "$T/bin" "$T/repo"
printf 'app_id = 4242\n' >"$HOME/.ssh/pr-reviewer/config.toml"
SHA=0123456789abcdef0123456789abcdef01234567

# Fake gh: behavior driven by files in $T.
cat >"$T/bin/gh" <<EOF
#!/usr/bin/env bash
if [[ "\$1 \$2" == "pr view" ]]; then cat "$T/pr.json"; exit 0; fi
if [[ "\$1" == "api" ]]; then
  [[ "\$2" == *"commits/$SHA/check-runs"* ]] || { echo "wrong url \$2" >&2; exit 1; }
  cat "$T/runs.json"; exit 0
fi
exit 1
EOF
chmod +x "$T/bin/gh"
export PATH="$T/bin:$PATH"

git -C "$T/repo" init -q -b main
git -C "$T/repo" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -q --allow-empty -m init
git -C "$T/repo" branch feat/x

pr() { # labels...
  local l; l=$(printf '{"name":"%s"},' "$@"); l="[${l%,}]"; [[ $# -eq 0 ]] && l="[]"
  printf '{"number":7,"headRefOid":"%s","url":"https://github.com/o/r/pull/7","labels":%s}' "$SHA" "$l" >"$T/pr.json"
}
runs() { # runs, comma-separated
  printf '{"check_runs":[%s]}' "$*" >"$T/runs.json"
}
run() { # id conclusion('' = still open) [title] [app]
  local status=completed conclusion="\"$2\""
  [[ -n "$2" ]] || { status=in_progress; conclusion=null; }
  printf '{"id":%s,"app":{"id":%s},"status":"%s","conclusion":%s,"output":{"title":"%s"}}' \
    "$1" "${4:-4242}" "$status" "$conclusion" "${3:-Review passed}"
}

FAIL=0
expect() { # want(0|2) want_substring branch cmd
  local want=$1 sub=$2 br=$3 cmd=$4 out code
  git -C "$T/repo" checkout -q "$br"
  set +e
  out=$(jq -n --arg c "$cmd" --arg d "$T/repo" '{tool_input:{command:$c},cwd:$d}' | bash "$HOOK" 2>&1)
  code=$?
  set -e
  if [[ $code -ne $want || ( -n "$sub" && "$out" != *"$sub"* ) ]]; then
    echo "FAIL [$cmd on $br] want $want/'$sub' got $code: $out"; FAIL=1
  else echo "ok   [$cmd on $br] -> $code"; fi
}

# Pushes
expect 0 "" feat/x "git push -u origin HEAD:feat/x"
expect 0 "" feat/x "git push"
expect 2 "default branch" main "git push"
expect 2 "default branch" main "git push origin"
expect 2 "'main'" feat/x "git push origin HEAD:main"
expect 2 "'main'" feat/x "git push origin feat/x:refs/heads/main"
expect 2 "'main'" feat/x "git push origin +feat/x:main"
expect 2 "'master'" feat/x "git push origin master"
expect 2 "default branch" main "git push -u origin HEAD"
expect 2 "--all" feat/x "git push --all origin"
expect 0 "" feat/x "git push origin feat/x:feat/mainline"

# Merges
APPROVED="Review passed and approved by the owner"
WAITS="Review passed: waiting for the owner's approval"
HUMAN="Review passed: a human must merge"
M="gh pr merge 7 --squash"
pr; runs "$(run 1 success)"
expect 0 "" feat/x "$M"
expect 2 "--auto" feat/x "$M --auto"
runs "$(run 1 failure)"
expect 2 "found: failure" feat/x "$M"
runs "$(run 1 success "$APPROVED" 999)"
expect 2 "found: none" feat/x "$M"
# The newest run decides, in whatever order GitHub lists them.
runs "$(run 1 failure),$(run 2 success)"
expect 0 "" feat/x "$M"
runs "$(run 2 failure),$(run 1 success)"
expect 2 "found: failure" feat/x "$M"
runs "$(run 1 '')"
expect 2 "found: in_progress" feat/x "$M"
runs "$(run 1 success),$(run 2 '')"
expect 2 "found: in_progress" feat/x "$M"
pr other; runs "$(run 1 success)"
expect 0 "" feat/x "$M -R o/r"
# So does its title: a later plain pass on the same head merges, an earlier one does not help.
pr; runs "$(run 1 success "$HUMAN"),$(run 2 success)"
expect 0 "" feat/x "$M"
runs "$(run 1 success),$(run 2 success "$HUMAN")"
expect 2 "the user merges this PR" feat/x "$M"
# A PR for the user: only their approval, as the reviewer reports it, lets an agent merge.
pr needs-human; runs "$(run 1 success)"
expect 2 "does not say that the user approved it" feat/x "$M"
runs "$(run 1 success "$APPROVED")"
expect 0 "" feat/x "$M"
expect 2 "--auto" feat/x "$M --auto"
runs "$(run 1 success "$APPROVED" 999),$(run 2 success)"
expect 2 "does not say that the user approved it" feat/x "$M"
runs "$(run 1 failure "$APPROVED")"
expect 2 "found: failure" feat/x "$M"
runs "$(run 1 success "$APPROVED but not really")"
expect 2 "does not say that the user approved it" feat/x "$M"
for label in needs-human other; do # Removing the label changes nothing.
  pr "$label"
  runs "$(run 1 '' "$WAITS")"
  expect 2 "the user has not approved head 0123456789ab" feat/x "$M"
  runs "$(run 1 success "$APPROVED"),$(run 2 '' "$WAITS")"
  expect 2 "the user has not approved head 0123456789ab" feat/x "$M"
  runs "$(run 1 stale "$WAITS")"
  expect 2 "the user has not approved head 0123456789ab" feat/x "$M"
  runs "$(run 1 success "$HUMAN")"
  expect 2 "the user merges this PR" feat/x "$M"
  runs "$(run 1 action_required "$HUMAN")"
  expect 2 "found: action_required" feat/x "$M"
done
rm "$HOME/.ssh/pr-reviewer/config.toml"
expect 2 "not set up" feat/x "gh pr merge 7 --squash"
expect 2 "gh api" feat/x "gh api -X PUT repos/o/r/pulls/7/merge"
expect 0 "" feat/x "gh api repos/o/r/pulls/7"
expect 0 "" feat/x "ls -la"
exit $FAIL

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
runs() { # app conclusion [completed_at]
  printf '{"check_runs":[%s]}' "$*" >"$T/runs.json"
}
run_ok() { printf '{"app":{"id":%s},"status":"completed","conclusion":"%s","completed_at":"%s","output":{"title":"%s"}}' "$1" "$2" "$3" "${4:-Review passed}"; }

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
pr; runs "$(run_ok 4242 success 2026-12-27T10:00:00Z)"
expect 0 "" feat/x "gh pr merge 7 --squash"
expect 2 "--auto" feat/x "gh pr merge 7 --squash --auto"
runs "$(run_ok 4242 failure 2026-12-27T10:00:00Z)"
expect 2 "found: failure" feat/x "gh pr merge 7 --squash"
runs "$(run_ok 999 success 2026-12-27T10:00:00Z)"
expect 2 "found: none" feat/x "gh pr merge 7 --squash"
runs "$(run_ok 4242 failure 2026-12-27T09:00:00Z),$(run_ok 4242 success 2026-12-27T10:00:00Z)"
expect 0 "" feat/x "gh pr merge 7 --squash"
runs "$(run_ok 4242 success 2026-12-27T09:00:00Z),$(run_ok 4242 failure 2026-12-27T10:00:00Z)"
expect 2 "found: failure" feat/x "gh pr merge 7 --squash"
runs '{"app":{"id":4242},"status":"in_progress","conclusion":null,"completed_at":null}'
expect 2 "found: none" feat/x "gh pr merge 7 --squash"
pr needs-human; runs "$(run_ok 4242 success 2026-12-27T10:00:00Z)"
expect 2 "needs-human" feat/x "gh pr merge 7 --squash"
pr other; expect 0 "" feat/x "gh pr merge 7 --squash -R o/r"
# A pass the user must merge: refused by its title even with the label removed.
pr; runs "$(run_ok 4242 success 2026-12-27T10:00:00Z 'Review passed: a human must merge')"
expect 2 "the user merges this PR" feat/x "gh pr merge 7 --squash"
# Only the newest run's title counts: a later plain pass on the same head merges.
runs "$(run_ok 4242 success 2026-12-27T09:00:00Z 'Review passed: a human must merge'),$(run_ok 4242 success 2026-12-27T10:00:00Z)"
expect 0 "" feat/x "gh pr merge 7 --squash"
rm "$HOME/.ssh/pr-reviewer/config.toml"
expect 2 "not set up" feat/x "gh pr merge 7 --squash"
expect 2 "gh api" feat/x "gh api -X PUT repos/o/r/pulls/7/merge"
expect 0 "" feat/x "gh api repos/o/r/pulls/7"
expect 0 "" feat/x "ls -la"
exit $FAIL

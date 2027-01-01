#!/usr/bin/env bash
# Tests for the never-allowed terms in home/.claude/skills/privacy-audit/scan.sh.
# Usage: bash tests/privacy-scan.test.sh
set -euo pipefail

SCAN="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/home/.claude/skills/privacy-audit/scan.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export PRIVACY_TERMS_FILE="$TMP/terms"
printf '# a comment\n\n  secret-lab.example  \nodd[1]term\n' > "$PRIVACY_TERMS_FILE"
fails=0

# new_repo NAME: a repo with one harmless commit; leaves the shell inside it
new_repo() {
  mkdir -p "$TMP/$1"
  cd "$TMP/$1"
  git init -q
  git config user.name tester
  git config user.email tester@users.noreply.github.com
  commit "first"
}

# commit MESSAGE [git args...]
commit() {
  local message="$1"
  shift
  git "$@" commit -q --allow-empty -m "$message"
}

# section TITLE: the body of one report section
section() { bash "$SCAN" | awk -v t="## $1" '/^## /{on = ($0 == t); next} on && NF' || true; }

# check NAME WANTED_SECTION WANTED_TEXT: the section has the text
check() {
  if grep -qF -- "$3" <<<"$(section "$2")"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi
}

# check_none NAME: no never-allowed section at all
check_none() {
  if grep '^## NEVER-ALLOWED' <<<"$(bash "$SCAN" || true)"; then echo "FAIL $1"; fails=$((fails + 1)); else echo "ok   $1"; fi
}

MESSAGES="NEVER-ALLOWED terms, commit and tag messages"
TREE="NEVER-ALLOWED terms, working tree"
HISTORY="NEVER-ALLOWED terms, git HISTORY"
NAMES="NEVER-ALLOWED terms, branch, tag and file names"

new_repo clean
echo "secret-labXexample odd1term a comment" > f
git add f
commit "near misses only"
check_none "near misses and comment lines do not match"

new_repo message
commit "fix: cannot reach HOST9.Secret-Lab.Example today"
check "subdomain in a commit message, any case" "$MESSAGES" "HOST9.Secret-Lab.Example"

new_repo author
commit "harmless" -c user.email=me@secret-lab.example
check "author email" "$MESSAGES" "<me@secret-lab.example>"

new_repo tag
git tag -a v1 -m "built on secret-lab.example"
check "annotated tag message" "$MESSAGES" "tag v1: built on secret-lab.example"

new_repo tree
echo "url=https://x.secret-lab.example/" > f
check "untracked file" "$TREE" "f:1:url=https://x.secret-lab.example/"

new_repo history
echo "value odd[1]term" > f
git add f
commit "add"
git rm -q f
commit "remove"
check "deleted file, term with regex characters" "$HISTORY" "f:1:value odd[1]term"

new_repo subfolder
echo "secret-lab.example" > f
git add f
commit "add"
mkdir empty
cd empty
check "whole tree is searched from a subfolder" "$TREE" "f:1:secret-lab.example"
check "whole history is searched from a subfolder" "$HISTORY" "f:1:secret-lab.example"

new_repo report
echo "secret-lab.example privacy-audit-report.md" > f
echo "secret-lab.example" > privacy-audit-report.md
check "a line that mentions the report file still counts" "$TREE" "f:1:secret-lab.example privacy-audit-report.md"
if section "$TREE" | grep '^privacy-audit-report.md:'; then
  echo "FAIL the report file itself is skipped"; fails=$((fails + 1))
else
  echo "ok   the report file itself is skipped"
fi

new_repo labels
git tag -a v1 -m "harmless"
printf 'commit\ntag v1\n%s\n' "$(git rev-parse --short HEAD)" > "$TMP/label-terms"
PRIVACY_TERMS_FILE="$TMP/label-terms" check_none "location labels are not matched"

new_repo refname
git branch fix/secret-lab.example
check "branch name" "$NAMES" "fix/secret-lab.example"

new_repo refprefix
git update-ref refs/tags/v1 HEAD
git update-ref refs/remotes/myremote/topic HEAD
printf 'refs\nheads\ntags\nremotes\nmyremote\n' > "$TMP/prefix-terms"
PRIVACY_TERMS_FILE="$TMP/prefix-terms" check_none "ref prefixes and remote names are not matched"

new_repo remotenames
git remote add team/myprivate .
git update-ref refs/remotes/team/myprivate/topic HEAD
git remote add origin .
git update-ref refs/remotes/origin/trunk HEAD
git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/trunk
printf 'myprivate\nHEAD\n' > "$TMP/remote-terms"
PRIVACY_TERMS_FILE="$TMP/remote-terms" check_none "remote names with a slash and a remote's HEAD are not matched"
git update-ref refs/remotes/team/myprivate/fix/secret-lab.example HEAD
check "remote branch name" "$NAMES" "fix/secret-lab.example"

new_repo header
report="$(bash "$SCAN" || true)"
if grep -qx 'Never-allowed terms searched: 2' <<<"$report" && ! grep -qiE 'secret-lab|odd' <<<"$report"; then
  echo "ok   a clean report gives the number of terms, not the terms"
else
  echo "FAIL a clean report gives the number of terms, not the terms"; fails=$((fails + 1))
fi

new_repo quoting
printf 'lab"a\\b\n' > "$TMP/quote-terms"
: > 'x-lab"a\b'
PRIVACY_TERMS_FILE="$TMP/quote-terms" check "file name with a quote and a backslash" "$NAMES" 'x-lab"a\b'
git add .
commit "add"
git rm -q -- 'x-lab"a\\b'
commit "remove"
PRIVACY_TERMS_FILE="$TMP/quote-terms" check "deleted file name with a quote and a backslash" "$NAMES" 'x-lab"a\b'

new_repo filename
echo "harmless" > secret-lab.example.conf
check "untracked file name" "$NAMES" "secret-lab.example.conf"
git add .
commit "add"
git mv secret-lab.example.conf fine.conf
commit "rename"
check "old file name in history" "$NAMES" "secret-lab.example.conf"

new_repo binary
printf '\377\376secret-lab.example\000rest' > f
check "untracked binary file" "$TREE" "Binary file f matches"
git add f
commit "add"
blob="$(git rev-parse HEAD)"
git rm -q f
commit "remove"
check "deleted binary file" "$HISTORY" "Binary file $blob:f matches"

new_repo control
commit "$(printf 'subject\n\n\001secret-lab.example in a body')"
git tag -a v2 -m "$(printf 'subject\n\n\001secret-lab.example in a tag')"
check "commit line that starts with a control byte" "$MESSAGES" "secret-lab.example in a body"
check "tag line that starts with a control byte" "$MESSAGES" "secret-lab.example in a tag"

# The documented search of GitHub text must read the terms file the way the scanner does.
skill="$(dirname "$SCAN")/SKILL.md"
search="$(grep -F 'grep -inFf <(' "$skill" | sed "s#~/.config/privacy-audit/terms#$PRIVACY_TERMS_FILE#")"
mkdir "$TMP/text"
printf 'fine\nsee secret-lab.example\n' > "$TMP/text/text-1"
if [ "$(bash -c "${search//DIR/$TMP/text}")" = "2:see secret-lab.example" ]; then
  echo "ok   documented GitHub text search finds a padded term"
else
  echo "FAIL documented GitHub text search finds a padded term"; fails=$((fails + 1))
fi

# The downloads can be private: every documented path must be in the private folder.
if grep -q 'mktemp -d' "$skill" && ! grep -qE '/tmp|TMPDIR' <<<"$(grep -E '^(gh|grep) ' "$skill")" \
  && [ "$(grep -cE '^(gh|grep) .*"DIR' "$skill")" = 4 ]; then
  echo "ok   documented downloads go to a private folder"
else
  echo "FAIL documented downloads go to a private folder"; fails=$((fails + 1))
fi

new_repo missing
commit "secret-lab.example"
export PRIVACY_TERMS_FILE="$TMP/none"
report="$(bash "$SCAN" || true)"
if grep -qF "WARNING: no never-allowed terms: $TMP/none is missing or empty" <<<"$report"; then
  echo "ok   missing terms file is reported"
else
  echo "FAIL missing terms file is reported"; fails=$((fails + 1))
fi

echo "$fails failed"
[ "$fails" -eq 0 ]

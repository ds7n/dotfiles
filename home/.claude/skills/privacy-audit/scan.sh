#!/usr/bin/env bash
# privacy-audit/scan.sh — READ-ONLY detector for personal / private / local
# data in a git repo's working tree AND full git history.
#
# It NEVER modifies files, refs, or history. Output is a categorized report on
# stdout; exit code 1 if any findings, 0 if clean.
#
# Usage:
#   scan.sh [extra_term ...]
# Extra terms are added to the personal-identifier search (case-insensitive
# literal). Run from inside the target git repo.
#
# What it derives automatically (so it works for any user, not hard-coded):
#   - git config user.name tokens + user.email + email domain
#   - $USER, basename of $HOME, $PWD path components
#   - git remote hosts, `hostname`
# Terms that must never appear in any repo come from a private file on this machine (one
# per line, # for comments): $PRIVACY_TERMS_FILE, default ~/.config/privacy-audit/terms.
# They match inside longer words too, and in binary files, commit and tag messages,
# identities, and branch, tag and file names.
# Plus a fixed pattern library: home/abs paths, RFC1918 + link-local IPs,
# secrets/keys/tokens, .env files, and email addresses.

set -uo pipefail

if ! git rev-parse --git-dir >/dev/null 2>&1; then
  echo "privacy-audit: not inside a git repository" >&2
  exit 2
fi

# ---------------------------------------------------------------------------
# 1. Derive personal/local literal terms from the environment.
# ---------------------------------------------------------------------------
declare -A TERMS=()           # set -> dedupe; key = lowercased term
# Generic words + public git hosts that would only create false positives.
STOP=" home users user src lib bin usr var opt tmp etc the and com net org dev www \
 server client main master test tests data file files name build release debug dist \
 target node app api web src docs doc github gitlab bitbucket github.com gitlab.com \
 bitbucket.org users.noreply.github.com noreply localhost local "
# Exclude the repo/project name itself — it is expected everywhere and is not private.
repo_name="$(basename "$(git rev-parse --show-toplevel 2>/dev/null)" 2>/dev/null | tr '[:upper:]' '[:lower:]')"
[ -n "$repo_name" ] && STOP="$STOP $repo_name "

add_term() {
  local t
  t="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  [ "${#t}" -ge 3 ] || return 0          # skip very short tokens (false positives)
  case "$STOP" in *" $t "*) return 0 ;; esac
  TERMS["$t"]=1
}

# git identity
add_term "$(git config user.name 2>/dev/null)"
for tok in $(git config user.name 2>/dev/null); do add_term "$tok"; done
email="$(git config user.email 2>/dev/null)"
if [ -n "$email" ]; then
  add_term "$email"
  add_term "${email#*@}"                  # domain
  add_term "${email%@*}"                  # local part
fi

# environment / paths
add_term "${USER:-}"
[ -n "${HOME:-}" ] && add_term "$(basename "$HOME")"
IFS='/' read -ra parts <<< "$PWD"
for p in "${parts[@]}"; do add_term "$p"; done

# git remotes (hosts) + hostname
while read -r _name url _rest; do
  [ -n "${url:-}" ] || continue
  host="${url#*@}"; host="${host%%:*}"; host="${host%%/*}"   # forgejo:org/x or git@h:..
  add_term "$host"
done < <(git remote -v 2>/dev/null)
add_term "$(hostname 2>/dev/null)"

# caller-supplied extra terms
for arg in "$@"; do add_term "$arg"; done

# Build an alternation regex of escaped literal terms, word-bounded so short
# tokens (e.g. "proj") don't match inside larger words ("pin-project-lite").
PERSONAL_ALT=""
for t in "${!TERMS[@]}"; do
  esc="$(printf '%s' "$t" | sed 's/[.[\*^$()+?{|]/\\&/g')"
  PERSONAL_ALT="${PERSONAL_ALT:+$PERSONAL_ALT|}$esc"
done
PERSONAL_RE=""
[ -n "$PERSONAL_ALT" ] && PERSONAL_RE="\\b(${PERSONAL_ALT})\\b"

# Never-allowed terms: no word bounds and no stop list, so a domain also matches its subdomains.
TERMS_FILE="${PRIVACY_TERMS_FILE:-$HOME/.config/privacy-audit/terms}"
NEVER_RE=""
NEVER_TERMS=""                          # the same terms as plain text, one per line
if [ -r "$TERMS_FILE" ]; then
  while IFS= read -r t || [ -n "$t" ]; do
    t="$(printf '%s' "$t" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
    case "$t" in ''|'#'*) continue ;; esac
    esc="$(printf '%s' "$t" | sed 's/[][\.*^$()+?{}|]/\\&/g')"
    NEVER_RE="${NEVER_RE:+$NEVER_RE|}$esc"
    NEVER_TERMS="$NEVER_TERMS$t"$'\n'
  done < "$TERMS_FILE"
fi

# Scan the whole repo even when started in a subfolder: git grep only looks below the
# current folder. A bare repo has no top level and needs no cd.
root="$(git rev-parse --show-toplevel 2>/dev/null)"
if [ -n "$root" ]; then
  cd "$root" || exit 2
fi

# ---------------------------------------------------------------------------
# 2. Fixed pattern library (same for every user).
# ---------------------------------------------------------------------------
PATH_RE='/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+'
IP_RE='\b10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\b|\b192\.168\.[0-9]{1,3}\.[0-9]{1,3}\b|\b172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3}\b|\b169\.254\.[0-9]{1,3}\.[0-9]{1,3}\b'
SECRET_RE='-----BEGIN [A-Z ]*PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|(password|passwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|client[_-]?secret)["'"'"' ]*[:=]|[Bb]earer[ ]+[A-Za-z0-9._-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}'
EMAIL_RE='[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'

FOUND=0

# scan_tree CATEGORY REGEX [-a]: working tree (tracked + untracked, skip ignored).
# With -a, binary files are searched too and a hit names only the file.
scan_tree() {
  local cat="$1" re="$2" out
  local -a skip=(-I)
  [ "${3:-}" = -a ] && skip=()
  [ -n "$re" ] || return 0
  out="$(git grep "${skip[@]}" -n -E -i --untracked -e "$re" -- . ':(exclude,glob)**/privacy-audit-report.md' 2>/dev/null | head -100)"
  if [ -n "$out" ]; then
    FOUND=1
    printf '\n## %s, working tree\n%s\n' "$cat" "$out"
    [ "$(printf '%s\n' "$out" | wc -l)" -ge 100 ] && printf '  ... (truncated at 100)\n'
  fi
}

# scan_history CATEGORY REGEX [-a]: every blob across all refs; -a as above
scan_history() {
  local cat="$1" re="$2" out
  local -a skip=(-I)
  [ "${3:-}" = -a ] && skip=()
  [ -n "$re" ] || return 0
  # xargs: a long history would not fit on one command line, and would look clean.
  out="$(git rev-list --all 2>/dev/null \
    | xargs -r git grep "${skip[@]}" -n -E -i -e "$re" 2>/dev/null | head -60)"
  if [ -n "$out" ]; then
    FOUND=1
    printf '\n## %s, git HISTORY\n%s\n' "$cat" "$out"
    [ "$(printf '%s\n' "$out" | wc -l)" -ge 60 ] && printf '  ... (truncated at 60)\n'
  fi
}

# match_records TERMS: read NUL-ended records, print the lines that contain a term.
# The first line of a record says where it came from and is not matched. Git text cannot
# contain a NUL, so no message can pass itself off as the start of a record.
match_records() {
  local rec where text line term
  local -a terms
  mapfile -t terms <<< "${1,,}"
  while IFS= read -r -d '' rec; do
    rec="${rec#$'\n'}"
    where="${rec%%$'\n'*}"
    text="${rec#*$'\n'}"
    for term in "${terms[@]}"; do
      [ -n "$term" ] && [[ "${text,,}" == *"$term"* ]] || continue
      while IFS= read -r line; do
        [[ "${line,,}" == *"$term"* ]] && printf '%s: %s\n' "$where" "$line"
      done <<< "$text"
    done
  done
}

# scan_messages CATEGORY TERMS: commit messages and identities, and tag messages.
# TERMS is plain text, one per line.
scan_messages() {
  local cat="$1" out
  [ -n "$2" ] || return 0
  out="$({
    git log --all --format='commit %h%n%an <%ae>%n%cn <%ce>%n%B%x00'
    git for-each-ref refs/tags --format='tag %(refname:short)%0a%(taggername) %(taggeremail)%0a%(contents)%00'
  } 2>/dev/null | match_records "$2" | sort -u | head -60)"
  if [ -n "$out" ]; then
    FOUND=1
    printf '\n## %s, commit and tag messages\n%s\n' "$cat" "$out"
  fi
}

# remote_branches: names of remote branches, without the remote's own name, which may have slashes.
# Skips symbolic refs such as origin/HEAD: they are not branches.
remote_branches() {
  local ref symref remote best
  while IFS=' ' read -r ref symref; do
    [ -z "$symref" ] || continue
    ref="${ref#refs/remotes/}"
    best="${ref%%/*}"                     # refs left by a remote that is gone
    while IFS= read -r remote; do
      case "$ref" in "$remote"/*) [ "${#remote}" -le "${#best}" ] || best="$remote" ;; esac
    done < <(git remote)
    printf '%s\n' "${ref#"$best"/}"
  done < <(git for-each-ref --format='%(refname) %(symref)' refs/remotes)
}

# scan_names CATEGORY REGEX: branch, tag and file names, now and in history.
# -z: without it git escapes quotes and backslashes in names, which would hide a term.
scan_names() {
  local cat="$1" re="$2" out
  [ -n "$re" ] || return 0
  out="$({
    git for-each-ref --format='%(refname:lstrip=2)' refs/heads refs/tags
    remote_branches
    git ls-files -z --cached --others --exclude-standard | tr '\0' '\n'
    git log --all -m --no-renames --name-only -z --format= | tr '\0' '\n'
  } 2>/dev/null | grep -a -E -i -e "$re" | sort -u | head -60)"
  if [ -n "$out" ]; then
    FOUND=1
    printf '\n## %s, branch, tag and file names\n%s\n' "$cat" "$out"
  fi
}

echo "# privacy-audit report"
echo
echo "Derived personal/local terms searched: ${PERSONAL_ALT:-<none>}"
if [ -n "$NEVER_RE" ]; then
  # Only the number: a report may end up in a file that others can read.
  echo "Never-allowed terms searched: $(grep -c . <<<"$NEVER_TERMS")"
else
  echo "WARNING: no never-allowed terms: $TERMS_FILE is missing or empty"
fi

# 3. Commit-identity check (history-only signal).
ids="$(git log --all --format='%an <%ae>%n%cn <%ce>' 2>/dev/null | sort -u)"
echo
echo "## Commit identities in history"
printf '%s\n' "$ids"

# 4. Run all scans (working tree + history).
scan_tree "NEVER-ALLOWED terms" "$NEVER_RE" -a
scan_history "NEVER-ALLOWED terms" "$NEVER_RE" -a
scan_messages "NEVER-ALLOWED terms" "$NEVER_TERMS"
scan_names "NEVER-ALLOWED terms" "$NEVER_RE"
for pair in "Personal/local terms|$PERSONAL_RE" \
            "Filesystem paths|$PATH_RE" \
            "Private IP addresses|$IP_RE" \
            "Secrets / keys / tokens|$SECRET_RE" \
            "Email addresses|$EMAIL_RE"; do
  cat="${pair%%|*}"; re="${pair#*|}"
  scan_tree "$cat" "$re"
  scan_history "$cat" "$re"
done

# 5. .env files (tracked now or anywhere in history).
env_tree="$(git ls-files 2>/dev/null | grep -E '(^|/)\.env($|\.)' | grep -v '\.env\.example$')"
env_hist="$(git log --all --diff-filter=A --name-only --format= 2>/dev/null | sort -u | grep -E '(^|/)\.env($|\.)' | grep -v '\.env\.example$')"
if [ -n "$env_tree$env_hist" ]; then
  FOUND=1
  echo
  echo "## .env files"
  [ -n "$env_tree" ] && printf 'tracked now:\n%s\n' "$env_tree"
  [ -n "$env_hist" ] && printf 'present in history:\n%s\n' "$env_hist"
fi

echo
if [ "$FOUND" -eq 0 ]; then
  echo "RESULT: clean — no personal/private/local data found in tree or history."
  exit 0
else
  echo "RESULT: findings above. See the skill's remediation section."
  exit 1
fi

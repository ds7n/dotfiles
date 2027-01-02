---
name: privacy-audit
description: Use when preparing a repo to go public or be shared, auditing a repository for leaked personal/private/local data (real names, usernames, home/project paths, internal hostnames, private IP ranges, emails, secrets/tokens/keys/.env), or verifying that git history (not just current files) is free of such data before pushing or open-sourcing.
---

# privacy-audit

## Overview

Find personal, private, and local-infrastructure data in a git repo's
**working tree AND full git history**, then remediate it. Cleaning current
files is not enough — anything ever committed lives in history and is visible
on the remote (GitHub/forgejo) until history is rewritten.

Core principle: **the repo is the working tree plus every blob and commit in
history.** Audit all of it.

## When to use

- Before making a private repo public or open-sourcing it
- Before pushing a repo you've been developing locally to a shared remote
- After noticing a leaked path, email, IP, or secret and wanting the full picture
- Periodic hygiene check on a shared repo

Not for: detecting vulnerabilities in code (that's a security review), or
license issues (use a license audit).

## Quick start

Run the read-only detector from inside the target repo:

```bash
~/.claude/skills/privacy-audit/scan.sh [extra_term ...]
```

It modifies nothing. Exit code 1 = findings, 0 = clean, 2 = part of it
could not be searched, so never call that clean. Extra args add
case-insensitive personal terms (e.g. a prior employer, a real name not in
git config). The report quotes what it finds, so to triage it from a file, save it in a
folder only you can read: `mktemp -d` prints one, then `scan.sh > DIR/privacy.txt`.

## What it checks

**Auto-derived personal/local terms** (so it works for any user): git
`user.name` tokens + `user.email` + domain, `$USER`, `$HOME` basename, `$PWD`
ancestor components, git remote hosts, `hostname`. The repo/project name and
common words (server, main, test, github.com, …) are excluded to cut noise.

**Never-allowed terms**, from `~/.config/privacy-audit/terms` (one per line, `#` for
comments). Any hit is a real leak, never benign. They match in any case and inside longer
words, so a domain also catches its subdomains. `find_terms.py` reads every object git can
reach (file contents, link targets, file names, commits, tags), the working tree, and branch
and tag names. It does not look inside archives or other encoded files,
ignored files, or repos inside this one. To see which commits
hold a blob it lists: `git log --all --find-object=ID`; for a file name: `git log --all -- NAME`.

The terms file is private to the machine: never copy it, or a term from it, into a repo, a
commit message or a PR. If the scan warns that the file is missing, say so in the report.

**Fixed pattern library** (same for everyone):

| Category | Examples |
|---|---|
| Filesystem paths | `/home/<user>/…`, `/Users/<user>/…` |
| Private IPs | `10.x`, `172.16–31.x`, `192.168.x`, `169.254.x` |
| Secrets / keys / tokens | `-----BEGIN … PRIVATE KEY-----`, `AKIA…`, `gh[pousr]_…`, `xox…`, `password=`/`api_key:`/`bearer …` |
| `.env` files | tracked now **or** ever added in history |
| Emails | any address |
| Commit identities | every author/committer `name <email>` in history |

Each category is scanned in the **working tree** (tracked + untracked,
ignoring `.gitignore`d files) and across **all history blobs**
(`git rev-list --all`).

## Text on GitHub

The scan cannot see PR and issue text, which is as public as the code. For a repo on
GitHub, make a folder only you can read with `mktemp -d` and put the path it prints in
place of `DIR`. Then download each of these with its own `gh` command:

```bash
gh api -X GET repos/OWNER/REPO/issues -f state=all -f per_page=100 --paginate --jq '.[].title, .[].body' > "DIR/text-1"
gh api -X GET repos/OWNER/REPO/issues/comments -f per_page=100 --paginate --jq '.[].body' > "DIR/text-2"
gh api -X GET repos/OWNER/REPO/pulls/comments -f per_page=100 --paginate --jq '.[].body' > "DIR/text-3"
```

Then search them locally (never send a term to GitHub's search):

```bash
~/.claude/skills/privacy-audit/find_terms.py "DIR"/text-*
```

Delete that folder afterwards.

Editing a PR keeps the old text in its edit history until it is deleted there. After a
history rewrite, GitHub still serves the old commits through `refs/pull/*` until GitHub
Support removes them.

## Interpreting results

Triage, don't panic-delete. Expected benign hits:

- **Emails / private IPs inside test fixtures** (pcap, eml, sample CSVs) are
  usually legitimate test data, not leaks.
- **Derived generic ancestors** (e.g. `proj`) can match unrelated fixture
  text — word-bounded but still benign.
- **Your own kept handle** (the git-config username) will appear in repo URLs
  you intentionally kept.

Real leaks to act on: `/home/<you>/…` build paths, internal hostnames, real
names/emails you don't want public, any secret/key/token, and a tracked or
in-history `.env`.

## Remediation

### 1. Non-destructive (current files)

- Delete files that shouldn't be there; add them to `.gitignore` so
  regenerated copies aren't re-added (e.g. LevelDB `LOG` files, `.env`).
- Edit leaking strings in tracked files (repo URLs, paths) and commit.
- If your committing identity leaks, fix it so future commits are clean:
  `git config user.email "<neutral>@users.noreply.github.com"`

### 2. Destructive — rewrite history (only if history has leaks)

Cleaning HEAD does **not** remove data from past commits/blobs on the remote.
Use `git filter-repo` (https://github.com/newren/git-filter-repo). This
rewrites every commit SHA and requires a force-push — get explicit user
confirmation first.

```bash
# a. Backup the whole repo (all refs) before touching anything.
git bundle create /tmp/repo-backup-$(git rev-parse --short HEAD).bundle --all

# b. Prepare rule files.
#    replace-text: one rule per line, `search==>replacement`
printf 'oldhandle==>newhandle\n' > /tmp/replace.txt
#    mailmap: rewrite leaking author/committer identities across all commits
printf 'Name <new@noreply> <old@leaky.domain>\n' > /tmp/mailmap.txt

# c. Rewrite: drop leaking files by path, replace text, fix identities.
git filter-repo \
  --path-glob 'path/to/**/LEAKING_FILE' --invert-paths \
  --replace-text /tmp/replace.txt \
  --mailmap /tmp/mailmap.txt --force
# (If filter-repo reports "already ran", confirm continuation: pipe `echo Y |`.)

# d. filter-repo removes the remote as a safety measure — re-add it.
git remote add origin <remote-url>
```

Then verify before pushing:

```bash
git grep -inE 'leakterm' $(git rev-list --all)      # expect no output
git log --all --format='%ae|%ce' | sort -u          # expect only clean emails
~/.claude/skills/privacy-audit/scan.sh               # expect clean / only intentional hits
```

### 3. Force-push (user runs this)

Never force-push automatically. Present the exact command for the user to run:

```bash
git push --force origin <branch>
```

After the force-push, the remote's old (leaking) commits become unreachable
and are eventually garbage-collected by the host.

## Common mistakes

- **Only cleaning current files.** The data stays in history and on the
  remote. Always scan and (if needed) rewrite history.
- **Forgetting the commit-author identity.** A leaking email in `git config`
  is stamped on every commit, not in any file. Fix the config and rewrite.
- **Re-committing regenerated files.** Tools (LevelDB, build systems) recreate
  path-bearing files on next run. Gitignore them after removal.
- **Auto-force-pushing.** It rewrites shared history; require explicit user
  action.

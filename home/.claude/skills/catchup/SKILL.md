---
name: catchup
description: Grounded "where are we at / what's next" for the current project, read from real state (resume notes, project memory, git, worktrees, open PRs, CI, last TestFlight build) and cross-checked for drift. Read-only. Use when the user invokes /catchup, or at session start or after a compaction asks "where are we at", "what's next", "what's left", or "where were we". Not for "what's left" about the task currently in progress.
---

# catchup

The read side of `/sync`. Rebuild the project picture from files and live state, not from memory of the conversation, then hand the owner a short report and a numbered next list.

**Read-only.** Never edit files, commit, push, or prune. Drift goes in the report; fixing it is `/sync`'s job or the owner's call. The only network actions are `git fetch` and read-only `gh` queries.

**Plain-ask scope.** Run on "what's left?" only when no task is in progress (session start, after a compaction, after finishing something). Mid-task, that question is about the current plan: answer it directly instead.

## Command rules (hooks)

- `gh` and `git fetch` run as standalone commands: no `cd X &&`, no `git -C`, no pipes, no `;`, `&`, backticks, `$(`, or newlines anywhere, including inside `--jq`. `cd` in its own call; always pass `-R <owner/repo>` to gh; use `--json` and read the output yourself.
- A hook or permission block is a skip reason for the report ("could not fetch: hook blocked, using local refs"), never a question to the owner.

## 1. Locate the project

- Not in a git repo: if cwd contains several repos (for example a folder that holds several projects), say so and ask which one; that is a real choice. Otherwise report from memory only and say git was unavailable.
- **Project root** = the main checkout: first entry of `git worktree list`. Read TODO.md and notes there (they are gitignored and do not exist in linked worktrees). Note if cwd is a linked worktree and which branch it holds.
- **GitHub repo:** any remote whose URL contains `github.com` (often named `github` when `origin` points at a self-hosted host). Use its `owner/repo` with `gh -R`. No GitHub remote: skip PR, CI, and TestFlight checks and say "no GitHub remote".
- **Default branch:** `gh repo view -R <slug> --json defaultBranchRef`; without GitHub, `main` if it exists, else `master`.
- `git fetch <github remote>` (and `git fetch origin` if different), best effort.

## 2. Read the written state

Find the resume state in `/sync`'s order, using whichever exist:

1. A `## Resume here` heading (prefix match; it may carry a date and topic) in the project root's `TODO.md`.
2. The same heading in `ROADMAP.md`, `NOTES.md`, an open plan under `plans/`, or a status file under `docs/`.
3. Project memory: the session's own project memory dir (`~/.claude/projects/<cwd slug>/memory/`, where the slug is the absolute path with every character other than a letter or digit turned into `-`), then the project root's slug if different, then the home folder's memory dir (`~/.claude/projects/<home slug>/memory/`) entries whose name or description mentions the project. Read `MEMORY.md` first, then the files it points to that look like status (pending, in progress, resume, TestFlight).

Also read: the rest of `TODO.md` (open items), the newest `docs/decisions/*-impl.md` (in-flight implementation logs), and `plans/` files modified in the last two weeks.

4. Items waiting on the user: `~/.claude/inbox/*.md` for this project. For dotfiles also `~/.local/state/apply-merged/status.json`: report `ok: false` with its reason.

Everything written is a **claim**, including memory. Step 3 checks claims against live state.

## 3. Read the live state

- `git status` in the project root, and `git worktree list`: for each linked worktree, its branch and whether it is dirty (`git status --short` run from that worktree in its own call).
- `git log --oneline -15 <remote>/<default>` for what landed recently.
- Open PRs: `gh pr list -R <slug> --state open --json number,title,headRefName,isDraft,mergeable,updatedAt`. For each, CI state: `gh pr checks <n> -R <slug>`.
- Last CI on the default branch: `gh run list -R <slug> --branch <default> --workflow ci.yml -L 1 --json conclusion,headSha,createdAt,url`.
- TestFlight (only if `.github/workflows/release-testflight.yml` exists): `gh run list -R <slug> --workflow release-testflight.yml -L 5 --json number,conclusion,headBranch,headSha,createdAt`. Report the latest successful run's `number` (the build number), its branch and date, and the PRs merged to the default branch since that run's commit. A build from a feature branch is not what main contains; say so.

## 4. Cross-check (drift)

Report, never edit:

- Resume block describes work that live state shows finished (its PR merged, its branch gone): "resume note is stale (from <date or file mtime>)".
- Open TODO item that names exactly one PR or commit, where that PR is MERGED (not just closed) or the commit is on the default branch, and the item has no partial-progress wording: "TODO item looks done: <item> (#N merged <date>)". Anything less clear is not reported as drift.
- TODO or memory status lines that contradict git (for example "main @ abc123" when main is past it, or "PR not opened" when it merged).
- Open PRs or dirty worktrees that no note mentions.
- Branches: only the current branch, worktree branches, and branches with commits in the last 14 days. Squash merges defeat ancestry checks, so do not call a branch unmerged by ancestry alone.

## 5. Report

One screen. Sections, skipping empty ones:

- **Landed recently:** a few lines from the default branch log since the resume note (or the last ~10 commits).
- **In flight:** open PRs with CI state, dirty worktrees, the current branch.
- **TestFlight:** build N from <branch> on <date>; merges since.
- **Blocked / waiting:** red CI, conflicts, owner-only tasks (device checks, App Store Connect steps).
- **Drift:** the step 4 findings.
- **Couldn't check:** skipped checks and why.

End with `Next:` and a numbered list of 3 to 5 items, ranked: red CI and broken main first, then PRs ready to merge, release blockers, the resume note's next action, then TODO order. Stop there. The list is the question; do not add "want me to start?".

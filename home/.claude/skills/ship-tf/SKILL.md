---
name: ship-tf
description: Ship an iOS app branch to TestFlight unattended (commit, push, PR, CI green, TestFlight build from the branch, stop for the owner's device test), then merge the tested PR with `/ship-tf merge`. User-invoked only.
disable-model-invocation: true
argument-hint: "[X.Y.Z] [--supporter-preview] | merge [PR#] [--release]"
---

# ship-tf

Runs the iOS ship loop for a repo with `.github/workflows/release-testflight.yml` (workflow_dispatch) on GitHub.

**Invoking this skill is the owner's authorization** for this run's push, PR, CI rerun, TestFlight dispatch, and merge. It overrides the global "drafted, not done" rule for those actions only. Do not ask for confirmation of them. If a permission rule or hook still blocks one, stop and report the exact rule or hook message; never work around it (no alternate command that does the same thing).

The only intended stop is the device test after a branch build. Other stops are real decisions: a merge conflict you cannot resolve confidently, an Apple rejection, a third failed CI fix, or a blocked action.

## Command rules (hooks)

- `gh`, `git push`, `git fetch`, `git pull` run as **standalone** commands: no `cd X &&`, no `git -C`, no pipes, no `;`, `&`, backticks, `$(`, or newlines anywhere in the command, including inside quoted titles and `--jq`. `cd` to the repo in its own call first; always pass `-R <owner/repo>` to gh.
- PR bodies go through `--body-file <scratchpad file>`. Titles are conventional commits without `& ; | $` or backticks (the title becomes the squash commit subject on main).
- Use `--json` fields and read the output yourself instead of `--jq` filters with pipes.
- Never use `git push --force*`, `git push --delete`, `git branch -D`, `git reset --hard`, or `gh run rerun` on a TestFlight run.

## Preflight (both modes)

1. **Repo root:** `git rev-parse --show-toplevel`. Note whether this is a linked worktree (`git rev-parse --git-common-dir` differs from `.git`) and the main checkout's path (from `git worktree list`, first entry).
2. **GitHub remote:** from `git remote -v`, the remote whose URL contains `github.com` (it may be named `github` or `origin`). Call it `R`; its `owner/repo` is `SLUG`. No GitHub remote: stop.
3. `git fetch R`. Default branch: `gh repo view -R SLUG --json defaultBranchRef`. Call it `MAIN`; compare against `R/MAIN`, never local main.
4. TestFlight enabled: `gh variable list -R SLUG` shows `TESTFLIGHT_ENABLED` = `true`; otherwise stop and say so.

## Mode: `/ship-tf [X.Y.Z] [--supporter-preview]`

1. **Branch.** On `MAIN` with this session's changes: create `feat/` or `fix/<short-slug>` from them. Detached HEAD: stop. Otherwise use the current branch.
2. **Commit this session's work only.** Stage by explicit path the files this session changed for this work. Never stage untracked files you did not create for this work, and never `git add -A` or `.`. Leave unrelated changes (for example `.idea`, `.vscode`, local docker files, `plans/` notes) uncommitted and list them in the report. Conventional message.
3. **Version** (only if `X.Y.Z` given): set `MARKETING_VERSION` in `project.yml` and commit `chore: version X.Y.Z` on this branch. If `X.Y.Z` is not greater than `MARKETING_VERSION` on `R/MAIN`, add a non-blocking warning line to the report (App Store Connect rejects versions not above the last approved one; TestFlight-only versions are likely fine). Never bump without being told.
4. **Merge main in before pushing.** If `R/MAIN` has commits the branch lacks: `git merge R/MAIN`. Conflicts: resolve when the resolution is mechanical and you are confident; otherwise `git merge --abort`, stop, and report the files. Never rebase.
5. **Push:** `git push -u R <branch>`.
6. **PR:** reuse the open PR for this branch (`gh pr list -R SLUG --head <branch> --json number,url,headRefOid`), else `gh pr create -R SLUG --base MAIN --head <branch> --title "<conventional title>" --body-file <file>`.
7. **CI.** Find the run for the pushed SHA: `gh run list -R SLUG --workflow ci.yml --commit <sha> --json databaseId,status,conclusion,event,createdAt`. If none yet, do other prep (step 8's test list) and check again, up to 3 checks. Still none: if every changed file matches the workflow's `paths-ignore`, CI is not expected; continue and say so. Otherwise stop and report.
   - Watch with one background `gh run watch <id> -R SLUG -i 30` (no `--exit-status`), then read `gh run view <id> -R SLUG --json conclusion,headSha`.
   - `cancelled`: a newer push superseded it; find the run for the current head SHA.
   - `failure`: read `gh run view <id> -R SLUG --log-failed`. Looks like infrastructure (runner lost, network, Apple or GitHub service, timeout with no test failure): `gh run rerun <id> -R SLUG --failed` once. Real failure: fix, commit, push, wait again. Never skip, disable, or mark a check as allowed to fail. Stop after 3 failed fix attempts.
8. **What to test:** from commits on this branch since the `headSha` of its last successful TestFlight run (or the whole PR if none). Plain language, device-checkable.
9. **TestFlight from the branch.** Record the time, then `gh workflow run release-testflight.yml -R SLUG --ref <branch>`; add `-f supporter_preview=true` only with `--supporter-preview` and only if the workflow defines that input. Find the run: `gh run list -R SLUG --workflow release-testflight.yml --branch <branch> --event workflow_dispatch --json databaseId,number,headSha,createdAt,status` and pick the one created after the recorded time whose `headSha` is the pushed SHA. Watch as in step 7.
   - `success` with the job skipped: TestFlight is disabled; report "not uploaded".
   - Failure mentioning version or build rules (ITMS-90062, "higher version", "bundle version", "already been used"): stop and report; that is the owner's decision. Never bump on your own.
   - Other failure: fix like CI if it is a code or config bug; re-dispatch, never rerun (a rerun reuses the build number).
10. **Report and stop:** version (`MARKETING_VERSION` on the branch), build number (the run's `number`), run URL, PR URL, the test list, uncommitted unrelated files, any warnings. End with: "Test on device, then `/ship-tf` again for another round or `/ship-tf merge`."

## Mode: `/ship-tf merge [PR#] [--release]`

1. **Pick the PR:** the given number, else the open PR whose head is the current branch. Read `gh pr view <n> -R SLUG --json number,headRefName,headRefOid,baseRefName,state,url`.
2. **Tested gate.** Latest successful TestFlight run on the head branch: `gh run list -R SLUG --workflow release-testflight.yml --branch <head> --status success --json number,headSha,createdAt -L 5`. Let `T` be its `headSha`.
   - No such run: stop: "no tested build on this branch; run `/ship-tf` first."
   - Head is `T`: proceed.
   - Head differs: list commits in `T..head`. If every one is a merge of `MAIN` into the branch, proceed and note the gap. Otherwise stop: "untested commits since build N: ...; run `/ship-tf` for a new build."
3. **Main moved since the test:** if `R/MAIN` has commits the head lacks, merge `R/MAIN` in, push, and wait for green CI on the new head (Mode 1 step 7). Do not require a new TestFlight build; report "tested build N predates these main commits: ..." so the owner knows the combination was CI-tested, not device-tested.
4. **CI green on the exact head SHA**, else stop.
5. **Worktrees.** If the head branch is checked out in a linked worktree: if that worktree is clean, `git worktree remove <path>`; if dirty, skip local cleanup and report it. Run the merge from the main checkout (`cd` there in its own call).
6. **Merge:** `gh pr merge <n> -R SLUG --squash --delete-branch --match-head-commit <head sha>`. `--match-head-commit` makes GitHub refuse if the head moved. If gh reports the merge succeeded but local cleanup failed, say exactly what is left; do not delete branches by other means.
7. **Sync main:** `git fetch R --prune`; if the main checkout is on `MAIN`, `git merge --ff-only R/MAIN`.
8. **`--release` only:** this PR is an App Store candidate. Wait for the `ci.yml` run on the merge commit on `MAIN` to succeed, then `gh workflow run release-testflight.yml -R SLUG --ref MAIN` with supporter preview never set (refuse `--supporter-preview` with `--release`). Watch as above. Report the build number as the App Store candidate: same source as the tested build plus any main gap from step 3.
9. **Report:** merged commit on main, PR URL, any gap from steps 2 or 3, leftover branches or worktrees, and for `--release` the candidate build number and version.

## Prerequisites (owner, one time)

Without these, pushes or dispatches prompt and the run stops waiting: allow `git push` (the global `ask` rule prompts on every push in every mode; force, delete, and mirror pushes stay denied) and allow `gh pr merge`, `gh workflow run`, `gh run rerun`, `gh variable list`. Add them to `permissions.allow` in `~/.claude/settings.json`.

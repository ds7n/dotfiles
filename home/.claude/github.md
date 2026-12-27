# GitHub repo setup and PR workflow

Read when creating or configuring a GitHub repo, or before pushing or opening a PR. GitHub has no account-wide defaults, so every new repo needs steps 1 and 2. The agent never runs them: `gh repo create/edit` is denied and the bot has no admin. Queue them for the user, who runs them outside cred-steward (inside it, `gh` is the bot).

## 1. Repo settings (every repo)

- Squash merge only (merge commits and rebase merges off).
- Squash commit = PR title + PR description.
- Allow auto-merge.
- Automatically delete head branches (local cleanup depends on it, see 3).

```sh
gh api -X PATCH repos/OWNER/REPO \
  -F allow_squash_merge=true -F allow_merge_commit=false -F allow_rebase_merge=false \
  -f squash_merge_commit_title=PR_TITLE -f squash_merge_commit_message=PR_BODY \
  -F allow_auto_merge=true -F delete_branch_on_merge=true
```

New repo in one step: `gh repo create OWNER/REPO --private --clone`, then the command above.

## 2. Ruleset `protect-main` (default branch)

Squash only, PR required with 0 approvals, required checks pinned to GitHub Actions, signed commits, linear history, no force push or deletion, admin bypass always. Enforced on public repos (Free) and on paid plans; on a private Free repo it is NOT enforced, so treat that repo as unprotected (agent queues pushes there).

```sh
gh api -X POST repos/OWNER/REPO/rulesets --input - <<'JSON'
{
  "name": "protect-main",
  "target": "branch",
  "enforcement": "active",
  "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
  "bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}],
  "rules": [
    {"type": "deletion"},
    {"type": "non_fast_forward"},
    {"type": "required_linear_history"},
    {"type": "required_signatures"},
    {"type": "pull_request", "parameters": {
      "required_approving_review_count": 0,
      "dismiss_stale_reviews_on_push": false,
      "require_code_owner_review": false,
      "require_last_push_approval": false,
      "required_review_thread_resolution": false,
      "allowed_merge_methods": ["squash"]}},
    {"type": "required_status_checks", "parameters": {
      "strict_required_status_checks_policy": false,
      "required_status_checks": [{"context": "CHECK_NAME", "integration_id": 15368}]}}
  ]
}
JSON
```

- `actor_id` 5 is the repository admin role; `integration_id` 15368 is GitHub Actions. Unverified from memory: after creating, check with `gh api repos/OWNER/REPO/rulesets/ID` and in Settings > Rules.
- `CHECK_NAME` = the CI job name as shown on a PR. A workflow with `paths-ignore` never reports on skipped PRs and blocks them: skip at job level instead.
- Signed commits: unsigned branch commits can block a squash merge even though GitHub signs the squash commit; agents sign as the bot.

## 3. Branch lifecycle (all repos, global git config)

- Agent: work in a worktree on `feat/` `fix/` `refactor/`, commit, then hand off the branch: queue `git push -u origin HEAD:<branch>` and `gh pr create --fill`. Never merge into the default branch locally. `-u` matters: cleanup keys on the upstream.
- After merge GitHub deletes the head branch; `git sync` in the main checkout pulls and runs `git gone`, which removes `[gone]` branches and their clean worktrees (dirty ones are kept). Aliases, `fetch.prune` and `push.autoSetupRemote` live in `~/.gitconfig`.

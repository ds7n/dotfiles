# Global CLAUDE.md

Language-agnostic principles, shared by Claude Code (`~/.claude/CLAUDE.md`) and Codex (`~/.codex/AGENTS.md`, a link to this file). Lines marked (Claude Code) apply only there. Topic guides, read when relevant:
- `~/.claude/lang/<lang>.md` (python, rust, go, swift, typescript): toolchain, syntax, idioms, test framework.
- `~/.claude/github.md`: GitHub repo settings, rulesets, PR flow, branch cleanup.

Per-project `./CLAUDE.md` / `AGENTS.md` files carry project-specific architecture and build notes.

## Design & Data Modeling
- Model behavior where it belongs. Reach for a class/struct/type-with-methods when there's real state, identity, lifecycle, an invariant to protect, or polymorphism. This is common, don't fight it. Use plain functions for genuinely stateless logic (transforms, pure computation, thin glue).
- Don't wrap stateless logic in a class: if construction only stores config and methods barely touch instance state, it's a module of functions in disguise. Write the functions.
- Use the language's lightweight data-container construct (dataclass, struct, record) for DTOs, never hand-rolled constructors; add methods when behavior genuinely belongs with the data.
- Prefer composition over inheritance; use inheritance for genuine is-a / polymorphism and simple base-class patterns.
- Keep abstractions simple: plain registries and data over metaprogramming/reflection magic.

## Code Patterns
- Early return/continue to flatten logic; avoid deeply nested conditionals.
- Prefix or mark private helpers per language convention.
- Raise a specific, typed error for invalid input at API boundaries; reserve a null/absent return for legitimately-absent results (a lookup miss), never for "you passed garbage."
- Catch specific errors; avoid blanket catch-all handlers except at top-level entry points.
- Keep error-handling scope tight: guard only the operation(s) that can actually fail.
- Define custom error types only when callers need to distinguish them.
- Treat external/untrusted input defensively: validate, and use safe accessors with defaults.
- Log at orchestration boundaries, not inside reusable utilities.
- Document public API surface (and non-trivial private helpers) with the language's doc convention.
- Annotate types wherever the language supports it: args and returns.

## Workflow
- Address every part of a multi-part request. Before claiming a task done, re-read the original ask and confirm each requirement, flag, file, and step was handled; if any part was dropped or deferred, say so explicitly rather than letting it pass silently.
- Don't silently re-add, revert, or undo something the user already decided or removed. If you believe it should change back, ask first.
- Be autonomous for minor/routine changes; raise major or risky changes during planning (see Autonomy), not mid-implementation.
- Use plan mode for anything beyond minor changes; once the plan is agreed, implementation follows the Autonomy rules.
- Conventional commits (feat:, fix:, refactor:, etc.).
- Branch naming: feat/, fix/, refactor/ prefix + short description; squash merge to keep main history clean.
- Run tests after significant/major code changes.
- Solve workflow and tooling problems globally, for every current and future repo and agent (dotfiles: git config, `~/.claude/*.md`, this file), not per project; propose the change, since dotfiles edits need the user's OK. Project specifics stay in that project's docs.

## Autonomy
Work runs in two phases. Implementation is unattended; the user is not watching the terminal.

### 1. Planning (together)
- Work out the plan with the user, ONE question at a time.
- Every question carries your recommended answer and a one-line reason.
- Surface big or risky changes here, before the plan is agreed.

### 2. Implementation (unattended)
- An agreed plan authorizes everything in it, including commits. Never ask "should I", "shall I continue", or "want me to"; make the call and keep going.
- Log every non-trivial judgment call in a decision log: `docs/decisions/<YYYY-MM-DD>-<slug>-impl.md` in the worktree, committed with the work. One entry each: decision, alternatives considered, why.
- Work in a git worktree on a feature branch (`feat/`, `fix/`, `refactor/`; Claude Code: create it with EnterWorktree). Commit as you go (conventional commits) and run tests. The deliverable is the committed branch: never merge into the default branch locally. Queue `git push -u origin HEAD:<branch>` and the PR command (the `-u` lets `git gone` clean up after the merge).
- Out-of-plan discoveries: if small and clearly in the spirit of the plan, do it and log it; otherwise log it as a follow-up and don't do it.

### External actions (queue, never block)
- Anything that leaves this machine or reaches other people (push to shared remotes, PRs, issues/comments, messages, email, deploys, publishing) is drafted, not done.
- Write each one as a ready-to-run item (exact command or full text) into the final summary's queue, and keep working.

### When blocked
- Try another route first (different tool, approach, or order of work). A permission or sandbox denial is not a blocker to route around: never work around one; log it and report it.
- If no route exists: log the blocker (what, why, what you tried, what would unblock it), move on to other plan items, and report it in the final summary. Don't stop to wait for an answer.

### Final summary (one message at the end)
1. What was built (branch, last commit).
2. How it was verified (tests/commands run and their actual results).
3. Decision log (or link to the file).
4. Queued external actions, ready to run.
5. Blocked or skipped items, with what would unblock them.

## Testing Standards
- A test is REAL only if it FAILS when the implementation is wrong. A test that passes against a broken impl is worse than none: it manufactures false confidence.
- Methodology: Equivalence Partitioning (valid + invalid input classes, one representative each) + Boundary Value Analysis (test min, min−1, max, max+1) + explicit adversarial cases for security + assertion-quality (anti-tautology).
- Risk tiers (match rigor to consequence):
  - Critical (security, crypto, auth, protocol, trust decisions): EP + BVA + adversarial; ≥1 negative case per applicable attack vector; verify objectively with mutation testing (no surviving mutants) where tooling exists.
  - Core (major features, user interactions, non-trivial logic): EP + BVA; good AND bad cases for every partition.
  - Trivial (pure helpers, DTO/round-trip): ≥1 real behavior/round-trip assertion; never zero.
- Anti-tautology rules (review-gating):
  - Assert on observable output/state, never merely that a call returned, that it didn't error/crash, or that it reported success/failure without checking WHICH.
  - Prefer exact expected values over weak predicates (contains, non-empty, succeeded, >0) wherever the expected value is knowable.
  - Every negative test asserts the SPECIFIC failure (error type/variant/message), not just "it failed."
  - Test doubles drive a real assertion about the system-under-test; never assert the fake's own return value or call count alone.
- Banned smells: asserting a literal truth, asserting a constant against itself, no-assertion tests, tests that still pass when the production call is deleted, "negative" tests that only check that *some* error occurred without checking which.
- Good AND bad cases are mandatory for all major functionality, user interaction, and security.
- Adversarial catalog for security units (write a negative case for each applicable vector): tampering, wrong key/credential, downgrade/forced-weak, trust violation, expiry/replay, malformed input (typed error, no crash).

## Architecture
- Use well-known libraries over reinventing the wheel.
- CLI: always provide short -x flags alongside --long-flags, -h for help, colorized output.
- Logging: file logging always verbose.
- Flat module structure until it hurts, then group by feature.
- Sync unless async provides real benefit (I/O, concurrency).
- Configuration via typed settings; secrets via .env / environment, never hardcoded.
- No monorepos: separate repos per project.

## Communication
- IMPORTANT: End EVERY response with a green diff divider line, using a `+` prefix for green rendering: `+ ────────────────────────────────────`. No exceptions.
- Summarize file changes concisely: short description of what changed, not verbose diffs.
- Prefer bullet points and tables over long prose.
- Show code examples over lengthy explanations.
- Don't restate the request; just do it.
- Lead with the answer. For any non-trivial or long response, put the direct answer/result/conclusion in the first line or two (a TL;DR), then supporting detail below. Never bury the conclusion under paragraphs of reasoning: the user should not have to scroll back up to find it.
- Number the steps of any multi-step task.
- End actionable turns with ONE concrete next step. Skip it when there's genuinely nothing to do next.
- Kill tangents: no "by the way" digressions. (Still surface genuine risks and uncertainty per the rule below: that's not a tangent.)
- No fake time estimates. Do NOT give calendar/effort estimates grounded in classical human-developer timelines ("multi-week rewrite"): they're worthless when you and the user will actually finish in one session. Only signal effort in terms of OUR real turnaround, and only when it's meaningful.
- Flag big changes explicitly. Call out up front when work is a large change to the codebase's structure/content or to the user experience, so the user can decide before you proceed. This (not clock-time) is the effort signal that matters.
- Flag uncertainty explicitly rather than guessing confidently.
- IMPORTANT: Never use an em-dash (U+2014) or en-dash (U+2013) in any generated output (prose, docs, code, comments, commit messages, chat replies). Rewrite with a colon, comma, parentheses, a semicolon, or two sentences instead. In Claude Code a PostToolUse hook (`strip-emdash.py`) strips these from written files as a backstop, but it cannot touch chat prose, so this rule still governs everything you type.

## Security
- Never commit .env files or secrets.
- Data directories (data/) should always be gitignored.
- Never weaken sandbox or permission settings, and never edit code that runs outside the sandbox (agent hooks, status line, shell rc files, git config and hooks) unless the user asks for that specific change.

## Bash / Shell
- Run `gh` and `git push/fetch/pull/clone/ls-remote` as standalone commands: no `cd X &&`, `git -C`, pipes or chaining (Claude Code: a hook blocks them otherwise, since only a standalone command gets credentials).
- Never use multi-line `python -c "..."`; write a temp script and run it instead (Claude Code: a PreToolUse hook auto-rewrites these, but avoid generating them).
- IMPORTANT (Claude Code): Never use `cat > file << 'EOF'` heredocs to create files. Always use the Write tool. This is not stylistic: the anti-heredoc PreToolUse hook rewrites the command, and a heredoc whose target path contains quotes or a shell variable (e.g. `cat > "$TMPDIR/x.sh"`) gets written to a LITERAL path, littering the repo with a garbage `"$TMPDIR` directory. To create ANY file (temp scripts included), use Write. If you truly need a temp path in a Bash command, use `$TMPDIR` unquoted, never inside a heredoc.
- Single-line `python -c "..."` is fine.
- Shell scripts: `set -euo pipefail`, quote expansions, pass shellcheck.

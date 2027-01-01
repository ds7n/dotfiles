---
description: "Pre-context-clear housekeeping: finish or checkpoint active work, update and prune project docs, save resumable state, and leave git in a good state so nothing is lost."
argument-hint: "[optional plain-language steer, e.g. 'just checkpoint, don't finish' or 'skip the push']"
allowed-tools: Bash, Read, Edit, Write, Glob, Grep
---

# /sync: end-of-session housekeeping before a context clear

Goal: make it safe to clear context. Nothing in-flight should be lost, every
important doc should reflect reality, git should be in a good state, and if work
is unfinished there must be enough written down to resume from a fresh session.

Work through the steps in order. Skip cleanly (and say so) when a step does not
apply.

Anything you write during this command (commit messages, docs, resume notes,
memory) follows the global style rules: conventional commits, no em-dashes.

**Arguments.** If `$ARGUMENTS` is present, treat it as a plain-language steer and
honor it where it conflicts with the default flow (e.g. "skip the push" leaves the
commit local; "just checkpoint" skips finishing work, doc edits, and merge).
Interpret loosely rather than ignoring it. One hard limit: a steer may relax
outward-facing or risky actions (push, merge, finishing work, aggressive pruning),
but it must NOT skip the local safety commit or the resume-state write. Those are
the whole point of the command.

**Asking.** Make a best guess and proceed for low-stakes decisions (doc phrasing,
whether a minor edit belongs), and note the guess in the report. Stop and ask only
when a decision is genuinely important and a wrong guess is costly or hard to undo
(ambiguous-and-consequential finish-vs-checkpoint, pushing or merging to a shared
remote, an aggressive prune, anything that could lose or expose work). The bar for
asking is importance, not mere uncertainty.

## 1. Assess where we are

- Review what happened this session: what was being worked on, and whether it
  reached a clean stopping point.
- If this is a git repo, run `git status`, `git diff`, and `git log --oneline -10`
  to ground the assessment in actual changes. If it is NOT a git repo, skip git
  commands and assess from the conversation and working files.
- **No-op short-circuit:** if nothing changed this session (no file edits, clean
  working tree, no active work), report "nothing to sync, safe to clear" and stop.
- Otherwise classify the active work as: **finished**, **nearly finished**, or
  **mid-work**.

## 2. Finish or checkpoint the active work

This is the most important step. Match the action to the classification:

- **Finished** -> confirm it is actually complete, then treat verification (below)
  as a hard gate before anything downstream calls it done.
- **Nearly finished** (trivially close: tests green with one edit left, a rename to
  propagate, a final assertion) -> **first capture the current known-good state**
  (a checkpoint commit, or at minimum the resume state from step 4), THEN attempt
  the finish. If the "one edit" balloons into real work (new logic, cascading
  changes, tests go red), abort the finish and fall back to the checkpoint; do not
  leave it half-done. Ballooning is an important uncertainty: default to the
  checkpoint, ask if unsure.
- **Mid-work** (non-trivial remaining) -> do NOT force it done. Checkpoint: capture
  what is done, what is next, and the context needed to resume (decisions made,
  files touched, the exact next action) via the resume-state rules in step 4.

**Verification gate.** Before treating any work as finished, run the tests/build
fresh in THIS run (do not rely on "I ran them earlier this session"). If there are
no tests or you did not run them, say so explicitly. Only work that passes this
fresh gate may be documented as done (step 3) or committed as a finished change
(step 5). Never leave the tree broken: if mid-work code does not build or pass,
either reach a green checkpoint or clearly record in the resume state that it is
WIP and how to get to a working state.

## 3. Update, prune, and synthesize docs

Not just adding: prune stale content, synthesize what was learned, edit what is now
wrong, and tighten what is bloated. Living docs only.

**Semi-prescriptive core** (handle each if present):

- **CLAUDE.md**: add build/test commands, patterns, and gotchas discovered this
  session; remove anything no longer accurate.
- **SPEC.md**: light incremental fixes to things now factually wrong. Do NOT do a
  deep rewrite (use `/spec` for that). Skip if nothing changed.
- **README.md**: fix outdated capability lists, numbers (counts, versions, pass
  rates), and architecture descriptions that no longer match reality. Verify code
  examples still work with the current API. Do not restyle prose or restructure.
- **TODO.md**: prune completed and stale items (do NOT add new items unless asked).
  Reflect checkpoint boundaries so we are at a clean stopping point. If it ends up
  empty, leave a single "No current items." line.

**Flexible per-project discovery.** The core list is not exhaustive. Detect and
update whatever docs THIS project maintains: files under `docs/`, module READMEs,
ROADMAP/NOTES, etc. Update the ones affected by this session; skip the rest.

**Append-only records.** ADRs and already-written CHANGELOG entries are historical
and immutable. NEVER rewrite, prune, or "tighten" an existing entry. If a decision
changed, add a NEW ADR/entry that supersedes the old one, and only if this session
actually produced that decision.

Rules for all docs: only change what is clearly wrong, outdated, or newly true;
document as "done" only what passed the step-2 verification gate; never invent
information; keep everything concise. When a prune would delete content you do not
fully understand, lean toward leaving it and asking rather than deleting before a
context clear.

## 4. Save resumable state (only if work is unfinished)

If step 2 produced a checkpoint, the detail must land somewhere durable, and a
breadcrumb must make it discoverable from any directory next session.

**Detailed resume state (first applicable wins):**

1. **TODO.md exists** -> add a `## Resume here` block at the top: what is done, the
   exact next action, key context. (Note: TODO.md is globally gitignored, so this
   is a local working note, not a committed artifact.)
2. **No TODO but a project status doc exists** (ROADMAP.md, NOTES.md, an open plan
   file, a `docs/` status file) -> append the resume block there.
3. **Neither exists** -> do NOT create a TODO.md. The auto-memory breadcrumb below
   becomes the FULL resume record: write done/next/context into it, not just a
   pointer.

**Auto-memory breadcrumb (always, when work is unfinished):**

Update the `project`-type memory for this project in
`~/.claude/projects/<project-slug>/memory/` and its `MEMORY.md` index line. Note the
project, that it is mid-work, a one-line status, and where the detailed resume
state lives (or the full state itself in case 3). Discipline: this path is outside
any project repo (and memory is gitignored), so it never lands in a project commit.
READ before writing; edit `MEMORY.md` append-only (add/adjust the one relevant
line, never rewrite the file); update the existing per-project memory in place
rather than creating a near-duplicate. Follow the global memory format/rules;
convert relative dates to absolute.

If a branch was created or switched to in step 5, record its name here (and in the
resume-state location) so the work is not stranded after the clear.

If work is **finished**, skip this step. Optionally update an existing project
memory to mark the work done.

## 5. Git housekeeping (only if a git repo)

Skip this whole step for non-repos, and say so. Note that `CLAUDE.md` and `TODO.md`
are globally gitignored: they are updated locally but will not (and should not) be
committed. Do not report them as failed commits.

1. **Stage precisely.** Stage by explicit path only, naming the files this run
   touched (`git add <file> ...`). NEVER `git add -A`, `git add .`, or
   `git commit -am`. After staging, run `git status` and confirm only intended
   files are staged. If anything secret- or data-like is staged (`.env*`, `data/`,
   key/token files), unstage it and surface it; do not commit it.

2. **Commit.** Use a conventional message. If step 2 finished verified code AND
   step 3 changed docs, make TWO commits: a `feat:`/`fix:`/`refactor:` commit for
   the code (only if the verification gate passed green) and a separate
   `docs:` commit for housekeeping. Never fold code changes into a docs-labeled
   commit. Commit related changes together; do not sweep in unrelated edits. If on
   the default branch and the change is non-trivial (any source/config logic, not
   just docs/comments/whitespace), branch first per the global workflow rules and
   record the branch name in step 4.

   Never pass `--no-verify`/`-n`. If a pre-commit hook (betterleaks) blocks the
   commit, STOP: do not bypass. Unstage the flagged file, report exactly what was
   flagged, and surface it. A real secret means the hook did its job; a false
   positive is the user's call, not something to route around under task pressure.

3. **Push (GitHub only).** List every push URL of the remote with
   `git remote get-url --push --all <remote>`: git pushes to all of them. Each rule
   below must hold for every URL listed. If any is Forgejo, do not push; report it.
   - **Feature branch that already tracks a branch on GitHub, in a repo the user
     owns**: push automatically, WIP included.
   - **`main`/`master`**: never push; work lands through a PR (`~/.claude/github.md`
     section 3).
   - **Forgejo**: never push. It is a backup mirror that copies from GitHub. If it
     is the only remote, commit locally and report that the repo is not on GitHub
     yet, so its new commits have no backup.
   - **Any other host, or a repo the user does not own**: do not push; offer it.
   - **No upstream**: offer, do not auto-create one with `-u`.
   - **Always**: fetch and confirm the push is fast-forward first; if the branch
     has diverged, STOP and surface it. Never use `--force`/`--force-with-lease`.

4. **Offer merge/PR.** If on a feature branch and the work is finished, offer to
   merge or open a PR to main (prefer squash merge). Do NOT merge without
   confirmation. If mid-work, leave the branch as-is.

If nothing changed, skip the commit and say so.

## 6. Report

Summarize concisely:
- Active work: finished / checkpointed, and where the resume state lives.
- Docs changed: one bullet per file, what changed (not full diffs).
- Git: commit hash(es) + branch, whether pushed (and to which host), any merge/PR
  offered or made. Name any new branch and note you are no longer on the previous one.
- **Verdict.** "Safe to clear context" only if ALL hold: tree is green OR WIP is
  explicitly documented; resume state written if work is unfinished; memory
  breadcrumb and any new branch name recorded; nothing important left waiting.
  Otherwise emit a loud **"NOT safe to clear"** listing exactly what is unprotected
  and what to do about it.

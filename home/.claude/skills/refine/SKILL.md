---
name: refine
description: Improve an artifact (design doc, PRD, plan, or code) by fixing critique findings without regressing intended functionality. Builds a baseline of invariants from docs and tests, then loops critique -> fix -> regression audit, up to 3 rounds, without stopping to ask. Use when the user invokes /refine or explicitly asks to refine an artifact or to fix a critique's findings. Do NOT use for plain implementation or improvement requests ("add X", "fix this bug", "make it faster").
---

# refine

You are the **orchestrator** of a fix loop. Subagents do the work: a scout builds the baseline, a critic finds problems, a fixer changes the artifact, an auditor checks nothing regressed, and a proofreader looks over the judgment calls. You coordinate, keep the record, and stop the loop.

**Never stop to ask.** There is no start gate and no mid-run question: conflicts are settled by the rules below and logged, judgment calls are made provisionally and listed, and goals, values, and taste are left open. Safety comes from per-round snapshots.

## Roles

| Role | Agent | Model | Effort |
|---|---|---|---|
| Scout | `refine-scout` | `opus` | high |
| Critic | `critique-reviewer` (via critique), plus a Codex reviewer when available (see critique's "Calling Codex") | `fable` (+ `codex`) | high (xhigh for high stakes) |
| Fixer | `refine-fixer` | `opus` | xhigh |
| Auditor | `refine-auditor` | `fable` | high |
| Proofreader | `critique-reviewer` | `fable` | high |

Pass `model` and `effort` explicitly on every Agent call; family aliases only. Retry a failed or empty turn once; a scout, critic, fixer, or auditor that fails twice stops the run as **blocked** (a failed proofread is just noted).

## 0. Baseline

Note in the record which files are already dirty. Then spawn the scout: it gathers sources of intent (design/PRD/reqs, README/usage, CLI help, tests, docstrings, changelogs) and returns invariants with source(s) and trust (**confirmed**: two sources agree or a test proves it; **unverified**: a single doc; **conflicting**). For code it records the test command, counts, and failing test names.

- **Trust ranking** (current behavior): executable evidence > the artifact > recent design/PRD/reqs > README/usage/older docs/changelogs.
- **Intent** follows the artifact's role: a prescriptive artifact (design doc, spec, PRD) is the statement of intent unless a later logged decision (e.g. an `-impl` entry) changed course; for code, design/PRD/reqs outrank the code. Later logged decisions outrank older docs.
- Conflicts are resolved by these rules and logged, never asked. Only an equal-trust contradiction is flagged in the Result, non-blocking.
- Provisional decisions from earlier runs are not invariants. An invariant changes on purpose only when the user marked it at invocation.
- **Thin docs:** current behavior plus "everything not targeted by a finding stays as is", backed by tests where present. Never invent requirements.

## 1. Critique

Given a critique, start fixing; otherwise run the critique skill (inline, see its "When called by refine") with the intent invariants (not the current-behavior fallback) and the user's focus. A new reviewer every round.

**Scope:** critical and major findings. Minors too when the user asks, or for a supplied critique with only minors (those findings only; later rounds use the default). Outside-focus criticals are report-only, named in the Result.

**Matching:** a finding matches an earlier one when it's at the same location and the earlier evidence applies again; cite earlier ones with their round (`R1-C4`). Known-and-reported findings (reported or left open) aren't put in the critic's brief; drop re-raised ones after the critique and note them. Disputed findings still go to the fixer.

## 2. Snapshot, then fix

Before each round's fix, copy the artifact scope, keeping relative paths, to `<decisions folder>/.refine/<record-name>/r<N>/`; create `.refine/.gitignore` containing `*` if it's missing.

Spawn the fixer with the artifact path, the in-scope findings, and the invariants. It fixes only those findings, records changes per finding ID, and triages each:

- **Mechanical** (the answer exists in a higher-trust source): fix, citing the source.
- **Judgment call** (a new, reversible decision): pick the option most consistent with existing decisions and invariants, mark it provisional in the artifact (for code, in the record), and list it under Decisions made for you. Code that diverges from its spec while passing tests assert the current behavior is a judgment call: the fixer may follow the spec and update those tests.
- **Would reverse** an invariant or an explicit user decision: don't fix; report.
- **Leave open** (a goal, value, or taste question): not decided; it goes to the artifact's Open questions (for code, the record) and joins the known-and-reported list.

Otherwise passing tests are invariants and test edits are out of scope. After the fix, generate a `diff -u` of each changed file against the snapshot (new files against `/dev/null`) and a manifest of files changed or created.

## 3. Audit

Spawn the auditor with fresh context (never the critic): the baseline, the diff, the manifest, the snapshot scope, the addressed findings with each one's class and citations, and the updated artifact; not the fixer's reasoning. It checks invariants (rerunning tests and comparing failing test names), resolution, citations (one it can't verify turns that finding into a judgment call), and scope (manifest entries outside the snapshot scope, untargeted test edits). A regression, unresolved finding, or out-of-scope change goes back to the fixer once; if it still fails, carry it into the next round as a finding with its ID and severity.

## 4. Stop

Cap 3 rounds. Stop states:

- **clean:** no in-scope findings.
- **cap:** after round 3's audit, with no extra critique.
- **oscillation:** a fix reintroduces a resolved finding or reverts an earlier fix; report the cycle. It needs a resolved-then-returned history; a disputed or never-resolved finding doesn't count.
- **blocked:** only known-and-reported findings remain, every in-scope finding is reported or left open, or a role failed twice.

A carried audit failure counts in the stop test.

## 5. Proofread (only if judgment calls were made)

Once, at the end: a fresh `critique-reviewer` gets the artifact, the baseline, and the Decisions made for you list (not the fixer's reasoning), and returns keep / look at this per decision, one line each (consistency, reversibility, an obviously better alternative). It changes nothing and triggers no fixes; its flags go at the top of the Result.

## Git (code only)

On a feature branch: one local commit per round (e.g. `refactor: refine round 2 (C1, C3)`), staging only files refine changed that weren't already dirty. On the default branch: no commits. Never push. Nothing rolls back automatically.

## Output

Edit the artifact in place, and keep the record updated each round.

- **Folder:** `docs/decisions/` in the git repo holding the artifact (else the working directory's repo); otherwise `~/docs/decisions/`.
- **File:** `YYYY-MM-DD-<slug>-refine.md`. Slug: the artifact's slug if it is a decisions doc (`2026-12-04-auth-design.md` gives `auth`), else its file or directory name, kebab-case. Never overwrite another run's file: add `-2`, `-3`, ...; updating your own record is not a collision. `.refine/` is exempt from these naming rules.

```markdown
# Refine: <artifact>

Related: <artifact path>, <critique path(s)>
Date: <date>
Dirty at start: <files or none>

## Baseline
| # | Invariant | Kind | Source(s) | Trust |
|---|---|---|---|---|
Test baseline: `<command>`: <counts>; failing: <names>

## Conflicts
- <conflict>: <resolution> (<rule that decided it>)

## Round 1
- Findings: C1 (mechanical, cites <source>), C3 (judgment call), ...
- Changes: <per finding>
- Audit: <pass | failures and how resolved>
- Snapshot: `.refine/<record-name>/r1/`; manifest: <files>
- Diff: <diff -u output>
- Commit: <sha | uncommitted>

## Result
- Proofread flags:
- Failed or oscillating changes:
- Stopped because: clean | cap | oscillation | blocked
- Remaining findings:
- Decisions made for you:
- Reported findings:
- New open questions:
- Equal-trust contradictions:
- Undo (manual, latest round first): restore round N's snapshot, delete files the manifests list as created since, revert round commits. Pruning `.refine/` is up to you.
- Next step:
```

In chat: proofread flags, failed or oscillating changes, the stop reason, Decisions made for you, and the record path.

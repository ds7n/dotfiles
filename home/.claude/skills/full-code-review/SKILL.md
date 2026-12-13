---
name: full-code-review
description: Whole-codebase correctness + quality review driven by a top-level orchestrator that spawns fresh-context subagents to review the codebase across independent lenses (bugs/logic, concurrency, tests-are-real, complexity/reuse/dead-code, spec/CLAUDE.md adherence), then an INDEPENDENT verifier scores each finding to kill false positives before it's reported. Grounded in Google's engineering-practices review checklist + Anthropic's Claude Code adversarial-reviewer pattern (fresh-context reviewer, confidence filtering, flag-only-correctness-gaps). Findings-only: never applies fixes. Use for a pre-release codebase audit or any "review the whole codebase for bugs/quality" request. For SECURITY specifically, use full-security-review instead (this skill defers security to it).
---

# full-code-review

A whole-codebase correctness + quality audit. A **reasoning orchestrator** reads the project's conventions and specs, plans a risk-tiered sweep, and dispatches **fresh-context subagents** each carrying one review *lens*. Every candidate finding is scored by an **independent verifier** (fresh context, prompted to challenge it and rate confidence) before it reaches the report — the pattern from Claude Code best-practices: *a reviewer prompted to find gaps will over-report; flag only gaps that affect correctness or stated requirements.*

**Findings-only.** Never applies fixes, never edits code. The output is a prioritized report; fixes are a separate, reviewed step.

**Grounding.** Correctness lenses from [Google eng-practices — "What to look for in a code review"](https://google.github.io/eng-practices/review/reviewer/looking-for.html) (design, functionality, complexity, tests, naming, comments, consistency, docs). Orchestration + verification from the Claude Code best-practices adversarial-reviewer / fresh-context-subagent guidance.

**Scope split:** this skill owns **correctness + quality**. It does NOT do the security pass — that's `full-security-review`. If a security-shaped issue surfaces here, note it and defer to that skill rather than half-analyzing it.

## Invocation

| Invocation | Behavior |
|---|---|
| `/full-code-review` | **Default.** Whole-codebase audit on an **Opus 4.8 orchestrator**: detect conventions/specs, tier by risk, review across lenses with subagents, verify, write report. |
| `/full-code-review <path>` | Scope the sweep to a subtree. |
| `/full-code-review --model <id>` | Override the orchestrator model (e.g. `--model fable` / `claude-fable-5` for max depth, `--model sonnet` for a cheaper pass). Default `claude-opus-4-8`. |

## Model tiers — Opus orchestrator by default, overridable

**Orchestrator: default `claude-opus-4-8`.** Opus 4.8 is the default — strong at the logic/concurrency reasoning this review needs and cost-predictable. Override with `--model` when you want more depth (`--model fable` → `claude-fable-5`) or a cheaper run (`--model sonnet`). Whatever model the user pins is used for orchestration + adjudication.

**Subagents: the orchestrator chooses each subagent's model per-dispatch** (not overridden by `--model`, which only sets the orchestrator):

- **Cheap tier (Sonnet 4.6 / Haiku)** — bounded, mechanical lenses: dead-code/reuse scan, naming/comment/style adherence, "does this file follow the CLAUDE.md rule X."
- **Strong tier (Opus 4.8 / Fable 5)** — hard reasoning: concurrency/interleaving traces, cross-tier logic, state-machine correctness, judging whether a "tested" claim is actually real, the verifier pass. Match the strong tier to the orchestrator's own model where practical.

The orchestrator states which tier it chose per dispatch and why (one clause). Escalate a cheap lens to the strong tier when it hits something it can't adjudicate. (No cyber-classifier refusal risk here — that's a security-review concern.)

## Output

Single file: `plans/code-review/REPORT.md` (project-relative). If `plans/` doesn't exist, fall back to `.code-review/REPORT.md` at the project root. Never write under `docs/`.

Header records: audit date (session date — never `Date.now()`), scope, commit SHA (`git rev-parse HEAD`), specs/conventions consulted, model-tier choices, and false-positives-dropped count.

Body: a **single prioritized findings table**, Critical → Important → Minor.

```markdown
| # | Severity | File:Line | Lens | Finding + evidence | Spec/convention violated | Verifier confidence | Fix sketch |
|---|---|---|---|---|---|---|---|
```

- **Severity:** Critical = a real bug that misbehaves at runtime (crash, wrong result, data loss, a state the code can reach that has no valid path out). Important = correctness bug in a narrow case, a broken/tautological test on important logic, or a weakened invariant. Minor = reuse/dead-code/naming/complexity — quality, not correctness.
- **Finding + evidence:** the concrete path. A bug shows the inputs/state that trigger it; a race shows the interleaving; a dead branch shows why it's unreachable. **No hand-waving.**
- **Verifier confidence:** 0–100 from the independent pass (rubric below). Only findings ≥ the reporting bar make the table.

## The 6 phases

### Phase 0 — Ground truth (READ FIRST)

1. **Read the root + relevant `CLAUDE.md` files** — the project's own coding rules, tier/architecture constraints, and testing standard. These are the adherence bar (but remember CLAUDE.md is guidance-for-writing; not every line is a review rule — judge which are).
2. **Read the relevant design specs** for any non-trivial subsystem under review (`docs/`, `docs/**/specs/`). A subsystem that violates its own locked design is an Important finding even if it "works."
3. **Read the project's testing standard** if one exists — it defines what "a real test" means here (e.g. equivalence-partitioning + boundary values, assert specific values, negative tests assert the *specific* failure). This is the bar the "tests-are-real" lens judges against.

### Phase 1 — Map the codebase, tier by risk

Enumerate and classify. Skip generated code, vendored/third-party trees, and pure cosmetics. Tier by *blast radius of a bug*:

- **Tier 1 — CORE CORRECTNESS (deepest):** hand-rolled concurrency (threads/locks/fd/async ownership), connection/session state machines, protocol/data-flow logic, resolution/precedence logic where a wrong answer silently uses the wrong thing, and any code the rest of the system trusts to be correct.
- **Tier 2 — FEATURE LOGIC (thorough):** the non-trivial feature modules, parsers, model/storage layers, the recently-changed files (check `git log`/blame for what moved lately).
- **Tier 3 — SUPPORTING (reuse/dead-code lens):** views/UI wiring, helpers, config.

### Phase 2 — Review across lenses (fan-out, fresh contexts)

Dispatch subagents each carrying ONE lens with a **scoped prompt + explicit termination criteria** ("review THESE files through THIS lens; return findings then stop; flag only correctness/requirement gaps, not style preferences unless the CLAUDE.md mandates them"). The lenses (adapted from Google eng-practices + the project's own rules):

1. **Bugs / logic (shallow-then-deep):** first a focused scan for real bugs in the changed/high-risk files — off-by-one, nil/None/unwrap, wrong operator, missing case, incorrect early-return, resource not released. Then, on Tier-1 files, a deep trace: **can the state machine reach a state with no valid exit?** Can a value be used before it's set? Does an error path leave the system half-initialized?
2. **Concurrency:** for every hand-rolled thread/lock/fd/async path, enumerate the interleavings of the lifecycle methods and hunt double-free / use-after-free / callback-after-teardown / missed-join / lost-wakeup / data race. State the breaking interleaving, or state the ownership model holds and why.
3. **Functionality vs intent:** does the code do what the spec/PR says? Mentally test edge cases and boundaries. (Google: reviewers mentally test edge cases and concurrency scenarios.)
4. **Complexity / over-engineering:** flag code that "can't be understood quickly" and speculative future-proofing (abstractions, flags, helpers for cases that can't happen). Per best-practices: don't reward defensive code for impossible states.
5. **Reuse / dead code:** duplication, unreachable branches, `TODO`/placeholder stragglers, app-tier code re-implementing what a shared/pure tier already does.
6. **Tests-are-real:** judge tests against the project's testing standard. A test that passes against a broken impl, asserts only that a call returned, or checks `is_err()`/`is ok` without asserting *which* failure = **not a real test** → Important finding on the unit it pretends to cover.
7. **Convention / spec adherence:** does the code follow the CLAUDE.md rules that are actually review-relevant, and does each subsystem honor its locked spec? Cite the exact rule/spec line.

**Exclude as noise** (don't report): pre-existing issues outside the review's risk focus; pure nitpicks a senior engineer wouldn't raise; anything a linter/compiler/typechecker catches (assume CI runs them); missing-tests-in-general unless the CLAUDE.md mandates coverage; changes that are plausibly intentional.

### Phase 3 — Verify (independent confidence scoring)

Every candidate finding goes to a **different** subagent (fresh context) prompted to challenge it and score confidence 0–100 (rubric, give verbatim to the scorer):

- **0** — false positive / doesn't survive light scrutiny / pre-existing.
- **25** — maybe real, couldn't verify; if stylistic, not explicitly mandated by CLAUDE.md.
- **50** — verified real but a nitpick or rare in practice.
- **75** — verified, will be hit in practice, the current approach is insufficient — OR directly named by a CLAUDE.md rule / violates a locked spec.
- **100** — certain, will happen frequently, evidence directly confirms it.

**Reporting bar: keep findings ≥ 75** (drop the rest; record the dropped count). For a lighter pass the orchestrator may lower to ≥ 50 and say so in the header. The scorer double-checks any CLAUDE.md-based finding actually cites a real rule, and treats "flagged but silenced in-code (lint-ignore, explained deviation)" as a 0.

### Phase 4 — Consolidate + de-duplicate

Merge, de-dupe by root cause, assign final severity, order Critical → Important → Minor, cross-reference each against the Phase-0 spec/convention table.

### Phase 5 — Write the report

Write `plans/code-review/REPORT.md` per the Output spec. Zero findings ≥ bar: still write the report ("no correctness issues found above the confidence bar; checked N files across M lenses; dropped K low-confidence candidates") — a record, not a silence.

## Guardrails

- **Findings-only.** Never edit code in this skill.
- **Correctness, not security.** Defer security-shaped findings to `full-security-review`; don't half-analyze them here.
- **Flag gaps, not tastes.** A reviewer told to find gaps will invent them — the verifier's ≥75 bar and the "correctness/requirements only" instruction are what keep the report trustworthy. Chasing every maybe leads to over-engineering.
- **Evidence over assertion.** Every reported finding carries a concrete triggering path. "Looks fragile" without a path is not a finding.

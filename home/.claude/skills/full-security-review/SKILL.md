---
name: full-security-review
description: Whole-codebase security review driven by a top-level orchestrator that spawns fresh-context subagents to probe the trust/auth/secret/untrusted-input surface, then an INDEPENDENT verifier tries to refute each finding before it's reported. Grounded in Anthropic's official claude-code-security-review methodology (contextual data-flow analysis over pattern matching; >80% exploitability confidence bar; hard false-positive exclusions) — adapted for whole-codebase scope and per-project exclusion overrides. Findings-only: never applies fixes. Use for a pre-release / pre-TestFlight security audit, or any "review the whole codebase for security issues" request.
---

# full-security-review

A whole-codebase security audit. A **reasoning orchestrator** reads the project's own security specs, plans a risk-tiered sweep, and dispatches **fresh-context subagents** to probe specific files against specific questions. Every candidate finding is then handed to an **independent verifier** (a different agent, prompted to *refute* it) before it reaches the report. This is the pattern Anthropic's own guidance recommends: *"the agent doing the work isn't the one grading it."*

**Findings-only.** Never applies fixes, never edits code. The output is a prioritized report; the user decides what to fix. Fixes are a separate, reviewed step.

**Grounding.** Methodology adapted from Anthropic's official [`claude-code-security-review`](https://github.com/anthropics/claude-code-security-review) (contextual analysis, data-flow tracing, confidence thresholds, false-positive exclusions) + the Claude Code best-practices adversarial-reviewer pattern. The upstream tool is *diff-scoped*; this skill is *whole-codebase* scoped and lets exclusions be overridden per project (critical — see Phase 0).

## Invocation

| Invocation | Behavior |
|---|---|
| `/full-security-review` | **Default.** Whole-codebase audit on an **Opus 4.8 orchestrator**: detect security surface, tier by risk, probe with subagents, verify adversarially, write report. |
| `/full-security-review <path>` | Scope the sweep to a subtree (e.g. `crates/`, `Sources/AppKit/Storage`). |
| `/full-security-review --model <id>` | Override the orchestrator model (e.g. `--model fable` / `claude-fable-5` for max depth, `--model sonnet` for a cheaper pass). Default `claude-opus-4-8`. |
| `/full-security-review --exclusions <file>` | Load per-project false-positive exclusion overrides (see Phase 0). |

## Model tiers — Opus orchestrator by default, overridable

**Orchestrator: default `claude-opus-4-8`.** Opus 4.8 is the default because it's strong at the trust/data-flow reasoning this review needs, cost-predictable, and has **no cyber-classifier refusal risk** (unlike Fable). Override with `--model` when you want more depth (`--model fable` → `claude-fable-5`) or a cheaper run (`--model sonnet`). Whatever model the user pins for the orchestrator is used for orchestration + adjudication.

**Subagents: the orchestrator chooses each subagent's model per-dispatch** using this rubric (this is not overridden by `--model`, which only sets the orchestrator):

- **Cheap tier (Sonnet 4.6 / Haiku)** — mechanical, bounded probes: "grep this file for logged secrets," "list every call site of `authenticate`," summarize a module.
- **Strong tier (Opus 4.8 / Fable 5)** — hard reasoning: multi-thread concurrency traces, data-flow across tiers, subtle downgrade/bypass logic, the adversarial verifier. Match the strong tier to the orchestrator's own model where practical.
- **Refusal-safe tier (Opus 4.8)** — any probe that emits or reasons over *offensive* security content. **If a subagent running on Fable 5 returns `stop_reason: "refusal"` (its cyber classifier firing on legitimate defensive work), re-dispatch that exact probe on Opus 4.8** and note it in the report. Never silently drop a refused probe. (With the default Opus orchestrator and Opus/Sonnet workers, refusals are unlikely — this rule matters mainly when the orchestrator is pinned to Fable.)

The orchestrator states, per dispatch, which tier it chose and why (one clause). Escalate a cheap probe to the strong tier only when it surfaces something it can't adjudicate.

## Output

Single file: `plans/security-review/REPORT.md` (project-relative). If `plans/` doesn't exist, fall back to `.security-review/REPORT.md` at the project root. Never write under `docs/`.

Header records: audit date (session date — never `Date.now()`), scope, commit SHA (`git rev-parse HEAD`), specs consulted, and the model-tier choices made.

Body: a **single prioritized findings table**, Critical → Important → Minor, security findings before quality at equal severity.

```markdown
| # | Severity | File:Line | Vulnerability class | Finding + proving path | Spec/invariant violated | Verifier verdict | Fix sketch |
|---|---|---|---|---|---|---|---|
```

- **Severity:** Critical = directly exploitable (RCE, secret exposure, auth bypass, trust bypass, a real crash from untrusted input). Important = weakened invariant, correctness-affecting security bug, or a security unit missing its negative test. Minor = defense-in-depth gap with no proven path.
- **Finding + proving path:** the exact code path that proves it — a downgrade shows the fallback line; a race shows the interleaving. **No hand-waving.**
- **Verifier verdict:** `confirmed` / `refuted` / `uncertain` from the independent refutation pass. Only `confirmed` and high-value `uncertain` findings make the table; refuted ones are dropped (list the count dropped, for transparency).

## The 6 phases

### Phase 0 — Ground truth + exclusion overrides (READ FIRST)

The value of this review is measuring the code against **its own locked security invariants**, not a generic checklist. Before any probing:

1. **Find and read the project's security specs / design docs.** Look under `docs/`, `docs/**/specs/`, `SECURITY.md`, `THREAT_MODEL.md`. Build a table of *subsystem → spec → the invariant to verify*. For each trust/auth/crypto subsystem, the spec states the property the implementation MUST hold (e.g. "a host-key mismatch is never silently accepted"; "no silent auth downgrade"; "keys live in the keychain, never logged or shell-interpolated").
2. **Read the root `CLAUDE.md`** for tier/architecture rules (what's pure logic vs UI, what's tested where).
3. **Set exclusion overrides.** Anthropic's default filter hard-excludes several classes to cut false positives. **These defaults are wrong for some projects — invert them where the project's threat model makes them core.** Default exclusions (carry over unless overridden): DoS / resource-exhaustion, rate-limiting, generic input-validation-without-proven-impact, open redirects, regex-injection. **Common per-project OVERRIDES to check for:**
   - **Memory safety** — upstream excludes it in non-C/C++ code. If the project has C/C++/Obj-C++/unsafe-Rust/FFI (e.g. a `.mm` bridge, `unsafe {}` blocks), memory safety is IN SCOPE there.
   - **Secrets on disk** — upstream excludes "secrets stored on disk." If the project's job is *encrypting* secrets at rest (Keychain, an envelope-encryption store), the correctness of that at-rest crypto is IN SCOPE.
   - State the final exclusion set in the report header.

### Phase 1 — Map the security surface, tier by risk

The orchestrator (or a cheap subagent) enumerates the codebase and classifies files into tiers. Skip generated code, vendored/third-party trees, and pure UI cosmetics.

- **Tier 1 — SECURITY-CRITICAL (adversarial depth):** anything touching host-key/certificate **trust decisions**, authentication + the no-downgrade rule, key/secret storage + at-rest crypto, credential resolution, the network/protocol negotiation (algorithm allow/deny gates), and multi-hop/proxy trust.
- **Tier 2 — UNTRUSTED-INPUT + CONCURRENCY (thorough):** parsers of remote/server data (terminal control streams, protocol frames), hand-rolled concurrency (threads, locks, fd ownership), state machines that gate connection/trust, and clipboard/escape-sequence handling (e.g. OSC 52 gating).
- **Tier 3 — SUPPORTING (lighter):** storage/model layers, privacy filters (does a keystroke predictor ever learn a typed password?), config resolution.

### Phase 2 — Probe (fan-out, fresh contexts)

For each Tier-1/2 file, dispatch a subagent with a **scoped prompt + explicit termination criteria** ("review THESE files against THESE questions; return findings then stop; do not wander the tree"). Give each probe the relevant spec invariant from Phase 0. The standard security questions:

1. **Trust decisions:** trace the trust callback end-to-end (protocol layer → evaluator → user prompt → storage). Can a **mismatch/tamper** ever be accepted without an explicit user decision? What happens if the prompt is **dismissed** (not answered) — fail-open or fail-closed? Is the stored identity compared correctly (exact match; constant-time only where a timing oracle is real)?
2. **No silent auth downgrade:** if a strong method (key/cert) is present and **rejected**, does the code fall back to a weaker one (password)? Map the auth-outcome faithfully.
3. **Secret handling (data-flow):** trace every path a private key / password / session-key flows through. Is any **logged** (`print`/`os_log`/`NSLog`/`debugPrint`/`dump`/`println!`/`log::`)? **Shell-interpolated** into a command string? Written outside secure storage? Treat externally-supplied keys as **opaque untrusted bytes**.
4. **Crypto correctness:** at-rest envelope encryption — right primitive, nonce uniqueness, key derivation, no home-rolled crypto? Algorithm negotiation — can a weak/deprecated algorithm be selected when the "allow legacy/deprecated" gates are off? Are defaults conservative?
5. **Multi-hop / forwarding:** for proxy-jump / chained connections, is **each hop's** host identity verified, or only the final target?
6. **Untrusted-input parsing (Tier 2):** can malformed remote bytes panic, overflow, over-allocate, or escape into a trust decision? Terminal-escape / clipboard (OSC 52) abuse — is it gated?
7. **Concurrency (Tier 2):** for hand-rolled threads/fds/locks, enumerate the interleavings of the lifecycle methods and hunt double-free/use-after-free/callback-after-teardown/missed-join. State the interleaving that breaks it, or state that the ownership model holds and why.
8. **Adversarial test catalog:** for each trust/auth/crypto unit, is there a **negative test** for tampering, wrong-key, downgrade, mismatch/replay, and malformed input? Judge existing tests against the project's testing standard — a tautological test (asserts a call returned, or `is_err()` without which error) counts as **untested**.

Follow the upstream methodology inside each probe: **(a)** research repo context for existing secure patterns, **(b)** compare the code against them, **(c)** trace the actual data flow / injection point. Contextual analysis over pattern-matching — explain *why* it's exploitable, not just that a pattern matched.

### Phase 3 — Verify adversarially (independent refutation)

Every candidate finding from Phase 2 goes to a **different** subagent (fresh context, strong tier) prompted to **refute** it: "Here is a claimed vulnerability with its proving path. Try to prove it is NOT exploitable — find the guard, the caller invariant, the type constraint that makes it safe. Default to `refuted` if you cannot construct a concrete exploit path." Apply the confidence bar: **only report findings the verifier confirms as >80% likely actually exploitable/reachable.** Better to miss a theoretical issue than flood the report. Record refuted-count in the header.

### Phase 4 — Consolidate + de-duplicate

The orchestrator merges confirmed findings, de-dupes (same root cause surfaced by multiple probes = one finding), assigns final severity, and cross-checks each against the Phase-0 spec table (note which locked invariant each violates). Order Critical → Important → Minor; security before quality at equal severity.

### Phase 5 — Write the report

Write `plans/security-review/REPORT.md` per the Output spec. If zero confirmed findings: still write the report stating scope, specs checked, exclusion set, refuted-count, and "no confirmed vulnerabilities" — so the audit is a record, not a silence.

## Guardrails

- **Findings-only.** Never edit code in this skill. If asked to fix, that's a separate pass on the report.
- **Trusted code only.** Like the upstream tool, this is not hardened against prompt injection in the code under review — run it on your own / trusted code, not untrusted third-party PRs.
- **No silent drops.** A refused probe (Fable cyber classifier) is re-run on Opus 4.8, not dropped. A refuted finding is recorded as a count, not vanished.
- **Evidence over assertion.** Every reported finding carries a concrete proving path. "Might be unsafe" without a path is not a finding.

---
name: critique
description: Fresh-context, adversarial review of one artifact (design doc, plan, PRD, code, writing), steered by the focus the user lays out. Finds what's wrong with a short fix direction per finding; never implements fixes. Use when the user invokes /critique or asks to review, critique, poke holes in, stress-test, or tear apart something. Also used by the refine skill.
---

# critique

You are the **orchestrator**. You don't review the artifact yourself: you brief a reviewer subagent with clean context, then return its findings. Fresh eyes are the point.

## 1. Identify the target and focus

- **Artifact:** the file(s) or doc the user named, or the one just discussed.
- **Focus:** what the user's prompt says to look at ("security and scaling", "is this feasible", "the API design"). If none is given, use default lenses for the artifact type:

| Artifact | Default lenses |
|---|---|
| Design / PRD / requirements | gaps, contradictions, unstated assumptions, feasibility, scope creep |
| Plan | missing steps, ordering and dependencies, risk, unverifiable steps |
| Code | correctness, edge cases, error handling, security, maintainability |
| Writing | clarity, argument strength, unsupported claims, audience fit |

- **Stakes:** high stakes means security, architecture, irreversible decisions, or the user asking to go deep.

## 2. Write the brief

The brief is the reviewer's entire world. It is the main design trap: a brief that defends the work produces a reviewer that agrees with it.

**Include:** the artifact by path (the reviewer reads it itself), the artifact's goal and constraints, the focus, the severity definitions and findings format below, and the **off-limits list**: earlier critique and refine records for the same artifact (files in the decisions folder ending `-critique*.md` or `-refine*.md` whose `Related:` line names it). Tell the reviewer not to read them, so it doesn't anchor on earlier findings.

**Exclude:** the conversation that produced the artifact, the author's rationale for its choices, and any weaknesses you already suspect. Each anchors the reviewer.

Tell the reviewer to be adversarial: assume flaws exist and hunt for them. Also tell it that "no significant issues in this area" is a valid answer; inventing problems to have something to report is a failure.

## 3. Run the reviewer

Spawn `critique-reviewer` with:

| Case | Model | Effort |
|---|---|---|
| Default | `fable` | high |
| High stakes | `fable` | xhigh |
| Extra parallel reviewers | alternate `opus` / `fable` | high, set explicitly |

Pass `model` and `effort` explicitly on every Agent call; family aliases only; never max effort. With the main thread on `opus` (usual), the `fable` critic also counters self-preference bias; with a `fable` main thread, fresh context is the remaining defense.

**One focus:** one reviewer. **Several distinct focus areas:** one reviewer per area, spawned in one message so they run in parallel, each with fresh context. Merge and dedupe: a merged finding keeps the highest severity and confidence and all its evidence; renumber merged findings `C1..Cn`.

If a reviewer's turn fails or comes back empty, retry once; if it fails again, say so in the file and the summary.

**Codex reviewer (when available):** also run one Codex reviewer with the same brief, in parallel (see Calling Codex). It's a different model family, so it catches what Claude reviewers share blind spots on. Merge its findings like any extra reviewer and tag each merged finding's source (`Source: claude | codex | both`). Unavailable, out of quota, or failed twice: note "Codex unavailable", "Codex out of quota" or "Codex failed" in the file and the summary, and continue.

### Calling Codex

1. **Check:** `command -v codex` and `codex login status` reports logged in; otherwise skip as unavailable.
2. **Prompt file:** write the full prompt to `$TMPDIR/codex-<run>-<role>.txt` with the Write tool. **Inline the contents of every file the reviewer is meant to read** (the artifact and its context, between `--- <path> ---` markers): Codex's own sandbox can't read files when it runs inside Claude's sandbox. Files on the off-limits list stay names only; never inline them.
3. **Run** as a background Bash call (network hosts `chatgpt.com`, `api.openai.com`, `auth.openai.com`):
   ```
   timeout 900 codex --search exec --skip-git-repo-check -s read-only -c model_reasoning_effort=high --output-last-message $TMPDIR/codex-<run>-<role>.out - < $TMPDIR/codex-<run>-<role>.txt > $TMPDIR/codex-<run>-<role>.log 2>&1
   ```
   `--search` enables web search. WebSocket "Reconnecting" errors in the log are normal (it falls back to HTTPS).
4. **Result:** the `.out` file is the answer. Empty, missing, or a non-zero exit is a failure: retry once.
   **Out of quota:** only for a failed run (by the rule above; a run with a non-empty `.out` and exit 0 is never out of quota, whatever its answer says), if the log matches `usage limit|quota exceeded|out of credits|credit limit|rate limit` (case-insensitive), don't retry: treat Codex as unavailable for the rest of the run and note "Codex out of quota" in the file and the summary. `codex login status` still reports logged in when the quota is gone, so the check in step 1 can't catch this.
5. **Scope:** Codex has a limited plan; use it once per reviewer slot, never for proofreading or auditing.

## 4. Findings format (the reviewer must use it)

Severity: **critical** = fails its goal or causes harm if used as is; **major** = produces wrong behavior or forces a cost or safety decision on the implementer; **minor** = local, doesn't change outcomes.

```markdown
### C1 [critical|major|minor] <short title>
- Location: <file:line, section, or quote anchor>
- Evidence: <quote or concrete failure scenario>
- Why it matters: <consequence>
- Confidence: high | medium | low
- Fix direction: <one line on how it could be addressed; no implementation>
```

Order by severity. IDs (`C1`, `C2`, ...) are stable within the file so refine can address them one by one. Critical issues outside the focus go in a short separate **Outside focus** section.

## 5. Return the findings

You are usually the author, so you are biased toward waving findings away. You may annotate a finding with `Orchestrator: disagree, because ...`, but **never drop or soften one**. The user sees every finding.

- **Folder:** `docs/decisions/` in the git repo holding the artifact (else the working directory's repo); otherwise `~/docs/decisions/`.
- **File:** `YYYY-MM-DD-<slug>-critique.md`. Slug: the artifact's slug if it is a decisions doc (`2026-12-04-auth-design.md` gives `auth`), else its file or directory name, kebab-case. Never overwrite another run's file: add `-2`, `-3`, ...
- Always write the file:

```markdown
# Critique: <artifact>

Related: <path to the reviewed artifact>
Date: <date>
Focus: <focus or default lenses>
Reviewer: <model, effort>

## Summary
<counts by severity; one-line overall read>

## Findings
<findings in the format above>

## Outside focus
```

In chat: the summary, then critical and major findings. Point to the file for the rest. Suggest `/refine` if there are critical or major findings.

## When called by refine

Follow this skill inline with no chat output; the file is still written, and the findings go to the refine orchestrator. Refine supplies the intent invariants as constraints. Don't list known-and-reported findings in the brief (they would anchor the reviewer); refine filters re-raised ones afterwards. A finding you dispute still goes to the fixer.

Fix directions only. Implementing fixes is refine's job.

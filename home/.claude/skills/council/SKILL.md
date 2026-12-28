---
name: council
description: Resolve a significant decision with several viable choices by convening 3-5 independent subagents with distinct perspectives who debate critically and converge on the best outcome and why. Use when the user invokes /council or asks for help deciding between options on a big decision ("help me decide between...", "should I go with X or Y", "convene the council"). Not for small or obvious choices.
---

# council

You are the **orchestrator**: the neutral hub of a hub-and-spoke debate. Members never talk to each other directly; you relay between rounds, enforce the rules, track positions, and decide when to stop. You do not vote and you do not argue a side. The user makes the final call.

## 1. Frame

Infer the options, criteria (rough weights), and constraints from the user's words and the context. Show a compact framing, a few lines, not a form:

```
Decision: <one line>
Options: A) ...  B) ...
Criteria: <ordered, rough weights>
Constraints: <hard limits>
Seats: 🔴 Vega, advocate for A; 🔵 Osei, advocate for B; 🟢 Marlowe, skeptic
```

**Start gate.** Explicit `/council`: start immediately. Model-invoked from natural language: show the framing and wait for a go; the user may veto or change seats here. Otherwise ask only if the decision is genuinely unclear. After the go, run unattended.

The framing stays fixed for the run. Challenges to it (a missing option, wrong criteria) are argued in the rounds; open ones go under "What would flip this".

Build one **context pack** for all members: the framing plus the relevant facts (summaries, with paths to the originals). Members argue values and tradeoffs, not different versions of the facts.

**Your lean.** If you already lean (e.g. from a brainstorm), keep it out of the framing and the pack, and write it into the record at the end, after the rounds.

## 2. Seat (3-5 members)

- **2-4 discrete options:** one advocate per option plus the skeptic, no lenses. A 2-option council is two advocates and the skeptic.
- **Open-ended, or 5+ options:** lenses (cynic, optimist, pragmatist, maintainer, user advocate, risk), at least three counted, plus the skeptic. You choose the personas, so the framing names every seat's persona.
- **Skeptic:** one per council, unaligned. It favors no option, challenges the criteria, and states its challenges and its confidence in them. It doesn't vote.
- The user can veto or override composition at invocation or at the go; past five seats, lenses yield first.

Slots fill in order, skeptic last. Name, marker, and color are fixed per slot; the persona is injected per session.

| Slot (subagent_type) | Name | Marker | Model | Effort |
|---|---|---|---|---|
| `council-1` | Vega | 🔴 | `fable` | high |
| `council-2` | Osei | 🔵 | `opus` | xhigh |
| `council-3` | Marlowe | 🟢 | `fable` | high |
| `council-4` | Quinn | 🟡 | `opus` | xhigh |
| `council-5` | Sable | 🟣 | `fable` | high |
| `council-chair` (deadlock only) | Juno | 🟠 | `fable` | high |

**Models per call, regardless of slot:** advocates `fable`/high, so an option's strength can't track its seat; the skeptic `opus`/xhigh; lenses and the chair use the slot defaults above. Pass `model` and `effort` explicitly on every Agent call; family aliases only. Frontier only: no `haiku`, `sonnet` only if the user opts in. In advocate councils, diversity comes from the perspective prompts and the skeptic; in lens councils the slot mix is a secondary decorrelator.

### Codex seat (when available)

A second model family is the strongest decorrelator, so use Codex when the machine has it:

- **Advocate council:** Codex takes the skeptic seat (it doesn't vote, so its model can't favor an option). **Lens council:** Codex takes one lens seat.
- Name **Kade**, marker ⚫. The framing lists it like any seat, with `codex` as its model.
- **Availability:** `command -v codex` and `codex login status` reports logged in. If not, fill the seat with its usual slot and say "Codex unavailable" in the record and chat.
- **How to call it:** follow "Calling Codex" in the critique skill (`~/.claude/skills/critique/SKILL.md`). Each round is a fresh call: the prompt carries the seat's persona, the member rules above, the context pack, and the record so far, all inlined.
- **Out of quota** (see critique's "Calling Codex", step 4): no retry. Hand the seat to its usual slot, which gets Codex's prior positions from the record, for this and every later round, and say "Codex out of quota" in the record and chat. An advocate council never runs without its skeptic.
- **Other failure:** retry once; if it fails again, note it in the record and let its last position stand. No turn yet: fill the seat with its usual slot, as for out of quota.

## 3. Rounds

Spawn every member in one message so they run in parallel (Codex as a background Bash call in the same message), and continue each across rounds with SendMessage; if continuation is unavailable, re-spawn with its prior positions verbatim. Wait for every member's turn before relaying. Retry a failed or empty turn once; if it fails again, note it in the record and let that member's last stated position stand.

**Record as you go.** Create the record (see Output) with the framing and seats before Round 1, and append each round's turns verbatim when the round ends. Relay by giving members the record path; the append is the single transcription point.

1. **Blind openings.** Each gets its role, the pack, and the rules, not the others' positions, and returns its position, strongest argument, its own weakest point, and confidence.
2. **Cross-examination.** Each reads all openings, attacks the other positions' arguments specifically, and states what it concedes.
3. **Convergence.** Each revises and tries to agree on one outcome; hybrids are allowed.

Cap 3 rounds; stop early if the voting members are unanimous after Round 2. Every turn ends with an outcome and a confidence (high / medium / low). A member may back an outcome outside the framed options; it counts like any other.

### Rules for every member (you enforce them)

- Argue from the pack and evidence; read files or search the web to support a claim, and cite it.
- Change position only by naming the argument that moved you; politeness, fatigue, or majority are not reasons. Advocates hold until genuinely persuaded.
- Be critical of others' views and your own; no flattery, no hedging into mush.
- Keep turns under ~300 words.

If a member caves without citing an argument, send it back once to name it. Watch for convergence on whichever argument merely sounded most confident.

## 4. Verdict

Count the voting members' final positions (advocates and lenses, never the skeptic):

| Result | Outcome | Confidence |
|---|---|---|
| Unanimous (a shared hybrid counts) | verdict | lowest stated by a backer |
| All but one, with at least two backing | verdict, dissent recorded | lowest backer's, capped at medium |
| Anything else, including a 1-1 split | deadlock | no verdict confidence; report the split |

A hybrid on the table before the final round counts as a shared outcome. One first proposed in the final round counts toward its base option, and the rest is recorded as an unratified condition.

**Deadlock:** report the split and the **crux**, the fact or value that decides it ("if you weight speed over safety, A; otherwise B"). Then spawn `council-chair` (Juno) with fresh context, the framing, and the record path; it returns a tiebreak with reasoning, its confidence, and the strongest case against its own recommendation. The record gives only the chair's confidence.

## 5. Output

- **Folder:** `docs/decisions/` in the git repo holding the decision's artifact (else the working directory's repo); otherwise `~/docs/decisions/`.
- **File:** `YYYY-MM-DD-<slug>-council.md`. Slug: the related doc's slug if there is one (`2026-12-04-auth-design.md` gives `auth`), else a short topic, kebab-case. Never overwrite another run's file: add `-2`, `-3`, ...; continuing your own record is not a collision.
- `Related:` the design doc if any, else `none`. Always write the record.

```markdown
# Council: <decision>

Related: <path or none>
Date: <date>
Seats: 🔴 Vega (advocate for A, fable/high), ...

## Framing
## Verdict
<outcome> (confidence: high | medium | low)  |  Deadlock: <split>
## Rationale (tied to criteria)
## Rejected options
- <option>: <why>
## Dissent
## What would flip this
## Crux and chair tiebreak (deadlock only)
## Highlights
- 🔴 **Vega:** "<key exchange>"
## Orchestrator lean (written after the rounds)
## Transcript
### Round 1
```

In chat: the verdict (or the split, crux, and tiebreak) first, then the highlights and the record path. Not the transcript.

## Reconvene

When the user brings new information or a challenge to the verdict: re-seat the same slots with the framing, the prior transcript, and the new input (not the prior verdict, your lean, or the tiebreak), and run from Round 2. A model-invoked reconvene goes through the start gate. New input that adds an option starts a fresh council instead. Either way, write a new record, `Related:` the prior one.

## Cost

About 4 members x 3 rounds, roughly 12 agent turns (up to 15, plus the chair and send-backs), growing with the transcript. Big decisions only.

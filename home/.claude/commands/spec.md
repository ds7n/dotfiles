Deep review and rewrite of SPEC.md to match the current state of the codebase.

## If SPEC.md doesn't exist yet

Create it by reading the codebase thoroughly. Structure:

```markdown
# <Project Name>

## Overview
One paragraph: what this is, what problem it solves, who it's for.

## Architecture
Key design decisions and why. Module/crate responsibilities.
Data flow for the primary operations.

## Supported Features
What works today. Be specific (e.g., which Cypher clauses, which query patterns).

## Known Limitations
What's intentionally unsupported vs. planned but not yet implemented.

## Non-Goals
What this project deliberately does NOT try to do.
```

## If SPEC.md already exists

1. Read the entire codebase — module structure, public APIs, tests, README.
2. Compare against each section of SPEC.md.
3. Rewrite sections that have drifted from reality.
4. Flag contradictions or ambiguities to the user before changing them.
5. Remove sections that no longer apply. Add sections for new capabilities.

## Rules
- Be thorough — this is a deep audit, not a quick pass.
- Write for a developer who has never seen the project. Clear, specific, no jargon without explanation.
- Keep it concise despite being thorough. Dense information, not verbose prose.
- Do NOT commit automatically. Show the user the result and let them decide.
- If you're unsure about design intent, ask rather than guess.

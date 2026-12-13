# TypeScript Language Pack

Language-specific rules. Assumes the principles in the global CLAUDE.md. (Applies to JavaScript too, minus the type-system items.)

## Toolchain
- Pin the package manager (pnpm preferred; npm/yarn if the project dictates) — one lockfile, committed.
- `tsc --noEmit` in strict mode as the type gate.
- ESLint + Prettier; keep both clean.
- Target current LTS Node / modern browser baseline as the project requires.

## Style
- `tsconfig` in `strict` mode — no implicit `any`, `strictNullChecks` on.
- JSDoc/TSDoc on exported API; types carry most of the documentation.
- `const` by default, `let` when reassigned; never `var`.
- Named exports over default exports for refactorability.
- ES modules (`import`/`export`), not CommonJS `require`, in new code.

## Data Modeling
- `interface`/`type` for shapes; discriminated unions for closed variant sets (`{ kind: 'a' } | { kind: 'b' }`).
- `class` only for genuine state/identity/lifecycle or framework requirements — plain objects + functions otherwise.
- Prefer `readonly` and immutable updates; avoid mutating shared objects.
- Runtime validation at boundaries (zod/valibot) — don't trust `as` casts for external data.

## Error Handling
- Throw `Error` subclasses (not strings); preserve `cause`.
- Model expected failures explicitly (a `Result`-style union or typed thrown errors) rather than `null` overloading.
- Never swallow errors silently; no empty `catch`.
- Avoid `any` and non-null `!` assertions — narrow with type guards instead.

## Testing
- Realize the global Testing Standards with the project's runner (vitest/jest).
- Assert exact values (`expect(x).toBe(...)`/`toEqual(...)`), not just truthiness.
- Negative tests assert the SPECIFIC error (`expect(fn).toThrow(SpecificError)` / message), not bare `toThrow()`.
- Banned: no-assertion tests, snapshot-only tests as a substitute for real assertions, tests that pass when the impl is deleted.

## Idioms
- `async`/`await` over raw promise chains; always handle rejection.
- Prefer immutable array/object methods (`map`/`filter`/spread) over in-place mutation where clear.
- Avoid `any`; reach for `unknown` + narrowing when a type is genuinely dynamic.

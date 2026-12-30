# Rust Language Pack

Language-specific rules. Assumes the principles in the global CLAUDE.md.

## Toolchain
- `cargo` for build/test/run; pin toolchain via `rust-toolchain.toml`.
- `cargo clippy -- -D warnings` — clippy clean, warnings are errors.
- `cargo fmt` (rustfmt) for formatting.
- Target stable unless a feature genuinely requires nightly (document why).

## Style
- `///` doc comments on all public items; `//!` module docs.
- Prefer borrowing (`&T`, `&str`, `&[T]`) in signatures over owned types unless ownership is needed.
- Derive rather than hand-implement (`Debug`, `Clone`, `PartialEq`, etc.) where it fits.
- `use` at module top; avoid glob imports except for preludes.

## Data Modeling
- Structs for data with invariants; enums for closed sets of variants — lean on the type system to make illegal states unrepresentable.
- Newtype wrappers for domain identity (`struct UserId(u64)`) over bare primitives.
- Traits for polymorphism; prefer generics + trait bounds over `dyn` unless dynamic dispatch is needed.

## Error Handling
- `Result<T, E>` for fallible ops; reserve `panic!`/`unwrap`/`expect` for genuine invariant violations and tests.
- `thiserror` for library error types; `anyhow` for application-level error propagation.
- `?` for propagation; never swallow errors silently.
- Avoid `unwrap()` in production paths — model absence with `Option`, failure with `Result`.

## Testing
- Realize the global Testing Standards in Rust terms.
- `#[test]` units colocated in `mod tests`; integration tests in `tests/`.
- Assert exact values (`assert_eq!`), not just that something is `Ok`.
- Negative tests assert the SPECIFIC `Err` variant (match on it), never bare `is_err()`.
- Banned: asserting a literal truth; tests that only check `is_ok`/`is_err` without inspecting the value/variant.
- No surviving mutants for critical-tier code where mutation tooling exists.
- `cargo mutants`: commit first, never `--in-place` (an interrupted run leaves a mutant in your source), and cap memory, since a mutant can loop and allocate forever and this server has no swap: `(ulimit -v 4000000; CARGO_BUILD_JOBS=1 cargo mutants -j 2 --timeout 30 --in-diff <diff>)`. Keep the cap in that subshell: `git commit` runs a secret scan that needs more. After an interrupted run, `grep -rn "changed by cargo-mutants" src`.

## Idioms
- Iterators over manual index loops; `map`/`filter`/`collect` over mutation where clear.
- `clippy::pedantic` awareness; avoid needless allocations and clones.
- `unsafe` only with a documented safety-invariant comment and a hard justification.

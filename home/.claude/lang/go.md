# Go Language Pack

Language-specific rules. Assumes the principles in the global CLAUDE.md.

## Toolchain
- `go build`/`go test`/`go run`; modules via `go.mod`.
- `gofmt`/`goimports` for formatting (non-negotiable, canonical).
- `go vet` + `golangci-lint` clean.
- Target the current stable Go release.

## Style
- Doc comments on all exported identifiers, starting with the identifier name.
- Exported = capitalized; keep the exported surface minimal.
- Accept interfaces, return concrete types.
- Short variable names in small scopes; descriptive names as scope widens.

## Data Modeling
- Structs for data; small interfaces (often one method) defined at the consumer, not the producer.
- Embed for composition; Go has no inheritance — don't emulate it.
- Zero values should be useful where possible; avoid constructors that only set defaults.

## Error Handling
- Return `error` as the last value; check it immediately — never discard with `_` unless deliberate and commented.
- Wrap with `fmt.Errorf("...: %w", err)` to preserve the chain; inspect with `errors.Is`/`errors.As`.
- Sentinel errors (`var ErrNotFound = errors.New(...)`) or typed errors when callers must distinguish.
- `panic` only for truly unrecoverable programmer errors, not control flow.

## Testing
- Realize the global Testing Standards in Go terms.
- Table-driven tests with subtests (`t.Run`); each row is an equivalence-partition/boundary case.
- Assert exact expected values; check the SPECIFIC error (`errors.Is`/`errors.As`), not just `err != nil`.
- Banned: tests with no assertion, negative tests that only check `err != nil` without identifying which error.
- Use `testing`; reach for `testify/require` for readable assertions where the team allows.

## Idioms
- `defer` for cleanup; guard against `nil` before deref.
- Concurrency: channels or explicit `sync` primitives; pass `context.Context` as the first arg for cancellation/deadlines.
- Prefer the standard library before adding dependencies.

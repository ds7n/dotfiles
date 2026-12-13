# Swift Language Pack

Language-specific rules. Assumes the principles in the global CLAUDE.md.

## Toolchain
- Swift Package Manager (`swift build`/`swift test`) for packages; Xcode for app targets.
- `swift-format` or SwiftLint for style; keep the linter clean.
- Target the current stable Swift; note minimum deployment target when it constrains APIs.

## Style
- Doc comments (`///`) on public API; document parameters/returns/throws.
- `let` by default; `var` only when mutation is required.
- Access control explicit on public API (`public`/`internal`/`private`); default to the narrowest.
- Trailing-closure and shorthand argument syntax where it stays readable.

## Data Modeling
- `struct` (value type) by default; `class` only when reference semantics, identity, or inheritance is genuinely needed.
- `enum` with associated values for closed variant sets — make illegal states unrepresentable.
- Protocols for polymorphism; protocol-oriented composition over class inheritance.
- Prefer immutability; `Codable` for serialization boundaries.

## Error Handling
- `throws`/`try` for recoverable errors; typed `Error` enums so callers can distinguish cases.
- Optionals for legitimate absence; avoid force-unwrap (`!`) and `try!` outside tests/known-safe invariants.
- `guard let` for early exit and unwrapping; keep the happy path un-nested.
- `Result` where completion-style APIs require it.

## Testing
- Realize the global Testing Standards in Swift terms (XCTest or Swift Testing).
- Assert exact values (`XCTAssertEqual`), not just non-nil.
- Negative tests: `XCTAssertThrowsError` and inspect the SPECIFIC error case, never just that it threw.
- Banned: no-assertion tests, tests that only check "did not throw" without checking outcome.

## Idioms
- Value semantics and immutability first.
- `async`/`await` and structured concurrency over completion handlers for new code; actors for shared mutable state.
- Avoid retain cycles: `[weak self]`/`[unowned self]` in escaping closures as appropriate.

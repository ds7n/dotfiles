---
name: license-audit
description: Language-agnostic license audit. Detects the project's manifest (Cargo.toml / package.json / pyproject.toml / go.mod / Gemfile / pom.xml / build.gradle / composer.json / Package.swift / mix.exs / .csproj), enumerates direct + transitive dependencies, resolves each license via the native package tool or registry API, and classifies every dep as compatible / requires-attention / blocker against the project's declared license. Writes a single report. Findings-only — never edits manifests, never removes deps. Use when asked to audit licenses, check copyleft/GPL contamination, verify license compatibility, or vet a dep tree before release.
---

# license-audit

Audit every dependency in a project for license compatibility with the project's declared license. **Language-agnostic.** Detects the toolchain from manifest files present, runs the right native tool (or falls back to manifest + registry API), and writes one cited report.

**Findings-only.** Never edits manifests. Never removes deps. The output is a report; the user decides what to do with blockers.

## Invocation

| Invocation | Behavior |
|---|---|
| `/license-audit` | **Default.** Detect project type, enumerate all deps (direct + transitive), resolve licenses, classify against project license, write report. No mutation. |
| `/license-audit <package>` | Single-package mode. Resolve and classify one dep. |
| `/license-audit --refresh` | Force re-fetch of license metadata (ignore caches). |
| `/license-audit --direct-only` | Audit direct dependencies only; skip transitive resolution. Faster but misses indirect copyleft. |
| `/license-audit --explain <license>` | Print the compatibility rules for a specific SPDX identifier against the detected project license. No audit. |

## Output

Single file: `plans/license-audit/REPORT.md` (project-relative). Replaces the file on every full audit; single-package mode upserts the row for that package.

If `plans/` doesn't exist in the project, fall back to `.license-audit/REPORT.md` at the project root. Never write under `docs/`.

The report header records:
- Audit date (the user's session date; do not call `Date.now()` — read from the conversation context or pass through git/env)
- Project license (the declared `license:` / `licenses:` field in the manifest)
- Toolchain detected
- Dep counts: direct, transitive, total

The report body is a single table:

```markdown
| Package | Version | License (SPDX) | Source | Classification | Notes |
|---|---|---|---|---|---|
```

Rows sorted: `blocker` first, then `requires-attention`, then `compatible`. Within each group, alphabetical.

## The 5 phases

### Phase 1 — detect project type

Walk the project root (and one level into common monorepo subdirs like `packages/*`, `crates/*`, `apps/*` if no manifest at root) and identify manifests by filename. The table below maps each manifest to a toolchain and the resolution strategy (native tool first, registry API fallback):

| Manifest | Toolchain | Native tool | Registry API |
|---|---|---|---|
| `Cargo.toml` | Rust | `cargo metadata --format-version 1 \| jq` (or `cargo-license --json` if installed) | `https://crates.io/api/v1/crates/<name>` |
| `package.json` + `package-lock.json` / `pnpm-lock.yaml` / `yarn.lock` | Node | `license-checker --json` (if installed); else parse lockfile | `https://registry.npmjs.org/<name>` |
| `pyproject.toml` + `uv.lock` | Python (uv) | `uv tree --format json` or `pip-licenses --format json` (if active venv) | `https://pypi.org/pypi/<name>/json` |
| `pyproject.toml` + `poetry.lock` | Python (poetry) | `poetry show --no-ansi --format=json` (if installed) | `https://pypi.org/pypi/<name>/json` |
| `requirements.txt` / `Pipfile` | Python (pip / pipenv) | `pip-licenses --format json` (if active venv) | `https://pypi.org/pypi/<name>/json` |
| `go.mod` + `go.sum` | Go | `go-licenses csv ./...` (if installed); else `go list -m -json all` | `https://pkg.go.dev/<name>` (HTML scrape — last resort) |
| `Gemfile` + `Gemfile.lock` | Ruby | `license_finder report --format json` (if installed); else parse lockfile | `https://rubygems.org/api/v1/gems/<name>.json` |
| `pom.xml` | Maven | `mvn license:add-third-party` (if installed) | `https://search.maven.org/solrsearch/select?q=...` |
| `build.gradle` / `build.gradle.kts` | Gradle | `gradle-license-plugin` task output if present | Maven Central API |
| `composer.json` + `composer.lock` | PHP | `composer licenses --format=json` (if installed); else parse lockfile | `https://repo.packagist.org/p2/<vendor>/<name>.json` |
| `Package.swift` | Swift | `swift package show-dependencies --format json` | `https://swiftpackageindex.com/api/<owner>/<name>` |
| `mix.exs` + `mix.lock` | Elixir | `mix licenses` (if installed); else parse lockfile | `https://hex.pm/api/packages/<name>` |
| `*.csproj` + `packages.lock.json` | .NET | `dotnet-project-licenses --json` (if installed); else parse lockfile | `https://api.nuget.org/v3/registration5-semver1/<name>/index.json` |
| `Podfile.lock` | CocoaPods | parse lockfile (no API needed; licenses inline) | — |
| `pubspec.yaml` + `pubspec.lock` | Dart / Flutter | parse lockfile + `pub.dev` API | `https://pub.dev/api/packages/<name>` |
| `cabal.project` / `stack.yaml` | Haskell | parse + Hackage API | `https://hackage.haskell.org/package/<name>` |

If multiple manifests are present (polyglot project), audit each toolchain and merge into one report with a `Toolchain` column added.

If no manifest is found, exit with message: `license-audit: no recognized package manifest found in <dir>. Supported: Cargo.toml, package.json, pyproject.toml, go.mod, Gemfile, pom.xml, build.gradle, composer.json, Package.swift, mix.exs, *.csproj, Podfile.lock, pubspec.yaml, cabal.project, stack.yaml.`

### Phase 2 — extract the project's declared license

Read the manifest's `license` / `licenses` field. Normalize to SPDX where possible:

- Rust: `license = "MIT OR Apache-2.0"` (SPDX expression)
- Node: `"license": "MIT"` or `"licenses": [{...}]` (legacy)
- Python: `license = {text = "MIT"}` or `[project] license = "MIT"` (PEP 621) or classifiers
- Go: no manifest field; check for `LICENSE` / `COPYING` file at repo root
- Ruby: `gemspec.license` or `gemspec.licenses`
- Maven/Gradle: `<licenses>` section in `pom.xml`
- PHP: `"license"` in `composer.json`
- Swift: License field in `Package.swift` is rarely set; check repo root file
- .NET: `<PackageLicenseExpression>` or `<PackageLicenseFile>` in `.csproj`

For projects with no machine-readable license field, look for `LICENSE` / `LICENSE.md` / `LICENSE.txt` / `COPYING` files at the repo root and SPDX-classify the first 40 lines using these signatures:

| Signature | SPDX |
|---|---|
| "Permission is hereby granted, free of charge, to any person obtaining a copy" | `MIT` |
| "Licensed under the Apache License, Version 2.0" | `Apache-2.0` |
| "Redistribution and use in source and binary forms, with or without" + "3." | `BSD-3-Clause` |
| Same as above but only two conditions | `BSD-2-Clause` |
| "GNU GENERAL PUBLIC LICENSE" + "Version 3" | `GPL-3.0-or-later` (or `-only` if "only" appears) |
| "GNU GENERAL PUBLIC LICENSE" + "Version 2" | `GPL-2.0-or-later` (or `-only`) |
| "GNU LESSER GENERAL PUBLIC LICENSE" + "Version 3" | `LGPL-3.0-or-later` |
| "GNU AFFERO GENERAL PUBLIC LICENSE" | `AGPL-3.0-or-later` |
| "Mozilla Public License Version 2.0" | `MPL-2.0` |
| "ISC License" | `ISC` |
| "Boost Software License" | `BSL-1.0` |
| "The Unlicense" | `Unlicense` |
| "CC0 1.0 Universal" | `CC0-1.0` |

If detection still fails, record the project license as `UNKNOWN` and mark the audit `requires-attention` overall.

### Phase 3 — enumerate dependencies

Use the native tool from the phase-1 table if installed (check with `which <tool>` or equivalent). If not installed, fall back to parsing the lockfile directly + querying the registry API.

Each dep record must carry:
- name
- version (exact, from lockfile — never the manifest spec)
- license (SPDX string; may be `UNKNOWN` if neither the tool nor the API returns one)
- source URL (registry API endpoint, lockfile line, or LICENSE-file path used)
- direct-vs-transitive flag

For Go's lack of a license-in-go.sum: when `go-licenses` isn't installed, fetch the module's go.dev / proxy.golang.org metadata; if that's missing, clone-shallow to inspect the LICENSE file at the resolved version tag.

For Swift's lack of license metadata in Package.swift: use the Swift Package Index API or shallow-clone each dep.

**Bound the work.** Cap transitive deps at 2000 for any single toolchain. If exceeded, print one line per toolchain reporting the cap, audit the first 2000 deterministically (sorted by name), and warn in the report header.

### Phase 4 — classify against the project license

Apply the compatibility matrix below. The matrix is **directional**: "is `dep_license` compatible when consumed by a project under `project_license`?" The decision is one of:

- **`compatible`** — no action needed
- **`requires-attention`** — usable but with caveats (attribution required, source-disclosure of modifications required, weak-copyleft considerations, etc.)
- **`blocker`** — incompatible; using this dep would force the project to relicense or violate the dep's terms

The matrix below covers the project-license rows we actually see in the wild. For projects under uncommon licenses, fall back to `requires-attention` for any non-trivial dep license and flag in notes.

#### Project license: MIT, Apache-2.0, BSD-2/3-Clause, ISC, Unlicense, CC0, MIT OR Apache-2.0

| Dep license | Classification | Notes |
|---|---|---|
| MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, Unlicense, CC0-1.0, 0BSD | `compatible` | Standard permissive set. |
| BSL-1.0, Zlib, MIT-0, PSF-2.0 | `compatible` | Permissive variants. |
| Apache-2.0 WITH LLVM-exception, Apache-2.0 WITH Classpath-exception-2.0 | `compatible` | Standard exception clauses; permissive. |
| MPL-2.0 | `requires-attention` | Weak copyleft. Modifications to MPL'd files must stay MPL. Linking permissive code against unmodified MPL code is fine. Most consumers are fine — note for completeness. |
| LGPL-2.1, LGPL-3.0 (any -only/-or-later) | `requires-attention` | Dynamic linking allowed without contaminating the host. Static linking requires either object files for relinking or LGPL the combined work. Flag for static-binary projects (most Rust binaries, Go binaries). |
| EPL-1.0, EPL-2.0 | `requires-attention` | Weak copyleft, file-scope. |
| CDDL-1.0, CDDL-1.1 | `requires-attention` | Weak copyleft, file-scope. Some ASF/MIT projects prefer to avoid. |
| GPL-2.0 (any), GPL-3.0 (any) | `blocker` | Strong copyleft. Forces the combined work under the same GPL. Incompatible with shipping permissively-licensed builds. |
| AGPL-3.0 (any) | `blocker` | Strongest copyleft. Network-use is distribution. Incompatible with closed/permissive distribution. |
| SSPL-1.0, BUSL-1.1, Elastic-2.0, RSAL-1.0, Commons Clause | `blocker` | Source-available but non-OSI; explicit redistribution / SaaS restrictions. |
| CC-BY-NC-* (any non-commercial Creative Commons) | `blocker` | Non-commercial restriction. |
| Proprietary, EULA-only, no LICENSE file | `blocker` | Must obtain commercial terms or remove. |
| `UNKNOWN` | `requires-attention` | Cannot verify; manually inspect repo. |

#### Project license: GPL-2.0 / GPL-3.0 (any), AGPL-3.0 (any)

| Dep license | Classification | Notes |
|---|---|---|
| GPL-2.0+, GPL-3.0+, AGPL-3.0+ (matching project's version-or-later) | `compatible` | Same family. |
| MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, Unlicense, CC0, MPL-2.0, LGPL | `compatible` | All upward-compatible into GPL. |
| GPL-2.0-only when project is GPL-3.0 (or vice-versa for 3.0-only into 2.0) | `requires-attention` or `blocker` | Version mismatches between GPL-only variants are real incompatibilities. Flag explicitly with version diff. |
| SSPL, BUSL, Commons Clause, Elastic | `blocker` | Same as permissive-project case. |
| Proprietary | `blocker` | |

#### Project license: LGPL (any)

| Dep license | Classification | Notes |
|---|---|---|
| Permissive + LGPL + (matching) GPL | `compatible` | |
| GPL of a different major version | `requires-attention` | Compatibility depends on `-only` vs `-or-later` clauses. |
| AGPL | `blocker` | Stronger copyleft than LGPL. |
| SSPL, BUSL, Commons Clause | `blocker` | |

#### Project license: SSPL, BUSL, Commercial, Proprietary

Don't try to enforce a matrix. Output every dep as `requires-attention` with the note "consult licensing counsel for redistribution scenarios" and let the human decide.

#### Project license: UNKNOWN

Flag every dep as `requires-attention`. The user must declare a project license before automated classification is possible.

### Phase 5 — write the report

Output to `plans/license-audit/REPORT.md` (or `.license-audit/REPORT.md` fallback). Replace the file atomically.

Header:

```markdown
# License audit

| Field | Value |
|---|---|
| Audited | <YYYY-MM-DD from session context> |
| Project license | <SPDX or UNKNOWN> |
| Toolchain | <Rust / Node / Python (uv) / ...> |
| Direct deps | <N> |
| Transitive deps | <M> |
| Total deps | <N+M> |
| Audit tool | <native-tool used, e.g. cargo-license / pip-licenses / fallback (registry API)> |
| Classification counts | compatible: <X>  ·  requires-attention: <Y>  ·  blocker: <Z> |
```

Body table (one row per dep). Sort: blocker → requires-attention → compatible. Within each: alphabetical.

```markdown
## Findings

| Package | Version | License | Source | Class | Notes |
|---|---|---|---|---|---|
| <name> | <v> | <SPDX> | <URL or "Cargo.toml:line"> | blocker | <one-line reason> |
| ...     | ... | ... | ... | ... | ... |
```

After the table, an optional section per blocker explaining the specific incompatibility:

```markdown
## Blocker details

### <package>

- License: <SPDX>
- Why: <e.g. GPL-2.0 forces combined work into GPL; project is MIT.>
- Options:
  1. Find a permissively-licensed alternative
  2. Negotiate a commercial license with the upstream
  3. Relicense the project (rarely viable)
- Cited at: <URL>
```

End with a footer:

```markdown
---

Generated by `/license-audit`. Findings only — no manifest edits. Re-run with `--refresh` to bypass caches.
```

## Failure modes

- **Network unavailable during fallback path** → record affected deps with `license: UNKNOWN`, `source: <registry-not-reachable>`, classification `requires-attention`. Don't abort; produce the partial report and note network failure in the header.
- **Native tool installed but broken** (returns exit code != 0 with partial output) → log the error, fall back to lockfile + registry API for the affected packages, proceed.
- **Lockfile missing** (e.g. `package.json` but no `package-lock.json`) → resolve only direct deps from the manifest; note in header "transitive deps not enumerated — lockfile missing".
- **Polyglot project, one toolchain's audit fails** → produce the report for the toolchains that succeeded, note the failed toolchain in the header.
- **SPDX expression in dep license** (`MIT OR Apache-2.0`) → classify as the most-permissive component (here: MIT) but record the full expression in the License column.
- **Compound expressions with AND** (`(MIT AND BSD-3-Clause)`) → classify against the most-restrictive component.

## Caching

Cache resolved license metadata in `~/.cache/license-audit/<registry>/<package>-<version>.json` (24h TTL by default; bypass with `--refresh`). This avoids hitting registry APIs repeatedly during iterative work.

## Edge cases

- **Dual-licensed deps with non-permissive option** (e.g. `GPL-2.0 OR Commercial`) → classify by the more-permissive option for OSS use; flag in notes if commercial-only is the only practical path.
- **Source-available with usage restrictions** (BUSL/SSPL/Elastic) → always `blocker` regardless of project license, because the restrictions kick in regardless of the consumer's license.
- **License changed mid-version-range** (e.g. Elasticsearch SSPL'd at 7.11 from Apache-2.0) → classify by the version the lockfile pins. Don't assume the package's current license applies to the locked version.
- **OS-bundled / system deps** (libc, OpenSSL via system) — out of scope. Audit only language-package-manager-managed deps. Mention in report footer.

## Conversation summary on completion

After the report is written, print a tight summary to the conversation:

```
license-audit complete: <total> deps, project license <SPDX>
  compatible:          <n>
  requires-attention:  <n>
  blocker:             <n>
report: plans/license-audit/REPORT.md
```

If any blockers exist, append:

```
blockers:
  - <package>@<version> (<license>): <one-line reason>
  - ...
```

No verbose output beyond that. The report file is the artifact.

## What this skill does NOT do

- **Does not edit any manifest.** Findings only.
- **Does not remove deps.** Output is a report; the user decides.
- **Does not commit anything.**
- **Does not install missing tools.** If `cargo-license` / `pip-licenses` / etc. aren't installed, the skill falls back to registry APIs and notes this in the report. It does NOT run `cargo install cargo-license`.
- **Does not interpret OS-bundled deps** (system libraries linked at runtime — those need a separate audit pass).
- **Does not enforce.** This is advisory. The license matrix above is industry-conventional but not legal advice.

## Output discipline

- No emojis.
- Cite every license claim (URL to registry / line:N for lockfile / file path for LICENSE file).
- Tables over prose.
- Conversation summary at end is the only thing printed; everything else lives in the report.
- When a registry returns multiple licenses (e.g. `LICENSE` and `LICENSE-MIT` and `LICENSE-APACHE`), record the SPDX expression that combines them (`MIT OR Apache-2.0`) — don't pick one arbitrarily.

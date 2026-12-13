---
name: dep-audit
description: Language-agnostic dependency health audit and triage. Detects every ecosystem in the repo (Cargo / npm / pnpm / yarn / uv / pip / poetry / go / bundler / composer / swiftpm), runs the native vulnerability + outdated + unmaintained/deprecated scanners, checks advisory ignore lists for stale entries, and classifies each finding by whether it ships to users. Produces a prioritized fix plan (what to bump, breaking-change and MSRV risk, whether it warrants a patch release). Findings-only: never edits manifests or lockfiles. Use for "check deps for vulns/updates/deprecations", after a scheduled audit CI failure or a Dependabot/Renovate PR batch, before cutting a release, or when an issue reports an advisory.
---

# dep-audit

Detection belongs in CI (scheduled advisory scans, Dependabot/Renovate). This skill is the **judgment** layer: run every scanner, cut the noise, and say what actually matters and what to do about it.

**Findings-only.** Never edits manifests, lockfiles, or ignore lists. Never runs `cargo update` / `npm update` / `uv lock --upgrade` against the working tree. Dry-run modes only.

## Invocation

| Invocation | Behavior |
|---|---|
| `/dep-audit` | Full audit of every detected ecosystem. Writes the report. |
| `/dep-audit <ecosystem>` | One ecosystem (`cargo`, `npm`, `python`, `go`, ...). |
| `/dep-audit --vulns-only` | Advisories + stale ignores only; skip outdated/majors. |
| `/dep-audit --pre-release` | Full audit plus a ship/no-ship verdict for the next release. |

## Step 1: Detect ecosystems

Find manifests and lockfiles with `git ls-files` (tracked only; skip `target/`, `node_modules/`, vendored caches, CI runner caches). Record each ecosystem with its directory. Note separate workspaces (e.g. `fuzz/`, `benches/` with their own lockfile) and mark them dev-only.

Read the project's own config first: `deny.toml`, `.cargo/audit.toml`, `.github/dependabot.yml`, `renovate.json`, `audit-ci.json`, `.npmrc`, `.nsprc`, `pip-audit` config, MSRV (`rust-version`), `engines`, `requires-python`, `go` directive.

## Step 2: Run scanners (per ecosystem)

Use the native tool when installed; if missing, say so in the report (never silently skip) and fall back to the OSV API (`https://api.osv.dev/v1/querybatch`) with package names + versions from the lockfile only. Never send project names, paths, or user details.

| Ecosystem | Vulns / unmaintained / yanked | Outdated (incl. majors) |
|---|---|---|
| Cargo | `cargo deny --all-features check advisories` (preferred; covers unmaintained + yanked) or `cargo audit` | `cargo update --dry-run` (compatible); `cargo outdated -R` or crates.io API for majors |
| npm/pnpm/yarn | `npm audit --json` (split prod vs `--omit=dev`) | `npm outdated --json` |
| uv / pip / poetry | `uv export --frozen --no-hashes \| uvx pip-audit -r /dev/stdin --disable-pip --no-deps` | `uv lock --upgrade --dry-run` or `uv pip list --outdated` |
| Go | `govulncheck ./...` (symbol mode; fall back to `-scan module` if cgo build fails) | `go list -m -u all` |
| Bundler / Composer / SwiftPM | `bundle audit` / `composer audit` / OSV | `bundle outdated` / `composer outdated` / `swift package show-dependencies` + registry |

Also check: toolchain EOL (Node, Python, Go versions in CI matrices and `engines`/`requires-python`), and pinned GitHub Actions major versions that are deprecated.

## Step 3: Stale-ignore sweep

For every advisory id in any ignore list (`deny.toml [advisories].ignore`, `.cargo/audit.toml`, `.nsprc`, pip-audit `--ignore-vuln` in scripts/CI, etc.):

1. Look up the advisory's affected range.
2. Check every lockfile for a version inside it.
3. If none match: **stale**, recommend removal (it would mute a future regression).
4. If still matching: confirm the written justification is still true (e.g. "we don't call X" still holds via grep).

Also flag ignores with no written justification.

## Step 4: Classify each finding

| Field | Values |
|---|---|
| Kind | vulnerability / unmaintained / deprecated / yanked / outdated-major / outdated-compatible / stale-ignore / toolchain-EOL |
| Ships to users? | **runtime** (linked/bundled into published artifacts: crate, wheel, npm pkg, static lib; bundled C sources count) / **build-only** / **dev/test-only** |
| Reachability | reachable (we call the affected API, or it's an always-on component like a bundled database engine) / unreachable (justify with grep) / unknown |
| Fix | exact target version, breaking-change risk (read the changelog between current and target), MSRV/engine bump required?, blocked-by (another dep pinning it) |

Severity for prioritization: runtime + reachable vulnerability > runtime unmaintained with no alternative path > build-only vuln > dev-only anything. A library's lockfile does not reach crate consumers, but **does** reach prebuilt binaries/wheels/npm packages built from it: say which.

## Step 5: Report

Write `plans/dep-audit/REPORT.md` (fall back to `.dep-audit/REPORT.md`; never `docs/`). Replace on each full run.

```markdown
# Dependency audit: <date>

**Verdict:** <one line: e.g. "1 runtime vulnerability: patch release recommended">

## Act now
| # | Finding | Kind | Ships? | Fix | Risk |
## Plan (not urgent)
...
## Stale ignores
...
## Tooling gaps
<scanners that were missing; CI monitoring missing or disabled (no scheduled advisory job, Dependabot alerts off)>
```

Then in chat: lead with the verdict, list the "Act now" rows, and recommend ONE next step (usually a `fix/` branch for the top item, or "no action").

## Release guidance

Recommend a patch release when a runtime, reachable vulnerability is fixed, or a yanked dep ships. Lockfile-only or dev-only changes do not justify a release on their own; batch them into the next one.

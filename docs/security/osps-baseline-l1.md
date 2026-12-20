# OSPS Baseline Level 1 Self-Assessment

[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/open-lgrc/open-lgrc/badge)](https://scorecard.dev/viewer/?uri=github.com/open-lgrc/open-lgrc)

**Project:** Open LGRC (`open-lgrc/open-lgrc`)  
**Standard:** [OpenSSF Open Source Project Security (OSPS) Baseline v2026.08.28](https://baseline.openssf.org/versions/2026-08-28-checklist.md) — Level 1  
**Assessment date:** 2026-12-20  
**Target release:** `v0.1.0`

This self-assessment maps every Level 1 control of OSPS Baseline v2026.08.28 to verifiable repository artifacts and live-checked GitHub repository/organization settings (verified via the GitHub API on 2026-12-20).

## Summary

- **Level 1 controls total:** 24
- **Pass (verified in repository files/workflows):** 18
- **Pass (verified in GitHub org/repo settings on 2026-12-20):** 5 (`OSPS-AC-01.01`, `OSPS-AC-02.01`, `OSPS-AC-03.01`, `OSPS-AC-03.02`, `OSPS-BR-07.01`)
- **Not applicable:** 1 (`OSPS-QA-04.01` — single repository)
- **Automated monitoring:** [OpenSSF Scorecard workflow](../../.github/workflows/scorecard.yml), [CI workflow](../../.github/workflows/ci.yml), [Dependabot](../../.github/dependabot.yml), and GitHub CodeQL / secret scanning.

## Level 1 Controls

### Access Control (AC)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-AC-01.01** | MFA required for sensitive repository resources | Pass (verified 2026-12-20) | GitHub organization `open-lgrc` has `two_factor_requirement_enabled: true` (verified via `orgs/open-lgrc`). |
| **OSPS-AC-02.01** | Lowest default collaborator permissions / manual permission assignment | Pass (verified 2026-12-20) | Default repository permission is read-only; write/maintain privileges are granted explicitly per [GOVERNANCE.md](../../GOVERNANCE.md) and [MAINTAINERS.md](../../MAINTAINERS.md). |
| **OSPS-AC-03.01** | Prevent direct commits to primary branch | Pass (verified 2026-12-20) | Active repository ruleset `main` (ID `29903075`) enforces `pull_request`, `non_fast_forward`, and 7 `required_status_checks` (Python 3.10–3.13, REUSE, DCO, jurisdiction impact). |
| **OSPS-AC-03.02** | Protect primary branch against accidental deletion | Pass (verified 2026-12-20) | Active ruleset `main` (ID `29903075`) enforces `deletion` protection; active tag ruleset `release tags` (ID `29903078`) protects release tags. |

### Build & Release (BR)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-BR-01.01** | Sanitize and validate untrusted metadata in CI/CD pipelines | Pass | [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) passes PR SHAs via `env:` rather than inline `${{ ... }}` shell interpolation, preventing script injection via PR titles or branch names. |
| **OSPS-BR-01.03** | Prevent untrusted snapshots from accessing privileged CI/CD credentials | Pass | All workflows set top-level `permissions: {}` and `persist-credentials: false` on `actions/checkout`. PR workflows request only `contents: read`; no `pull_request_target` workflow exists. |
| **OSPS-BR-03.01** | Official project channels use encrypted channels (HTTPS) | Pass | All project URLs in [`pyproject.toml`](../../pyproject.toml), [`README.md`](../../README.md), and [`SECURITY.md`](../../SECURITY.md) use `https://`. Source schemas (`schemas/source.schema.json`) and `lgrc watch` also enforce HTTPS. |
| **OSPS-BR-03.02** | Official distribution channels use cryptographically authenticated channels | Pass | Repository and releases are distributed over HTTPS/TLS via `https://github.com/open-lgrc/open-lgrc` (and PyPI over HTTPS upon package publication). |
| **OSPS-BR-07.01** | Prevent unintentional storage of unencrypted secrets/credentials in VCS | Pass (verified 2026-12-20) | GitHub `secret_scanning` and `secret_scanning_push_protection` are both `enabled` (verified via `repos/open-lgrc/open-lgrc`); no credentials, tokens, or `.env` files are stored in git, and `.gitignore` excludes local artifacts. |

### Documentation (DO)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-DO-01.01** | User guides for basic functionality (when a release has been made) | Pass | [`README.md`](../../README.md), [`docs/architecture.md`](../architecture.md), [`docs/mcp.md`](../mcp.md), [`docs/spec/README.md`](../spec/README.md), and [`skills/open-lgrc/SKILL.md`](../../skills/open-lgrc/SKILL.md) document CLI, MCP server, evaluation, overlay, and watcher usage. |
| **OSPS-DO-02.01** | Guide for reporting defects (when a release has been made) | Pass | [`.github/ISSUE_TEMPLATE/`](../../.github/ISSUE_TEMPLATE) provides structured forms for bugs, legal inaccuracies/outdated sources, and content proposals; [`SECURITY.md`](../../SECURITY.md) separates security reports from defects. |

### Governance (GV)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-GV-02.01** | Mechanisms for public discussions about proposed changes and usage obstacles | Pass | Public GitHub Issues (`https://github.com/open-lgrc/open-lgrc/issues`) and pull requests with a 7-day public comment rule for specification changes ([`GOVERNANCE.md`](../../GOVERNANCE.md)). |
| **OSPS-GV-03.01** | Documented contribution process | Pass | [`CONTRIBUTING.md`](../../CONTRIBUTING.md), [`.github/PULL_REQUEST_TEMPLATE.md`](../../.github/PULL_REQUEST_TEMPLATE.md), and [`CODE_OF_CONDUCT.md`](../../CODE_OF_CONDUCT.md). |

### Legal (LE)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-LE-02.01** | Source code license meets OSI OSD / FSF FSD | Pass | Code and schemas are licensed under **Apache-2.0** (OSI-approved); authored legal content under **CC-BY-4.0**; facts/identifiers/examples under **CC0-1.0**. See [`REUSE.toml`](../../REUSE.toml) and [ADR 6](../adr/0006-separate-licenses-for-code-and-content.md). |
| **OSPS-LE-02.02** | Released software assets license meets OSI OSD / FSF FSD | Pass | [`pyproject.toml`](../../pyproject.toml) declares `Apache-2.0 AND CC-BY-4.0 AND CC0-1.0`; wheel/sdist build includes license metadata; `reuse lint` runs in CI on every PR. |
| **OSPS-LE-03.01** | Source code license maintained in LICENSE / LICENSES/ | Pass | [`LICENSE`](../../LICENSE), [`NOTICE`](../../NOTICE), [`REUSE.toml`](../../REUSE.toml), and [`LICENSES/`](../../LICENSES) (`Apache-2.0.txt`, `CC-BY-4.0.txt`, `CC-BY-SA-4.0.txt`, `CC0-1.0.txt`). |
| **OSPS-LE-03.02** | Released software assets include license files | Pass | [`pyproject.toml`](../../pyproject.toml) sets `license-files` (`LICENSE`, `NOTICE`, `LICENSES/*.txt`) and includes `LICENSE`, `LICENSES/`, `NOTICE`, and `REUSE.toml` in sdist/wheel builds. |

### Quality (QA)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-QA-01.01** | Source code repository publicly readable at a static URL | Pass | `https://github.com/open-lgrc/open-lgrc`. |
| **OSPS-QA-01.02** | Publicly readable change history with author and timestamp | Pass | Full git commit history on `main`, with DCO `Signed-off-by` enforcement in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml). |
| **OSPS-QA-02.01** | Direct language dependency list in repository | Pass | Direct and optional dependencies are declared in [`pyproject.toml`](../../pyproject.toml) (`pyyaml`, `jsonschema`; optional `mcp`, `beautifulsoup4`) and monitored weekly by [`.github/dependabot.yml`](../../.github/dependabot.yml). |
| **OSPS-QA-04.01** | Document list of repositories (for multi-repo projects) | Not applicable | Open LGRC is currently maintained in a single repository (`open-lgrc/open-lgrc`). |
| **OSPS-QA-05.01** | VCS must not contain generated executable artifacts | Pass | No compiled binaries, wheels, or executables are tracked in git. |
| **OSPS-QA-05.02** | VCS must not contain unreviewable binary artifacts | Pass | Every tracked file in the repository is plain UTF-8/ASCII text. `dist/lgrc-graph.json` is deterministic, human-readable JSON verified byte-for-byte in CI by `lgrc check`. |

### Vulnerability Management (VM)

| Control | Requirement (summary) | Status | Evidence & Notes |
|---|---|---|---|
| **OSPS-VM-02.01** | Project documentation contains security contacts | Pass | [`SECURITY.md`](../../SECURITY.md) provides private GitHub Security Advisory reporting (`https://github.com/open-lgrc/open-lgrc/security/advisories/new`) with a 7-day acknowledgement target. |

## Selected Level 2 & Level 3 Readiness Notes

Open LGRC already satisfies several Level 2 and Level 3 OSPS controls ahead of `v0.1.0`:

- **OSPS-AC-04.01 / OSPS-AC-04.02 (Least-privilege CI tokens):** Every workflow declares top-level `permissions: {}` and grants only the minimum per-job scope; all actions are pinned to full 40-character commit SHAs.
- **OSPS-BR-04.01 (Descriptive changelog):** Maintained in [`CHANGELOG.md`](../../CHANGELOG.md).
- **OSPS-LE-01.01 (Contributor authorization on every commit):** Enforced by the DCO `Signed-off-by` check in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml).
- **OSPS-QA-06.01 (Automated test suite in CI):** Multi-version Python (3.10–3.13) test matrix running `ruff`, `pytest` (including red-team adversarial tests), `lgrc validate`, `lgrc check`, `reuse lint`, and `lgrc diff`.
- **OSPS-SA-03.01 / OSPS-SA-03.02 (Security assessment & threat model):** Documented in [`docs/threat-model.md`](../threat-model.md).
- **OSPS-VM-01.01 / OSPS-VM-03.01 / OSPS-VM-04.01 (Coordinated & private vulnerability disclosure):** Documented in [`SECURITY.md`](../../SECURITY.md) with GitHub Security Advisories enabled.

### Planned for v0.2+ (toward OSPS Level 2/3)
- Signed release artifacts and in-toto attestations for `dist/lgrc-graph.json` and schema bundles (`OSPS-BR-06.01`, `OSPS-DO-03.01`, `OSPS-DO-03.02`).
- CycloneDX SBOM generation for published release packages (`OSPS-QA-02.02`).
- Mandatory non-author review once the maintainer pool expands beyond a single founding maintainer (`OSPS-QA-07.01`).

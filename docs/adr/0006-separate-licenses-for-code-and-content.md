# 6. Separate licenses for code and content

- Status: accepted
- Date: 2026-12-18

## Context

Open LGRC holds two kinds of material. Code, schemas and documentation are software artifacts. Principles, conflicts and golden evals are authored legal content, and source records and taxonomies are mostly facts and identifiers. Until now everything was under the Apache License 2.0, which is written for software: its patent grant and NOTICE rules fit code, and they are unfamiliar to people who reuse data.

The license has to be settled before anyone outside the project contributes. Contributions come in under the Developer Certificate of Origin, which grants no right to relicense them later.

Comparable open legal and governance data uses Creative Commons licenses. EUR-Lex publishes consolidated texts under CC BY 4.0 and its metadata under CC0. AIPolicyTracker and the FINOS AI Governance Framework publish under CC BY 4.0.

## Decision

Each path has one license, recorded in `REUSE.toml` and checked in CI with `reuse lint`:

| Material | Paths | License |
|---|---|---|
| Code, schemas, tests, documentation, policy-hook rules, configuration | everything not listed below | Apache-2.0 |
| Authored legal content | `library/principles/`, `library/conflicts/`, `evals/`, `dist/` | CC BY 4.0 |
| Facts and identifiers, and examples meant to be copied | `library/sources/`, `taxonomy/`, `examples/` | CC0 1.0 |

Two files keep the license they came with: `CODE_OF_CONDUCT.md` (CC BY-SA 4.0, adapted from the Contributor Covenant) and the vendored OSCAL schema in `tests/fixtures/oscal/` (CC0 1.0, from NIST).

The attribution for CC BY 4.0 material is "Open LGRC contributors, https://github.com/open-lgrc/open-lgrc". Tools that hand library content to people or agents, such as the MCP server, state the content license and this attribution in their output.

## Consequences

- Anyone can reuse principles and conflicts, including commercially, if they credit the project. Source records, taxonomies and example overlays can be copied without conditions, so other projects can adopt our identifiers and an organization can copy the example overlay into its private files.
- A contribution is licensed under the license of the path it changes. CONTRIBUTING.md says so.
- Package metadata declares `Apache-2.0 AND CC-BY-4.0 AND CC0-1.0`, because the source distribution includes library content. The installed package contains only code.
- Material we cannot redistribute under these licenses stays out of the repository and is referenced by identifier only (see [landscape.md](../landscape.md#licensing-boundaries)).

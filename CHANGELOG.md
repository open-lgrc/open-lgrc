# Changelog

All notable changes to the specification, the library and the reference implementation are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Specification versions follow [ADR 2](docs/adr/0002-public-specification-starts-at-0-1.md).

## [Unreleased] — 0.1.0, first public draft

### Specification

- Schemas for sources, principles, conflicts, overlays, golden evals, taxonomies, the evaluation tool contract and decision records. Ids are `urn:open-lgrc:schema:<name>:0.1`.
- Review provenance: `verification.method` on sources and an optional `review` block on principles (`ai_assisted_draft`, `maintainer_review`, `qualified_review`). `stable` requires a qualified legal review.
- Evaluation results carry the graph digest, principle identities, citations with URLs, the sources used, and the overlay exceptions that were not applied.

### Library

- Seed library ported from the internal design package: 6 sources (EU GDPR, UK GDPR, EU AI Act, Israel's Protection of Privacy Law, the OFAC 50 Percent Rule, the NIST Privacy Framework), 4 principles, 1 conflict, 1 example overlay and 2 golden evals.
- All seed content is marked `beta` and `ai_assisted_draft` until a qualified legal review.
- Removed content hashes and CSS selectors that could not be reproduced ([ADR 5](docs/adr/0005-content-hashes-must-be-reproducible.md)).

### Reference implementation

- Installable package with the `lgrc` command: `validate`, `build`, `check`, `evaluate`, `diff`, `freshness`, `new`.
- Pure evaluation engine shared by golden evals and the CLI. Eval results and UUIDv5 identities are identical to the design package's implementation.
- New guards: duplicate YAML keys, unexpected file extensions, unfinished `TODO` scaffolds, file names that do not match record ids, voluntary global standards used to ground a specific jurisdiction, non-hexadecimal git revisions, and runtime validation of overlay exceptions (statutory floor, version drift, expiry).
- CI on Python 3.10 to 3.13, a pull-request job listing affected jurisdictions, and a weekly review-freshness job.

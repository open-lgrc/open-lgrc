# Changelog

All notable changes to the specification, the library and the reference implementation are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Specification versions follow [ADR 2](docs/adr/0002-public-specification-starts-at-0-1.md).

## [Unreleased] — 0.1.0, first public draft

### Specification

- Schemas for sources, principles, conflicts, overlays, golden evals, taxonomies, the evaluation tool contract and decision records. Ids are `urn:open-lgrc:schema:<name>:0.1`.
- Review provenance: `verification.method` on sources and an optional `review` block on principles (`ai_assisted_draft`, `maintainer_review`, `qualified_review`). `stable` requires a qualified legal review.
- Evaluation results carry the graph digest, principle identities, citations with URLs, the sources used, and the overlay exceptions that were not applied.
- A principle whose required nexus kinds the context did not supply is reported as undetermined (`unknown_nexus_principles`) instead of being dropped. `needs_more_information` flags any undetermined principle, and a conflict with undetermined members is listed in `potential_conflicts`.
- Evaluation results add `effective_appetites`, `jurisdiction_notices`, `review_warnings` and `principle_review`.
- The jurisdiction taxonomy gains `aliases` (`UK` → `GB`, `EL` → `GR`). Library records must use the ISO 3166 code; contexts may use an alias and get a notice.
- Every control must state `waivable`; there is no default.
- Golden evals can assert `expected_unknown_nexus_principles`.

### Library

- Seed library ported from the internal design package: 6 sources (EU GDPR, UK GDPR, EU AI Act, Israel's Protection of Privacy Law, the OFAC 50 Percent Rule, the NIST Privacy Framework), 4 principles, 1 conflict, 1 example overlay and 2 golden evals.
- All seed content is marked `beta` and `ai_assisted_draft` until a qualified legal review.
- Removed content hashes and CSS selectors that could not be reproduced ([ADR 5](docs/adr/0005-content-hashes-must-be-reproducible.md)).
- The United Kingdom is coded `GB` throughout, as ISO 3166-1 requires.
- New golden eval: a German controller that gives no nexus data gets data minimization as undetermined, not as absent.

### Reference implementation

- Installable package with the `lgrc` command: `validate`, `build`, `check`, `evaluate`, `diff`, `freshness`, `new`.
- Pure evaluation engine shared by golden evals and the CLI. Eval results and UUIDv5 identities are identical to the design package's implementation.
- New guards: duplicate YAML keys, unexpected file extensions, unfinished `TODO` scaffolds, file names that do not match record ids, voluntary global standards used to ground a specific jurisdiction, non-hexadecimal git revisions, and runtime validation of overlay exceptions (statutory floor, version drift, expiry).
- The engine fails closed where the design package failed open. It rejects contexts with unknown vocabulary, non-finite or out-of-range metrics and unknown jurisdiction codes; a context can no longer loosen the overlay's risk appetite; the appetite defaults to conservative; and a conflict evaluated under a conservative appetite always escalates.
- The compiler rejects jurisdiction aliases and unknown blocs in library records, safeguards defined differently in two resolution paths, and control or safeguard ids that reuse a principle or conflict id.
- CI on Python 3.10 to 3.13, a pull-request job listing affected jurisdictions, and a weekly review-freshness job.

# 2. The public specification starts at version 0.1

- Status: accepted
- Date: 2026-12-18

## Context

The model was designed privately through several iterations; the last was labelled 3.2. None of those versions was ever published or used by anyone outside the project.

## Decision

The first public specification is version 0.1. Schema ids are `urn:open-lgrc:schema:<name>:0.1`, and every content file declares `schema_version: "0.1"`. While the version is 0.x, a minor version may contain breaking changes; each one is listed in the changelog. Version 1.0 will follow real-world use and a stable review process.

URN ids keep schema identity independent of hosting. Tools that need a fetchable copy can use the file in the tagged release.

## Consequences

Adopters see an honest maturity signal and are not left looking for versions 1 to 3. The design lineage is recorded in `docs/architecture.md`.

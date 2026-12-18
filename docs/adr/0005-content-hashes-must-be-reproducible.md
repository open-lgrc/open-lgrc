# 5. Content hashes must be reproducible

- Status: accepted
- Date: 2026-12-18

## Context

Source cards can record a SHA-256 hash of the official text so that a change in the law is detected and rotates the identities of the principles that cite it. The design package contained hash values, but no fetch and canonicalization method existed that could reproduce them, so nobody could check them.

## Decision

A content hash is recorded only if it was produced by the published method `lgrc-canon-v1` (see `docs/spec/watch-canonicalization.md`) implemented by `lgrc watch`. The unverifiable hashes and CSS selectors from the design package were removed, and those watch feeds were set to `manual` until a reproducible hash is adopted.

## Consequences

Every hash in the library can be recomputed by anyone. Sources behind bot protection stay `manual` and rely on the scheduled review deadline instead.

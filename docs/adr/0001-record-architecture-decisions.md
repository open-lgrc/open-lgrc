# 1. Record architecture decisions

- Status: accepted
- Date: 2026-12-18

## Context

Open LGRC encodes legal judgments in software. People who join later need to know why the model and the engine behave as they do, not only what they do.

## Decision

Significant decisions about the specification, the engine and governance are recorded as short architecture decision records in `docs/adr/`, numbered in order. A record is never deleted; a later record can supersede it.

## Consequences

Reviewers can trace any rule of the engine to a written reason. Proposals that would reverse a decision must engage with the recorded reasoning.

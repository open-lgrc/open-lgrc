# 3. Review provenance and the maturity ladder

- Status: accepted
- Date: 2026-12-18

## Context

An open legal knowledge base is only as useful as it is trustworthy. Readers need to know, for each record, whether a person checked it against the official text and whether that person is legally qualified in the jurisdiction. Content drafted with AI assistance makes this more pressing.

## Decision

- Sources carry a required `verification.method` and principles an optional `review` block. Both use the same values: `ai_assisted_draft`, `maintainer_review`, `qualified_review`.
- Principles disclose AI assistance with `provenance.ai_assisted`.
- A principle can be `maturity: stable` only with `review.method: qualified_review`. The compiler enforces this.
- The seed library ported from the design package starts at `beta` with `ai_assisted_draft` until it is reviewed.

## Consequences

Consumers can filter by trust level, and the MCP tools return the review status with every principle. Reaching `stable` requires recruiting qualified reviewers per jurisdiction, which is the main governance task of the project.

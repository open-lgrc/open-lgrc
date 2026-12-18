## What this changes

<!-- One or two sentences. Link the issue it resolves. -->

## Type

- [ ] Legal content (source, principle, conflict, eval)
- [ ] Specification (schema, taxonomy, engine semantics)
- [ ] Engine, CLI or tooling
- [ ] Documentation

## Checklist

- [ ] `python -m pytest -q` passes
- [ ] `lgrc build --reference-date <date>` was run and `dist/lgrc-graph.json` is committed (`lgrc check` passes)
- [ ] Every legal statement cites the official text (article, section or paragraph) with an official URL
- [ ] `verification.method` and `review` honestly state how the content was checked (`ai_assisted_draft`, `maintainer_review` or `qualified_review`)
- [ ] `provenance.ai_assisted` is `true` if AI tools helped draft the content
- [ ] A golden eval covers the new or changed behavior
- [ ] Commits are signed off (`git commit -s`) under the Developer Certificate of Origin

## Jurisdictions affected

<!-- The "Jurisdictions affected by this change" CI job lists them. Say who should review. -->

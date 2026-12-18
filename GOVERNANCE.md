# Governance

Open LGRC is at an early stage and has one maintainer. This document describes how decisions are made today and how that changes as reviewers and maintainers join.

## Roles

| Role | What they do | How someone gets it |
|---|---|---|
| Contributor | Opens issues and pull requests. | Anyone. Contributions are made under the [Developer Certificate of Origin](CONTRIBUTING.md#developer-certificate-of-origin). |
| Domain reviewer | Reviews content in a domain (privacy, AI governance, IP, commercial, corporate, ethics/trade/sanctions) or a jurisdiction. | Invited by the maintainers after sustained, accurate contributions. |
| Qualified legal reviewer | Checks records against the official texts of a jurisdiction where they are legally qualified. Their review is what allows a principle to become `stable`. | A domain reviewer who is admitted or otherwise legally qualified in that jurisdiction, recorded in [MAINTAINERS.md](MAINTAINERS.md). |
| Maintainer | Merges pull requests, publishes releases, enforces the [Code of Conduct](CODE_OF_CONDUCT.md). | Nominated by an existing maintainer, with no objection from the others within 14 days. |

## How content earns trust

Every principle has a `maturity`, and every source and principle records how it was checked against the official text.

| `maturity` | Meaning | Who may set it |
|---|---|---|
| `community` | A proposal. It may be incomplete or untested. | Anyone |
| `beta` | Complete, schema-valid, covered by golden evals. Checked by a maintainer, or drafted with AI assistance and disclosed as such. | A maintainer |
| `stable` | Checked against the official text by a qualified legal reviewer for its jurisdictions who did not write the record. | A maintainer, after the review is recorded in the principle's `review` block |

The check is recorded as `verification.method` on sources and `review.method` on principles:

- `ai_assisted_draft`: drafted with AI assistance; no person has yet checked it against the official text.
- `maintainer_review`: a maintainer checked it against the official text.
- `qualified_review`: a legally qualified reviewer for that jurisdiction checked it against the official text.

The compiler refuses a `stable` principle without a `qualified_review`. The reviewer must not be an author of the record; maintainers check this when they set `stable`. Each review records its date, and the record is reviewed again by its `next_review_due` date. A review confirms that a record accurately reflects the cited texts. It is not legal advice to anyone and creates no lawyer-client relationship.

## AI assistance

AI tools may help draft content and code. Their use must be disclosed: `provenance.ai_assisted: true` on principles, and `ai_assisted_draft` as the verification method until a person has checked the official text. AI output never counts as verification.

## Decisions

- **Everyday changes.** Lazy consensus on pull requests. A maintainer merges once checks pass and reviewers for the affected jurisdictions have had a chance to comment. The "Jurisdictions affected" CI job lists them.
- **Specification changes** (schemas, taxonomies, engine semantics). Open a *Specification change* issue. It stays open for public comment for at least 7 days before a pull request is merged. While the specification is `0.x`, breaking changes ship only in a new minor version and are listed in the [CHANGELOG](CHANGELOG.md).
- **Disagreements.** The maintainers decide and write down the reasons in the issue, or in an architecture decision record under [`docs/adr/`](docs/adr/).

## Participation

- **Personal capacity.** Maintainers, reviewers and contributors take part in a personal capacity. Their contributions do not state the views of their employers or clients.
- **Conflicts of interest.** Disclose any interest in a change you review or decide, for example a client, employer or product affected by it, and step back from deciding it.
- **Nothing confidential.** Discussions, issues and pull requests are public. Never share confidential or privileged information, including client matters. Examples must be synthetic.

## Appeals

You can ask for any maintainer decision to be reconsidered by commenting on the issue or pull request, or by opening a new issue, within 30 days. A maintainer answers in writing within 14 days. Once there is more than one maintainer, the maintainer who made the original decision does not decide the appeal alone.

## Toward neutral governance

The goal is a project that no single company or person controls. When at least three maintainers from different organizations are active, the project will adopt a steering committee charter and evaluate hosting with a neutral foundation. Until then:

- decisions are made in public issues and pull requests;
- the repository lives in the [open-lgrc](https://github.com/open-lgrc) GitHub organization, not in a personal account;
- contributions stay under the license they were made under.

## Changing this document

Changes to governance follow the specification-change process: an issue, at least 7 days of comment, then a pull request approved by every active maintainer.

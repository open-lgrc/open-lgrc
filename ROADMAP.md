# Roadmap

This is the plan, not a promise. Target dates are estimates, and they depend most on how many qualified legal reviewers join. Each milestone has a matching [GitHub milestone](https://github.com/open-lgrc/open-lgrc/milestones) with its issues. [Landscape and positioning](docs/landscape.md) explains where Open LGRC fits among related projects.

## 0.1.0: Corrected draft and foundations (target: end of January 2027)

A correct, clearly labeled draft specification, with the governance, licensing and repository controls that are expensive to change later.

- The seed library matches the law in force on its check date: the EU AI Act as amended by Regulation (EU) 2026/1744, the UK GDPR as amended by the Data (Use and Access) Act 2025, the NIST Privacy Framework 1.1, the Israeli Protection of Privacy Law after Amendment 13 with its Data Security Regulations, and the OFAC 50 Percent Rule.
- Date-aware golden evals, for example an obligation that a system meets only from a future date, and a Norway-only system that the AI Act does not reach.
- Reproducible content hashes for every watched source, with an amendment-aware watch for EU law (consolidated versions), Israeli law (the Knesset's open data service) and UK law (legislation.gov.uk).
- Schema changes before the first tag: typed identifiers (ELI, CELEX, ECLI and others), separate fields for ISO codes and blocs, recommendation and deterrence as deontic values, validity dates on thresholds, normative force and enforcement status, AI classification facets, and license and reuse fields.
- HTTPS schema identifiers under w3id.org in place of the `urn:open-lgrc` identifiers.
- Repository controls: a protected main branch with required checks, CodeQL, OpenSSF Scorecard, a DCO check, and a published self-assessment against OSPS Baseline Level 1.
- A threat model for content that tries to steer AI agents, and a lint for it in CI.

## 0.2.0: An evaluator for agents, decision records and the EU AI Act (target: March 2027)

Give agents and CI pipelines a cited, dated answer they can rely on, and a trail they can verify.

- MCP evaluator: a required as-of date, a pinned graph, an applicability state with reason codes for every principle, a coverage statement, and explicit "input required", "escalate" and "abstain" answers. CI checks that the same input always gives byte-identical output.
- Decision records with the dispositions of the OWASP Agent Control Standard (allow, deny, modify, ask, defer), digests of the request, response, graph and overlay, a canonical (RFC 8785) hash chain and a signature, and a mapping to the OCSF Compliance Finding class.
- An EU AI Act pack, in draft until reviewed: prohibited practices, AI literacy, the transparency duties of Article 50, duties for general-purpose AI models, the Article 4a permission, and high-risk classification under Annex III.
- A crosswalk schema based on the relationship styles of NIST IR 8477, and OSCAL profile and mapping exports validated in CI.
- Release integrity: attested graph and schema bundles, PyPI Trusted Publishing and an SBOM.
- A proposal to the OpenSSF Gemara maintainers for legal-source fields.
- The first qualified reviewer, other than the author, for EU privacy and AI law.

## 0.3.0: US state privacy and GRC exports (target: June 2027)

Prove the model on many thresholds and dates, and reach the tools GRC teams already use.

- US state comprehensive privacy laws: applicability thresholds with three-state results, entity-level and data-level exemptions, effective dates, consumer rights, assessment triggers and opt-out signals, each threshold checked against the statute.
- Exports to the CISO Assistant library format (original content that references its identifiers), CycloneDX attestations and, if its maintainers agree, Gemara documents.
- Mappings to the W3C Data Privacy Vocabulary and to AIPolicyTracker records, and import adapters for openly licensed AI Act datasets that produce candidates for review.
- Design partners: privacy and AI-governance leads, maintainers of open-source GRC tools, and a team that runs AI agents in production.
- OSPS Baseline Level 2 and the OpenSSF Best Practices passing badge.

## 0.4.0: Conflicts at scale and more AI governance (target: September 2027)

- Conflict records that state their basis (lex superior, lex specialis, lex posterior, an explicit carve-out, cumulative application, or no resolution), and a LegalRuleML export of override statements.
- US state AI laws, with an enforcement status for laws that are stayed or enjoined.
- GDPR changes once they are in force, and notices for pending proposals.
- OPA bundles that carry the graph digest, and an adapter from OPA decision logs to decision records.
- A decision on cyber incident-reporting duties: a seventh domain or a partnership.

## 1.0.0: Stable specification and neutral governance (target: late 2027)

- A compatibility policy: semantic versioning for schemas, at least one minor release of deprecation before anything is removed, and 12 months' notice before the MCP contract changes.
- At least three maintainers from at least two organizations, and no change merged without approval from someone other than its author.
- Every `stable` principle reviewed by a qualified reviewer who did not write it, with a date for the next review, and a coverage statement for each jurisdiction.
- A public conformance suite for tools that export or import Open LGRC data.
- A recorded decision on a neutral home, for example OASIS Open Projects, the Linux Foundation or the Joint Development Foundation.
- A NIST OLIR submission that maps the privacy principles to the NIST Privacy Framework 1.1.

## How to help

The bottleneck is review. If you are qualified in a covered jurisdiction (the EU and EEA, the United Kingdom, Israel or the United States), see [MAINTAINERS.md](MAINTAINERS.md#we-are-looking-for). Engineers can start with issues labeled `good first issue`.

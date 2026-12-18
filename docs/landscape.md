# Landscape and positioning

Checked against primary sources on 18 December 2026. Versions, licenses and project status change often, so each row links to the source we used. Claims we could not confirm are listed under "Not verified on 18 December 2026" at the end of this page.

## What Open LGRC covers

Open LGRC stores obligations, prohibitions, permissions and rights as versioned records. Each record cites an article-level anchor in the official text, says when it applies (jurisdiction, nexus, actor role, trigger, numeric threshold and date) and shows its review status. Conflict records say how competing requirements are resolved, and statutory floors cannot be waived. The engine evaluates a context for a stated date. When an input is missing it answers "unknown" and names the input, instead of answering "no". Each result carries the digest of the graph that produced it, citations to the official texts and the review status of every record behind it, so it can be traced and checked later.

Open LGRC is not legal advice. It is not a control catalog, a GRC system of record or a search service for legislation. It works with those tools by exporting to them and by reusing their identifiers.

## Where it sits

1. Legal sources and identifiers: official journals and legislation databases, ELI, ECLI, CELEX, Akoma Ntoso.
2. Legal obligations: what a law requires, of whom, from when, and how conflicting requirements are resolved. This is Open LGRC's layer. AIPolicyTracker covers part of it for AI policy.
3. Controls and mappings: OSCAL, Gemara, OpenCRE, SCF, FINOS catalogs.
4. Systems of record and evidence: CISO Assistant, Probo, CycloneDX attestations, OCSF findings.
5. Enforcement and runtime control: Open Policy Agent and agent guardians such as the OWASP Agent Control Standard.

## Comparison

The relationship column uses four values:

- **complements**: does a different job and is used alongside Open LGRC.
- **exports-to**: Open LGRC writes this format.
- **aligns-with**: Open LGRC adopts its identifiers, vocabulary or semantics.
- **differs**: no integration planned.

### Control catalogs, mappings and GRC models

| Initiative | What it models | License | Relationship to Open LGRC | Planned interop |
|---|---|---|---|---|
| [NIST OSCAL 1.2.3](https://github.com/usnistgov/OSCAL/releases/tag/v1.2.3) (August 2026) | Control catalogs, profiles, control mappings (since [1.2.0](https://github.com/usnistgov/OSCAL/releases/tag/v1.2.0)), system security plans, assessment plans and results, POA&M | U.S. public domain and CC0 1.0 ([LICENSE.md](https://github.com/usnistgov/OSCAL/blob/main/LICENSE.md)) | exports-to | A catalog export already exists. Planned: a profile generated from an org overlay, mapping collections, approved exceptions as POA&M deviations, and validation of every export in CI |
| [OpenSSF Gemara 1.6.0](https://github.com/gemaraproj/gemara) (September 2026) | A [seven-layer](https://gemara.openssf.org/model/) GRC model in CUE: guidance, controls, policy, evaluation, enforcement and audit. Its guidance, principle, policy and mapping-document schemas are marked experimental | Apache-2.0 | complements | Export guidance, control and mapping documents. Propose legal-source fields to the maintainers |
| [OWASP OpenCRE](https://github.com/OWASP/OpenCRE) | A graph that links sections of security standards through Common Requirement IDs | CC0-1.0 | aligns-with | Optional CRE IDs on technical controls. Submit a mapping if the project accepts legal obligations |
| [Secure Controls Framework](https://github.com/securecontrolsframework/securecontrolsframework/releases/tag/2026.4) (release 2026.4) | 1,500+ controls mapped to 200+ laws, regulations and frameworks | CC BY-ND 4.0 under an [EULA](https://securecontrolsframework.com/terms-and-conditions) that also bars AI-generated derivatives. Derivatives need a [commercial license](https://securecontrolsframework.com/commercial-license) | differs | None by default. An ID-only crosswalk only after written confirmation from the SCF Council |
| [FINOS Common Cloud Controls](https://github.com/finos/common-cloud-controls) | Control catalogs for cloud services, written in Gemara layer 2 format | Community Specification License 1.0 | complements | Reference CCC control IDs from technical controls through mapping documents |
| [FINOS AI Governance Framework v3](https://air-governance-framework.finos.org/) (October 2026) | Risks and mitigations for AI in financial services, mapped to the EU AI Act, NIST and ISO/IEC 42001 | CC BY 4.0 ([repository](https://github.com/finos/ai-governance-framework)) | complements | A joint mapping from ai.* principles to its risks and mitigations |
| [NIST IR 8477](https://nvlpubs.nist.gov/nistpubs/ir/2024/NIST.IR.8477.pdf) and [NIST OLIR](https://csrc.nist.gov/Projects/olir/olir-submissions) | Relationship styles for mappings between documents, and a NIST program that publishes mappings to NIST publications | NIST publications | aligns-with | A crosswalk schema built on these styles. A possible OLIR submission mapping privacy principles to NIST Privacy Framework 1.1 |
| [OSPS Baseline v2026.08.28](https://baseline.openssf.org/versions/2026-08-28-checklist.md) | Security requirements for open source projects at three maturity levels, including a legal (LE) family | Apache-2.0 ([repository](https://github.com/ossf/security-baseline)) | aligns-with | The repository targets Level 1 at v0.1. ip.* principles map to its legal controls |

### GRC systems of record

| Initiative | What it models | License | Relationship to Open LGRC | Planned interop |
|---|---|---|---|---|
| [CISO Assistant 4.4.4](https://github.com/intuitem/ciso-assistant-community) | A GRC platform with YAML framework libraries (422 library files on 18 December 2026), cross-framework mapping sets, audits, risk and an MCP server | AGPLv3 outside /enterprise, commercial license inside ([LICENSE.md](https://github.com/intuitem/ciso-assistant-community/blob/main/LICENSE.md)) | exports-to | Original library YAML: a framework of principles, reference controls, and mapping sets to its GDPR and AI Act nodes. Its library text is not copied |
| [Probo](https://github.com/getprobo/probo) | A compliance platform for risk, controls, privacy, vendors and audits, with 270+ MCP tools | MIT | exports-to | A framework export after v0.3. A documented agent workflow that pairs Open LGRC answers with Probo records |
| [Comp AI Community Edition](https://github.com/trycompai/comp) | Compliance automation for SOC 2, ISO 27001, HIPAA and GDPR | AGPL-3.0 | differs | None planned |

### Legal informatics standards and vocabularies

| Initiative | What it models | License | Relationship to Open LGRC | Planned interop |
|---|---|---|---|---|
| [OASIS LegalRuleML Core 1.0](https://docs.oasis-open.org/legalruleml/legalruleml-core-spec/v1.0/os/legalruleml-core-spec-v1.0-os.html) (2021) | An XML interchange format for obligations, permissions, prohibitions and rights, override statements for defeasibility, and violations and reparations | OASIS Standard (license terms not checked) | aligns-with | Open LGRC's deontic and override semantics follow it. A lossy export of rules and override statements |
| [OASIS Akoma Ntoso 2.0 / AKN 3.1](https://www.oasis-open.org/standard/akoma-ntoso-version-2-0-part-2-specifications-of-akn-3-1/) (approved 2 October 2026) | XML markup and [FRBR identifiers](https://docs.oasis-open.org/legaldocml/akn-nc/v1.0/os/akn-nc-v1.0-os.html) for legislation and judgments, with element ids such as art_10__para_5 | OASIS Standard. The 2.0 schema files are CC BY 4.0 | aligns-with | Anchors carry Akoma Ntoso element ids and expression dates where a publisher serves Akoma Ntoso |
| [ELI](https://eur-lex.europa.eu/eli-register/eu_publications_office.html), [ECLI](https://eur-lex.europa.eu/legal-content/EN/TXT?uri=oj%3AJOC_2019_360_R_0001) and CELEX | Identifiers for legislation (with consolidated versions, subdivisions and change feeds), for case law and for EUR-Lex documents | EUR-Lex documents reusable under Decision 2011/833/EU. Consolidated texts CC BY 4.0, metadata CC0 ([legal notice](https://eur-lex.europa.eu/content/legal-notice/legal-notice.html)) | aligns-with | Typed identifiers on every source, subdivision anchors, and an amendment watch built on consolidated versions |
| [W3C Data Privacy Vocabulary 2.3](https://w3c.github.io/dpv/2.3/changelog) (February 2026) | A Community Group vocabulary (not a W3C Recommendation) for data-protection roles, legal bases, rules (permission, recommendation, obligation, prohibition, deterrence), locations and risks. Extensions cover the EU AI Act and 40+ jurisdictions | W3C Software and Document License | aligns-with | Mappings for actor roles, deontic types and jurisdictions, pinned to DPV 2.3. A proposed Israel legal extension |
| [W3C ODRL 2.2](https://www.w3.org/TR/odrl-model/) and the [proposed ODRL 3.0 working group](https://www.w3.org/2026/12/proposed-dppwg-charter.html) | A policy language for permissions, prohibitions and duties. A charter for version 3.0 is proposed, to start in January 2027 | W3C Recommendation | aligns-with | An ODRL profile for org-overlay exceptions. Conflict test cases if the group is chartered |

### Rules as code and obligation datasets

| Initiative | What it models | License | Relationship to Open LGRC | Planned interop |
|---|---|---|---|---|
| [AIPolicyTracker](https://aipolicytracker.org/open-data) | Open data on AI-policy instruments, obligations, deadlines and change events, with a read-only [MCP server](https://aipolicytracker.org/mcp). Its [own notes](https://aipolicytracker.org/llms.txt) say most records are not yet confirmed by a reviewer | Data CC BY 4.0, code Apache-2.0 | complements | Links from ai.* principles to its records, with attribution. Reuse of its provenance-field pattern |
| [Catala](https://github.com/CatalaLang/catala) | A programming language for statutes, with prioritized default logic | Apache-2.0 | complements | Catala programs as a sandboxed hook type for computable thresholds |
| [OpenFisca](https://github.com/openfisca/openfisca-core) | A rules-as-code and microsimulation engine for tax and benefit systems | AGPL-3.0 | complements | Calls over HTTP only, so its license terms stay outside the Apache-2.0 runtime |
| Open EU AI Act datasets, for example [SafeLegalAI eu-ai-act-structured](https://github.com/SafeLegalAI/eu-ai-act-structured) | Obligation lists for a single law. This example codes 677 obligations on the text as amended by Regulation (EU) 2026/1744 | This example: code Apache-2.0, data CC BY 4.0 | complements | Import adapters that create review candidates with attribution, instead of a new standalone AI Act list |

### Evidence, enforcement and agents

| Initiative | What it models | License | Relationship to Open LGRC | Planned interop |
|---|---|---|---|---|
| [CycloneDX 1.7](https://github.com/CycloneDX/specification), standardized as [ECMA-424](https://ecma-international.org/publications-and-standards/standards/ecma-424) 2nd edition | A bill-of-materials standard with attestations: standards, requirements, levels, claims and evidence | Apache-2.0 | exports-to | Each domain published as a CycloneDX standard, plus an attest command for claims and evidence |
| [OCSF 1.10](https://github.com/ocsf/ocsf-schema/releases/tag/1.10) | A security event schema with a Compliance Finding class for evaluation results | Apache-2.0 | aligns-with | A mapping from decision records to Compliance Finding, and an exporter |
| [in-toto attestation](https://github.com/in-toto/attestation) | Signed statements about software artifacts | Apache-2.0 | complements | Attestations for every released graph and schema bundle |
| [Open Policy Agent](https://github.com/open-policy-agent/opa) | A general-purpose policy engine and the Rego language | Apache-2.0 | complements | Policy hooks shipped as OPA bundles that carry the graph digest |
| [Model Context Protocol](https://modelcontextprotocol.io/specification/latest/changelog) | A protocol for AI agents to call tools, now under the Linux Foundation's [Agentic AI Foundation](https://blog.modelcontextprotocol.io/posts/2025-12-09-mcp-joins-agentic-ai-foundation) | Not checked | aligns-with | A read-only, deterministic evaluation server (`lgrc mcp`) |
| [OWASP Agent Control Standard 0.1.6](https://github.com/GenAI-Security-Project/agent-control-standard) | A wire format in which an agent asks a separate guardian before acting (allow, deny, ask or defer, and optionally modify), with signed, hash-chained answers | Code and schemas Apache-2.0, documentation CC BY-SA 4.0 | aligns-with | Decision records use the same dispositions and reason codes. Open LGRC supplies legal policy content to guardians |
| Legislation retrieval MCP servers: [GovInfo](https://www.govinfo.gov/features/mcp-public-preview), [i.AI Lex](https://github.com/i-dot-ai/lex), [legislation-mcp-ts](https://github.com/legislation/legislation-mcp-ts), [EUR-Lex MCP](https://github.com/cyanheads/eur-lex-mcp-server) | Search and retrieval of legislation, point-in-time versions and amendment relations | Varies: i.AI Lex MIT, legislation-mcp-ts OGL v3, EUR-Lex MCP Apache-2.0. GovInfo is a U.S. government service | complements | Optional adapters for anchor resolution and the amendment watch |
| [MITRE ATLAS](https://github.com/mitre-atlas/atlas-data) and the [OWASP LLM Top 10 2026](https://github.com/GenAI-Security-Project/GenAI-LLM-Top10) | Attack techniques and mitigations for AI systems, and a ranked list of risks in LLM applications | ATLAS data Apache-2.0. OWASP Top 10 CC BY-SA 4.0 | aligns-with | References by ID with a version pin. No CC BY-SA text in the library |

### Proprietary and source-available

| Initiative | What it models | License | Relationship to Open LGRC | Planned interop |
|---|---|---|---|---|
| Licensed regulatory-intelligence libraries, for example [CUBE](https://cube.global/resources/news/cube-completes-acquisition-of-thomson-reuters-regulatory-intelligence-and-oden-businesses) and [Archer with Compliance.ai](https://www.archerirm.com/press-releases/archer-acquires-compliance.ai-to-drive-ai-powered-regulatory-compliance-and-risk-management) | Regulatory-change and obligation feeds that GRC platforms license | Proprietary | differs | None. Open LGRC offers an open format and openly licensed records for selected laws, and does not compete on breadth |
| [OpenGRC](https://github.com/LeeMangold/OpenGRC/blob/main/LICENSE.txt) and [VerifyWise](https://github.com/verifywise-ai/verifywise/blob/develop/LICENSE.md) | GRC and AI-governance applications | Elastic License 2.0, and the VerifyWise Community and Evaluation License 1.2. Both are source-available, not OSI-approved open source | differs | None |

## Closest neighbors

### OpenSSF Gemara

Gemara overlaps with Open LGRC more than any other project. Its guidance catalog has a Regulation type, and its policy schema defines scope dimensions such as technologies, geographies and user groups. It publishes mapping documents with a 1 to 10 strength and a confidence level, it runs its own MCP server, and it also uses the word "principle". On the main branch, the guidance, principle, policy and mapping-document schemas are marked experimental.

Its guidance schema has no case-law type, authority level, per-provision effective or amended dates, anchor hashes or structured jurisdiction. Applicability values must point to groups defined in each document's metadata, so they cannot express a legal applicability test. The two projects also use "principle" differently: in Gemara it is a value or tenet, while in Open LGRC it is a deontic rule with conditions for when it applies.

We plan to export to Gemara and to propose legal-source fields upstream, rather than maintain a parallel model.

### AIPolicyTracker

AIPolicyTracker publishes open data on AI-policy instruments, obligations, deadlines and change events. As of 11 December 2026 it had 259 jurisdictions, 373 instruments, 129 obligations and 1,079 change events. It also runs a read-only MCP server whose tools report which deadlines bind an organization, with each record's official source and review status. Its own notes say that a reviewer has not yet confirmed most records.

Open LGRC differs in four ways:

- It covers more than AI policy.
- It models conflicts, non-waivable floors and private overlays.
- A record can only become stable after a qualified reviewer approves it.
- It links to AIPolicyTracker records instead of duplicating them.

### CISO Assistant

CISO Assistant has article-level libraries for laws such as the GDPR and the EU AI Act, mapping sets between frameworks, and an MCP server with 80+ tools. Its libraries are AGPLv3. Open LGRC will publish original libraries in CISO Assistant's format and reference its node URNs, without copying its library text.

### Secure Controls Framework

SCF maps many laws to one common control set, which overlaps with our crosswalks. Its CC BY-ND 4.0 license and its EULA forbid distributing derivatives, including derivatives generated with AI, without a commercial license. Open LGRC does not import SCF content.

### Catala, OpenFisca and LegalRuleML

Catala and OpenFisca make statutes computable, mainly for tax and benefits. LegalRuleML standardizes how deontic rules and their overrides are exchanged. Open LGRC focuses on the compliance obligations of organizations. It follows LegalRuleML semantics for deontic rules and overrides, and it can call Catala or OpenFisca programs as hooks.

### Open EU AI Act datasets

At least five open EU AI Act obligation datasets appeared in 2026. We checked [SafeLegalAI](https://github.com/SafeLegalAI/eu-ai-act-structured), [elevate-qcs](https://github.com/elevate-qcs/eu-ai-act-requirements), an [Oriq dataset on data.gouv.fr](https://www.data.gouv.fr/datasets/referentiel-ia-act-echeances-obligations-et-sanctions-du-reglement-europeen-sur-lia), [olon-standards](https://github.com/olon-standards), and [one dataset](https://github.com/Kroniquedubaboo/eu-ai-act-obligation-evidence-dataset) whose README says it was archived on 27 October 2026. Open LGRC will not publish another standalone AI Act list. It will provide import adapters, with attribution, and add applicability across laws and conflict handling on top.

### Proprietary regulatory intelligence

Large obligation libraries are licensed products, and GRC platforms consume them as feeds. For example, [ServiceNow Regulatory Change Management](https://www.servicenow.com/docs/r/governance-risk-compliance/regulatory-change-management-service-portal/using-rcm.html) integrates Thomson Reuters Regulatory Intelligence (now part of CUBE) and LexisNexis. Open LGRC does not compete on breadth. It provides an open format and openly licensed records for selected laws.

## Mapping semantics

[NIST IR 8477](https://nvlpubs.nist.gov/nistpubs/ir/2024/NIST.IR.8477.pdf) defines four relationship styles for mappings between documents: concept crosswalk, supportive, set theory and structural. Custom styles are allowed. The projects above each use one of these styles:

- OSCAL's control-mapping model uses set-theory relationships and distinguishes equal-to from equivalent-to.
- [Gemara mapping documents](https://github.com/gemaraproj/gemara/blob/main/mappingdocument.cue) use supportive-style relationships, with a strength from 1 to 10 and a confidence level.
- CISO Assistant mapping sets record a relationship, a rationale and a strength.

Open LGRC's crosswalk schema records the style, relationship, rationale, strength, confidence and provenance. Each export then keeps whatever its target format can express.

## Licensing boundaries

The Open LGRC repository holds only material we can redistribute under its licenses. The following are kept out, or referenced by identifier only:

- **SCF content.** CC BY-ND 4.0, and its EULA bars AI-generated derivatives. Distributing derivatives needs a [commercial license](https://securecontrolsframework.com/commercial-license): Tier 1 costs $25,000 a year. Tier 2 costs $50,000 to $500,000 a year and requires RPO or ASP status.
- **ISO/IEC standards.** ISO [reserves its text and data mining rights](https://www.iso.org/glossary-for-iso-3166.html). We cite standard and clause numbers only.
- **AGPL code and content.** CISO Assistant libraries (AGPLv3) and OpenFisca (AGPL-3.0) are referenced or called, never copied into the repository.
- **OWASP Top 10 lists.** These are CC BY-SA 4.0 and are referenced by identifier.
- **Non-commercial datasets.** The [CSET AGORA Zenodo record](https://zenodo.org/records/14499135) (CC BY-NC 4.0) and [Digital Policy Alert](https://digitalpolicyalert.org/ai-governance) website content (CC BY-NC 4.0) are linked only.
- **SALI LMSS.** The [SALI standard](https://sali.org/explore-the-standard) is CC BY-ND and is linked only.

Official texts can be reused, under conditions that depend on the publisher:

- **EU.** Legal documents can be reused under [Commission Decision 2011/833/EU](https://eur-lex.europa.eu/eli/dec/2011/833) with acknowledgment of the source. EUR-Lex consolidated texts are CC BY 4.0.
- **UK.** Legislation is available under the [Open Government Licence v3.0](https://legislation.github.io/data-documentation/reuse-licence.html).
- **US.** Federal works have no copyright under [17 U.S.C. 105](https://uscode.house.gov/us/usc/t17/s105).
- **Israel.** Statutes, regulations and judgments have no copyright under section 6 of the [Copyright Act 2007](https://www.wipo.int/wipolex/en/text/202010).

Regulator guidance can carry its own copyright. Until its terms are checked, we link to it and summarize it.

## Not verified on 18 December 2026

- The license terms of the OASIS LegalRuleML specification and of the MCP specification.
- Whether the Gemara maintainers will accept legal-source fields.
- Whether OWASP OpenCRE accepts legal obligations as common requirements.
- Whether the SCF Council treats an ID-only crosswalk as a derivative.
- Whether the W3C Advisory Committee approves the proposed Digital Policy Platform Working Group (ODRL 3.0). The proposed charter gives two different start dates.
- The licenses of legislation MCP servers other than those listed, and any claim about proprietary vendors beyond the cited announcements.
- Whether any project not listed here already combines all the elements in "What Open LGRC covers". This page reports only the projects we checked.

## Keeping this page current

Re-check every row before each release and update the check date. Remove any claim that can no longer be confirmed at its source.

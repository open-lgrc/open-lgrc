# Architecture

Open LGRC turns legal obligations into versioned, testable records that people, tools and AI agents can evaluate the same way every time. It has four layers.

```mermaid
flowchart TB
  subgraph CORE["Public knowledge core (library/, taxonomy/)"]
    RESU["RESU: sources\nofficial texts, anchors, status, watch feeds"]
    PRINCI["Princi: principles\nrules, applicability, controls, floors"]
    CONF["_conflicts: conflicts\nprioritized resolution paths"]
    TAX["Taxonomies\ntriggers, jurisdictions, metrics"]
    PRINCI -->|grounded_in| RESU
    CONF -->|principles_in_tension| PRINCI
    TAX -.->|vocabulary| PRINCI
    TAX -.->|vocabulary| CONF
  end
  CORE -->|lgrc build| GRAPH[("dist/lgrc-graph.json\ncontent-derived UUIDv5 identities")]
  OVL["Private overlay (per organization)\njurisdictions, systems, appetite, exceptions"] --> ENGINE
  GRAPH --> ENGINE["Engine: evaluate(context)"]
  ENGINE --> CLI["lgrc CLI"]
  ENGINE --> MCP["MCP tools for AI agents"]
  ENGINE --> EVALS["Golden evals (CI)"]
  HOOKS["Policy hooks\nOPA Rego, Semgrep"] -.->|rule hashes fold into identities| GRAPH
```

1. **Knowledge core.** Public YAML records: sources, principles and conflicts, plus shared vocabularies. Each record type has a JSON Schema in [`schemas/`](../schemas/).
2. **Compilation.** `lgrc build` validates everything and writes a single compiled graph. Validation fails closed: anything it cannot verify is an error, never a silent skip.
3. **Overlays.** Each organization keeps a private overlay that states where it operates, which systems it runs, how much risk it accepts per domain, and which waivable controls it has formally excepted.
4. **Runtime.** A pure evaluation engine answers "what applies to this context?" for the CLI, the golden evals and the MCP tools. Policy hooks connect principles to code and infrastructure checks.

The component names Princi, RESU and `_conflicts` come from the project's original design blueprint.

## Sources (RESU)

A source card describes one official legal text. Sources are grouped in five tiers:

| Tier | `type` | `authority_level` | Examples |
|---|---|---|---|
| 1. Primary legislation | `legislation` | `binding` | GDPR, EU AI Act, Israel's Protection of Privacy Law |
| 2. Binding regulations and orders | `regulation` | `binding` | Implementing regulations, sector rules |
| 3. Case law | `case-law` | `binding` or `persuasive` | Court judgments, identified by ECLI where available |
| 4. Regulatory guidance | `guidance` | `persuasive` | Supervisory authority guidelines and FAQs |
| 5. Standards and best practices | `standard` | `standard` or `best_practice` | NIST frameworks |

Each card records the issuer, jurisdiction, canonical URL, which language versions are authoritative, the dates it took effect, its status (`proposed`, `enacted`, `in_force`, `amended`, `repealed`, `superseded`), and **anchors**: the specific articles or sections principles cite, each with its own effective and last-amended dates.

A **watch feed** says how to detect that the official text changed: a hash of a page section, a PDF, an Atom or RSS feed, an API, or `manual`. `verification` records who is accountable for the card and how it was checked (`ai_assisted_draft`, `maintainer_review`, `qualified_review`).

## Principles (Princi)

A principle states one obligation, prohibition, permission or right (`rule.deontic`) and everything needed to decide when it applies and what to do about it. Every principle belongs to one of six domains, and its id starts with the domain's prefix:

| Domain | Prefix |
|---|---|
| Privacy | `priv.` |
| AI governance | `ai.` |
| Intellectual property | `ip.` |
| Commercial | `comm.` |
| Corporate | `corp.` |
| Ethics, trade and sanctions | `ets.` |

**Applicability** combines:

- `jurisdictions`, expanded through the hierarchy in `taxonomy/jurisdictions.yaml` (for example DE belongs to the EU and the EEA, and US-CA belongs to the US);
- `required_nexus`: which connection to the jurisdiction triggers the rule (corporate establishment, customer markets, compute regions, or any);
- `transfer_scope` for rules that apply only to outbound data flows;
- `actor_roles` (controller, processor, AI provider, exporter and others);
- `conditions` over activity triggers (`all_of`, `any_of`, `none_of`), with optional alternative groups;
- numeric `thresholds` over metrics such as headcount, authorized users or sanctioned ownership;
- AI risk tiers, for AI-specific rules.

**Grounding.** `grounded_in` cites sources and anchors with a relation: `mandates`, `interprets`, `implements` or `recommends`. Every non-global jurisdiction a principle claims must be covered by a binding or persuasive source; a voluntary standard alone cannot establish what a country's law requires.

**Counsel** lists controls in three layers: technological, organizational and legal/contractual. Each control has an id, an owner role, effort, maturity-tiered guidance (startup, growth, enterprise) and the evidence an auditor would inspect. `waivable: false` marks statutory floors that no organization can except.

**Interpretations.** Where the law is unsettled (`consensus: evolving` or `contested`), a principle gives conservative and balanced readings, and optionally a pragmatic one. Settled rules need none: the compiler copies the summary to every appetite. If an unsettled rule gives no pragmatic reading, the compiler marks it `pragmatic_capped_at_balanced`, and consumers must use the balanced reading for a pragmatic appetite.

## Conflicts (`_conflicts`)

Some principles pull in opposite directions, for example data minimization under the GDPR and bias detection under Article 10(5) of the EU AI Act. A conflict record names the principles in tension, an optional trigger guard, the legal reasoning (`precedence_logic`), and ordered **resolution paths**. Each path has a priority, the jurisdictions and risk appetites it covers, a resolution mode (override, synthesized carve-out, geographic partition, conditional hold with escalation, concurrent bounded compliance), and the safeguards it requires.

## Overlays

An overlay is an organization's private profile, in the spirit of an OSCAL profile. It lists active jurisdictions and nexus, directed data flows, systems with their own roles and AI risk tier, the default risk appetite and per-domain overrides, mappings from library controls to internal implementations, and approved exceptions.

An exception can waive only a `waivable: true` control. It is pinned to the UUID of the principle version that was approved, and it expires. When the principle or the law it cites changes, the UUID changes and the exception no longer applies until someone re-approves it.

## Evaluation semantics

`evaluate(graph, context, overlay, system_id)` is deterministic: the same inputs always give the same output. When the engine cannot tell what a context means, it refuses to answer rather than guess.

**Input checks.** A context is rejected, with every problem listed, if it names an unknown trigger, actor role, metric, nexus kind, domain, risk appetite or AI risk tier (the error lists the valid or closest names), gives a metric that is not a finite number or falls below the metric's minimum, has an invalid `as_of_date`, or uses a jurisdiction code that is neither an ISO 3166 code nor a bloc defined in `taxonomy/jurisdictions.yaml`. Known aliases are accepted and reported in `jurisdiction_notices`: `UK` becomes `GB` and `EL` becomes `GR`. A `system_id` must name a system in the overlay; that system's roles, nexus and AI risk tier then replace the context's.

**Risk appetite.** For each domain, the effective appetite is the most conservative of what the context states and what the overlay declares. A context can make an answer stricter than the organization's policy, never looser. When neither states an appetite, it is conservative. The result reports the appetite used for every domain in `effective_appetites`.

For each active principle, in id order:

1. **Jurisdiction and nexus.** With `required_nexus: [any]`, the principle is a candidate if any context jurisdiction or nexus code falls under its jurisdictions. With specific nexus kinds, only codes supplied under those kinds count. If those kinds were not supplied at all, but the context touches the principle's jurisdictions, the principle is kept as undetermined and listed in `unknown_nexus_principles` with the missing kinds. It is not dropped.
2. **Transfer scope.** If the principle is limited to outbound transfers, at least one data flow must leave one of its jurisdictions. Without flows in the context, the overlay's flows are used.
3. **Roles and AI tier.** If the principle lists actor roles, at least one context role must be among them; the AI risk tier must match if the principle names tiers.
4. **Conditions.** The trigger conditions, or one of the alternative groups, must hold.
5. **In force.** At least one mandating source (or any source, if none mandates) must be in force on `as_of_date`, including the effective dates of the cited anchors.
6. **Thresholds.** Each threshold is true, false or unknown. False excludes the principle. Unknown, because a metric was not supplied, puts it in `unknown_threshold_principles` with the missing metrics.

An undetermined principle is not reported as matched and adds no controls. `needs_more_information` is then true, so the caller knows the answer is incomplete and what to supply.

For each matched principle, its controls are required, except controls the overlay validly waived. The overlay can waive a control only if it is `waivable`, the exception was approved for the principle's current UUID, and the exception has not expired on `as_of_date`. Every exception that does not apply is listed in `exception_warnings` with the reason.

Then, for each conflict whose trigger guard holds:

- if some of its principles are undetermined and the rest matched, the conflict is listed in `potential_conflicts` and is not resolved;
- if all of its principles matched, the **effective appetite** is the most conservative appetite among the domains involved;
- resolution paths are tried in priority order; with `first_match`, the first matching path wins;
- the selected paths' safeguards become required controls;
- **escalation is required** when no path matches, when a `conditional_hold_with_escalation` path is selected, or when the effective appetite is conservative. An unresolved conflict always goes to a person.

The result lists matched principles with their UUIDs and review status, undetermined principles with what is missing, matched and potential conflicts with the selected paths, the effective appetites, required and waived controls, exceptions that were not applied and why, citations with URLs, and whether escalation is required. It carries the digest of the graph it came from and these notices:

- `jurisdiction_notices`: aliases that were normalized, and every context jurisdiction that no principle in the graph covers. An empty result for such a jurisdiction does not mean there are no obligations there; it means the library has nothing on it yet.
- `translation_notices`: cited sources that list an unofficial translation, which is not legally binding.
- `source_drift_warnings`: cited sources whose watch reported a change (`drift`) or a failed check (`watch_error`).
- `review_warnings`: principles and conflicts whose `next_review_due` date, and sources whose next watch check, fell before the evaluation date.
- `principle_review`: for each matched or undetermined principle, its maturity, review method and whether it was drafted with AI assistance. `verified` is true only for a `stable` principle with a qualified legal review.

## Identity and drift

Each compiled principle gets a UUIDv5 computed over its normative content: applicability, rule, grounding, controls and policy checks. The SHA-256 of every referenced hook rule and the content hash of every mandated anchor are folded in, and set-like lists are sorted first, so reordering a list does not change the identity but changing a rule, a hook or the cited law does.

## Golden evals

An eval is a realistic scenario with the exact expected outcome. Evals run on every build, so a change that alters a legal outcome fails CI until the expected outcome is updated on purpose.

## Interfaces

- **CLI.** `lgrc validate`, `build`, `check`, `evaluate`, `diff`, `freshness` and `new`.
- **MCP server** (`lgrc mcp`, optional `mcp` extra). Read-only tools that let AI agents evaluate a context and look up principles, sources and conflicts. Every answer carries the graph digest and the review status of what it cites. See [mcp.md](mcp.md).
- **Source watch** (`lgrc watch`, optional `watch` extra). Fetches each source's watch feed, canonicalizes it and compares the hash with the recorded one, so a change in the official text is flagged for review. See [watch-canonicalization.md](spec/watch-canonicalization.md).
- **OSCAL export** (`lgrc export oscal-catalog`). Writes the library as an OSCAL catalog so GRC tools that read OSCAL can import it. See [oscal.md](interop/oscal.md).

## Supply-chain guards

The compiler rejects symlinks, duplicate YAML keys, files with unexpected extensions, file names that differ from record ids, unfinished `TODO` scaffolds, hook rules that use network or host builtins, Semgrep autofix directives, and regular expressions prone to catastrophic backtracking. Jurisdiction codes in library records must be canonical: an alias such as `UK` or a bloc missing from the taxonomy is an error. A safeguard defined differently in two resolution paths, and a control or safeguard id that reuses a principle or conflict id, are errors too. Source URLs must be HTTPS and cannot be IP literals or `localhost`. CI compiles both sides of a pull request and lists every jurisdiction whose outcome may change.

## Repository layout

```text
schemas/            JSON Schemas (Draft 2020-12) for every record type and the MCP and audit contracts
taxonomy/           triggers, jurisdiction hierarchy, metrics
library/sources/    source cards (RESU)
library/principles/ principles (Princi)
library/conflicts/  conflicts (_conflicts)
examples/overlays/  example organization overlay
evals/              golden scenarios
runtime/hooks/      policy-hook rules and the OPA capability allowlist
src/open_lgrc/      reference implementation and the lgrc CLI
tests/              red-team guards and unit tests
dist/               the committed compiled graph
docs/               architecture, specification notes, decision records
```

## Lineage

Specification version 0.1 is the first public draft. It derives from internal design iteration 3.2, which defined the RESU, Princi and `_conflicts` model, the fail-closed validator and the golden-eval approach.

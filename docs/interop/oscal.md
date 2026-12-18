# OSCAL catalog export

`lgrc export oscal-catalog` writes a compiled Open LGRC graph as an
[OSCAL](https://pages.nist.gov/OSCAL/) catalog in JSON. OSCAL is NIST's open format for control
catalogs, profiles, component definitions, system security plans and assessment results. With the
export, a tool that reads OSCAL can reference Open LGRC principles, counsel controls, conflict
safeguards and legal sources by stable identifiers.

The export targets OSCAL 1.2.3, the latest release when the exporter was written. The test suite
validates it against the official catalog JSON schema of that release, which is kept in
`tests/fixtures/oscal/` together with its provenance.

## Usage

```sh
lgrc export oscal-catalog
lgrc export oscal-catalog --graph dist/lgrc-graph.json --output dist/oscal/open-lgrc-catalog.json
```

The second line spells out the defaults. Relative paths are resolved from the current directory.
If the graph file does not exist yet, run `lgrc build --reference-date YYYY-MM-DD` first.

The command exits with 0 on success. Every refusal prints the reason to standard error after
`FAILED:`, exits with 2 and writes nothing, not even a directory: a missing or unreadable graph
file, a file that is not valid JSON, input that is not a compiled Open LGRC 0.1 graph (see
"Input"), a graph that would give invalid or ambiguous OSCAL (see "Guarantees"), an `--output`
that is a directory or the graph file itself, and a failed write.

The command builds the whole catalog before it writes anything. Then it creates the missing
directories of the output path and writes the catalog to a temporary file with a short name of its
own, `.lgrc-<16 hex digits>.tmp`, in the output directory. The temporary file is renamed over the
output path, so no reader ever sees a partial catalog, and any file name that the file system
accepts can be the output. If the write fails, the temporary file and the directories that the
command created are removed; a directory that was there before is kept. A symlink at the output
path is replaced by the catalog, not followed.

## Input

The exporter reads compiled Open LGRC 0.1 graphs, the files that `lgrc build` writes. It refuses
anything else instead of exporting a partial or empty catalog:

- a JSON value that is not an object, or an object without `schema_version`;
- a graph whose `schema_version` is not `0.1`;
- a graph without the `sources`, `principles` or `conflicts` section, or with no principles;
- a record that lacks a field the export reads or has one of the wrong type, for example a
  `jurisdictions` string instead of a list or a `waivable` flag that is missing or not `true` or
  `false`;
- a value outside the 0.1 vocabulary where the export depends on it: domains, record statuses,
  nexus kinds, transfer scopes, AI risk tiers, threshold operators, grounding relations,
  evaluation strategies, resolution modes, risk appetites, source types and source statuses;
- an id that does not follow the 0.1 id pattern or differs from the key the graph files it under;
- an impossible date, and the non-standard JSON constants `NaN` and `Infinity`;
- a reference to a principle, a source or a provision (anchor) that is not in the graph;
- a `reference_date` that OSCAL 1.2.3 cannot write as a timestamp (see below).

Every check on a record's fields is also a constraint of the 0.1 content schemas in `schemas/`,
or covers a field that `lgrc build` always adds (`uuid`, `schema_version`, `_compiled`); the test
suite compares the checks with the schemas. Two refusals go further on purpose. A threshold value,
at the top level or in a group of `any_of_groups`, must be a finite number. The schemas say only
`number`; the compiler refuses NaN and infinities as well, so this check matters for a graph that
`lgrc build` did not write. And the reference date must be one that OSCAL can write as a timestamp.

`metadata.last-modified` is the reference date at `T00:00:00Z`. The date-time pattern of the
official OSCAL 1.2.3 schema accepts only the years 1900 to 2999, and no 29 February from 1900 to
1999: its leap-year rule accepts 2000-02-29 and 2004-02-29, but not 1996-02-29. The exporter
refuses exactly the dates that the pattern refuses, with a message that names the rule:

```text
FAILED: the reference_date '1996-02-29' cannot be written as an OSCAL timestamp: the date-time pattern of the OSCAL 1.2.3 schema accepts no 29 February in the years 1900 to 1999. Rebuild the graph with another reference date (`lgrc build --reference-date YYYY-MM-DD`).
```

The test suite checks every date from 1900-01-01 to 2999-12-31 against the vendored pattern.

## Guarantees

- The output validates against the official OSCAL 1.2.3 catalog JSON schema. The tests read the
  schema's regular expressions as ECMA-262 defines them, as JSON Schema requires, and check its
  formats `date-time`, `uri` and `uri-reference` against RFC 3339 and RFC 3986. To keep that true
  for every graph, the exporter collapses white space in single-line fields, writes source URLs as
  URIs and refuses text that cannot be written as UTF-8 (see "What the export loses").
- Three OSCAL rules that the JSON schema cannot express are tested as well. Ids are unique across
  groups, controls and parts (metaschema index `oscal-catalog-groups-controls-parts`). Every
  control has a `statement` part (`oscal-catalog-control-require-statement-when-appropriate`).
  Every `rel: reference` link with a `#` href points to a back-matter resource
  (`oscal-metadata-link-reference-index-back-matter-resource`), and every other `#` link points to
  a control in the catalog. Every id and class is an OSCAL token.
- With the same version of Open LGRC, the same graph file always gives byte-identical output.
  Nothing depends on the clock: `metadata.last-modified` is the graph's `reference_date` at
  `T00:00:00Z`. The file is written as bytes, without platform newline translation.
- `metadata.version` is the reference date, a `+` and the first 12 hex digits of the SHA-256 of
  the catalog's content, so it reads `2026-12-18+` and 12 hex digits for the committed graph. Two
  exports with the same reference date but different content therefore have different versions.
- The metadata property `graph-digest` is the SHA-256 of the graph file, the same value that
  `lgrc evaluate` reports as `graph_digest`. An evaluation result and a catalog with the same
  digest describe the same knowledge base.
- The command refuses, and writes nothing, when the graph would give invalid or ambiguous OSCAL:
  two objects with the same id, an id that cannot be written as an OSCAL token, a safeguard
  defined differently in two resolution paths, or a source URL that is not a valid URI even after
  percent-encoding.

## Identifiers

Open LGRC ids are kept as OSCAL ids. A principle control has the principle id, a counsel control
its `control_id`, a conflict control the conflict id and a safeguard control its `safeguard_id`.
The ids that the engine lists in `required_controls` therefore resolve to controls in the catalog,
and an OSCAL profile can select them by id. The one exception is an id that needs the prefix
described next; its control carries the engine's id in `alt-identifier`.

OSCAL ids are tokens, which must start with a letter or `_`. Principle and conflict ids always
do. A `control_id` or `safeguard_id` may start with a digit or a hyphen; such an id is prefixed
with `lgrc_` (`9th.control` becomes `lgrc_9th.control`) and the control keeps the original in an
OSCAL `alt-identifier` property. Open LGRC ids never contain `_`, so a prefixed id cannot collide
with another Open LGRC id.

Part ids are the id of their control followed by a suffix:

| Suffix | Part |
|---|---|
| `_smt` | statement |
| `_smt.<n>` | item of the statement, numbered from 1 |
| `_gdn` | guidance |
| `_gdn.<appetite>` | interpretation under one risk appetite |
| `_gdn.<tier>` | implementation at one organization tier |
| `_ovw` | overview of a conflict; the `conflicts` group's overview is `conflicts_ovw` |
| `_applicability` | applicability of a principle |
| `_asm-examine` | assessment method |
| `_asm-examine.objects` | its assessment objects |
| `_path.<path_id>` | resolution path |
| `_path.<path_id>.approach` | recommended approach of the path |
| `_path.<path_id>.residual-risk` | residual risk of the path |
| `_path.<path_id>.fallback` | fallback of the path if its safeguards are not met |

Every UUID is a UUIDv5 under the Open LGRC namespace (`OPEN_LGRC_NAMESPACE` in `constants.py`):

- The catalog `uuid` is derived from the same SHA-256 of the catalog's content as
  `metadata.version`; the hash leaves out those two fields. OSCAL declares this UUID
  `change-on-write`. Deriving it from the content gives a new UUID whenever the exported content
  changes, and the same UUID when an unchanged graph is exported again, so the output stays
  reproducible.
- A back-matter resource `uuid` is derived from the source id alone (`oscal-resource:<source_id>`).
  A source keeps its resource UUID across exports, so references to it from other OSCAL documents
  stay valid.
- The Open LGRC UUIDs of principles and conflicts are exported as the `principle-uuid` and
  `conflict-uuid` properties. They change when the record's normative content changes; a
  principle's UUID also changes when a hook rule it references or the legal text it mandates
  changes. Overlay exceptions pin these UUIDs, and an OSCAL consumer can pin them the same way to
  notice that a rule changed.

## Namespace

Every Open LGRC property and part name is qualified with `ns: urn:open-lgrc:ns:oscal`. The
namespace is a URN, so it does not depend on where the project is hosted, like the URN ids of the
Open LGRC schemas (ADR 0002). It is an identifier and is not fetched. It is stable: OSCAL
consumers key on a property's namespace and name, so it will not change.

Names without `ns` are OSCAL's own: the control properties `status` and `alt-identifier`, the
resource property `type`, and the parts `statement`, `item`, `guidance`, `overview`,
`assessment-method` and `assessment-objects`. The assessment `method` property is in the NIST RMF
namespace `http://csrc.nist.gov/ns/rmf`, because OSCAL 1.2.3 deprecates `method` in its own
namespace in favor of that one.

## License

The catalog is licensed under CC BY 4.0, like the compiled graph it is made from (`dist/` in
`REUSE.toml`, see ADR 6). The attribution is "Open LGRC contributors,
https://github.com/open-lgrc/open-lgrc". The source records that the back-matter resources describe
are also published under CC0 1.0 in that repository.

The catalog states this in its metadata:

- `metadata.links` holds one link with `rel: license`, the `href`
  `https://creativecommons.org/licenses/by/4.0/` and the text
  `CC BY 4.0. Credit: Open LGRC contributors, https://github.com/open-lgrc/open-lgrc`. `license` is
  the relation that the IANA link relations registry defines for a license (RFC 4946). For
  metadata links, the OSCAL 1.2.3 metaschema lists the values `canonical`, `alternate`,
  `latest-version`, `predecessor-version` and `successor-version` and allows others
  (`allow-other="yes"`), and the JSON schema accepts any token as `rel`.
- The last paragraph of `metadata.remarks` states the license, the attribution and the CC0
  dedication of the source records.

OSCAL metadata has no license field of its own, and the export adds none: the schema refuses
fields it does not define.

## Mapping

### Catalog and metadata

| Open LGRC | OSCAL |
|---|---|
| Compiled graph | `catalog` |
| `reference_date` | `metadata.last-modified` (`<date>T00:00:00Z`), the start of `metadata.version`, and property `reference-date` |
| Content of the export | the rest of `metadata.version` (`+` and 12 hex digits of its SHA-256) and the catalog `uuid` |
| `schema_version` | property `open-lgrc-schema-version` |
| SHA-256 of the graph file | property `graph-digest` |
| Exporter version | property `generator` |
| Content license | `metadata.links` with `rel: license`, and the last paragraph of `metadata.remarks` (see "License") |
| (fixed) | `metadata.oscal-version` is `1.2.3` |

### Domains and principles

| Open LGRC | OSCAL |
|---|---|
| Domain | `group` with `class: domain` and the domain as id. Groups follow the specification's domain order; a domain without principles has no group. |
| Principle | `control` with `class: principle`, the principle id and its `title` |
| `uuid` | property `principle-uuid` |
| `domain`, `version`, `status`, `maturity`, `consensus` | properties with the same names (`status` defaults to `active` and `maturity` to `community`) |
| `status: draft` | also the OSCAL property `status: experimental`, on the principle and its counsel controls |
| `status: deprecated` | also the OSCAL property `status: withdrawn`, because the engine never evaluates it |
| `rule.deontic` | property `deontic` |
| `rule.summary` | `statement` part |
| `rule.non_negotiables` | `item` parts of the statement with `class: non-negotiable`, in order |
| `rule.interpretations` | `guidance` part with one `interpretation` part per risk appetite (`class` is the appetite) |
| `rule.interpretations_grounding` | `rel: reference` links on the matching `interpretation` part |
| `applicability.jurisdictions` | one `jurisdiction` property per code |
| `applicability` | `applicability` part, as prose (see "Applicability") |
| `grounded_in` | one `rel: reference` link per entry to the source's resource, with the text `<relation>: <ref>`, for example `mandates: Art. 5(1)(b), Art. 5(1)(c)`. The catalog links every entry; `lgrc evaluate` checks and cites only the entries relevant to the codes that matched (see "Applicability"). |
| `relationships.depends_on` | `rel: required` link to the other principle |
| `relationships.enables` | `rel: related` link with the text `enables` |
| Membership in a conflict | `rel: related` link to the conflict control |
| `risk_profile` | properties `severity`, `enforcement-priority` and `statutory-penalty-ceiling` |
| `provenance.ai_assisted` | property `ai-assisted` (`true` or `false`) |
| `review.method`, `review.reviewed_at` | properties `review-method` and `reviewed-at` |
| `lifecycle` | properties `last-verified`, `next-review-due` and `volatility` |
| Review status on the reference date (`_compiled.ttl_status`) | property `review-status`: `fresh`, or `overdue` when `next_review_due` had passed |

### Applicability

The `applicability` part of a principle describes, as Markdown, how `lgrc evaluate` decides
whether the principle applies to a context. OSCAL tools cannot evaluate it. It follows the engine:

- The engine evaluates only active principles. The part of a draft or deprecated principle says
  that the engine skips it.
- Jurisdictions. A context code falls under the principle's jurisdictions when one of them is the
  code itself, the code's country, a bloc that contains the code or its country, or GLOBAL. Every
  ISO 3166-2 subdivision belongs to its country, whatever the country: DE-BY falls under DE, the
  EU and the EEA, and US-CA under US. A bloc falls under every bloc that contains all of its
  members, as the EU under the EEA. A country does not fall under its own subdivisions: US does
  not fall under a principle scoped only to US-CA.
- Nexus. With `required_nexus: [any]`, a jurisdiction or nexus code of the context must fall under
  the principle's jurisdictions. With specific nexus kinds, only nexus codes of those kinds count.
  If none of them falls under the principle's jurisdictions, but the context lacks one of the
  required kinds and one of its codes falls under them, the principle is undetermined and reported
  in `unknown_nexus_principles`, not dropped. The codes that fall under the principle's
  jurisdictions are its matched codes: among the codes of the required kinds, or among all
  context codes with `[any]` and when the nexus is undetermined.
- Transfer scope, actor roles, AI risk tiers and triggers (`all_of`, `any_of`, `none_of`). A
  transfer scope other than `any` requires a data flow that starts at a code under the principle's
  jurisdictions and ends at a different code. The engine does not check whether a destination is
  restricted, and a flow between two codes of one country, such as DE-BY to DE, counts.
- Groups. When the principle has `any_of_groups`, at least one group must hold as well as the
  triggers. A group holds when its trigger lists hold and its own thresholds, if any, hold. The
  part lists the groups, and the thresholds in each, in the order used to compute the principle's
  UUID, so their order in the record does not change the export.
- Thresholds have three values: unknown when the context does not supply the metric, false when
  the supplied metric fails the threshold, and true otherwise. A list of thresholds is false if one
  is false, else unknown if one is unknown, else true. A group is false if its triggers do not
  hold, else it takes the value of its thresholds. The groups together are true if one is true,
  else unknown if one is unknown, else false. If the triggers hold and neither the groups nor the
  thresholds are false, but one of them is unknown, the principle is undetermined and reported in
  `unknown_threshold_principles` with the missing metrics of the unknown parts.
- In force. The engine checks only the groundings relevant to the matched codes: those whose
  source's jurisdiction a matched code falls under, and those that implement or recommend a source
  with the authority level `standard` or `best_practice`, whatever its jurisdiction. Of these it
  checks the ones with the relation `mandates`, or all of them if none has that relation. If no
  grounding is relevant, it checks all groundings in the same way and adds a notice to
  `jurisdiction_notices`. A grounding is in force when its source's status is `in_force`,
  `amended` or `current` (the current version of a guidance document or a standard) and the
  evaluation date is neither before the grounding's start date nor after the source's
  `sunset_date`. The start date is the later of the source's `effective_from` and the
  `effective_date` of every provision (anchor) the grounding cites; a provision without one uses
  `effective_from`. The part lists every grounding with its relation, the jurisdiction it is
  relevant to (every matched code for GLOBAL and for a voluntary framework), its source's status,
  its start date with the dates it is the later of, and the sunset date. A source's `phased_dates`
  are listed in its resource's remarks for information; the engine does not evaluate them.
- Upcoming. When every condition holds except the in-force check, the engine lists the principle in
  `upcoming_principles` if a grounding it checks takes effect later: one whose source's status is
  `in_force`, `amended`, `current` or `enacted`, whose start date is after the evaluation date,
  and whose source's sunset date, if any, is not before that start date. `applies_from` is the
  earliest such start date. A principle can be upcoming with an undetermined nexus or threshold;
  its entry then has `needs_more_information: true`. An upcoming principle does not apply yet and
  adds no controls. Without such a grounding, the principle is left out.

A principle is undetermined only when every other condition holds, including the in-force check;
the engine then sets `needs_more_information`. `applicability.sectors` is printed after the list
for information only. The engine does not evaluate sectors, so they are not a condition.

### Counsel controls

| Open LGRC | OSCAL |
|---|---|
| Counsel control | child `control` of its principle with `class: counsel-control`, ordered by layer (technological, organizational, legal_contractual), then by `control_id` |
| `control_id` | control id |
| `control` | both the `title` and the `statement` part. OSCAL requires both, and Open LGRC has one sentence. |
| Layer | property `layer` |
| `waivable` | property `waivable` (`true` or `false`). The flag is required in 0.1, and the engine treats any other value as a non-waivable statutory floor, so a control without it is refused. |
| `effort`, `roles` | property `effort` and one `role` property per role |
| `tiers` | `guidance` part with one `tier` part per tier (`class` is the tier) |
| `evidence` | `assessment-method` part with the RMF property `method: EXAMINE` and an `assessment-objects` part that lists the evidence |

Open LGRC evidence entries are artifacts that an assessor reviews: a configuration, a signed
record, a log. In OSCAL terms that is the EXAMINE assessment method, and the artifacts are its
assessment objects. Open LGRC does not record interview or test methods, so none are exported.

### Conflicts and safeguards

A conflict is not an obligation. It is a rule for resolving a tension between principles. OSCAL
has no construct for conditional resolution rules, so the export represents conflicts as controls
and marks them as conditional:

- All conflicts are in a separate group, `conflicts`. Its `overview` part says that the controls
  in it are conditional rules, not standalone requirements.
- Every conflict control and every safeguard has the OSCAL property `status: conditional`, which
  OSCAL defines as "only applicable under certain conditions", and the class `conflict` or
  `conflict-safeguard`.
- The `statement` of a conflict describes how the engine activates and resolves the conflict, not
  a requirement to implement. Its items list when a person must decide.
- Each safeguard names the resolution paths that require it in `resolution-path` properties.

The statement follows the engine:

- A conflict is active only when every principle in tension applies to the context and its
  trigger guard (`when_triggers`), if any, holds. When the guard holds and each principle in
  tension either applies or is undetermined, with at least one undetermined, the engine lists the
  conflict in `potential_conflicts` and does not resolve it. When the guard holds and each one
  either applies or is upcoming, with at least one upcoming, the engine lists the conflict in
  `upcoming_conflicts`, with the latest `applies_from` of its upcoming principles, and does not
  resolve it either. A conflict with both undetermined and upcoming principles is in neither list.
- For an active conflict, the effective risk appetite is the most conservative of the appetites
  in effect for the domains of the principles in tension. For each domain, that is the more
  conservative of what the context states and what the organization overlay declares, and
  conservative when neither states one.
- Resolution paths are tried in ascending priority, and paths with the same priority in the order
  of the record. A path matches when a jurisdiction or nexus code of the context falls under its
  jurisdictions, as for a principle (DE-BY falls under a path scoped to the EEA), its risk
  appetites include the effective appetite, its AI risk tiers, if listed, include the context's
  tier, and its trigger guard, if any, holds.
  With `first_match` the first matching path is selected; with `all_matching` every matching path
  is. The required safeguards of the selected paths become required controls.
- The engine requires a person to decide (`escalation_required`) when no path matches, when the
  effective appetite is conservative whichever path is selected, and when a selected path has the
  resolution mode `conditional_hold_with_escalation`. These three cases are the statement items
  with `class: escalation-rule`.
- The conflict's `escalation_trigger` is a fourth item, with `class: escalation-trigger`. It is the
  record's own description of when to escalate; the engine does not evaluate it.

They are controls because the engine reports safeguard ids in `required_controls` when it selects
a resolution path. As controls, safeguards can be referenced from profiles, system security plans
and assessment plans in the same way as counsel controls. A profile that imports the catalog with
`include-all` therefore also imports these conditional controls. To build a baseline of
unconditional requirements, select principle and counsel controls by id, or list the conflict and
safeguard ids in `exclude-controls`.

| Open LGRC | OSCAL |
|---|---|
| Conflict | `control` in the `conflicts` group with `class: conflict` and the title `Conflict between <principle ids>` |
| `uuid` | property `conflict-uuid` |
| `principles_in_tension` | `rel: related` links with the text `principle in tension` |
| `tension` | `overview` part |
| `when_triggers`, `evaluation_strategy` | prose of the `statement` part, and property `evaluation-strategy` (default `first_match`) |
| The engine's escalation rules | three `item` parts of the statement with `class: escalation-rule` |
| `escalation_trigger` | the last `item` part of the statement, with `class: escalation-trigger` |
| `precedence_logic` | `guidance` part, as a numbered list in order |
| `grounded_in` | `rel: reference` links with the text `<relation>: <ref>`, for example `carveout: Art. 4a(1), Art. 4a(2)` |
| `lifecycle` | properties `last-verified`, `next-review-due` and `volatility` |
| Review status on the reference date (`_compiled.ttl_status`) | property `review-status` |
| Resolution path | `resolution-path` part with `class` set to the `resolution_mode` and `title` set to the `path_id`, in the order the engine tries paths (ascending priority, then position) |
| `priority` | property `priority`. A path without one gets the priority the engine uses: 1000 plus its position in `resolution_paths`, counted from 0. |
| `resolution_mode`, `risk_appetite_match`, `applies_to_jurisdictions`, `ai_risk_tiers`, `requires_jurisdiction_ringfencing`, `decision_record_template` | properties `resolution-mode`, `risk-appetite`, `jurisdiction`, `ai-risk-tier`, `requires-jurisdiction-ringfencing` and `decision-record-template`. The defaults are written out: every appetite, `GLOBAL` and `false`. A path without `ai_risk_tiers` has no `ai-risk-tier` property, because it matches any tier. |
| `condition` and the path's `when_triggers` | prose of the path part |
| `recommended_approach`, `residual_risk`, `fallback_if_unmet` | parts `recommended-approach`, `residual-risk` and `fallback-if-unmet` |
| `prevailing_principles` | `rel: related` links with the text `prevailing principle` |
| `required_safeguards` | `rel: required` links from the path part, and one child control per distinct `safeguard_id` with `class: conflict-safeguard`. Its statement is the safeguard text; its evidence is mapped as for counsel controls. |

### Sources

| Open LGRC | OSCAL |
|---|---|
| Source | back-matter `resource` whose `uuid` is the UUIDv5 of `oscal-resource:<source_id>` |
| `id` | property `source-id` |
| `title` | `title` |
| `canonical_url` | the only `rlink`, written as a URI (see "What the export loses") |
| `type` | OSCAL property `type` (table below), and property `source-type` with the exact value |
| `authority_level`, `jurisdiction`, `status`, `issuer`, `effective_from`, `sunset_date`, `superseded_by`, `supersedes`, `canonical_uri_scheme` | properties `authority-level`, `jurisdiction`, `status`, `issuer`, `effective-from`, `sunset-date`, `superseded-by`, `supersedes` and `canonical-uri-scheme` |
| `verification.method`, `verification.verified_at` | properties `verification-method` and `verified-at` |
| Source watch result (`_compiled.drift_status`) | property `drift-status`: `clean`, `drift` (the official text changed and the change is not reviewed yet) or `watch_error`. The engine warns about a source that is not `clean`. |
| Watch check status on the reference date (`_compiled.ttl_status`) | property `review-status`: `fresh`, or `overdue` when the last check is older than `check_cadence_days` |
| Unofficial translations (`_compiled.has_unofficial_translation`) | property `unofficial-translation` (`true` or `false`) |
| `languages`, `phased_dates`, `anchors` | `remarks`, as Markdown lists. Each provision (anchor) is listed with its `effective_date`, which the engine evaluates. |

| Open LGRC `type` | OSCAL resource `type` |
|---|---|
| `legislation` | `law` |
| `regulation` | `regulation` |
| `case-law` | `law`, because OSCAL has no case-law type |
| `standard` | `standard` |
| `guidance` | `external-guidance` |

Language versions are listed in the remarks, not as extra `rlink`s. OSCAL treats every `rlink` of
a resource as an equivalent copy, and an unofficial translation is not equivalent to the
authoritative text.

## What the export loses

OSCAL describes controls; it does not evaluate them. The export keeps what OSCAL can express, puts
the rest into prose, and leaves out the following:

- Applicability logic appears only as prose in the `applicability` part (see "Applicability"). No
  OSCAL tool can evaluate it. To decide whether a principle applies, run `lgrc evaluate` against
  the graph that `graph-digest` identifies.
- Conflict activation and resolution path selection appear only as prose and properties. OSCAL
  tools will not select a path.
- `policy_checks` (OPA, Semgrep and JSON Schema hook rules) are not exported. Their file hashes are
  part of the principle UUID, so `principle-uuid` still changes when a rule changes.
- Also not exported: `provenance.changelog_summary`, `lifecycle.maintainers`, `review.reviewed_by`
  and `review.notes`; a source's `watch_feed`, `verification.verified_by` and
  `verification.archive_url`, and its anchors' `selector`, `content_hash`, `last_amended_date` and
  `amended_by`; the graph's `compiled_at`, `counts`, `taxonomy` and `eval_results`; and the
  compiled bookkeeping in `_compiled`, except the statuses listed above and the two
  interpretation flags, which become a sentence in the guidance prose.
- Open LGRC content hashes cover a watched feed or section, not the file behind `canonical_url`,
  so they are not exported as `rlink` hashes.
- A property holds one value, so a list becomes repeated properties with the same name, for
  example one `jurisdiction` property per code.
- Single-line fields (titles, link texts, property values) have runs of white space, including
  line breaks, collapsed to one space and white space at either end removed. White space means
  what it means in ECMA-262, whose regular expressions the OSCAL schema uses (this includes
  U+FEFF), and in Python. Prose keeps its text; only white space at either end is removed. OSCAL
  renders prose as Markdown while Open LGRC text is plain, so characters such as `*`, `_` or
  backticks may render as formatting.
- A `canonical_url` is written as a URI. Characters that RFC 3986 does not allow in a URI, such as
  non-ASCII letters, spaces or `|`, are percent-encoded as UTF-8, which RFC 3987 prescribes for
  turning an IRI into a URI. A URL that is still not a valid URI, for example one with a malformed
  percent-encoding, is refused.

## Example

An excerpt of `lgrc export oscal-catalog` run on the committed graph (reference date 2026-12-18),
shortened by leaving out properties, parts and child controls. The values shown are unchanged, and
the test suite checks that they still match the export. The first object is a principle control
with one of its counsel controls; the second is the back-matter resource that the principle's first
link points to.

```json
{
  "id": "priv.data-minimization",
  "class": "principle",
  "title": "Keep personal data adequate, relevant and limited to what is necessary for its purposes",
  "props": [
    {
      "name": "principle-uuid",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "11843559-3d60-5d88-8215-0b01488dae91"
    },
    {
      "name": "consensus",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "settled"
    },
    {
      "name": "deontic",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "obligation"
    },
    {
      "name": "jurisdiction",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "EEA"
    },
    {
      "name": "jurisdiction",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "GB"
    }
  ],
  "links": [
    {
      "href": "#98e39bec-1315-549f-8f33-318523d8109c",
      "rel": "reference",
      "text": "mandates: Art. 5(1)(b), Art. 5(1)(c), Art. 5(1)(e)"
    }
  ],
  "parts": [
    {
      "id": "priv.data-minimization_smt",
      "name": "statement",
      "prose": "Personal data must be adequate, relevant and limited to what is necessary in relation to the purposes for which they are processed (GDPR and UK GDPR Art. 5(1)(c)), collected for specified, explicit and legitimate purposes (Art. 5(1)(b)), and kept in identifiable form no longer than those purposes require (Art. 5(1)(e)). The controller is accountable for compliance (Art. 5(2)).",
      "parts": [
        {
          "id": "priv.data-minimization_smt.1",
          "name": "item",
          "class": "non-negotiable",
          "prose": "Every ingested personal data field must map to a documented purpose before production ingestion."
        },
        {
          "id": "priv.data-minimization_smt.2",
          "name": "item",
          "class": "non-negotiable",
          "prose": "Set a retention period per purpose and enforce it automatically rather than by manual deletion."
        }
      ]
    }
  ],
  "controls": [
    {
      "id": "priv.min.field-allowlist",
      "class": "counsel-control",
      "title": "Enforce schema-level field allowlists at API and event-pipeline ingress to drop unapproved PII attributes.",
      "props": [
        {
          "name": "layer",
          "ns": "urn:open-lgrc:ns:oscal",
          "value": "technological"
        },
        {
          "name": "waivable",
          "ns": "urn:open-lgrc:ns:oscal",
          "value": "false"
        }
      ],
      "parts": [
        {
          "id": "priv.min.field-allowlist_smt",
          "name": "statement",
          "prose": "Enforce schema-level field allowlists at API and event-pipeline ingress to drop unapproved PII attributes."
        },
        {
          "id": "priv.min.field-allowlist_asm-examine",
          "name": "assessment-method",
          "props": [
            {
              "name": "method",
              "ns": "http://csrc.nist.gov/ns/rmf",
              "value": "EXAMINE"
            }
          ],
          "parts": [
            {
              "id": "priv.min.field-allowlist_asm-examine.objects",
              "name": "assessment-objects",
              "prose": "- API schema allowlist definitions in Git\n- Automated ingestion scrubber unit tests"
            }
          ]
        }
      ]
    }
  ]
}
```

```json
{
  "uuid": "98e39bec-1315-549f-8f33-318523d8109c",
  "title": "Regulation (EU) 2016/679 (General Data Protection Regulation, EEA-incorporated)",
  "props": [
    {
      "name": "type",
      "value": "law"
    },
    {
      "name": "source-id",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "eu.gdpr.2016"
    },
    {
      "name": "authority-level",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "binding"
    },
    {
      "name": "jurisdiction",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "EEA"
    },
    {
      "name": "status",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "in_force"
    },
    {
      "name": "drift-status",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "clean"
    }
  ],
  "rlinks": [
    {
      "href": "https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng"
    }
  ]
}
```

## Tests and schema updates

`tests/test_export_oscal.py` validates exports against the vendored schema and checks that every
principle, counsel control, conflict, safeguard and source appears with its properties. It checks
the described semantics against the engine: each escalation rule makes `lgrc evaluate` escalate
and nothing else does, resolution paths come out in the order the engine tries them (also without
priorities and with equal ones), sectors do not change a result, and a provision's effective date
does. On small workspaces it checks the applicability prose rule by rule: groups that are required
as well as the triggers, the three values of thresholds, the groundings relevant to the matched
codes and the fallback with its notice, the status `current`, subdivisions, transfer scopes, the
start date from which a principle applies, and upcoming conflicts. It also checks the input
refusals and the CLI's exit codes, every reference date from 1900 to 2999 against the date-time
pattern, that a refusal or a failed write leaves no file or directory behind, the license in the
metadata, that two runs give byte-identical files, that identifiers, links and statements follow
the OSCAL rules listed under "Guarantees", and that the example above is an excerpt of the current
export. `tests/fixtures/oscal/README.md` describes how to move to a newer OSCAL release. If the new
release changes the date-time pattern, the reference-date test fails until the exporter's check
follows the new pattern.

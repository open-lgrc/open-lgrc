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
`FAILED:`, exits with 2 and writes nothing: a missing or unreadable graph file, a file that is not
valid JSON, input that is not a compiled Open LGRC 0.1 graph (see "Input"), a graph that would
give invalid or ambiguous OSCAL (see "Guarantees"), an `--output` that is a directory or the graph
file itself, and a failed write.

The catalog is written to a temporary file in the output directory and then renamed over the
output path, so no reader ever sees a partial catalog. A symlink at the output path is replaced by
the catalog, not followed.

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
- a `reference_date` outside the years 1900 to 2999, which OSCAL timestamps cannot express.

Every check on a record's fields is also a constraint of the 0.1 content schemas in `schemas/`,
or covers a field that `lgrc build` always adds (`uuid`, `schema_version`, `_compiled`); the test
suite compares the checks with the schemas. Two refusals go further on purpose. A threshold value
must be a finite number: JSON has no `NaN`, yet `lgrc build` currently writes one when a YAML file
gives `.nan`, and the engine then never applies the principle. And the reference date must fall
between 1900 and 2999.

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
  the catalog's content, so it reads `2026-12-15+` and 12 hex digits for the committed graph. Two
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
| `grounded_in` | one `rel: reference` link per entry to the source's resource, with the text `<relation>: <ref>`, for example `mandates: Art. 5(1)(b), Art. 5(1)(c)` |
| `relationships.depends_on` | `rel: required` link to the other principle |
| `relationships.enables` | `rel: related` link with the text `enables` |
| Membership in a conflict | `rel: related` link to the conflict control |
| `risk_profile` | properties `severity`, `enforcement-priority` and `statutory-penalty-ceiling` |
| `provenance.ai_assisted` | property `ai-assisted` (`true` or `false`) |
| `review.method`, `review.reviewed_at` | properties `review-method` and `reviewed-at` |
| `lifecycle` | properties `last-verified`, `next-review-due` and `volatility` |
| Review status on the reference date (`_compiled.ttl_status`) | property `review-status`: `fresh`, or `overdue` when `next_review_due` had passed |

### Applicability

The `applicability` part of a principle describes, as a Markdown list, how `lgrc evaluate` decides
whether the principle applies to a context. OSCAL tools cannot evaluate it. It follows the engine:

- The engine evaluates only active principles. The part of a draft or deprecated principle says
  that the engine skips it.
- Jurisdictions and nexus. With `required_nexus: [any]`, a jurisdiction or nexus code of the
  context must fall under the principle's jurisdictions (directly, through a bloc such as EEA,
  through a federation such as US for US-CA, or through GLOBAL). With specific nexus kinds, only
  nexus codes of those kinds count. If none of them falls under the principle's jurisdictions, but
  the context omits one of the required kinds and touches the principle's jurisdictions, the
  principle is undetermined and reported in `unknown_nexus_principles`, not dropped.
- Transfer scope, actor roles, AI risk tiers and triggers (`all_of`, `any_of`, `none_of`, and the
  alternative groups of `any_of_groups`). A transfer scope other than `any` requires a data flow
  from one of the principle's jurisdictions to a different jurisdiction; the engine does not check
  whether a destination is restricted.
- In effect. The principle applies only while at least one of its `grounded_in` entries with the
  relation `mandates` (or, if it has none, any of its entries) is in force on the evaluation date:
  the entry's source has the status `in_force` or `amended`, the date is on or after the source's
  `effective_from` and not after its `sunset_date`, and every provision (anchor) the entry cites
  has reached its own `effective_date`. The part lists these entries with their sources' status
  and dates. A source's `phased_dates` are listed in its resource's remarks for information; the
  engine does not evaluate them.
- Thresholds. A metric that the context supplies and that fails its threshold means the
  principle does not apply. Otherwise a metric the context does not supply leaves the principle
  undetermined, reported in `unknown_threshold_principles`.

A principle is undetermined only when every other condition holds; the engine then sets
`needs_more_information`. `applicability.sectors` is printed after the list for information only.
The engine does not evaluate sectors, so they are not a condition.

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
  conflict in `potential_conflicts` and does not resolve it.
- For an active conflict, the effective risk appetite is the most conservative of the appetites
  in effect for the domains of the principles in tension. For each domain, that is the more
  conservative of what the context states and what the organization overlay declares, and
  conservative when neither states one.
- Resolution paths are tried in ascending priority. A path matches when its jurisdictions cover a
  jurisdiction or nexus code of the context, its risk appetites include the effective appetite,
  its AI risk tiers, if listed, include the context's tier, and its trigger guard, if any, holds.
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
| `grounded_in` | `rel: reference` links with the text `<relation>: <ref>`, for example `carveout: Art. 10(5)` |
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

An excerpt of `lgrc export oscal-catalog` run on the committed graph (reference date 2026-12-15),
shortened by leaving out properties, parts and child controls. The values shown are unchanged, and
the test suite checks that they still match the export. The first object is a principle control
with one of its counsel controls; the second is the back-matter resource that the principle's first
link points to.

```json
{
  "id": "priv.data-minimization",
  "class": "principle",
  "title": "Collect and retain only strictly necessary personal data",
  "props": [
    {
      "name": "principle-uuid",
      "ns": "urn:open-lgrc:ns:oscal",
      "value": "959df310-fe30-5278-88c7-233d33eb00de"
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
      "text": "mandates: Art. 5(1)(b), Art. 5(1)(c)"
    }
  ],
  "parts": [
    {
      "id": "priv.data-minimization_smt",
      "name": "statement",
      "prose": "Personal data collected, processed, or retained must be adequate, relevant, and strictly limited to what is necessary for the explicit, documented purpose.",
      "parts": [
        {
          "id": "priv.data-minimization_smt.1",
          "name": "item",
          "class": "non-negotiable",
          "prose": "Every ingested personal data field must map to a documented lawful purpose before production ingestion."
        },
        {
          "id": "priv.data-minimization_smt.2",
          "name": "item",
          "class": "non-negotiable",
          "prose": "Retention TTLs must be enforced automatically rather than relying on manual deletion."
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
and nothing else does, resolution paths come out in the order the engine tries them, sectors do
not change a result, and a provision's effective date does. It also checks the input refusals and
the CLI's exit codes, that two runs give byte-identical files, that identifiers, links and
statements follow the OSCAL rules listed under "Guarantees", and that the example above is an
excerpt of the current export. `tests/fixtures/oscal/README.md` describes how to move to a newer
OSCAL release.

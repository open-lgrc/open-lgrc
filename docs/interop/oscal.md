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
If the graph file does not exist yet, run `lgrc build --reference-date YYYY-MM-DD` first. The
command exits with 0 on success. It exits with 2 and prints the reason to standard error after
`FAILED:` when the graph file is missing or is not valid JSON, and when the graph cannot be
exported as valid OSCAL (see "Guarantees").

## Guarantees

- The output validates against the official OSCAL 1.2.3 catalog JSON schema.
- Three OSCAL rules that the JSON schema cannot express are tested as well. Ids are unique across
  groups, controls and parts (metaschema index `oscal-catalog-groups-controls-parts`). Every
  control has a `statement` part (`oscal-catalog-control-require-statement-when-appropriate`).
  Every `rel: reference` link with a `#` href points to a back-matter resource
  (`oscal-metadata-link-reference-index-back-matter-resource`), and every other `#` link points to
  a control in the catalog.
- With the same version of Open LGRC, the same graph file always gives byte-identical output.
  Nothing depends on the clock:
  `metadata.last-modified` is the graph's `reference_date` at `T00:00:00Z`. The file is written as
  bytes, without platform newline translation.
- The metadata property `graph-digest` is the SHA-256 of the graph file, the same value that
  `lgrc evaluate` reports as `graph_digest`. An evaluation result and a catalog with the same
  digest describe the same knowledge base.
- The command writes nothing and exits with 2 when the graph would give invalid or ambiguous
  OSCAL: two objects with the same id, a reference to a record that is not in the graph, a
  safeguard defined differently in two resolution paths, or a missing reference date.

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

Part ids are the id of their control followed by a suffix: `_smt` (statement), `_smt.<n>`
(statement item), `_gdn` (guidance), `_gdn.<appetite>` or `_gdn.<tier>`, `_ovw` (overview),
`_applicability`, `_asm-examine` (assessment method) and `_path.<path_id>` (resolution path).

Every UUID is a UUIDv5 under the Open LGRC namespace (`OPEN_LGRC_NAMESPACE` in `constants.py`):

- The catalog `uuid` is derived from a SHA-256 of the catalog's content. OSCAL declares this UUID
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

Every Open LGRC property and part name is qualified with
`ns: https://github.com/royazr/open-lgrc/ns/oscal`. The namespace is an identifier and is not
fetched. Names without `ns` are OSCAL's own: the control properties `status` and
`alt-identifier`, the resource property `type`, and the parts `statement`, `item`, `guidance`,
`overview`, `assessment-method` and `assessment-objects`. The assessment `method` property is in
the NIST RMF namespace `http://csrc.nist.gov/ns/rmf`, because OSCAL 1.2.3 deprecates `method` in
its own namespace in favor of that one.

## Mapping

### Catalog and metadata

| Open LGRC | OSCAL |
|---|---|
| Compiled graph | `catalog` |
| `reference_date` | `metadata.last-modified` (`<date>T00:00:00Z`), `metadata.version` and property `reference-date` |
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
| `domain`, `version`, `status`, `maturity`, `consensus` | properties with the same names (`maturity` defaults to `community`) |
| `status: draft` | also the OSCAL property `status: experimental`, on the principle and its counsel controls |
| `status: deprecated` | also the OSCAL property `status: withdrawn`, because the engine never evaluates it |
| `rule.deontic` | property `deontic` |
| `rule.summary` | `statement` part |
| `rule.non_negotiables` | `item` parts of the statement with `class: non-negotiable`, in order |
| `rule.interpretations` | `guidance` part with one `interpretation` part per risk appetite (`class` is the appetite) |
| `rule.interpretations_grounding` | `rel: reference` links on the matching `interpretation` part |
| `applicability.jurisdictions` | one `jurisdiction` property per code |
| Rest of `applicability` | `applicability` part, as prose (see "What the export loses") |
| `grounded_in` | one `rel: reference` link per entry to the source's resource, with the text `<relation>: <ref>`, for example `mandates: Art. 5(1)(b), Art. 5(1)(c)` |
| `relationships.depends_on` | `rel: required` link to the other principle |
| `relationships.enables` | `rel: related` link with the text `enables` |
| Membership in a conflict | `rel: related` link to the conflict control |
| `risk_profile` | properties `severity`, `enforcement-priority` and `statutory-penalty-ceiling` |
| `provenance.ai_assisted` | property `ai-assisted` (`true` or `false`) |
| `review.method`, `review.reviewed_at` | properties `review-method` and `reviewed-at` |
| `lifecycle` | properties `last-verified`, `next-review-due` and `volatility` |

### Counsel controls

| Open LGRC | OSCAL |
|---|---|
| Counsel control | child `control` of its principle with `class: counsel-control`, ordered by layer (technological, organizational, legal_contractual), then by `control_id` |
| `control_id` | control id |
| `control` | both the `title` and the `statement` part. OSCAL requires both, and Open LGRC has one sentence. |
| Layer | property `layer` |
| `waivable` | property `waivable`. A missing flag is exported as `true`, which is how the engine reads it. |
| `effort`, `roles` | property `effort` and one `role` property per role |
| `tiers` | `guidance` part with one `tier` part per tier (`class` is the tier) |
| `evidence` | `assessment-method` part with the RMF property `method: EXAMINE` and an `assessment-objects` part that lists the evidence |

Open LGRC evidence entries are artifacts that an assessor reviews: a configuration, a signed
record, a log. In OSCAL terms that is the EXAMINE assessment method, and the artifacts are its
assessment objects. Open LGRC does not record interview or test methods, so none are exported.

### Conflicts and safeguards

A conflict is not an obligation. It is a rule for resolving a tension between principles, and it
is active only when every principle in tension applies to the same context and its trigger guard,
if any, holds. OSCAL has no construct for conditional resolution rules, so the export represents
conflicts as controls and marks them as conditional:

- All conflicts are in a separate group, `conflicts`. Its `overview` part says that the controls
  in it are conditional rules, not standalone requirements.
- Every conflict control and every safeguard has the OSCAL property `status: conditional`, which
  OSCAL defines as "only applicable under certain conditions", and the class `conflict` or
  `conflict-safeguard`.
- The `statement` of a conflict describes the resolution procedure the engine applies, not a
  requirement to implement.
- Each safeguard names the resolution paths that require it in `resolution-path` properties.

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
| `when_triggers`, `evaluation_strategy` | prose of the `statement` part, and property `evaluation-strategy` |
| `escalation_trigger` | `item` part of the statement with `class: escalation-trigger` |
| `precedence_logic` | `guidance` part, as a numbered list in order |
| `grounded_in` | `rel: reference` links with the text `<relation>: <ref>`, for example `carveout: Art. 10(5)` |
| `lifecycle` | properties `last-verified`, `next-review-due` and `volatility` |
| Resolution path | `resolution-path` part with `class` set to the `resolution_mode` and `title` set to the `path_id`, in the order the engine tries paths (ascending priority, then position) |
| `priority`, `resolution_mode`, `risk_appetite_match`, `applies_to_jurisdictions`, `ai_risk_tiers`, `requires_jurisdiction_ringfencing`, `decision_record_template` | properties `priority`, `resolution-mode`, `risk-appetite`, `jurisdiction`, `ai-risk-tier`, `requires-jurisdiction-ringfencing` and `decision-record-template`. Defaults are written out. |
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
| `canonical_url` | the only `rlink` |
| `type` | OSCAL property `type` (table below), and property `source-type` with the exact value |
| `authority_level`, `jurisdiction`, `status`, `issuer`, `effective_from`, `sunset_date`, `superseded_by`, `supersedes`, `canonical_uri_scheme` | properties `authority-level`, `jurisdiction`, `status`, `issuer`, `effective-from`, `sunset-date`, `superseded-by`, `supersedes` and `canonical-uri-scheme` |
| `verification.method`, `verification.verified_at` | properties `verification-method` and `verified-at` |
| `languages`, `phased_dates`, `anchors` | `remarks`, as Markdown lists |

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

- Applicability logic: nexus, actor roles, AI risk tiers, trigger conditions (`all_of`, `any_of`,
  `none_of`, `any_of_groups`), thresholds with their three-valued result, transfer scope and
  sectors appear only as a readable list in the `applicability` part. No OSCAL tool can evaluate
  them. To decide whether a principle applies, run `lgrc evaluate` against the graph that
  `graph-digest` identifies.
- Conflict activation and resolution path selection appear only as prose and properties. OSCAL
  tools will not select a path.
- `policy_checks` (OPA, Semgrep and JSON Schema hook rules) are not exported. Their file hashes are
  part of the principle UUID, so `principle-uuid` still changes when a rule changes.
- Also not exported: `provenance.changelog_summary`, `lifecycle.maintainers`, `review.reviewed_by`
  and `review.notes`; a source's `watch_feed` and its anchors' `selector`, `content_hash`,
  `effective_date`, `last_amended_date` and `amended_by`; the graph's `taxonomy` and
  `eval_results`; and the compiled bookkeeping in `_compiled`, except the two interpretation flags,
  which become a sentence in the guidance prose.
- Open LGRC content hashes cover a watched feed or section, not the file behind `canonical_url`,
  so they are not exported as `rlink` hashes.
- A property holds one value, so a list becomes repeated properties with the same name, for
  example one `jurisdiction` property per code.
- Single-line fields (titles, link texts, property values) have runs of whitespace, including line
  breaks, collapsed to one space. Prose keeps its text; only leading and trailing whitespace is
  removed. OSCAL renders prose as Markdown while Open LGRC text is plain, so characters such as
  `*`, `_` or backticks may render as formatting.

## Example

An excerpt of `lgrc export oscal-catalog` run on the committed graph (reference date 2026-12-15),
shortened by leaving out properties, parts and child controls. The values shown are unchanged.
The first object is a principle control with one of its counsel controls; the second is the
back-matter resource that the principle's first link points to.

```json
{
  "id": "priv.data-minimization",
  "class": "principle",
  "title": "Collect and retain only strictly necessary personal data",
  "props": [
    {
      "name": "principle-uuid",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "37b5026f-ff14-56ab-9dcd-13e6c5a198ab"
    },
    {
      "name": "consensus",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "settled"
    },
    {
      "name": "deontic",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "obligation"
    },
    {
      "name": "jurisdiction",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "EEA"
    },
    {
      "name": "jurisdiction",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "UK"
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
          "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
          "value": "technological"
        },
        {
          "name": "waivable",
          "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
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
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "eu.gdpr.2016"
    },
    {
      "name": "authority-level",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "binding"
    },
    {
      "name": "jurisdiction",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "EEA"
    },
    {
      "name": "status",
      "ns": "https://github.com/royazr/open-lgrc/ns/oscal",
      "value": "in_force"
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
principle, counsel control, conflict, safeguard and source appears with its properties. It also
checks that two runs give byte-identical files and that identifiers, links and statements follow
the OSCAL rules listed under "Guarantees". `tests/fixtures/oscal/README.md` describes how to move
to a newer OSCAL release.

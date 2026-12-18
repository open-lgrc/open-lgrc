# Specification 0.1 (public draft)

The Open LGRC specification is the set of JSON Schemas in [`schemas/`](../../schemas/), the controlled vocabularies in [`taxonomy/`](../../taxonomy/), and the evaluation semantics described in [architecture.md](../architecture.md#evaluation-semantics). The reference implementation in `src/open_lgrc/` follows them; where the prose and the code disagree, report it as a bug.

## Schemas

| Schema | `$id` | Describes |
|---|---|---|
| `source.schema.json` | `urn:open-lgrc:schema:source:0.1` | A source card: one official legal text, its anchors, status, languages, watch feed and verification |
| `principle.schema.json` | `urn:open-lgrc:schema:principle:0.1` | A principle: rule, applicability, grounding, controls, policy checks, risk, review |
| `conflict.schema.json` | `urn:open-lgrc:schema:conflict:0.1` | A conflict between principles and its prioritized resolution paths |
| `overlay.schema.json` | `urn:open-lgrc:schema:overlay:0.1` | An organization's private profile: jurisdictions, systems, appetite, exceptions |
| `eval.schema.json` | `urn:open-lgrc:schema:eval:0.1` | A golden scenario and its exact expected outcome |
| `taxonomy.schema.json` | `urn:open-lgrc:schema:taxonomy:0.1` | The trigger, jurisdiction and metric vocabularies |
| `mcp-query.schema.json` | `urn:open-lgrc:schema:mcp-query:0.1` | Requests and responses of the evaluation tools |
| `decision-record.schema.json` | `urn:open-lgrc:schema:decision-record:0.1` | An audit record of a decision taken with the engine |

All schemas use JSON Schema Draft 2020-12 and set `additionalProperties: false`, so unknown fields are rejected rather than ignored.

## Versioning and compatibility

- Every content file declares `schema_version: "0.1"`, and every schema id ends in `:0.1`.
- While the specification is 0.x, a new minor version (0.2, 0.3, ...) may contain breaking changes. Each one is listed in the [changelog](../../CHANGELOG.md) with migration notes.
- Additive changes (a new optional field, a new trigger, a new metric) can ship within the same version.
- A compiled graph records the specification version and the reference date it was built for. MCP and CLI results carry the graph's SHA-256 digest, so any answer can be traced to the exact data that produced it.

## Editor validation

Point your YAML editor at a schema file to get completion and inline errors. With the YAML language server (VS Code and others), add a first line such as:

```yaml
# yaml-language-server: $schema=../../schemas/principle.schema.json
```

## Vocabularies

| File | Contents |
|---|---|
| `taxonomy/triggers.yaml` | Activity triggers that principles and conflicts test for, with synonyms, examples and exclusions |
| `taxonomy/jurisdictions.yaml` | Blocs (EU, EEA) and federal prefixes (US, CA) used to expand ISO 3166 codes |
| `taxonomy/metrics.yaml` | Numeric metrics that thresholds can use, with units |

Codes in YAML are always quoted, so that a YAML 1.1 parser does not read Norway (`NO`) as the boolean `false`.

## Related documents

- [Architecture and evaluation semantics](../architecture.md)
- [Watch canonicalization `lgrc-canon-v1`](watch-canonicalization.md)
- [Decision records](../adr/)

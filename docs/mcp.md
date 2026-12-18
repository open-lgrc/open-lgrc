# MCP server

`lgrc mcp` serves one compiled Open LGRC graph to AI agents over the [Model Context Protocol](https://modelcontextprotocol.io) on stdio. It exposes six read-only tools and one resource. Evaluations use the same engine as `lgrc evaluate` and the golden evals, so an agent, the CLI and CI get the same answer for the same inputs.

## Install

```bash
pip install 'open-lgrc[mcp]'
```

From a checkout, use `pip install -e '.[mcp]'`. The extra installs the MCP Python SDK 2.x (`mcp>=2.3,<3`) and needs Python 3.10 or later. The rest of the package works without it; only `lgrc mcp` needs the extra.

## Run

```bash
lgrc mcp --graph dist/lgrc-graph.json
lgrc mcp --graph dist/lgrc-graph.json --overlay examples/overlays/org-overlay.example.yaml
```

`python -m open_lgrc mcp ...` does the same.

| Option | Default | Purpose |
|---|---|---|
| `--graph` | `dist/lgrc-graph.json` | Compiled graph to serve |
| `--overlay` | none | Organization overlay. Enables `system_id` and applies the overlay's approved exceptions and data flows |
| `--schemas` | see below | Directory that holds the Open LGRC JSON schemas |

Before it serves anything, the server checks that:

- the graph is readable JSON without duplicate keys and declares `schema_version` `0.1`;
- the schemas exist and are Open LGRC 0.1 schemas;
- the overlay, if given, is valid against `overlay.schema.json` and does not repeat a `system_id`.

If a check fails, the server prints `FAILED: ...` to stderr and exits with code 2. It never starts with a partial setup. Once running, it prints one status line to stderr with the graph digest, the reference date and the overlay digest. Stdout carries only the protocol.

The server validates contexts against `schemas/mcp-query.schema.json` and reads the actor-role vocabulary from `schemas/principle.schema.json`. It looks for `schemas/` in the workspace the graph belongs to (`<workspace>/dist/lgrc-graph.json` gives `<workspace>/schemas/`), then in the source checkout it runs from. The wheel does not include the schemas, so a graph kept outside a workspace needs `--schemas`.

The graph and overlay are loaded once. To serve a new build, restart the server.

## Register the server

Clients start the server from their own working directory, so use absolute paths. If `lgrc` is not on the PATH the client sees, give the full path of the executable (for example `/path/to/.venv/bin/lgrc`) or run `/path/to/python -m open_lgrc mcp`.

### Claude Code

```bash
claude mcp add open-lgrc -- lgrc mcp --graph /absolute/path/to/open-lgrc/dist/lgrc-graph.json
```

To load an overlay, append `--overlay /absolute/path/to/org-overlay.yaml`. `--scope` chooses where the entry is stored: `local` (the default), `project` or `user`.

### Other MCP clients

Clients that read the common `mcpServers` configuration format, such as Claude Desktop, take an entry like this:

```json
{
  "mcpServers": {
    "open-lgrc": {
      "command": "lgrc",
      "args": [
        "mcp",
        "--graph", "/absolute/path/to/open-lgrc/dist/lgrc-graph.json",
        "--overlay", "/absolute/path/to/org-overlay.yaml"
      ]
    }
  }
}
```

Leave out the two `--overlay` items to serve the public graph only. See your client's documentation for where its configuration file lives.

## How an agent should use it

The server sends this workflow to the client as its instructions:

1. Call `lgrc_vocabulary` and map the situation to exact trigger, metric, actor-role and jurisdiction ids.
2. Call `lgrc_evaluate_context`.
3. Explain the answer with `lgrc_get_principle`, `lgrc_get_source` and `lgrc_check_conflict`, citing the official texts.
4. When `escalation_required` is true, a qualified person must review the matter before anyone acts on it.

## Results

Each result is a JSON object, returned both as structured content and as JSON text. It starts with the same fields:

| Field | Meaning |
|---|---|
| `tool` | Name of the tool that answered |
| `graph_digest` | `sha256:` digest of the graph file the answer came from |
| `graph_schema_version` | Specification version of the graph (`0.1`) |
| `reference_date` | Date the graph was compiled for. Review statuses (`ttl_status`) are computed for this date |
| `disclaimer` | `Informational only, not legal advice. Verify against the cited official texts.` |

When a call cannot be answered, the result is flagged as an error (`isError: true`) and carries the same fields plus `error`, `problems` and `hint`:

```json
{
  "tool": "lgrc_evaluate_context",
  "graph_digest": "sha256:…",
  "graph_schema_version": "0.1",
  "reference_date": "2026-12-15",
  "disclaimer": "Informational only, not legal advice. Verify against the cited official texts.",
  "error": "invalid_context",
  "problems": [
    "context.triggers: unknown trigger 'bias_testin'; did you mean 'bias_testing'?",
    "context.triggers: 'pii_collection' is a synonym, not a trigger id; use 'personal_data_collection'",
    "context.actor_roles: unknown actor role 'controler'; did you mean 'controller' or 'joint_controller'?"
  ],
  "hint": "Correct every problem listed and call the tool again. No partial answer is given."
}
```

| `error` | Cause |
|---|---|
| `invalid_context` | The context or `system_id` failed the schema, used unknown vocabulary, or was refused by the engine |
| `unknown_id` | A principle or source id does not exist |
| `invalid_argument` | A filter or list argument is malformed |

Arguments of the wrong JSON type, such as a string where a list is expected, are rejected by the MCP SDK before the tool runs, with the SDK's own message.

## Tools

### `lgrc_vocabulary`

No arguments. Returns every id the engine accepts:

| Field | Contents |
|---|---|
| `triggers` | Id, domain, description, synonyms, positive examples and exclusions of each trigger |
| `metrics` | Id, domain, unit, minimum and description of each metric |
| `actor_roles`, `risk_appetites`, `default_risk_appetite`, `domains`, `ai_risk_tiers`, `company_maturity_tiers`, `nexus_kinds` | The accepted values of each context field |
| `jurisdictions` | The code format, the wildcard (`GLOBAL`), the blocs with their member states, and the federal prefixes |
| `overlay` | Organization name, digest, systems (id, name, actor roles, AI risk tier) and declared risk appetite, or `null` without an overlay |
| `context_schema` | The JSON schema of the evaluation context |
| `notes` | How the engine reads the context |

### `lgrc_evaluate_context`

| Argument | Required | Meaning |
|---|---|---|
| `context` | yes | The situation to evaluate (fields below) |
| `system_id` | no | A system of the loaded overlay |

| Context field | Required | Meaning |
|---|---|---|
| `jurisdictions` | yes | ISO 3166 codes such as `DE`, `IL`, `US-CA` |
| `actor_roles` | yes | Actor-role ids from `lgrc_vocabulary` |
| `triggers` | yes | Trigger ids. Synonyms are rejected with the id they stand for |
| `jurisdiction_nexus` | no | Codes per nexus kind: `corporate_establishment`, `customer_markets`, `compute_regions`. Principles that require a specific nexus do not match without it |
| `data_flows` | no | `[{"from": "IL", "to": "DE"}]`, for transfer-scoped principles. When omitted, the overlay's data flows are used |
| `metrics` | no | Numbers by metric id. A missing metric makes a threshold principle undetermined, not inapplicable |
| `risk_appetite` | no | `conservative`, `balanced` (the default) or `pragmatic` |
| `domain_overrides` | no | Appetite per domain, for example `{"privacy": "conservative"}` |
| `ai_risk_tier` | no | `prohibited`, `high`, `limited`, `minimal` or `gpai` |
| `as_of_date` | no | `YYYY-MM-DD`. Defaults to the server's current date |
| `company_maturity_tier` | no | `startup`, `growth` or `enterprise`. Accepted for compatibility with eval contexts; not used to decide applicability |

The call is checked in three steps, and every problem from all three is reported together:

1. the context is validated against `request.properties.context` in `schemas/mcp-query.schema.json` (JSON Schema Draft 2020-12, with format checks such as real calendar dates);
2. every trigger, metric and actor role must exist in the vocabulary, and metric values must respect the metric's minimum;
3. `system_id` must match the schema pattern, the server must have an overlay, and the overlay must define that system.

Nothing is evaluated until every problem is fixed. The engine then runs unchanged on the context. The result contains:

| Field | Meaning |
|---|---|
| `evaluation` | The engine's answer, identical to what `lgrc evaluate` prints for the same inputs and valid against the `response` part of `mcp-query.schema.json`: matched principles with their UUIDs, undetermined principles, conflicts and selected resolution paths, required and waived controls, exception warnings, translation and drift notices, citations, `escalation_required` |
| `system_id` | The system that was evaluated, or `null` |
| `overlay` | Organization name, digest and system ids of the loaded overlay, or `null` |
| `as_of_date_source` | `context`, or `server_clock` when `as_of_date` was omitted |
| `notes` | What shaped the answer: the default date, values taken from the overlay system, a missing `jurisdiction_nexus`, undetermined principles, domains where the overlay declares a more conservative appetite than the context, and escalation |

With an overlay loaded, its approved exceptions apply whether or not `system_id` is given. The engine voids exceptions that target a non-waivable control, were approved for an earlier version of the principle, or have expired, and lists them in `exception_warnings`. With `system_id`, the system's actor roles, jurisdiction nexus and AI risk tier replace the context's. The engine does not apply the overlay's `default_risk_appetite` or `domain_overrides`: pass them in the context when they should apply. The `notes` name every domain where the overlay is more conservative than the context.

### `lgrc_get_principle`

Argument: `principle_id`. Returns:

| Field | Meaning |
|---|---|
| `principle` | The compiled record: rule, applicability, counsel (controls by type), risk profile, maturity, lifecycle, provenance and its content-derived `uuid` |
| `compiled_status` | Compiler results such as `ttl_status` |
| `verification` | `maturity`, `review_method`, `ai_assisted`, and `verified`, which is true only for a `stable` principle with a `qualified_review` |
| `controls` | Each control's id, type, `waivable` flag and text |
| `citations` | Each grounding resolved to the source title, issuer, jurisdiction, type, authority level, status, URL, cited anchors, the source's verification method and its drift and review status |
| `conflicts` | Ids of the conflicts the principle takes part in |
| `notes` | Review-status and citation reminders |

Each citation's `cited_text.status` says whether the URL is an `authoritative` language version, a `translation` (not legally binding) or `not_declared` (the source lists no language versions, common for voluntary standards). `authoritative_texts` and `translations` list every language version. Anchor summaries are Open LGRC paraphrases, not the official text.

### `lgrc_get_source`

Argument: `source_id`. Returns the source card (`source`), its `compiled_status` (drift, review status, whether an unofficial translation is listed), `cited_text`, the principles and conflicts that cite it (`cited_by_principles`, `cited_by_conflicts`) and `notes`.

### `lgrc_check_conflict`

Argument: `principle_ids`, a non-empty list. Returns the recorded conflicts whose principles in tension are all in the list. Each one has its tension, precedence logic, evaluation strategy, escalation trigger, citations, review status and every resolution path as recorded: priority, condition, trigger guard, jurisdictions, risk appetites, AI risk tiers, resolution mode, prevailing principles, recommended approach, required safeguards, residual risk and fallback.

This tool does not choose a path. The engine selects one from the context (jurisdictions, the effective risk appetite, the AI risk tier and the active triggers), so call `lgrc_evaluate_context` for the selected path. An empty `conflicts` list means the library records no conflict among these principles; it does not prove that they are compatible.

### `lgrc_list_principles`

Arguments: `domain` and `jurisdiction`, both optional. Returns `filters`, `count` and `principles`, each with id, title, domain, jurisdictions, deontic modality, maturity and status, sorted by id. The jurisdiction filter matches the way the engine does: `DE` also lists principles scoped to `EU`, `EEA` or `GLOBAL`, and `US-CA` also lists principles scoped to `US`. It accepts ISO 3166 codes, bloc names and `GLOBAL`.

## Resource `lgrc://about`

A JSON document with the package version, `graph_digest`, `graph_schema_version`, `reference_date`, `compiled_at`, counts of sources, principles, conflicts, triggers and metrics, the loaded overlay (name, digest, systems), the tool names and the disclaimer.

## Safety model

**Read-only.** No tool writes files, changes the graph or uses the network. Every tool is annotated `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true` and `openWorldHint: false`.

**Deterministic.** An answer depends only on the graph (`graph_digest`), the overlay (its digest) and the context. The only clock is the default `as_of_date`; set it, and the same inputs always give the same answer. To replay an evaluation, save the context as a file and run:

```bash
lgrc evaluate --graph dist/lgrc-graph.json --context context.json --overlay org-overlay.yaml --system-id hr-screening-ai
```

The `evaluation` object matches what the server returned for the same graph, overlay and context. The test suite checks this.

**Fail closed.** Invalid input, unknown vocabulary and unknown ids are refused with every problem listed and, where possible, a suggestion. Nothing is guessed, mapped silently or dropped. A missing metric makes a principle undetermined, and an active conflict that no resolution path handles requires escalation. A graph or overlay that fails its checks stops the server at start-up.

**Not legal advice.** Every result carries the disclaimer. Records state how they were reviewed; treat anything other than a `stable` principle with a `qualified_review` as unverified. Only authoritative-language texts are legally binding, so quote the official text at the cited URL. When `escalation_required` is true, a qualified person must review the matter before anyone acts on it. See [DISCLAIMER.md](../DISCLAIMER.md).

**What the agent sees.** The connected agent can read the whole public graph. With an overlay loaded, it also sees the organization name, the overlay digest, each system's id, name, actor roles and AI risk tier, the declared risk appetite and domain overrides, and the effect of exceptions and data flows on evaluations. No tool returns control mappings, owners, evidence locations, escalation contacts, or the rationale and approver of exceptions. Load only an overlay you are willing to share with that agent.

## Limitations in 0.1

- Stdio is the only transport.
- The wheel does not ship the schemas; outside a workspace, pass `--schemas`.
- The engine does not apply an overlay's risk appetite by itself; the evaluation notes point out where the overlay is more conservative than the context.
- Principles that require a specific nexus do not match when the context gives no `jurisdiction_nexus`; the evaluation notes list them.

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
| `--overlay` | none | Organization overlay. Enables `system_id` and applies the overlay's approved exceptions, data flows and risk appetite |
| `--schemas` | see below | Directory that holds the Open LGRC JSON schemas |

Before it serves anything, the server checks that:

- the graph is readable JSON without duplicate keys, NaN or infinities, declares `schema_version` `0.1` and has its `taxonomy`, `sources`, `principles` and `conflicts` sections;
- the schemas exist, are valid JSON Schema Draft 2020-12 and each carries exactly the `$id` it should, such as `urn:open-lgrc:schema:mcp-query:0.1`;
- the overlay, if given, is valid against `overlay.schema.json` and does not repeat a `system_id`. The overlay file is read once, so its digest describes exactly the bytes that were parsed;
- the installed MCP SDK provides the low-level server that the server reads stdin through (see [Repeated keys](#repeated-keys)).

If a check fails, the server prints `FAILED: ...` to stderr and exits with code 2. It never starts with a partial setup. Once running, it prints one status line to stderr with the package version, the graph digest, the reference date, the schemas directory it loaded and the overlay digest. Stdout carries only the protocol. Stderr also gets one line for each message the server refuses or drops before the SDK reads it (see [Repeated keys](#repeated-keys)).

The server takes each tool's arguments from `schemas/mcp-query.schema.json` and validates contexts against it. It reads the actor-role vocabulary from the graph's taxonomy, which the compiler builds from `schemas/principle.schema.json`, and from that schema only for a graph without one. `--schemas` names the schemas directory. Without it, the server uses `<workspace>/schemas/` when the graph is `<workspace>/dist/<file>`, and otherwise the `schemas/` directory of the source checkout it runs from. A graph in any other directory never picks up a `schemas/` directory next to it. The wheel does not include the schemas, so a graph kept outside a workspace needs `--schemas`.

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
4. Report what the answer leaves open. When `needs_more_information` is true, the principles in `unknown_threshold_principles` and `unknown_nexus_principles` may apply once the missing data is given, and `potential_conflicts` would then be active. `upcoming_principles` do not apply on the evaluation date: each would apply from its `applies_from` date, when its source takes effect (if its own `needs_more_information` is true, only once the missing data is given), and `upcoming_conflicts` become active from their `applies_from` date. Report them as obligations to come. `jurisdiction_notices` name codes the graph does not cover, where an empty result does not mean there are no obligations, aliases read as ISO codes, and principles none of whose sources is scoped to the codes that matched them.
5. Treat a principle whose `principle_review.verified` is false as unverified, and re-verify the records listed in `review_warnings`.
6. When `escalation_required` is true, a qualified person must review the matter before anyone acts on it.
7. Quote `graph_digest` and `package_version` so the answer can be replayed, and credit `attribution` when you reuse an answer.

## Results

Each result is a JSON object, returned both as structured content and as JSON text. It starts with the same fields:

| Field | Meaning |
|---|---|
| `tool` | Name of the tool that answered |
| `package_version` | Version of the `open-lgrc` package, and so of the engine, that produced the answer |
| `graph_digest` | `sha256:` digest of the graph file the answer came from |
| `graph_schema_version` | Specification version of the graph (`0.1`) |
| `reference_date` | Date the graph was compiled for. Review statuses (`ttl_status`) are computed for this date |
| `disclaimer` | `Informational only, not legal advice. Provided as is, without warranty. Verify against the cited official texts.` |
| `content_license` | `CC-BY-4.0`, the license of the compiled graph the answer comes from (see [Licenses](#licenses)) |
| `attribution` | `Open LGRC contributors, https://github.com/open-lgrc/open-lgrc`, the credit the license asks for |

When a call cannot be answered, the result is flagged as an error (`isError: true`) and carries the same fields plus `error`, `problems` and `hint`. Every refusal of a well-formed `tools/call` request has this form, including arguments of the wrong type, missing arguments and unknown tool names. A `tools/call` request that repeats a key gets this form too, with `error: repeated_key`, when its tool name is not in doubt (see [Repeated keys](#repeated-keys)). A request the MCP SDK cannot read gets a JSON-RPC error instead, or no answer (see [Limitations](#limitations-in-01)).

```json
{
  "tool": "lgrc_evaluate_context",
  "package_version": "0.1.0",
  "graph_digest": "sha256:…",
  "graph_schema_version": "0.1",
  "reference_date": "2026-12-18",
  "disclaimer": "Informational only, not legal advice. Provided as is, without warranty. Verify against the cited official texts.",
  "content_license": "CC-BY-4.0",
  "attribution": "Open LGRC contributors, https://github.com/open-lgrc/open-lgrc",
  "error": "invalid_argument",
  "problems": [
    "unexpected argument 'systemId'; did you mean 'system_id'? (lgrc_evaluate_context takes context, system_id)",
    "context.triggers: unknown trigger 'bias_testin'; did you mean 'bias_testing'?",
    "context.triggers: 'pii_collection' is a synonym, not a trigger id; use 'personal_data_collection'",
    "context.actor_roles: unknown actor role 'controler'; did you mean 'controller' or 'joint_controller'?"
  ],
  "hint": "Correct every problem listed and call the tool again. No partial answer is given."
}
```

| `error` | Cause |
|---|---|
| `invalid_argument` | An argument name the tool does not take, or a missing or malformed argument of `lgrc_get_principle`, `lgrc_get_source`, `lgrc_check_conflict` or `lgrc_list_principles`, including `principle_ids` sent as JSON text that repeats a key. When the call also has other problems, they are listed too |
| `invalid_context` | For `lgrc_evaluate_context`: the context is missing, is not an object, is JSON text that repeats a key, fails the schema or the vocabulary checks, or `system_id` is invalid; or the engine refused the context |
| `unknown_id` | A principle or source id does not exist |
| `unknown_tool` | The tool name does not exist |
| `repeated_key` | The JSON-RPC message of the call repeats a key in one of its objects. The call is not run, and nothing else in it is checked |
| `internal_error` | The server failed while answering. This is a defect, not a problem with the request; the details go to the server's stderr, not to the agent |

### How arguments are checked

The server checks every argument itself; the MCP SDK's argument model is not used, because it silently drops argument names it does not know. Each tool publishes an input schema with `additionalProperties: false`, built from the `request` part of `schemas/mcp-query.schema.json`, which lists each tool's arguments. The server's checks are at least as strict as that schema, with one exception, JSON text for `context` and `principle_ids` (below); the test suite checks a set of calls against both.

- An argument name the tool does not take is refused with a suggestion: `systemId` and `system` get "did you mean 'system_id'?".
- An optional argument sent as `null` counts as not given. A string is never converted: `"null"` is the string `null`, so `system_id: "null"` is refused as an unknown system.
- Some MCP clients send an object or array argument as a string that holds its JSON text. For `context` and `principle_ids` only, the server decodes such a string when it holds a JSON object or array of the expected kind, and says in `notes` that it decoded it. Decoding would keep the last value of a repeated key, so JSON text that repeats a key is refused instead, with the key and where it repeats: `context: the JSON text repeats the key 'risk_appetite'; send each key once`, or `context: the JSON text repeats the key 'privacy' in context.domain_overrides; send each key once`.
- Every problem in a call is reported together.

### Repeated keys

JSON lets an object repeat a key, and the MCP SDK's JSON parser keeps the last value. A call with `"system_id": "hr-screening-ai", "system_id": null` would then run without the system. On stdio, the server reads every line before the SDK does, and it never runs a request in which any object repeats a key:

- A `tools/call` request whose tool name is not in doubt gets the refusal envelope with `error: repeated_key`. Each problem names the key and where it repeats, for example `the JSON-RPC message repeats the key 'system_id' in params.arguments; send each key once`.
- Any other request gets a JSON-RPC error with code -32600 (Invalid Request): a request for another method, or a `tools/call` whose `method`, `params` or `params.name` repeats, so that its tool is in doubt. The error's `message` lists the problems and its `data` is `{"problems": [...]}`.
- A message that no answer can reach is dropped: a notification, a response, or a request whose `id` repeats or is neither a string nor an integer.
- Before initialization, the SDK answers every refused request, `initialize` included, with -32602 (`Invalid request parameters` on `mcp` 2.3 or `Received request before initialization was complete` on `mcp` 2.4) and no detail.

A refusal names at most 10 repeated keys and counts the rest. The server logs every refused or dropped message to stderr with its problems, which name keys and where they repeat but no values, and with the id of a refused request. A line that is not JSON is dropped and logged too; it gets no answer, as the SDK gives none.

## Tools

### `lgrc_vocabulary`

No arguments. Returns every id the engine accepts:

| Field | Contents |
|---|---|
| `triggers` | Id, domain, description, synonyms, positive examples and exclusions of each trigger |
| `metrics` | Id, domain, unit, minimum and description of each metric |
| `actor_roles`, `risk_appetites`, `domains`, `ai_risk_tiers`, `company_maturity_tiers`, `nexus_kinds` | The accepted values of each context field. Actor roles are the graph's, which the engine checks against |
| `default_risk_appetite` | `conservative`: the appetite the engine uses where neither the context nor the overlay states one |
| `jurisdictions` | The code format; `aliases` (`UK` is read as `GB`, `EL` as `GR`, also as the country of a subdivision: `UK-SCT` as `GB-SCT`); `covered`, every country code that at least one principle or conflict resolution path is scoped to, directly or through a bloc, and every subdivision code a record is scoped to; the wildcard (`GLOBAL`); the blocs with their member states; and how matching and coverage work. A subdivision of a covered country is covered too, because it matches through its country |
| `overlay` | Organization name, digest, systems (id, name, actor roles, AI risk tier), declared risk appetite and domain overrides, or `null` without an overlay |
| `context_schema` | The JSON schema of the evaluation context |
| `notes` | How the engine reads the context |

### `lgrc_evaluate_context`

| Argument | Required | Meaning |
|---|---|---|
| `context` | yes | The situation to evaluate (fields below) |
| `system_id` | no | A system of the loaded overlay, or `null` |

| Context field | Required | Meaning |
|---|---|---|
| `jurisdictions` | yes | ISO 3166 codes such as `DE`, `IL`, `US-CA`. A subdivision matches what its country matches: `DE-BY` matches principles scoped to `DE`, the EU and the EEA. `UK` and `EL` are read as `GB` and `GR`, also in a subdivision (`UK-SCT` as `GB-SCT`), with a notice |
| `actor_roles` | yes | Actor-role ids from `lgrc_vocabulary` |
| `triggers` | yes | Trigger ids. Synonyms are refused with the id they stand for |
| `jurisdiction_nexus` | no | Codes per nexus kind: `corporate_establishment`, `customer_markets`, `compute_regions`. A principle that needs a nexus kind the context does not give is undetermined, not inapplicable |
| `data_flows` | no | `[{"from": "IL", "to": "DE"}]`, for transfer-scoped principles. When omitted, the overlay's data flows are used |
| `metrics` | no | Finite numbers by metric id, at or above the metric's minimum. A missing metric makes a threshold principle undetermined, not inapplicable |
| `risk_appetite` | no | `conservative`, `balanced` or `pragmatic`. Where neither the context nor the overlay states an appetite, the engine uses `conservative` |
| `domain_overrides` | no | Appetite per domain, for example `{"privacy": "conservative"}` |
| `ai_risk_tier` | no | `prohibited`, `high`, `limited`, `minimal` or `gpai` |
| `as_of_date` | no | `YYYY-MM-DD`. Defaults to the server's current date |
| `company_maturity_tier` | no | `startup`, `growth` or `enterprise`. Accepted for compatibility with eval contexts; not used to decide applicability |

The call is checked in three steps, and every problem from all three is reported together:

1. the context is validated against `request.properties.context` in `schemas/mcp-query.schema.json` (JSON Schema Draft 2020-12, with format checks such as real calendar dates);
2. every jurisdiction code must be exactly an ISO 3166 code, since a schema pattern alone accepts a code with a trailing newline; every trigger, metric and actor role must exist in the vocabulary; and every metric value must be a finite number within floating-point range and at or above the metric's minimum;
3. `system_id`, unless `null`, must match the schema, the server must have an overlay, and the overlay must define that system.

These checks are meant to cover everything the engine refuses, and the test suite checks this for each kind of refusal. If the engine still refuses a context, its problems are returned as `invalid_context`. Nothing is evaluated until every problem is fixed. The engine then runs unchanged on the context. The result contains:

| Field | Meaning |
|---|---|
| `evaluation` | The engine's answer, unchanged and valid against the `response` part of `mcp-query.schema.json`: matched principles with their UUIDs, principles undetermined for a missing metric or nexus (`unknown_threshold_principles`, `unknown_nexus_principles`, `needs_more_information`), principles and conflicts that apply only from a later date (`upcoming_principles`, `upcoming_conflicts`), the review status of every matched, undetermined or upcoming principle (`principle_review`), matched conflicts with their selected resolution paths, `potential_conflicts`, `effective_appetites`, required and waived controls, `exception_warnings`, `jurisdiction_notices`, translation, drift and review warnings, sources used, citations, `escalation_required` and `escalation_reasons` |
| `system_id` | The system that was evaluated, or `null` |
| `overlay` | Organization name, digest and system ids of the loaded overlay, or `null` |
| `as_of_date_source` | `context`, or `server_clock` when `as_of_date` was omitted |
| `notes` | Only what shaped the answer and is not in `evaluation`: the server's date when `as_of_date` was omitted, the values the overlay system supplied, an evaluation date later than the graph's reference date, and a `context` that was decoded from JSON text |

The `evaluation` object is the same one `lgrc evaluate` prints for the same graph, overlay and context; the test suite compares the two serializations byte for byte. It also compares the evaluation, field by field and in order, with the engine's own output for every golden eval and for contexts with upcoming, undetermined and alias cases, and over stdio for a current and an upcoming case, and validates each against the `response` schema.

`upcoming_principles` lists the principles that pass every check except the in-force check, because their relevant sources take effect after `as_of_date`, sorted by id. Each has `applies_from`, the earliest date after `as_of_date` on which one of those sources takes effect, and its own `needs_more_information`, which is true when a metric or nexus kind it needs is missing. `upcoming_conflicts` lists the conflicts whose trigger guard holds and whose principles are all matched or upcoming, with at least one upcoming; their `applies_from` is the latest `applies_from` among those principles. Neither is an obligation on the evaluation date: they add no controls, do not set the top-level `needs_more_information` and never require escalation. A conflict with both undetermined and upcoming principles is in neither `potential_conflicts` nor `upcoming_conflicts`. For example, on its own date, 2026-12-18, the golden HR scenario lists `ai.high-risk-bias-examination` with `applies_from` `2027-12-02`, the `effective_date` the library records for the AI Act anchor it cites (`art-10-2-f-g`). With `as_of_date` `2026-06-01`, it also lists `ai.special-category-bias-detection` with `applies_from` `2026-07-27`, the date of its anchors `art-4a-1` and `art-4a-2`, and lists `conflict.priv-vs-ai-bias` in `upcoming_conflicts` with the same date.

With an overlay loaded, its approved exceptions apply whether or not `system_id` is given. The engine voids exceptions that target a non-waivable control, were approved for an earlier version of the principle, or have expired, and lists them in `exception_warnings`. With `system_id`, the system's actor roles, jurisdiction nexus and AI risk tier replace the context's. The engine also applies the overlay's `default_risk_appetite` and `domain_overrides`: in each domain it uses the most conservative of the context's appetite and the overlay's, so a context can make an answer stricter than the organization's policy but never looser. `effective_appetites` shows the result. An active conflict requires escalation when no resolution path matches it, when its effective appetite is conservative, or when the selected path is `conditional_hold_with_escalation`. A matched principle whose rule sets `escalate_when_applicable` requires escalation whenever it applies. `escalation_reasons` gives one line for each of these causes.

When the evaluation date is later than the graph's reference date, a note gives the gap: obligations that arose or changed after the reference date may be missing from the graph. The engine's `review_warnings` lists the principles, conflicts and sources whose scheduled review or watch check fell due before the evaluation date.

### `lgrc_get_principle`

Argument: `principle_id`. Returns:

| Field | Meaning |
|---|---|
| `principle` | The compiled record: rule, applicability, counsel (controls by type), risk profile, maturity, lifecycle, provenance and its content-derived `uuid` |
| `compiled_status` | Compiler results such as `ttl_status` |
| `verification` | `maturity`, `review_method`, `ai_assisted`, and `verified`, which is true only for a `stable` principle with a `qualified_review`. The same values as `principle_review` in an evaluation |
| `controls` | Each control's id, type, `waivable` flag and text. `waivable` is true only when the record says so, as the engine reads it |
| `citations` | Each grounding resolved to the source title, issuer, jurisdiction, type, authority level, status, URL, cited anchors, the source's verification method and its drift and review status |
| `conflicts` | Ids of the conflicts the principle takes part in |
| `notes` | Review-status and citation reminders |

Each citation's `cited_text.status` says whether the URL is an `authoritative` language version, a `translation` (not legally binding) or `not_declared` (the source lists no language versions, common for voluntary standards). `authoritative_texts` and `translations` list every language version. Anchor summaries are Open LGRC paraphrases, not the official text.

### `lgrc_get_source`

Argument: `source_id`. Returns the source card (`source`), its `compiled_status` (drift, review status, whether an unofficial translation is listed), `cited_text`, the principles and conflicts that cite it (`cited_by_principles`, `cited_by_conflicts`) and `notes`.

### `lgrc_check_conflict`

Argument: `principle_ids`, a non-empty list; a repeated id is counted once. Returns the recorded conflicts whose principles in tension are all in the list. Each one has its tension, precedence logic, evaluation strategy, escalation trigger, citations, review status and every resolution path as recorded: priority, condition, trigger guard, jurisdictions, risk appetites, AI risk tiers, resolution mode, prevailing principles, recommended approach, required safeguards, residual risk and fallback.

This tool does not choose a path. The engine selects one from the context (jurisdictions, the effective risk appetite, the AI risk tier and the active triggers), so call `lgrc_evaluate_context` for the selected path. An empty `conflicts` list means the library records no conflict among these principles; it does not prove that they are compatible.

### `lgrc_list_principles`

Arguments: `domain` and `jurisdiction`, both optional. Returns `filters`, `count`, `principles` and `jurisdiction_notices`. Each principle has its id, title, domain, jurisdictions, deontic modality, status and review status (`maturity`, `review_method`, `ai_assisted`, `verified`), sorted by id.

The jurisdiction filter matches the way the engine does: `DE` also lists principles scoped to `EU`, `EEA` or `GLOBAL`, and a subdivision also lists the principles of its country and of the country's blocs (`DE-BY`: `DE`, `EU`, `EEA`; `US-CA`: `US`). A country does not list principles scoped only to one of its subdivisions. The filter accepts ISO 3166 codes, the aliases `UK` and `EL` (also as the country of a subdivision, `UK-SCT`), bloc names and `GLOBAL`. `jurisdiction_notices` says when an alias was read as its ISO code and when no principle is scoped to the code, in the engine's words.

## Resource `lgrc://about`

A JSON document with the package version, `graph_digest`, `graph_schema_version`, `reference_date`, `compiled_at`, counts of sources, principles, conflicts, triggers and metrics, the loaded overlay (name, digest, systems), the tool names, the disclaimer, `licenses` and `attribution`.

## Licenses

Every result carries `content_license` (`CC-BY-4.0`) and `attribution` (`Open LGRC contributors, https://github.com/open-lgrc/open-lgrc`). The answers come from the compiled graph, which is licensed under CC BY 4.0, so credit the attribution when you reuse or publish an answer. `lgrc://about` gives the license of each part of Open LGRC in `licenses`:

| Key | License | Covers |
|---|---|---|
| `code_and_schemas` | `Apache-2.0` | The code, this server included, and the JSON schemas |
| `principles_conflicts_evals` | `CC-BY-4.0` | Principles, conflicts, golden evals and the compiled graph |
| `sources_taxonomy_examples` | `CC0-1.0` | Source records, taxonomies and examples |

[REUSE.toml](../REUSE.toml) gives the license of every file, and [ADR 6](adr/0006-separate-licenses-for-code-and-content.md) explains the choice.

## Safety model

**Read-only.** No tool writes files, changes the graph or uses the network. Every tool is annotated `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true` and `openWorldHint: false`.

**Deterministic.** An answer depends only on the graph (`graph_digest`), the overlay (its digest), the package version and the context. The only clock is the default `as_of_date`; set it, and the same inputs always give the same answer. To replay an evaluation, save the context as a file and run:

```bash
lgrc evaluate --graph dist/lgrc-graph.json --context context.json --overlay org-overlay.yaml --system-id hr-screening-ai
```

The `evaluation` object matches what the server returned for the same graph, overlay and context. The test suite checks this.

**Fail closed.** Invalid input, unknown argument names, unknown vocabulary and unknown ids are refused with every problem listed and, where possible, a suggestion. Nothing is converted except JSON text sent for `context` or `principle_ids`, which the server decodes and reports in `notes` unless it repeats a key, and the aliases `UK` and `EL`, which the engine reads as `GB` and `GR`, also in a subdivision, and reports in `jurisdiction_notices`. A JSON-RPC message that repeats a key is never run. A missing metric or nexus makes a principle undetermined, a jurisdiction the graph does not cover gets a notice, and an active conflict that no resolution path handles, or that is evaluated under a conservative appetite, requires escalation, and so does a matched principle marked `escalate_when_applicable`. A graph or overlay that fails its checks stops the server at start-up.

**Not legal advice.** Every result carries the disclaimer. Records state how they were reviewed; treat anything other than a `stable` principle with a `qualified_review` as unverified. Only authoritative-language texts are legally binding, so quote the official text at the cited URL. When `escalation_required` is true, a qualified person must review the matter before anyone acts on it. See [DISCLAIMER.md](../DISCLAIMER.md).

**What the agent sees.** The connected agent can read the whole public graph. With an overlay loaded, it also sees:

- the organization name, the overlay digest and the system ids, in `lgrc_vocabulary`, in every evaluation (`overlay`) and in `lgrc://about`;
- each system's name, actor roles and AI risk tier, and the overlay's default risk appetite and domain overrides, in `lgrc_vocabulary`;
- in evaluations, the effect of the overlay: the effective appetites, the controls its approved exceptions waive, and the principles that apply through the actor roles, jurisdiction nexus and AI risk tier of the system named by `system_id`, or through the overlay's data flows when the context gives none. With `system_id`, `notes` say which of these fields the system supplied;
- in `exception_warnings`, every approved exception that does not apply, with the reason: its principle id, its control id unless the principle does not exist, the UUID it was approved for when the principle has changed since, and its expiry date when it has expired;
- in `jurisdiction_notices`, codes from the overlay: an alias in the jurisdiction nexus of the system named by `system_id` (`overlay system hr-screening-ai.jurisdiction_nexus.corporate_establishment: 'UK' was read as 'GB' (ISO 3166-1)`), an alias in the overlay's data flows, which the engine uses when the context gives none (`overlay.data_flows: 'UK' was read as 'GB' (ISO 3166-1)`), and every code in that system's jurisdiction nexus that no principle covers (`No principle in this graph is scoped to JP; ...`).

No tool returns control mappings (internal implementations, owners, evidence locations), escalation contacts, the rationale, compensating controls or approver of an exception, the expiry date of an exception that applies, data flow mechanisms, or the overlay's other fields, such as its active jurisdictions, top-level jurisdiction nexus and actor roles, industry sectors, maturity tier, upstream version and release channel. Load only an overlay you are willing to share with that agent.

## Limitations in 0.1

- Stdio is the only transport.
- The wheel does not ship the schemas; outside a workspace, pass `--schemas`.
- The MCP SDK checks the shape of each JSON-RPC message before the server sees the call, and answers a request it cannot read with a JSON-RPC error, not with the refusal envelope. A `tools/call` whose `arguments` is not an object, whose `name` is not a string or that has no `params` gets -32602 (Invalid request parameters) with no detail. An unknown method gets -32601 (Method not found) with the method name.
- Some malformed messages cannot be matched to a request id: a request whose `id` is neither a string nor an integer, or a line with an integer longer than Python converts (4,300 digits by default). On `mcp` 2.3 these get no answer; on `mcp` 2.4 the SDK answers with a JSON-RPC `-32600` (Invalid request) or `-32700` (Parse error) error carrying `id: null`.
- The SDK converts numbers before the server sees them. A number beyond the floating-point range, such as `1e400`, arrives as infinity and is refused as `inf is not a finite number`. A number closer to 0 than the smallest floating-point value, such as `1e-400`, arrives as 0 and is evaluated as 0. An integer beyond the floating-point range, such as one of 400 digits, arrives whole and is refused as too large to evaluate.
- A message that repeats a key and that no answer can reach, such as a notification or a request whose `id` repeats, is dropped, and before initialization a refused request gets -32602 without detail. In both cases only the server's stderr says why (see [Repeated keys](#repeated-keys)).

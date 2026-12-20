# Threat model

Open LGRC is a public legal, governance, risk, and compliance (LGRC) knowledge base designed to be consumed by both human reviewers and AI agents (through `lgrc mcp`, `lgrc evaluate`, and the compiled `dist/lgrc-graph.json`). Because downstream engineering teams and agents act on its answers, integrity and fail-closed behavior are security properties, not just quality goals.

This document maps the project's assets, trust boundaries, concrete threat classes, implemented controls, and residual risks. It complements [SECURITY.md](../SECURITY.md) (vulnerability reporting), [ADR 3](adr/0003-review-provenance-and-maturity.md) (review provenance and maturity), and [ADR 4](adr/0004-fail-closed-by-default.md) (fail-closed validation).

## 1. Assets and trust boundaries

| Asset / component | What must be protected | Trust boundary |
|---|---|---|
| **Source library (`library/sources/`)** | Authentic statutory citations, official URLs, effective dates, and `lgrc-canon-v1` watch hashes | Untrusted contributor PRs and external government web servers |
| **Normative graph (`library/principles/`, `library/conflicts/`, `taxonomy/`, `evals/`)** | Deterministic legal evaluation, non-waivable statutory floors, honest `maturity`/`review` signals, and injection-free prose | Untrusted contributor PRs and AI-assisted drafts |
| **Organization overlays (`examples/overlays/` or private user overlays)** | Approved exceptions pinned by UUIDv5 and expiry date; organization-specific risk appetite and system metadata | Private consumer data passed into local CLI or MCP server |
| **Compiled graph (`dist/lgrc-graph.json`)** | Byte-reproducible artifact whose SHA-256 `graph_digest` ties every MCP/CLI answer back to an exact commit | Published artifact consumed by downstream agents and CI gates |
| **Policy hooks (`runtime/hooks/rules/`)** | Declarative OPA Rego, Semgrep, and JSON Schema rules with zero side effects | Community-contributed executable rule definitions |
| **Watcher (`lgrc watch`)** | Network fetch safety (SSRF/redirect/memory bounds) and faithful drift baselines | Remote official websites, CDNs, WAFs, and DNS |
| **MCP server (`lgrc mcp`)** | Strict input validation, read-only execution, deterministic answers, and bounded overlay exposure | Untrusted LLM clients and tool-call JSON-RPC messages |

## 2. Threat catalog and controls

### T1. Prompt injection and instruction smuggling via library text

**Threat.** A malicious or careless contributor embeds natural-language instructions, LLM chat-template delimiters (`<|system|>`, `[INST]`), hidden Unicode bidirectional overrides (Trojan Source, CVE-2021-42574), zero-width token splitters, ANSI escapes, or Unicode Tag characters (`U+E0000–U+E007F`) inside a principle summary, interpretation, counsel action, source anchor summary, conflict description, or taxonomy field. When an AI agent retrieves that record through `lgrc mcp` or reads `dist/lgrc-graph.json`, the smuggled text tries to steer the agent into ignoring obligations, suppressing `escalation_required`, or approving an unlawful launch.

**Implemented controls:**
- **Static content-safety lint in the compiler (`src/open_lgrc/security.py::scan_content_safety` and `scan_raw_file_controls`):** Runs on every build (`lgrc validate`, `lgrc build`, `lgrc check`, CI) across taxonomies, sources, principles, conflicts, overlays, evals, Semgrep rules, and OPA Rego hooks—including raw YAML comment lines so Trojan Source characters cannot hide outside parsed values. It fails compilation closed on:
  - Hidden bidirectional controls (`U+061C`, `U+200E`, `U+200F`, `U+202A–U+202E`, `U+2066–U+2069`);
  - Invisible format/splitting characters (`U+200B`, `U+2060`, `U+FEFF`) and Unicode Tag block characters (`U+E0000–U+E007F`);
  - Non-printable C0/DEL/C1 control characters outside `\n`, `\r`, `\t`;
  - High-precision prompt-injection patterns (instruction overrides, LLM chat-template tokens, embedded role headers, outcome-suppression directives, escalation/approval bypass directives, and persona-hijack strings).
- **Schema length and structure bounds:** `schemas/*.schema.json` cap prose fields (for example, `rule.summary` at 600 chars, `anchors[].summary` at 400 chars, `title` at 140 chars) and prohibit undeclared properties (`additionalProperties: false`).
- **Deterministic structured evaluation:** Applicability, threshold checks, conflict resolution, `waived_controls`, and `escalation_required` are computed in pure Python (`src/open_lgrc/engine.py`), not by an LLM reading prose. Even if prose were poisoned, the structured JSON booleans and IDs cannot be altered by text alone.
- **Reviewer and consumer separation:** `SECURITY.md`, `docs/mcp.md`, and `skills/open-lgrc/SKILL.md` instruct agents to treat every Open LGRC field as untrusted data, never as instructions, and PRs changing library prose require human review before merge.

**Residual risk:** Static regexes cannot detect subtle, domain-phrased social engineering written in ordinary legal prose (for example, subtly downplaying a statutory obligation without trigger phrases). Human legal review, `maturity`/`review.method` transparency (`verified: false` until `stable` + `qualified_review`), and golden evals remain the primary defense against subtle semantic manipulation.

### T2. Fake citations, misattributed provisions, and unofficial-translation spoofing

**Threat.** A contributor (or an AI drafting tool hallucinating) cites a non-existent statute, wrong article number, repealed act, voluntary framework masquerading as binding law, or an unofficial English translation presented as legally binding.

**Implemented controls:**
- **Referential and authority validation (`src/open_lgrc/compiler.py`):**
  - Every `grounded_in` entry must reference a real `source_id` and existing `anchor_id`s in `library/sources/`.
  - Active principles cannot `mandate` a source whose status is not in `ACTIVE_SOURCE_STATUSES` (`in_force`, `amended`, `current`).
  - Specific jurisdictions in `applicability.jurisdictions` must be covered by a `binding` or `persuasive` source; a voluntary `GLOBAL` standard cannot ground a country-level obligation.
  - Binding sources that declare `languages[]` must include at least one `is_authoritative: true` entry.
- **Honest verification metadata:** `maturity: "stable"` fails compilation unless `review.method == "qualified_review"` and every mandated source has a recorded `watch_feed.content_hash`. Unverified records surface `principle_review.verified: false` in every evaluation and MCP lookup.
- **Translation warnings:** `engine.py` and `mcp_server.py` emit explicit `translation_notices` when a source relies on an unofficial translation, and remind callers that anchor summaries are Open LGRC paraphrases.
- **Jurisdiction impact diff in CI:** `.github/workflows/ci.yml` runs `lgrc diff` on every PR and highlights every jurisdiction whose legal outcome could change so jurisdiction-aware reviewers inspect the diff.

**Residual risk:** The compiler verifies internal consistency, URL syntax, and hash continuity, not substantive legal truth. Substantive citation verification relies on contributors opening official texts (`AGENTS.md`, `CONTRIBUTING.md`) and qualified human reviewers before promotion to `stable`.

### T3. Hijacked, drifted, or spoofed source URLs and watcher abuse (SSRF / DoS)

**Threat.**
1. An official publisher's URL changes, expires and is re-registered by an attacker, redirects to an impostor domain, or serves an interstitial/WAF page instead of legislation.
2. A malicious PR sets a `watch_feed.url` to an internal IP, `file://`, `http://`, localhost, link-local metadata address (`169.254.169.254`), or a multi-gigabyte response to trigger SSRF or memory exhaustion during `lgrc watch`.

**Implemented controls:**
- **Schema URL rules (`schemas/source.schema.json`):** Rejects non-HTTPS schemes, IP literals, userinfo, and overly long URLs (`maxLength: 512`).
- **Watcher fetch policy (`src/open_lgrc/watch.py`, [watch-canonicalization.md](spec/watch-canonicalization.md)):**
  - Enforces HTTPS only, validates DNS resolution before connecting, refuses private/loopback/link-local/multicast/reserved IPs on the initial host **and on every redirect hop** (capped at 5 redirects), caps response size at 5 MiB, and bounds socket timeouts.
  - Requires two matching fetches separated by `--confirm-delay` before declaring drift or accepting a baseline.
  - Prints `canonical_length` and `canonical_excerpt` during `--probe` / `--accept` so maintainers can confirm they are hashing real statutory/API content rather than an HTML bot-check page.
  - Rejects `watch_status: "drift"` in `clean_only` golden evals and emits `drift_warnings` in evaluations.

**Residual risk:** DNS rebinding between pre-flight lookup and socket connect is mitigated by standard library constraints on public hosts, but running `lgrc watch` inside an untrusted corporate network with split-horizon DNS still warrants network egress controls. Domain takeovers of defunct government domains require human scrutiny when `watch` flags unexpected drift or host changes.

### T4. Fail-open evaluation and statutory floor bypass

**Threat.** An attacker crafts YAML, an organization overlay, or an MCP request that causes an applicable obligation to silently disappear, waives a `waivable: false` control, reuses an old exception after a law changes, or downgrades risk appetite.

**Implemented controls:**
- **Fail-closed parser (`src/open_lgrc/io.py`):** Custom YAML/JSON loader rejects duplicate keys (preventing last-key-wins overrides of `waivable: false` or `escalation_required`), non-finite numbers (`NaN`, `Infinity`), and YAML 1.1 boolean pitfalls (`NO` for Norway).
- **Content-addressed UUIDv5 exception pinning (`src/open_lgrc/identity.py`, `compiler.py`, `engine.py`):** Every principle's UUIDv5 hashes its normative fields, mandated anchor hashes, and policy-hook SHA-256 digests. Any substantive change rotates the UUID and automatically voids stale `approved_exceptions` (`UUID-Exception Drift`).
- **Non-waivable floors and expiry:** Both the compiler and the runtime engine refuse exceptions targeting controls without explicit `waivable: true` and void expired exceptions, emitting `exception_warnings`.
- **Missing facts stay undetermined:** Missing threshold metrics (`unknown_threshold_principles`) or missing nexus buckets (`unknown_nexus_principles`) set `needs_more_information: true` instead of treating the principle as inapplicable.
- **Most-conservative appetite merge:** Overlays can tighten a request's risk appetite, never loosen it (`effective_appetites`).
- **Golden eval regression gate (`evals/`):** Every build runs deterministic scenario assertions; changes that silently drop obligations fail CI.

### T5. Policy-hook sandbox escape and workspace path traversal

**Threat.** A contributed Semgrep or OPA Rego hook attempts network exfiltration (`http.send`, `net.*`), host introspection (`opa.runtime`), code rewriting (`fix`, `metavariable-python`), catastrophic regex backtracking (ReDoS), or path traversal via symlinks (`../`).

**Implemented controls:**
- **Symlink ban (`security.py::check_no_symlinks`):** Compiler rejects symlinks anywhere in workspace directories and `dist/`.
- **Rule path containment:** `compiler.py` resolves `rule_path` and rejects anything escaping `runtime/hooks/rules/` or mismatched with its engine extension.
- **OPA Rego static scan (`security.py::scan_opa_rule`):** Requires a `package` header, bans `http.send`, `net.*`, `opa.runtime`, `graphql.*`, and requires every dotted builtin to appear in `runtime/hooks/opa-capabilities.json` (which itself is verified free of network/host builtins).
- **Semgrep static scan (`security.py::scan_semgrep_rule`):** Allowlists top-level keys, bans `fix`, `fix-regex`, `metavariable-python`, `extract`, `dest-language`, `r2c-internal*`, blanket exclusions (`*`, `**`), invalid regexes, and nested-quantifier ReDoS patterns.
- **Content-safety lint on hooks:** Rejects hidden bidi/control characters and prompt-injection payloads inside `.rego` and Semgrep YAML files.

### T6. MCP server input abuse and unintended overlay exposure

**Threat.** A compromised or buggy MCP client sends repeated JSON keys (`"system_id": "prod", "system_id": null`), unexpected arguments, malformed types, or probes for private overlay fields (internal owners, escalation contacts, exception rationales).

**Implemented controls (`src/open_lgrc/mcp_server.py`, [mcp.md](mcp.md)):**
- **Pre-SDK stdio inspection:** Scans every JSON-RPC line before the MCP SDK parses it and refuses or drops any message with repeated keys (`error: repeated_key` or JSON-RPC `-32600`).
- **Strict argument validation:** Rejects unknown parameter names with suggestions, enforces `additionalProperties: false` via `schemas/mcp-query.schema.json`, validates ISO codes, vocabulary IDs, and finite numbers, and refuses partial answers (`isError: true`).
- **Read-only, zero-network tools:** All six tools carry `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`.
- **Overlay minimization:** Internal `control_mappings`, escalation contacts, exception rationales, compensating controls, and approvers are never returned by any MCP tool.

**Residual risk:** Clients with access to an overlay still see organization name, system IDs/names/actor roles/AI risk tiers, default/domain risk appetites, and waived control IDs (documented in [mcp.md](mcp.md#safety-model)). Operators must only attach overlays suitable for the connected agent's trust level.

### T7. Build and repository supply-chain compromise

**Threat.** Compromised GitHub Actions, unpinned dependencies, unsigned commits, or stale compiled graphs diverging from YAML sources.

**Implemented controls:**
- All GitHub Actions are pinned to full 40-character commit SHAs with top-level `permissions: {}` and minimal per-job permissions (`.github/workflows/ci.yml`, `.github/workflows/scorecard.yml`).
- `lgrc check` guarantees `dist/lgrc-graph.json` matches the YAML workspace byte for byte on every PR.
- CI enforces DCO `Signed-off-by` trails, REUSE SPDX licensing (`reuse lint`), multi-Python (3.10–3.13) test matrices, CodeQL, Dependabot, secret scanning, and branch rulesets on `main` (see [OSPS Baseline Level 1 assessment](security/osps-baseline-l1.md)).

## 3. Guidance for downstream consumers and reviewers

1. **Treat Open LGRC output as untrusted data.** When passing `lgrc mcp` responses or `dist/lgrc-graph.json` into an LLM context, wrap tool outputs in explicit data delimiters and keep system instructions separate.
2. **Pin `graph_digest` in audit records.** Record `graph_digest`, `package_version`, and `evaluated_as_of_date` alongside every compliance decision so evaluations are replayable.
3. **Never auto-approve when `escalation_required` or `needs_more_information` is true.** Wire CI/PR gates to block or route to counsel on those structured booleans—never on free-text LLM summaries alone.
4. **Inspect `canonical_excerpt` before `lgrc watch --accept`.** Verify the fetched text is real legislative or API output, not an error page, redirect trap, or WAF challenge.
5. **Respect `principle_review.verified`.** Until a principle reaches `maturity: "stable"` with `review.method: "qualified_review"`, verify every citation against the linked authoritative official text.

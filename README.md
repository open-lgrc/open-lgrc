# Open LGRC

[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/open-lgrc/open-lgrc/badge)](https://scorecard.dev/viewer/?uri=github.com/open-lgrc/open-lgrc)

An open schema, a source-grounded library and a reference engine for legal, governance, risk and compliance (LGRC) obligations.

> **Draft specification 0.1.** The seed library was drafted with AI assistance and has not yet had a qualified legal review. Open LGRC is not legal advice and is provided as is, without warranty; you use it at your own risk. Read the [disclaimer](DISCLAIMER.md).

Open LGRC writes legal obligations as versioned records that cite the official text, carry the logic that decides when they apply, and can be tested. A person, a CI job and an AI agent that ask the same question get the same answer, with citations and the review status of every record behind it.

## What it adds

- **Applicability you can evaluate.** Each principle states the jurisdictions, nexus (establishment, customer markets, compute regions), roles, activity triggers, numeric thresholds and AI risk tiers that make it apply. The engine evaluates them deterministically.
- **"Unknown" is not "no".** A missing metric or missing nexus data makes a principle undetermined, and the result says what to supply. It is never silently dropped.
- **Conflicts between obligations.** When two rules pull in opposite directions, for example GDPR data minimization and the bias-detection permission in Article 4a of the EU AI Act, a conflict record gives prioritized resolution paths by jurisdiction and risk appetite. An unresolved conflict always goes to a person.
- **Grounded in official sources.** Every principle cites source cards down to the article, with effective dates, authoritative languages and a watch that detects changes in the official text.
- **Exceptions that expire when the law changes.** Each principle's identity is a UUIDv5 computed from its normative content and the law it cites. An approved exception is pinned to that identity, so it stops applying when the rule or the law changes.
- **Built for AI agents.** An MCP server exposes read-only evaluation and lookup tools. Every answer carries the graph digest, citations and review status.
- **Interoperable.** The library exports to an OSCAL catalog.

## Quick start

Open LGRC needs Python 3.10 or later. It is not on PyPI yet, so install it from a clone:

```bash
git clone https://github.com/open-lgrc/open-lgrc.git
cd open-lgrc
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
lgrc validate    # validate the library and run the golden evals
lgrc check       # confirm the committed graph matches the sources
pytest -q
```

Evaluate a scenario. An HR-tech SaaS company established in Israel, with customers in Germany and Israel, wants to test its high-risk AI screening model for bias using special-category data. The scenario is dated 18 December 2026:

```bash
lgrc evaluate --context evals/eval.saas-llm-eu-il.yaml \
  --overlay examples/overlays/org-overlay.example.yaml --system-id hr-screening-ai
# Pass --format markdown for a PR or Jira-ready compliance brief.
```

An excerpt of the result:

```json
{
  "evaluated_as_of_date": "2026-12-18",
  "matched_principles": [
    "ai.special-category-bias-detection",
    "priv.data-minimization",
    "priv.il-dpo-appointment",
    "priv.il-high-security-level",
    "priv.il-purpose-limitation"
  ],
  "upcoming_principles": [
    {"principle_id": "ai.high-risk-bias-examination", "applies_from": "2027-12-02", "needs_more_information": false}
  ],
  "matched_conflicts": [
    {
      "conflict_id": "conflict.priv-vs-ai-bias",
      "effective_appetite": "conservative",
      "selected_paths": ["conservative-synthetic-only-hold"]
    }
  ],
  "matched_resolution_modes": ["conditional_hold_with_escalation"],
  "waived_controls": ["priv.min.retention-ttl"],
  "escalation_required": true
}
```

Article 4a of the EU AI Act lets the company process special-category data to detect and correct bias if conditions (a) to (f) are met, and that permission is in tension with GDPR data minimization. The organization's privacy appetite is conservative, so the engine selects the path that tests on synthetic data first and holds real special-category data until counsel and the DPO approve, and it requires escalation to a person. The Article 10 duty to examine training data for bias does not apply yet: the engine lists it as upcoming, from 2 December 2027 for this Annex III system. Under Israeli law, purpose limitation applies, and so do the high security level (the database has 150 authorized users) and the duty to appoint a data protection officer. The overlay's approved exception waives one waivable control for this system. The full result also lists the required controls, citations with URLs, the review status of each principle, and notices such as the unofficial translations of the Israeli texts.

## How it works

| Layer | Where | What |
|---|---|---|
| Sources (RESU) | `library/sources/` | Official texts in five tiers, from legislation to standards, with anchors, dates and watch feeds |
| Principles (Princi) | `library/principles/` | Obligations, prohibitions, permissions and rights, with applicability, grounding, controls and interpretations by risk appetite |
| Conflicts (`_conflicts`) | `library/conflicts/` | Principles in tension and their prioritized resolution paths |
| Overlays | `examples/overlays/` | An organization's private profile: where it operates, its systems, risk appetite and approved exceptions |
| Golden evals | `evals/` | Scenarios with exact expected outcomes, run on every build |
| Engine and CLI | `src/open_lgrc/` | Compiler, evaluation engine, `lgrc` command, MCP server, source watch, OSCAL export |

The JSON Schemas in [`schemas/`](schemas/) define every record type. [Architecture](docs/architecture.md) explains the evaluation semantics, identities and guards; the [specification overview](docs/spec/README.md) lists what version 0.1 covers.

## For AI agents

```bash
pip install -e ".[mcp]"
lgrc mcp --graph dist/lgrc-graph.json
```

See [docs/mcp.md](docs/mcp.md) for the tools and for registering the server with an MCP client, and [skills/open-lgrc/SKILL.md](skills/open-lgrc/SKILL.md) for an agent workflow skill. Drop-in PR, Jira intake, CI gate, and vendor flow-down templates live in [`examples/templates/`](examples/templates/).

## Security and governance

- [Threat model](docs/threat-model.md) — prompt-injection defenses, citation verification, watcher SSRF limits, and hook sandboxing.
- [OSPS Baseline Level 1 self-assessment](docs/security/osps-baseline-l1.md) — security posture mapped to OpenSSF OSPS Baseline v2026.08.28.
- [Draft RFCs](docs/rfc/) — upcoming specification proposals open for public comment per [GOVERNANCE.md](GOVERNANCE.md).

## Contributing

Contributions of sources, principles, conflicts and evals are welcome, and so are reviews by lawyers qualified in a covered jurisdiction. Start with [CONTRIBUTING.md](CONTRIBUTING.md). [GOVERNANCE.md](GOVERNANCE.md) explains roles, the maturity ladder and how decisions are made; [MAINTAINERS.md](MAINTAINERS.md) lists who is involved and which roles are open.

Please report a legal inaccuracy with the issue template of that name, and a security problem as described in [SECURITY.md](SECURITY.md).

## License

Code, schemas and documentation are licensed under the [Apache License 2.0](LICENSE). Principles, conflicts, golden evals and the compiled graph are licensed under [CC BY 4.0](LICENSES/CC-BY-4.0.txt); credit "Open LGRC contributors, https://github.com/open-lgrc/open-lgrc". Source records, taxonomies and examples are dedicated to the public domain under [CC0 1.0](LICENSES/CC0-1.0.txt). [REUSE.toml](REUSE.toml) gives the license of every file, and [ADR 6](docs/adr/0006-separate-licenses-for-code-and-content.md) explains the choice. See also [NOTICE](NOTICE).

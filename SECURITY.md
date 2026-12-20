# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub: https://github.com/open-lgrc/open-lgrc/security/advisories/new

Do not open a public issue for a vulnerability. You should receive an acknowledgement within 7 days. Once a fix is available, we will publish an advisory and credit you unless you prefer otherwise.

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | Yes |

## What counts as a vulnerability here

Open LGRC is a knowledge base that people and AI agents rely on to decide what the law requires. Beyond ordinary software bugs, the following are security issues:

- **Fail-open evaluation.** Any input that makes an applicable obligation disappear from a result, or makes a guard pass when it should fail, without a validation error.
- **Floor bypass.** Waiving a `waivable: false` control, or applying an exception approved for a different version of a principle.
- **Hook sandbox escape.** A policy-hook rule (OPA Rego, Semgrep, JSON Schema) that passes the static checks but can reach the network, read the host, or rewrite code.
- **Path and archive traversal.** Symlinks, crafted file names or git archives that make the compiler read or write outside the workspace.
- **Watcher abuse.** Making `lgrc watch` fetch non-HTTPS, internal or unexpected hosts (server-side request forgery), or exhaust memory.
- **MCP server input handling.** Inputs to the MCP tools that crash the server, leak local files, or return results for a context that failed validation.
- **Poisoned content.** Library text, source records or tool output written to steer AI agents (prompt injection), citations that point to the wrong text, or a source URL that now leads to an impostor site. Agents should treat everything Open LGRC returns as data, not as instructions.
- **Supply chain.** Unpinned or compromised CI actions or dependencies.

A legal inaccuracy is not a security issue by itself. Report it with the *Legal inaccuracy or outdated source* issue form, unless it is part of an attempt to hide an obligation.

## Security documentation

- [Threat model](docs/threat-model.md) — trust boundaries, prompt-injection and content-safety controls, watcher SSRF limits, policy-hook sandboxing, and consumer guidance.
- [OSPS Baseline Level 1 self-assessment](docs/security/osps-baseline-l1.md) — mapping against OpenSSF OSPS Baseline v2026.08.28, complemented by the [OpenSSF Scorecard workflow](.github/workflows/scorecard.yml).

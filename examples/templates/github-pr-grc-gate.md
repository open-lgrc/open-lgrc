## Summary of Change

<!-- Describe what this pull request ships, changes, or deprecates. -->

## Open LGRC Compliance Release Gate

Check every box that applies to this change:

- [ ] **Ships a downloadable client, mobile/desktop app, SDK, container, or a cloud backend required by one:** Evaluate whether the release enters **EU Cyber Resilience Act** scope (Regulation (EU) 2024/2847, including remote data processing solutions under Art. 3(2)); confirm SBOM generation in CI and 24-hour ENISA exploit triage readiness.
- [ ] **Adds, swaps, fine-tunes, or rebrands an AI model, chatbot, or synthetic-content generator:** Update AI system inventory, check provider vs. deployer role shift, and confirm user AI disclosure and machine-readable output marking (EU AI Act Art. 50, South Korea AI Basic Act Arts. 31–35, Viet Nam AI Law No. 134/2025/QH15 Arts. 11 & 29(2), China CAC AI Labeling Measures).
- [ ] **Introduces or changes personal-data collection, special-category data, retention, or cross-border transfers:** Verify purpose limitation, data minimization, retention TTL, access logging, and large-scale or potential-breach obligations (EU GDPR, UK GDPR, Israel PPL/Data Security Regulations, South Korea PIPA 72h potential-leak notice, China Decree No. 790 Art. 28 >=10M personal-data threshold).
- [ ] **Touches sanctions screening, restricted markets, or ownership checks:** Verify 31 CFR chapter V / OFAC 50 Percent Rule screening and escalation workflow (`ets.sanctions-50pct-screening`).
- [ ] **Introduces or changes an upstream AI/cloud/OSS supplier dependency:** Check supplier contract flow-downs (sub-24h actively-exploited vulnerability notice, secondary-use/retraining restrictions, model-swap notice, and deployer indemnity/reimbursement where applicable, e.g., Viet Nam AI Law Art. 29(2)).
- [ ] **None of the above:** Internal refactor or UI change with no new shipped boundary, AI capability, personal-data flow, or supplier dependency.

## Deterministic Evaluation Evidence

If any compliance box above is checked, run Open LGRC against your system context and paste the Markdown summary below (or attach it to the linked launch ticket):

```bash
lgrc evaluate \
  --graph dist/lgrc-graph.json \
  --context <path-to-context.yaml> \
  [--overlay <path-to-org-overlay.yaml> --system-id <system-id>] \
  --format markdown
```

<!-- Paste `lgrc evaluate --format markdown` output here. -->

### Sign-Off Checklist

- [ ] `escalation_required` is `false`, **or** qualified legal/GRC review is recorded here: `@legal-reviewer`
- [ ] `needs_more_information` is `false` (all required metrics and jurisdiction nexus buckets were supplied), **or** missing inputs are tracked before launch.
- [ ] Every `upcoming_principles` deadline within the product's support window has an owner and target milestone.
- [ ] `graph_digest` and `evaluated_as_of_date` are recorded above for audit replay.

> Informational only, not legal advice. Verify every applicable obligation against the cited official texts before shipping.

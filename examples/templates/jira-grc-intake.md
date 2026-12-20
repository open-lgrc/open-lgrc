# Product / Feature GRC Intake Ticket (Open LGRC)

**Title:** `[LGRC] Compliance Scoping: <Product / Feature Name>`
**Labels:** `lgrc`, `privacy`, `ai-governance`, `product-security`, `commercial`

## 1. Product & Market Scope

- **Product / Feature Name:**
- **Target Launch Date (`as_of_date`):** `YYYY-MM-DD`
- **Delivery Model:**
  - [ ] Standalone cloud SaaS (browser/API only)
  - [ ] Shipped desktop/mobile app, SDK, container, on-prem software, or connected device
  - [ ] Cloud backend required by a shipped client/device (check EU CRA Art. 3(2) remote data processing boundary)
- **ISO 3166 Jurisdictions (`jurisdictions`):** (e.g. `DE`, `GB`, `US-CA`, `IL`, `KR`, `VN`, `CN`)
- **Jurisdiction Nexus (`jurisdiction_nexus`):**
  - `corporate_establishment`:
  - `customer_markets`:
  - `compute_regions`:
- **Cross-Border Data Flows (`data_flows`):** (e.g. `IL -> DE`, `KR -> US`)

## 2. Canonical Open LGRC Context Snippet

Fill in only confirmed facts. Leave unknown metrics or nexus buckets omitted so `lgrc evaluate` surfaces them as `needs_more_information: true` instead of guessing.

```yaml
as_of_date: "2026-12-20"
jurisdictions: ["DE", "KR", "VN", "CN"]
jurisdiction_nexus:
  corporate_establishment: ["DE"]
  customer_markets: ["DE", "KR", "VN", "CN"]
  compute_regions: ["DE"]
actor_roles: ["controller", "ai_provider"]
ai_risk_tier: "limited" # prohibited | high | limited | minimal | gpai
risk_appetite: "conservative" # conservative | balanced | pragmatic
triggers:
  - "personal_data_collection"
  - "ai_direct_user_interaction"
  - "synthetic_content_generation"
  # Add exact trigger IDs from `taxonomy/triggers.yaml` (or `lgrc_vocabulary`):
  # - "deepfake_or_public_interest_ai_content"
  # - "high_risk_ai_deployment"
  # - "ai_rebranded_third_party_model"
  # - "third_party_ai_procurement"
  # - "personal_data_breach_suspected"
  # - "network_data_processing"
  # - "special_category_data"
  # - "bias_testing"
  # - "counterparty_onboarding"
metrics:
  # records_count: 10000000
  # authorized_users_count: 150
  # sanctioned_ownership_pct: 0
```

Run and paste output:

```bash
lgrc evaluate --graph dist/lgrc-graph.json --context context.yaml --format markdown
```

## 3. Shared Engineering Controls Check

- [ ] **Release inventory & SBOM:** Product components, shipped client boundaries, AI models/roles, and data flows tracked in CI.
- [ ] **AI transparency & synthetic marking:** Default user AI notice and machine-readable provenance/marking enabled where in scope (EU AI Act Art. 50, Korea AI Basic Act Art. 31, Viet Nam AI Law Art. 11, China CAC Labeling Measures).
- [ ] **Data governance & logging:** Purpose limitation, minimization, retention TTL, and tamper-evident access/processing logs verified.
- [ ] **Incident triage readiness:** SecOps runbook maps statutory notice clocks across active markets (including 72h GDPR/Korea PIPA potential-leak notice, 24h EU CRA early warning where applicable, Israel severe-incident notice, OFAC 10-business-day reporting).

## 4. Upstream Supplier & Commercial Flow-Down Check

Verify vendor/model-provider contracts cover:

- [ ] **Sub-24h security/exploit notice SLA** where shipped software or remote data processing feeds an EU CRA reporting obligation.
- [ ] **AI provider documentation, model-swap notice, and watermark/metadata integrity** so downstream deployers can fulfill Art. 50 / Korea / Viet Nam / China transparency duties.
- [ ] **Deployer reimbursement / indemnity flow-down** where local law imposes joint or primary liability on commercial deployers with a statutory recourse right against providers (for example, Viet Nam Law on AI No. 134/2025/QH15 Art. 29(2)).
- [ ] **Secondary-use & subprocessor limits** in DPAs covering telemetry, fine-tuning, evaluation datasets, and deletion on termination.

## 5. Legal / GRC Sign-Off

- **Graph digest:** `sha256:...`
- **Escalation required:** Yes / No
- **Unverified (`beta`) principles requiring primary-source review:**
- **Counsel / DPO Reviewer:** `@handle`
- **Decision & Date:**

> Informational only, not legal advice. Provided as is, without warranty. Verify against the cited official texts.

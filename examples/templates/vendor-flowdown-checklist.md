# Upstream Vendor Flow-Down & AI Procurement Checklist (Open LGRC)

> Operational procurement and engineering-GRC checklist mapped to Open LGRC records (`schema_version: 0.1`, checked `2026-12-20`). Informational only, not legal advice. Verify every clause against the cited official texts with qualified counsel.

Use this checklist when signing or renewing cloud, SDK, software-component, data-processor, or third-party AI model agreements for products shipping across the EU, UK, US, Israel, South Korea, Viet Nam, and China. Pair it with a deterministic context evaluation (`lgrc evaluate --context <context.yaml> --format markdown`).

---

## 1. Software, SDK, Connected Backend & Commercial OSS Suppliers (EU CRA)

*Grounded in [`eu.cra.2024`](../../library/sources/eu.cra.2024.yaml) (Regulation (EU) 2024/2847; Art. 14 reporting applies `2026-09-11`, full Annex I / SBOM / Art. 24 duties apply `2027-12-11`; domain expansion proposed in [RFC 0001](../../docs/rfc/0001-cyber-product-security-domain.md)).*

- [ ] **Remote data processing boundary (`eu.cra.2024#art-3-1-2`):** Confirm whether the supplier provides a shipped component (SDK, library, mobile/desktop package, container, firmware) or a cloud backend without which your shipped product cannot perform one of its functions. Standalone browser/API SaaS is outside CRA Art. 3(2), whereas connected backends pull suppliers into your CRA release boundary.
- [ ] **Sub-24-hour active-exploit notice (`eu.cra.2024#art-14`):** Replace legacy "72 hours" or "without undue delay" security notice clauses with a **sub-24-hour SLA** (target 8–12 hours from supplier awareness) for actively exploited vulnerabilities and severe security incidents so your team can meet ENISA's 24-hour early-warning clock.
- [ ] **Machine-readable SBOMs & vulnerability handling:** Require SPDX or CycloneDX SBOM delivery on every major release and security patch, plus security maintenance aligned with your product's support period.
- [ ] **Open-source steward vs. commercial vendor clarity (`eu.cra.2024#art-24`):** Document patching ownership, copyleft distribution exposure (`copyleft_distribution`), and IP indemnity scope.

---

## 2. Third-Party AI Model, API & Agent Suppliers (EU, South Korea, Viet Nam, China)

*Mapped to [`ai.eu-transparency-disclosure`](../../library/principles/ai.eu-transparency-disclosure.yaml), [`ai.eu-synthetic-content-marking`](../../library/principles/ai.eu-synthetic-content-marking.yaml), [`ai.kr-transparency-and-labeling`](../../library/principles/ai.kr-transparency-and-labeling.yaml), [`ai.kr-high-impact-governance`](../../library/principles/ai.kr-high-impact-governance.yaml), [`ai.vn-classification-and-marking`](../../library/principles/ai.vn-classification-and-marking.yaml), [`comm.vn-ai-deployer-reimbursement`](../../library/principles/comm.vn-ai-deployer-reimbursement.yaml), and [`ai.cn-synthetic-content-labeling`](../../library/principles/ai.cn-synthetic-content-labeling.yaml).*

- [ ] **Secondary-use limits beyond "no model training" (`priv.min.dpa-purpose-clause`):** Itemize and restrict prompt caching, safety/abuse review logs, automated evaluation pipelines, and "service improvement" reuse—not only foundation-model retraining.
- [ ] **Advance notice of silent model swaps & region fallbacks:** Require direct advance notice before a supplier swaps underlying model weights, enables new agentic tool calls, or routes fallback inference to a new compute region (which can invalidate cross-border transfer assessments or `jurisdiction_nexus.compute_regions`).
- [ ] **White-label / rebranding provider shift (`vn.ai-law.2025#art-3-4`, `eu.ai-act.2024#art-25-1`, trigger `ai_rebranded_third_party_model`):** Circulating or putting a third-party AI system into use under your own name, brand, or trademark triggers statutory Provider obligations across all risk tiers in Viet Nam (Art. 3(4)) and shifts provider duties onto you for high-risk systems under the EU AI Act (Art. 25(1)). Bind suppliers to supply technical dossiers, learning-data summaries, and inspection cooperation while respecting statutory trade-secret shields for weights/source code (`vn.ai-law.2025#art-14-1-e`, `kr.ai-basic-act.2025#art-34`).
- [ ] **Viet Nam strict deployer reimbursement (`comm.vn.ai-reimbursement-clause`, `vn.ai-law.2025#art-29-2`):** Under Art. 29(2), the deploying party of a high-risk AI system must compensate aggrieved parties first even when operating in full compliance, and may seek reimbursement from the provider/developer *"subject to any agreement between the parties."* Include an explicit contractual reimbursement and indemnity clause before deploying third-party high-risk AI in Viet Nam.
- [ ] **Machine-readable output provenance (`ai.eu-mark.machine-readable-provenance`, `ai.cn-label.dual-layer-metadata`, `ai.vn.marking-and-inspection-logs`):** Confirm whether generated audio, image, video, and text carry interoperable provenance metadata (such as C2PA or file-header metadata under China CAC Measures Art. 5 / GB 45438-2025) and forbid tools that strip required labels (`cn.ai-content-labeling.2025#art-10`).

---

## 3. Data Processors & Cloud Infrastructure (EU/UK GDPR, Israel, South Korea, China)

*Mapped to [`priv.data-minimization`](../../library/principles/priv.data-minimization.yaml), [`priv.il-high-security-level`](../../library/principles/priv.il-high-security-level.yaml), [`priv.kr-pipa-potential-breach-notice`](../../library/principles/priv.kr-pipa-potential-breach-notice.yaml), and [`priv.cn-large-scale-network-data`](../../library/principles/priv.cn-large-scale-network-data.yaml).*

- [ ] **Potential-leak & ransomware alteration notice (`priv.kr.vendor-potential-leak-sla`):** Require processors handling Korean personal data to notify **suspected or likely** breaches—explicitly including ransomware alteration, forgery, or damage—immediately without waiting for forensic confirmation, enabling amended PIPA 72-hour subject warnings and redress disclosures (`kr.pipc-pipa-amendment.2026`).
- [ ] **Tamper-evident audit & entrustment log retention:** Align processor log-retention commitments with the strictest applicable jurisdiction in your scope:
  - Israel medium/high security databases: **>= 24 months** automatic access logging (`il.data-security-regs.2017#reg-10`);
  - China network data sharing/entrustment: **>= 3 years** processing logs (`cn.network-data-security.2024#art-12`, control `priv.cn.d790-3yr-entrustment-logs`) plus **24-hour** notice for vulnerabilities threatening national security/public interest (`art-10`).
- [ ] **Hard deletion & subprocessor location locks (`priv.min.dpa-purpose-clause`, `priv.min.retention-ttl`):** Require verifiable hard deletion upon purpose completion or termination (not indefinite soft-delete backups) and advance approval for new offshore subprocessors.
- [ ] **Sanctions & beneficial-ownership warranties (`ets.sanctions-50pct-screening`):** Confirm counterparty ownership screening against the OFAC 50 Percent Rule (`us.ofac-regulations.31cfr`, `us.ofac-50pct.2014`) where U.S. nexus applies.

---

## 4. Pending Regional Proposals (Verify Primary Texts Before Contracting)

For jurisdictions currently tracked in [`docs/content-proposals/india-dpdp-and-vn-pdpl.md`](../../docs/content-proposals/india-dpdp-and-vn-pdpl.md) pending direct primary-source verification in Open LGRC:

- **India DPDP Act 2023 / DPDP Rules 2025 & CERT-In Directions:** Verify statutory processor indemnity exposure (Data Fiduciary penalty liability up to INR 250 crore from 13 May 2027), live 6-hour CERT-In cyber-incident reporting, 12-month log retention, immediate + 72-hour breach reporting, and under-18 behavioural-tracking restrictions against the official Gazette text with Indian counsel.
- **Viet Nam PDPL No. 91/2025/QH15:** Verify the 60-day outbound cross-border transfer dossier timeline (Art. 20, noting that initial Art. 20 outbound transfer dossiers are excluded from Art. 38(2)'s 5-year SME/startup DPIA/DPO deferral) and subprocessor location-change notice obligations against the authoritative Vietnamese statute with local counsel.

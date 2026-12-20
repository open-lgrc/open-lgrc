# Content Proposals Pending Primary-Source Text Verification

**Prepared:** 2026-12-20  
**Purpose:** Track high-priority global GRC regimes identified from multi-regime practitioner work whose official publisher texts could not be opened directly during automated verification (due to HTTP 403 bot protection or JS-only statutory viewers). Per [`AGENTS.md`](../../AGENTS.md) and [`CONTRIBUTING.md`](../../CONTRIBUTING.md), Open LGRC never fabricates citations, section numbers, thresholds, or URLs from secondary summaries—each item below lists the exact primary text a human contributor must open before authoring a source card and principles.

---

## 1. India — Digital Personal Data Protection Act, 2023 & DPDP Rules, 2025 (`IN`)

**Why it matters:** India's DPDP Rules, 2025 (notified as `G.S.R. 846(E)` in November 2025, with core substantive obligations reported to take effect 18 months later on 13 May 2027) introduce concrete engineering controls—including 1-year minimum log retention, zero-threshold personal data breach notification, purpose-bound erasure, Consent Manager interoperability, and verifiable parental consent plus a ban on tracking/behavioral advertising for children under 18.

**Why deferred on 2026-12-20:** Direct HTTP requests to `meity.gov.in` returned HTTP 403 (bot/WAF block). We did not bypass the block or encode rule numbers from secondary summaries.

**Primary-source verification checklist for contributor:**
1. Open the official Gazette of India (`egazette.gov.in`) or MeitY (`meity.gov.in`) PDF for:
   - **The Digital Personal Data Protection Act, 2023** (No. 22 of 2023, assented 11 August 2023);
   - **The Digital Personal Data Protection Rules, 2025** (`G.S.R. 846(E)`, November 2025) and commencement notification(s).
2. Verify exact section/rule numbers, effective dates (`phased_dates`), and verbatim scope for:
   - Notice & consent requirements (Act s. 5–6; Rules Schedule/Rule 3);
   - Reasonable security safeguards & 1-year log retention (Act s. 8(5); Rule 6);
   - Personal data breach notification to Data Protection Board & affected Data Principals (Act s. 8(6); Rule 7 — verify "without delay" + 72-hour detailed update wording);
   - Data erasure & retention schedules (Act s. 8(7); Rule 8 & Third Schedule);
   - Processing of children's personal data (under 18), verifiable parental consent, and prohibition on tracking/behavioral monitoring/targeted advertising (Act s. 9; Rule 10);
   - Statutory penalty schedule (Act Schedule — up to INR 250 crore).
3. Propose source cards `in.dpdp-act.2023.yaml` and `in.dpdp-rules.2025.yaml` plus principles (`priv.in-dpdp-security-and-breach`, `priv.in-dpdp-children-consent-and-no-tracking`) and a golden eval covering `as_of_date` before and after the commencement cliff.

---

## 2. Viet Nam — Personal Data Protection Law No. 91/2025/QH15 (`VN`)

**Why it matters:** Complements Viet Nam's Law on Artificial Intelligence No. 134/2025/QH15 (already encoded in [`library/sources/vn.ai-law.2025.yaml`](../../library/sources/vn.ai-law.2025.yaml)). Reported to take effect on `2026-01-01`, imposing impact-assessment and 60-day cross-border transfer dossier requirements (including when AI inference or fallback runs on servers outside Viet Nam).

**Why deferred on 2026-12-20:** No directly openable official National Assembly / Government Gazette full text (Vietnamese authoritative text or official Government News translation) was retrievable without third-party paywall/secondary mirrors.

**Primary-source verification checklist for contributor:**
1. Open the authoritative Vietnamese text of **Luật Bảo vệ dữ liệu cá nhân số 91/2025/QH15** on the National Assembly portal (`quochoi.vn`) or National Legal Database (`vbpl.vn` / `congbao.chinhphu.vn`), plus any official English translation on `en.baochinhphu.vn`.
2. Verify exact effective date (`2026-01-01`), implementing decree status, and verbatim articles for:
   - Outbound cross-border personal data transfer impact assessment dossier and 60-day submission window (reported Art. 20);
   - Personal data processing impact assessment (DPIA) filing requirements;
   - Statutory penalty caps and exemptions for SMEs/startups.
3. Propose source card `vn.pdpl.2025.yaml` (declaring Vietnamese as `is_authoritative: true`), principle `priv.vn-cross-border-transfer-dossier` (using `transfer_scope: outbound_from_jurisdictions`), and a golden eval with `data_flows: [{from: "VN", to: "US"}]`.

---

## 3. South Korea — AI Basic Act Enforcement Decree (`시행령`) Numeric Thresholds (`KR`)

**Why it matters:** Act No. 20676 ([`library/sources/kr.ai-basic-act.2025.yaml`](../../library/sources/kr.ai-basic-act.2025.yaml)) delegates the exact numeric thresholds for **Art. 32** (AI safety obligations for high-compute foundation models, widely reported as cumulative training compute `>= 10^26` FLOPs) and **Art. 36** (overseas business domestic-representative threshold, widely reported as global turnover `>= KRW 1 trillion`, Korean sales `>= KRW 10 billion`, or `>= 1 million` daily Korean users) to Presidential Decree (`인공지능 발전과 신뢰 기반 조성 등에 관한 기본법 시행령`).

**Why deferred on 2026-12-20:** Act No. 20676 itself was verified directly via KLRI/MOLEG (`lsiSeq=268543`) and encoded cleanly for Arts. 31, 33–35, and 43. The Korean Enforcement Decree body on `law.go.kr` requires client-side JavaScript rendering and could not be retrieved directly via plain HTTP.

**Primary-source verification checklist for contributor:**
1. Open the authoritative Korean text of the **AI Basic Act Enforcement Decree** on `law.go.kr` (MOLEG) and record its Decree number, promulgation date, and `lsiSeq` URL.
2. Verify verbatim article numbers and numeric thresholds for Art. 32 (cumulative compute FLOPs) and Art. 36 (global revenue, domestic sales, daily active Korean users), plus any grace period on Art. 43 administrative fines.
3. Add `kr.ai-basic-act-decree.2026.yaml` and threshold-gated principles (`ai.kr-frontier-safety-obligations`, `ai.kr-domestic-representative`) backed by canonical metrics in `taxonomy/metrics.yaml`.

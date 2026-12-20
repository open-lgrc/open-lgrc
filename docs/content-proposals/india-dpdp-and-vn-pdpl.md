# Content Proposals Pending Primary-Source Text Verification

**Prepared:** 2026-12-20 (updated 2026-12-21)  
**Purpose:** Track high-priority global GRC regimes identified from multi-regime practitioner work whose official publisher texts could not be opened directly during automated verification (due to HTTP 403 bot protection or JS-only statutory viewers). Per [`AGENTS.md`](../../AGENTS.md) and [`CONTRIBUTING.md`](../../CONTRIBUTING.md), Open LGRC never fabricates citations, section numbers, thresholds, or URLs from secondary summaries—each item below lists the exact primary text a human contributor must open before authoring a source card and principles.

---

## 1. India — Digital Personal Data Protection Act, 2023, DPDP Rules, 2025 & CERT-In Directions (`IN`)

**Why it matters:** India's DPDP Rules, 2025 (notified as `G.S.R. 846(E)` on 13 November 2025 alongside parent-Act commencement notification `G.S.R. 843(E)`, with Rule 4 Consent Manager registration opening 13 November 2026 and substantive Data Fiduciary obligations plus the penalty Schedule taking effect on 13 May 2027) introduce concrete engineering controls—including standalone itemised notices with an option to access in English or any of the 22 Eighth Schedule languages (Act s. 5(3) & Rule 3), 1-year minimum log retention (Rule 6(1)(e)), zero-threshold two-stage personal data breach notification (Rule 7), purpose-bound erasure, Consent Manager interoperability, and verifiable parental consent plus a ban on tracking/behavioural advertising for children under 18 (s. 9, Rule 10 & Fourth Schedule). In parallel, CERT-In `Direction No. 20(3)/2022-CERT-In` (28 April 2022) under IT Act s. 70B(6) already enforces a live 6-hour cyber-incident reporting clock.

**Why deferred on 2026-12-20:** Direct HTTP requests to `egazette.gov.in` / `meity.gov.in` Rules Gazette PDFs returned HTTP 403 (bot/WAF block). We did not bypass the block or encode rule numbers from secondary summaries.

**Primary-source verification checklist for contributor:**
1. Open the official Gazette of India (`egazette.gov.in`) or MeitY (`meity.gov.in`) PDFs for:
   - **The Digital Personal Data Protection Act, 2023** (No. 22 of 2023, assented 11 August 2023) and MeitY Commencement Notification **`G.S.R. 843(E)`** (13 November 2025);
   - **The Digital Personal Data Protection Rules, 2025** (`G.S.R. 846(E)`, 13 November 2025);
   - **CERT-In Cyber Security Directions** (`No. 20(3)/2022-CERT-In`, 28 April 2022, under IT Act s. 70B(6)).
2. Verify exact section/rule numbers, effective dates (`phased_dates`), and verbatim scope for:
   - Standalone itemised notice & option to access in English or any of the 22 Eighth Schedule languages (Act s. 5(3)–6; Rule 3);
   - Reasonable security safeguards & 1-year minimum log retention (Act s. 8(5); Rule 6(1)(e));
   - Personal data breach notification to Data Protection Board & affected Data Principals (Act s. 8(6); Rule 7 — verify "without delay" Stage 1 + 72-hour Stage 2 detailed report wording) alongside CERT-In's 6-hour cyber-incident clock;
   - Data erasure & retention schedules (Act s. 8(7); Rule 8 & Third Schedule);
   - Processing of children's personal data (under 18), verifiable parental consent, prohibition on tracking/behavioural monitoring/targeted advertising, and narrow Fourth Schedule exemptions (Act s. 9; Rule 10; Fourth Schedule);
   - Statutory penalty schedule attaching to the Data Fiduciary (Act s. 33(1) & The Schedule — up to INR 250 crore for s. 8(5) security safeguards and INR 200 crore for s. 8(6) breach notice / s. 9 children's data).
3. Propose source cards `in.dpdp-act.2023.yaml`, `in.dpdp-rules.2025.yaml`, and `in.certin-directions.2022.yaml` plus principles (`priv.in-dpdp-security-and-breach`, `priv.in-dpdp-children-consent-and-no-tracking`) and a golden eval covering `as_of_date` before and after `2027-05-13`.

---

## 2. Viet Nam — Personal Data Protection Law No. 91/2025/QH15 (`VN`)

**Why it matters:** Complements Viet Nam's Law on Artificial Intelligence No. 134/2025/QH15 (already encoded in [`library/sources/vn.ai-law.2025.yaml`](../../library/sources/vn.ai-law.2025.yaml)). Entered into force on `2026-01-01`, imposing 60-day cross-border personal data transfer impact assessment dossiers (Art. 20, including when AI inference or fallback runs on servers outside Viet Nam), 60-day processing DPIAs (Art. 21), 72-hour breach reporting (Art. 23), and revenue-linked administrative fines up to 5% of prior-year revenue for serious transfer violations (Art. 8).

**Why deferred on 2026-12-20:** Only the official Government News (`baochinhphu.vn`) enactment summary was retrievable via plain HTTP without JS/WAF gates on the full Vietnamese Gazette PDF.

**Primary-source verification checklist for contributor:**
1. Open the authoritative Vietnamese text of **Luật Bảo vệ dữ liệu cá nhân số 91/2025/QH15** on the National Assembly portal (`quochoi.vn`) or National Legal Database (`vbpl.vn` / `congbao.chinhphu.vn`), plus any implementing decree (such as Decree 356/2025/ND-CP).
2. Verify exact effective date (`2026-01-01`), implementing decree thresholds, and verbatim articles for:
   - Outbound cross-border personal data transfer impact assessment dossier and 60-day submission window (**Art. 20** / `Điều 20`);
   - General personal data processing impact assessment (DPIA) filing (**Art. 21** / `Điều 21`) and periodic/change updates (**Art. 22** / `Điều 22`);
   - 72-hour personal data breach reporting to MPS A05 (**Art. 23** / `Điều 23`);
   - Statutory penalty caps (**Art. 8** — up to 5% of prior-year revenue for serious cross-border transfer violations) and **Art. 38(2)** (`Điều 38 khoản 2`) transitional relief (confirming that the 5-year optional deferral for qualifying small enterprises and startups covers **Arts. 21, 22, and 33(2)** only—**not** initial **Art. 20** cross-border transfer dossiers—and falls away for data-processing service vendors, direct sensitive-data processing, or large-scale subject counts).
3. Propose source card `vn.pdpl.2025.yaml` (declaring Vietnamese as `is_authoritative: true`), principle `priv.vn-cross-border-transfer-dossier` (using `transfer_scope: outbound_from_jurisdictions`), and a golden eval with `data_flows: [{from: "VN", to: "US"}]`.

---

## 3. South Korea — AI Basic Act Enforcement Decree (`시행령`) Numeric Thresholds (`KR`)

**Why it matters:** Act No. 20676 ([`library/sources/kr.ai-basic-act.2025.yaml`](../../library/sources/kr.ai-basic-act.2025.yaml)) delegates the exact numeric thresholds for **Art. 32** (AI safety obligations for high-compute foundation models: cumulative training compute `>= 10^26` FLOPs) and **Art. 36** (overseas business domestic-representative designation under **Enforcement Decree Art. 29** / `시행령 제29조`: prior-year total revenue `>= KRW 1 trillion`, prior-year **AI-service sector revenue** `>= KRW 10 billion` [`인공지능서비스 부문의 전년도 매출액이 100억 원 이상`, converted at prior-year average exchange rate and not limited to domestic Korean sales], or `>= 1 million` average daily Korean users over the final 3 months of the preceding year, plus an enforcement-history trigger) to Presidential Decree (`인공지능 발전과 신뢰 기반 조성 등에 관한 기본법 시행령`).

**Why deferred on 2026-12-20:** Act No. 20676 itself was verified directly via KLRI/MOLEG (`lsiSeq=268543`) and encoded cleanly for Arts. 31, 33–35, and 43. The Korean Enforcement Decree body on `law.go.kr` requires client-side JavaScript rendering and could not be retrieved directly via plain HTTP watcher fetch.

**Primary-source verification checklist for contributor:**
1. Open the authoritative Korean text of the **AI Basic Act Enforcement Decree** on `law.go.kr` (MOLEG) and record its Decree number, promulgation date, and `lsiSeq` URL.
2. Verify verbatim Korean article numbers and numeric thresholds for Art. 32 (cumulative compute FLOPs) and Art. 36 / Enforcement Decree **Art. 29** (prior-year total revenue, prior-year AI-service sector revenue, average daily Korean users over the final 3 months of the prior year, and incident/order prong), plus MSIT's administrative-fine grace period guidance on Art. 43(1).
3. Add `kr.ai-basic-act-decree.2026.yaml` and threshold-gated principles (`ai.kr-frontier-safety-obligations`, `ai.kr-domestic-representative`) backed by canonical metrics in `taxonomy/metrics.yaml`.

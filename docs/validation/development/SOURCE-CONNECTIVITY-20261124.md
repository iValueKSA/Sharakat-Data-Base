# Source Connectivity Diagnosis and Geography Approval Trace — 2026-11-24

**Branch:** `feature/baseline-reestablish`. Local commits only; no push.
**Scope:** targeted read-only probes (one request per endpoint per user agent, spaced; no sync, no collection, no enumeration), a read-only browser-pane check, and a repo-document trace. **No data was written. No block was bypassed. No proxy, VPN, IP rotation, or header spoofing beyond a normal browser-like user agent.**

**FINAL_DECISION: PARTIAL.**
- TLS: fixed for two sources (`kfu`, `rcjy-investment-opportunities`). Verification is not disabled.
- Connectivity: five sources are blocked or unreachable from this workstation. Two are suspended or down at the source, and three need an owner decision or a Saudi-network vantage to confirm (see the table).
- Geography: a loadable dataset exists in the repo and matches the production digest. It has **no formal approval record** that satisfies the approval checklist. The NOT_VERIFIED decision was never formally superseded.

## EGRESS_COUNTRY_ASN

Neutral IP lookup (`ipinfo.io`, GET, no identifying data sent):

- Country: **JO** (Jordan). Region and city: Amman.
- ASN and org: **AS48832, Jordanian mobile phone services Ltd.**
- Timezone: Asia/Amman.

Cloudflare edge colo for the probed sites was **AMM** (Amman), consistent with this egress. **This workstation is not in Saudi Arabia.** The original workstation (where the historical data was collected) is not documented here as having the same egress; that difference is a plausible contributor to the geo-blocking hypothesis, but it is not proven (see GEO_BLOCK_EVIDENCE).

## PER_SOURCE_DIAGNOSIS

Probes: one request per endpoint per user agent, 2.5 s apart. "Collector UA" is the collector's own identifier; "browser UA" is a normal Chrome user agent. Browser pane: read-only navigations.

| Source | Endpoint (adapter) | Collector UA | Browser UA | Browser pane | Classification | Evidence |
|---|---|---|---|---|---|---|
| alahsa-opportunities | `https://alahsa-opportunities.com/` (`app/adapters.py:394`) | 302 → `/cgi-sys/suspendedpage.cgi` (403); Cloudflare, colo AMM | identical | Title **"Account Suspended"**, "This Account has been suspended. Contact your hosting provider." (HTTP 403) | **SOURCE_DOWN** (hosting account suspended). Not a geo rule. | Page content is an account-level suspension notice. The same page appears in the browser pane. |
| ahda | `https://www.ahda.gov.sa/sitemap.xml` (`app/adapters.py:55-56`) | 403 `403 Forbidden`, `via: 1.1 google`, body 134 bytes | identical | 403 "403 Forbidden" | **GEO_OR_WAF_BLOCKED (suspected)** | Bare 403 from a Google-fronted edge, identical across clients. No WAF-specific page to attribute. Geo vs IP reputation not separable from this evidence. |
| kfu | `https://www.kfu.edu.sa/ar/Departments/Investment/Documents/Newdesign/…html` (`app/adapters.py:714`) | TLS: self-signed certificate in chain | identical | not tested in pane | **OK_AFTER_FIX** (see TLS_FIX) | Verifies under strict checks against the Mozilla bundle; returns 200 after the fix. |
| rcjy-investment-opportunities | `https://invest.rcjy.gov.sa/InvestmentPortal/` (`app/adapters.py:2250`) | TLS: unable to get local issuer certificate | identical | not tested in pane | **OK_AFTER_FIX** (see TLS_FIX) | Verifies under strict checks against the Mozilla bundle; returns 200 after the fix. |
| mwan | `https://mwan.gov.sa/en/investment-opportunities` (`app/adapters.py:2129`) | TCP connect timeout (12 s) | TCP connect timeout | page load failed | **UNKNOWN** (unreachable from this egress) | DNS resolves; TCP 443 to the resolved address does not complete. Browser pane fails identically. Not TLS: the MWAN pinned intermediate is loaded (see TLS_FIX). |
| modon | `https://modon.gov.sa/en/InvestmentOpportunities` (`app/adapters.py:890`) | 200 body "Request Rejected … support ID …" (F5-style block page) | identical | "Request Rejected" (same support-ID page) | **GEO_OR_WAF_BLOCKED** | A WAF block page returned with HTTP 200, identical for the collector and the browser. Geo cause unconfirmed. |
| ncp | `https://ncp.gov.sa/en/MediaCenter/News/Pages/default.aspx` (`app/adapters.py:1075`) | TCP connect timeout (13 s) | TCP connect timeout | navigation refused by the pane's policy | **UNKNOWN** (unreachable from this egress) | DNS resolves; TCP 443 times out. The pane could not navigate, so no browser comparison is available. |
| pif | `https://www.pif.gov.sa/en/private-sector-hub/explore-opportunities/` (`app/adapters.py:1655`) | 403, Cloudflare (colo AMM), HTML challenge body | **403** (same Cloudflare page) | **loads normally**, content rendered | **WAF_BOT_BLOCKED** (client fingerprint) | The browser pane renders the page, and a `curl` request with the same browser UA returns 200. The Python HTTP client is rejected, so Cloudflare bot management is keyed on the TLS/client fingerprint. **Not bypassed** (see RECOMMENDATIONS). |

Recorded sync errors reproduced: `alahsa-opportunities` (403 suspended), `ahda` (403), `kfu` and `rcjy` (TLS), `modon` (FAILED with no message → 200 block page), `mwan` and `ncp` (FAILED with no message → TCP timeout), `pif` (INCOMPLETE with no message → Cloudflare 403). The empty messages for modon, mwan, ncp and pif are now explained by these probes.

## TLS_FIX

**Diagnosis (per source, exact chain errors):**

- `kfu`: `self-signed certificate in certificate chain`. The served chain is DigiCert G5 (`DigiCert G5 TLS RSA4096 SHA384 2021 CA1`) → `DigiCert TLS RSA4096 Root G5`. The root is present in the Mozilla bundle (certifi) but not in the Windows store used by Python on this machine. OpenSSL verifies the same chain against its own bundle.
- `rcjy-investment-opportunities`: `unable to get local issuer certificate`. The served chain is `*.rcjy.gov.sa` → `GlobalSign GCC R46 OV TLS CA 2025`. The issuer `GlobalSign Root R46` is not served and is absent from the Windows store. The Mozilla bundle contains it.
- Windows store vs certifi: both sources **fail** against the Windows store and **verify** against certifi (`certifi.where()`, version 2026.11.20), with `CERT_REQUIRED` and hostname checking.

**Fix (on this branch):**

- `app/tls.py`: sources listed in `_CERTIFI_TRUST_SOURCES = {"kfu", "rcjy-investment-opportunities"}` use `ssl.create_default_context(cafile=certifi.where())`. Every other source keeps the OS default. Strict verification, `CERT_REQUIRED`, and hostname checking are unchanged. No pinned or disabled verification was added for these two sources.
- `certifi` is already a dependency of `httpx` (version 0.28.1). It is not pinned in `requirements.txt`; see RECOMMENDATIONS.

**Tests:**

- `tests/test_source_tls.py::test_kfu_and_rcjy_trust_the_mozilla_root_bundle_with_strict_verification` (new): asserts `CERT_REQUIRED`, `check_hostname`, and that the context trusts `GlobalSign Root R46` and `DigiCert TLS RSA4096 Root G5`.
- Existing: `test_non_mwan_sources_keep_the_default_strict_trust_configuration` still passes.

**Re-probe after the fix** (through `app.tls.create_source_ssl_context`, single request each):

- `kfu`: TLS **VERIFIED**; HTTP 200.
- `rcjy-investment-opportunities`: TLS **VERIFIED**; HTTP 200.

**MWAN and the known strict-TLS test:**

- The pinned DigiCert Global G2 intermediate (`app/certificates/mwan-digicert-global-g2-tls-rsa-sha256-2020-ca1.pem`, SHA-256 verified by code) is loaded in the MWAN context: the context contains `DigiCert Global G2 TLS RSA SHA256 2020 CA1`.
- `tests/test_source_tls.py::test_mwan_context_keeps_strict_tls_and_loads_only_pinned_source_issuer` still fails here, with `52 > 52`. On this Windows machine the default context already includes that intermediate in the OS store, so the assertion "context has more CAs than default" is not a valid test of the pin here. The failure is a test-assumption issue, not a TLS defect. **The test was not changed.**
- MWAN's current blocker is the TCP timeout above, not TLS.

## GEO_BLOCK_EVIDENCE

What supports a geographic or network block:

- The egress is Jordan (AS48832), and the Cloudflare colo is Amman. Several Saudi government sites are blocked or unreachable from here.
- AHDA and MODON reject both the collector and the browser pane with the same response, which rules out a client-specific rule for those two. Their responses don't name a country.
- MWAN and NCP time out at TCP level. That behavior is consistent with network-level blocking of this egress, but a timeout alone does not establish geography.

What argues against a geo cause, or leaves it unproven:

- Alahsa-opportunities is an account suspension, not a geo block.
- PIF is blocked for the Python client but loads in the browser pane, so the block targets client fingerprints.
- No probe was made from a Saudi-located network. Testing from one would be the only way to separate geo from reputation or fingerprint causes. Using a proxy or VPN to do so is forbidden here.

**Conclusion:** the geo hypothesis is **plausible but not proven** for AHDA, MODON, MWAN and NCP. It is not supported for alahsa-opportunities (account suspension) or PIF (fingerprint).

## GEOGRAPHY_DATASET_TRACE

**Dataset:** `saudi_administrative_units`, version **`taadeen-public-gis-20261102-v3`**.

| Attribute | Value | Source |
|---|---|---|
| Canonical digest (recomputed with `app.geographic_references.canonical_dataset_digest`) | `ec0f22308cc4b6960c5c39aad416f7d7dafa5c13d5b2c7afd56a13f9dc634b8b` | recomputed here; equals `metadata.content_sha256` and the production `reference_sha256` |
| Units | 163: 1 country, 13 regions, 149 governorates | repo file |
| Repo file | `docs/validation/deployment/nationwide-geographic-expansion/evidence/saudi-administrative-reference-20261102.json` | this repo |
| Source | Taadeen GIS MapServer (`gis.taadeen.sa`), layers 2 (governorates) and 3 (regions) | metadata `source_url` |
| Retrieved | 2026-11-02 | metadata `retrieved_at_utc` |
| Operator | "Codex remediation, verified public GIS snapshot" | metadata `operator` |
| Loaded into the live database | 2026-11-02, in the remediation run | `NATIONAL-DATA-READINESS-REMEDIATION-20261102.md` |
| Pre-load backup | `backups/20261102T094506Z-pre-national-data-remediation.dump`, SHA-256 `4c438751…` (not on this machine) | same document |
| Production use | Al-Ahsa unit 501 assignments on 2026-11-11 (`reference_version: taadeen-public-gis-20261102-v3`); production release 2026-11-18 reports geography summary `taadeen-public-gis-20261102-v3`, 6,659 Masters, 6,309 mapped, Al-Ahsa 518 / 447 / 71 unmapped | production evidence and `furas-first-booklet-20261118/PRODUCTION-RELEASE-REPORT-20261118.md` |
| Licence | `license_name`: "Publicly accessible official government GIS service; **explicit license not asserted**"; `reuse_basis`: "Public access accepted by project task policy; **no formal license claim**" | metadata |
| Authority flags | `source_authority_verified: true`, `completeness_verified: true`, `parent_relationships_verified: true`, `public_access_verified: true` | metadata — set by the remediation operator, not by a custodian |

**Supersession and conflicts (dates):**

- 2026-11-01 `GEOGRAPHIC-REFERENCE-DECISION-20261101.md`: "We do not yet have a verified, production-usable Saudi geographic reference." Region, governorate and city: **NOT_VERIFIED**. Reuse rights, effective and version date, and a machine-readable contract were not established.
- 2026-11-01 `GEOGRAPHIC-REFERENCE-APPROVAL-CHECKLIST.md`: "no production reference approved." It requires written reuse rights for the exact version, a custodian, verified IDs and parents, and an effective date.
- 2026-11-02 `NATIONAL-DATA-READINESS-REMEDIATION-20261102.md`: "Result: COMPLETE." The dataset was loaded and marked operational. It does not record a licence, a custodian letter, or an owner sign-off against the checklist. National UI and map flags were left off "pending activation approval."
- 2026-11-03 to 2026-11-04 (`FINAL-NATIONAL-EXPANSION-ACCEPTANCE-20261103.md`, `FINAL-AUTHENTICATED-NATIONAL-GO-LIVE-20261104.md`, `FINAL-NATIONAL-UI-MAP-ACCEPTANCE-20261104.md`): go-live is **PARTIAL**; national UI, dashboard and map remain disabled. Live map activation returned HTTP 504 and the map flag was **rolled back**.
- 2026-11-09 `GEOSA-AUTHORITATIVE-BOUNDARY-ACQUISITION-AND-CRS-PLAN-20261109.md`: `AUTHORITATIVE_BOUNDARY_REFERENCE = NOT_ACQUIRED`; `BOUNDARY_REPLACEMENT_READINESS = NOT_READY`; `GEOGRAPHIC_CORRECTION_AUTHORIZATION = NOT_AUTHORIZED`. It states that the saved reference "is version taadeen-public-gis-20261102-v3" and identifies GeoSA as the required authority.
- 2026-11-18 production release report: the v3 dataset is in use for the geography summary.

Nothing in the repo records a later document that supersedes the NOT_VERIFIED decision for this dataset. The 2026-11-02 remediation and the 2026-11-18 release describe operational use, not approval.

## GEOGRAPHY_APPROVAL_STATUS

| Question | Answer | Basis |
|---|---|---|
| Is a loadable dataset in the repo? | **Yes.** `saudi-administrative-reference-20261102.json`, digest verified. | recomputed digest matches production |
| Did production load it? | **Yes**, on 2026-11-02, and used it through 2026-11-18. | remediation record, production evidence |
| Is there a licence or written reuse right for it? | **No.** The licence is "not asserted" and the reuse basis is "project task policy". | metadata |
| Is there a custodian authority confirmation? | **No.** Authority flags were set by the remediation operator. | metadata |
| Is there an owner or governance approval that supersedes NOT_VERIFIED? | **No formal record found.** | repo search; 2026-11-09 plan says GeoSA authority is still NOT_ACQUIRED |
| Does it meet the approval checklist? | **No.** It fails the licence, custodian and written-reuse items. | checklist |
| Status | **Loadable: yes. Formally approved: no.** Operational use exists without approval. | — |

The historical production figures (6,659 Masters, 6,309 mapped, Al-Ahsa 518 / 447) were produced with this dataset. Reproducing them requires loading it, which is a governed decision (Part 2 of this task forbids loading).

## RECOMMENDATIONS

**Connectivity (in order):**

1. **alahsa-opportunities:** account suspended at the hosting provider. Ask the source owner to restore the account or confirm a new endpoint. No technical fix on our side.
2. **pif:** a Cloudflare bot-management block on the Python client. Do not change the client to mimic a browser fingerprint. Ask PIF for an official feed or API, or an allow-list for the collector.
3. **ahda, modon:** WAF or geo blocks, unconfirmed. Run one manual check from a Saudi-located network that the owner controls. If it succeeds, the block is geographic and the fix is a source-owner allow-list or an official data channel. Do not use a proxy or VPN to make the collector appear Saudi.
4. **mwan, ncp:** TCP timeouts from this egress. Repeat the same probe from the owner's Saudi network before concluding.
5. **kfu, rcjy:** TLS fix applied on this branch. Owner review and merge decision required. No further action.

**TLS:**

6. Pin `certifi` explicitly in `requirements.txt` (currently transitive through `httpx`) so the trust store is reproducible. This was **not** done here because it changes the dependency set and needs owner approval.
7. Re-examine the MWAN strict-TLS test on Windows: its count assertion does not reflect the pin on this machine. Replace it with a check on the pinned fingerprint, under review, not by weakening verification.

**Geography:**

8. Do not treat the v3 dataset as approved. Obtain written reuse terms from Taadeen (or GeoSA) for the exact dataset and version, record a custodian confirmation, and only then decide whether to load it. Until then, the platform can operate with `NO_VERIFIED_REFERENCE`.
9. Record the owner's decision explicitly: either accept v3 with a documented risk acceptance (noting "no formal license claim"), or wait for the licensed GeoSA package.

## FILES_MODIFIED

- `app/tls.py`: certifi trust for `kfu` and `rcjy-investment-opportunities`; strict verification unchanged.
- `tests/test_source_tls.py`: one new test for the two sources.
- `docs/validation/development/SOURCE-CONNECTIVITY-20261124.md` (this report).

## Verification

- Targeted probes: 16 HTTP requests (8 endpoints × 2 user agents), 2.5 s apart, plus the egress lookup and the browser-pane navigations listed above.
- Re-probe after the TLS fix: `kfu` and `rcjy` verified and HTTP 200.
- `tests/test_source_tls.py`: 3 passed, 1 failed (the MWAN count assertion, explained above, unchanged).
- Not run: the full suite (no change beyond `app/tls.py`). The sync was not run; no collection, publication or data writes were made.

## Remaining blockers

- Five sources are blocked or unreachable from this egress (see the table). Two are down at source; three need owner confirmation or a Saudi-network check.
- The geography dataset has no formal licence or approval record, so it cannot be treated as approved for further loading.
- The MWAN count assertion in `tests/test_source_tls.py` is a test-assumption issue on Windows; it is left failing and documented.

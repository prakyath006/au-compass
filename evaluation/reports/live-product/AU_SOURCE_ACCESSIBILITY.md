# AU Bank source accessibility · December 18, 2026

**Decision** The PS-01 brief identifies AU Bank’s public site as the correct source and permits sitemap-led discovery of authorised public URLs. The approved-corpus network intake cannot proceed from this environment today. AU Bank’s robots file was accessible, but its advertised sitemap index returned a Cloudflare challenge. The direct assessment stopped there. No product page, FAQ or PDF body was retrieved by the canary or admitted to ingestion.

## Scope and restrictions

- The AI Discovery brief permits sitemap-based discovery and indexing of authorised public URLs, with an automatic check of the authorised inventory at least every 24 hours. The shortlisted Idea Phase deck maps this requirement to collection and refresh.
- The bank identifies `www.au.bank.in` as its current official website host. Its migration notice identifies `www.aubank.in` as the former domain. No redirect from that domain was tested, and it is outside this canary. [AU Bank domain migration notice](https://www.au.bank.in/pdfs/stock-exchange-disclosure/eca/2025-26/disclosure-under-regulation-30-of-sebi-lodr2025-20251028-change-of-website-domain-name.pdf)
- The current robots file advertises `sitemap-index.xml`, `sitemap.xml` and `blog-sitemap.xml`. The general crawler group allows `/` and disallows `/sample-homepage`. It separately blocks named crawlers such as `Python-urllib` and `Wget`. There was no published `Crawl-delay` or request-rate directive in the returned file. The assessment identified itself with a project-specific user-agent and used no crawler impersonation. [AU Bank robots.txt](https://www.au.bank.in/robots.txt)
- The site disclaimer permits browsing and limits ordinary downloads to personal, non-commercial use with attribution notices retained. It conditions public or commercial reuse on written permission. The hackathon brief establishes the intended project scope. Confirm whether its written authorisation covers the exact corpus, retained snapshots, model processing, and public demo reuse. The robots rules and indexed search visibility do not resolve these usage questions. [AU Bank website disclaimer](https://www.au.bank.in/disclaimer1)

## Direct canary observations

Two serial HTTPS GET requests with roughly 21 seconds between their HTTP response dates. No automatic redirect following, identity changes, retries, cookies reused between the two requests, or automated discovery of child URLs. The accessible response was the robots policy alone. No `429` or redirects were observed on the two requests.

| Endpoint | Response | Disposition |
| --- | --- | --- |
| `https://www.au.bank.in/robots.txt` | HTTP `200`, `text/plain`, response date `06:30:00 GMT` | Used to determine the permitted assessment and discover sitemap locations. |
| `https://www.au.bank.in/sitemap-index.xml` | HTTP `403`, `text/html`, `server: cloudflare`, `cf-mitigated: challenge`, response date `06:30:21 GMT` | Stopped on the challenge. No sitemap entries were read. |
| `https://www.au.bank.in/sitemap.xml` | Advertised by robots, untested | Deferred after the stop. |
| `https://www.au.bank.in/blog-sitemap.xml` | Advertised by robots, untested | Outside the first product canary. |

## Candidate inventory for confirmation

These are official URLs surfaced in an existing search index. They fit the brief’s public product and support content categories. Their direct HTTP accessibility, canonical redirects, exact approval status and version currency remain unverified. Keep them out of the runnable approved manifest until those checks pass.

| Document | Candidate use |
| --- | --- |
| [AU Value Savings Account](https://www.au.bank.in/personal-banking/savings-account/savings-account-value) | Product terms and branch-specific balance conditions. Capture the branch classes and the alternative deposit criterion together. |
| [Fixed deposit interest rates](https://www.au.bank.in/interest-rates/fixed-deposit-interest-rates) | Term and customer-class-specific table. Keep effective date, tenor, deposit band and exceptions together. |
| [AU LIT Credit Card](https://www.au.bank.in/personal-banking/credit-cards/lit-credit-card) | Public card terms and an informational answer. Keep application forms out of intake and defer executable card rules. |
| [Term deposits FAQs](https://www.au.bank.in/term-deposits-faq) | Public servicing questions, with FAQ question-and-answer extraction checked after access. |
| [Service fees and charges](https://www.au.bank.in/service-fee) and [resident savings fee schedule PDF](https://www.au.bank.in/content-fragmnets/pdf/service-fees/savings-account/consolidated-SOC-Resident-Savings-Accounts-EN.pdf) | Use the official fee page to verify which PDF and effective version apply. Keep superseded PDFs, variant mismatches and unresolved contradictions out of executable coverage. |

Exclude authenticated services, application and transaction flows, API endpoints, tracking-query variants, legacy or cross-host redirects that are outside the approved scope, and broad blog or media discovery. A search listing is a pointer and supplies no ingestion evidence or financial facts.

## Next ingestion step

Ask the organiser or AU Bank to confirm the small current-host corpus and provide a supported way to access it, such as an authorised feed or a bank-supplied snapshot with canonical URLs, effective dates and refresh metadata. Include the exact `403`, URL and timestamp in the request. If the approved method provides five or six directly accessible items, begin with exact `document_seeds` and matching exact `document_rules` in an isolated `g4-approved` project. Use one worker, zero retries, and at most 0.5 requests/second or the lower rate the bank authorises. Recheck robots and scope at each redirect and stop on any denial or challenge. For an approved offline corpus, keep live crawling disabled and use the local transport after provenance verification. Run deterministic-only intake first. Reconcile each source and effective version, review every executable financial rule, then activate behind the Recovery Safety Fence. A supplied snapshot can validate ingestion and answers. Coverage and freshness over 24 hours require an approved refreshable source. See the [first authorised release checklist](REAL_DATA_CANARY.md) and [integration runbook](../../../LIVE_INTEGRATION_RUNBOOK.md).

## December 19 Chromium recheck

The organiser clarified that PS-01 participants should address ingestion independently and suggested Chromium. A standard Playwright Chromium navigation with stock installed Chrome, a fresh browser context for each URL, a declared AU Compass user-agent suffix, one worker, zero retries and a four-second minimum request interval produced the following result.

| URL | Actual response | Result |
| --- | --- | --- |
| `https://www.au.bank.in/robots.txt` | HTTP `200`, `text/plain`, 6,458 bytes, `06:21:01 GMT` | The applicable rules allowed the sitemap and disallowed `/sample-homepage`. The three sitemap declarations were unchanged in the response. |
| `https://www.au.bank.in/sitemap-index.xml` | HTTP `403`, `text/html`, `server: cloudflare`, `cf-mitigated: challenge`, `06:21:06 GMT` | Stopped at the response headers and issued no further requests. |

Two outbound requests, zero retries, zero redirects, zero HTTP 429s. All six shortlisted public documents were untested after the denial, including the fee-schedule PDF. No bank document, hash, source version, parsed fact or citation entered the approved database. No real-data release activation or evaluation of customer questions, multilingual retrieval or comparisons took place. Synthetic acceptance remains separate.

The new Chromium transport plugs into the existing crawler `Response` contract, so URL scope, robots checks, canonical redirects, capture timestamps, byte hashes, parsers, effective-date fields, compiler review, quarantine and release activation remain on the existing path. It captures rendered HTML and returns the original decoded XML, plain-text and PDF bytes. It blocks unrelated requests and browser frames, uses fresh storage and latches on denials or rate limits. The optional worker mode is `app.evolve --chromium --once`; the raw CLI can only stage. Real browser regression against a local test server verified JavaScript rendering, suppression of unapproved fetches, frames and popups, no redirect auto-follow, and a latched denial. These fixture results establish adapter behaviour only.

The next submission-ready step is to send the recorded URL, time and `cf-mitigated` value to the organiser and request an approved export or a supported access path for the exact shortlist. Keep the published synthetic preview available while that dependency is open. If a snapshot is supplied, reconcile it against canonical URLs, dates and permissions before deterministic staging and review. Do not substitute search-index snippets, an alternate host, or a different browser identity for the denied source.

## December 19 exact-URL assessment

The project owner reported that the five shortlisted HTML pages opened in ordinary Chrome. A separate automated assessment used one fresh standard Chromium context per URL, the applicable robots policy, one worker, a four-second minimum interval, zero retries and zero redirect hops. The manifest listed six exact URL seeds and had no sitemap entries. The run made two requests and stopped at the first denial.

| Source | Controlled result |
| --- | --- |
| Current host `robots.txt` | HTTP `200`, `text/plain`, `06:35:37 UTC`. |
| AU Value Savings Account | HTTP `403`, `cf-mitigated: challenge`, `06:35:43 UTC`. No product content admitted. |
| Fixed-deposit rates, AU LIT credit card, service fees, term-deposit FAQs, and resident savings fee-schedule PDF | Untested after the stop. Their automated access status is unknown. |

**Coverage:** One of six content URLs attempted, zero of six captured or ingested, five untested, and zero redirects or HTTP 429 responses. No sitemap was visited in this run. The earlier sitemap limitation remains. No banking document contents, provenance hashes or real evidence citations were obtained. No AU Bank rule was compiled or activated, and there were no real-data browser comparisons or multilingual answers to validate.

### Private supplied-snapshot workflow

The project owner has switched this work to offline intake. Automated AU Bank requests stopped after the direct-seed denial. The exact-URL manifest and bundle templates are in the ignored `evaluation/private/au-direct-url-assessment/` directory. Their approval and capture fields require actual source information before use.

The existing intake and one-shot Evolve worker now accept a permitted local bundle of exact seed URLs. The importer checks the approval reference, file path bounds, SHA-256, capture time, HTML canonical link if present, challenge content, PDF signature, and any declared date against the extracted source date. The normal parser and compiler keep the original capture time, the hash, and the source locator. The audit counts supplied files separately from live fetches. A synthetic HTML/PDF regression verified staging, compilation, evidence metadata, human review and the continued recovery activation block with zero network requests.

Collect the five permitted HTML saves and original fee PDF or an approved organiser export. The current CSV workflow supports first publication in a new offline environment after human review and fresh local inventory validation. Use the original capture timestamps and exclude cookies and session exports. The offline workflow requires manual recapture and cannot demonstrate automated 24-hour website refresh. [CSV intake procedure](../../../data/README.md) · [Synthetic verification](OFFLINE_INVENTORY.md)

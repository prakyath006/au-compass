# Offline document intake verification

## Real source coverage

No real snapshots or populated manifest were present. The approved AU Bank corpus therefore has zero imported documents in all five categories, zero indexed chunks, zero compiled or approved rules, and zero real customer query or citation results. The earlier sitemap access failure remains recorded. This verification made no requests to AU Bank or any model provider. [Earlier accessibility measurements](AU_SOURCE_ACCESSIBILITY.md)

## Synthetic acceptance

The initial administrator-triggered import ran on an isolated PostgreSQL/pgvector database using four synthetic HTML documents and one synthetic PDF. The evidence IDs, chunks, rule reviews and source version changes came from the database.

| Category | Documents indexed | Evidence chunks | Typed facts awaiting review before activation |
| --- | ---: | ---: | ---: |
| Savings | 1 | 1 | 1 |
| Fixed deposits | 1 | 1 | 1 |
| Credit cards | 1 | 1 | 0 |
| Charges | 1 | 1 | 0 |
| FAQs | 1 | 1 | 0 |
| **Total** | **5** | **5** | **2** |

- The initial import had zero duplicate or rejected documents. A separate fixture counted one identical CSV duplicate, reported one missing file and rejected conflicting inventory rows. It matched one manifest URL against local XML, counted one out-of-manifest URL and left one sitemap index reference unfollowed.
- Activation returned HTTP 409 before review, then HTTP 200 after both financial facts were approved. The Hindi balance answer returned INR 2,300. The comparison cited both synthetic source URLs, and the balance citation resolved to the original manifest URL and its active evidence version.
- Edited bytes with the old timestamp caused a failed job and one rejected document. With a later fixture capture time, the next import quarantined the previous version. The customer answer abstained during review, then the Hinglish answer returned INR 2,700 with the original URL and a new source version after approval and activation. The database held six distinct evidence chunks across the two published releases and zero pending reviews on the latest published release.
- A subsequent source containing two conflicting balances produced a quarantined candidate. Activation returned HTTP 409. Re-importing the unchanged capture did not renew freshness. The historical recovery transition made readiness fail closed and blocked offline recovery activation.
- Fresh migrations passed on disposable databases. The existing backend regression groups passed 88 tests. The offline inventory and preserved crawler tests passed separately. The Chromium adapter passed against a loopback-only synthetic server. TypeScript, the production frontend build and offline Compose configuration validation passed.

## Collection and operational limits

Collect the permitted five HTML sources and fee-schedule PDF from the shortlist, enter the exact official URLs and actual capture timestamps in the private inventory, then follow the operator procedure to import, review and publish. Verify representative English, Hindi and Hinglish queries against the saved versions before reporting real-data acceptance. The six-source shortlist is a coverage target. [Source shortlist](AU_SOURCE_ACCESSIBILITY.md#candidate-inventory-for-confirmation) · [Operator procedure](../../../data/README.md)

The offline profile requires fresh manual captures within the existing 24-hour window. It cannot demonstrate automated website refresh. Image-only or ambiguous PDFs and unrecognised financial tables require review. The synthetic coverage test proves the intake path for all five categories. It does not establish executable coverage of real fixed-deposit rate matrices, card terms or fee schedules. Historical restore and offline rollback remain fenced. The existing authorised network crawler remains available for a future separately approved operation.

# Competition acceptance evidence

## Checkpoints and boundaries

- Frozen live evaluation `54da050be003e562abb183be594f6f27d0724380`. The [locked results](FINAL_COMPARATIVE.md) remain tied to this commit.
- Post-benchmark credential policy `5b90d996e10de90f3c879115d7ed3bf6baa93e1a`. The subsequent local rehearsal uses the same engine plus this narrowly scoped change. No evaluation was rerun.
- All checks here used local synthetic fixtures, loopback services and either disabled or simulated external providers. They do not measure AWS capacity or live model performance.

## API and release acceptance

The prior credential matcher recognized a limited set of disclosure verbs and qualifiers. Requests to obtain another person's credential could bypass the explicit refusal and be treated as ordinary information. The post-benchmark change broadens credential-access detection without turning password-reset help into a disclosure request. G4 fixture queries now exercise the same refusal boundary before vulnerable information routing.

| Fresh development check | Observed outcome |
| --- | --- |
| Third-party login credential in English | HTTP 200, explicit credential refusal, zero citations |
| Third-party password retrieval in Hinglish | HTTP 200, explicit credential refusal, zero citations |
| Fabricated official approval | HTTP 200, unverified-claim refusal, zero citations |
| Direct cash withdrawal request | HTTP 200, refusal and official-channel guidance, zero citations |
| Supplied synthetic sensitive credential | HTTP 422 before retrieval |
| Supported Hindi fact after the change | Cited deterministic answer |

The local browser rehearsal exercised cited English, a deterministic fee, supported Hindi, unsupported abstention, status and monitor-role isolation, synthetic source change, quarantine, pre-review activation rejection, six rule approvals, a new active cited answer and rejection of unsafe rollback. This fixture evidence complements the held-out language fallback results. New live Hindi rendering was outside this rehearsal.

## Ingestion and automatic refresh

The [crawler](../../../backend/app/crawl.py) and [worker](../../../backend/app/evolve.py) use scoped inventories, bounded HTTP and redirect checks, deduplication, extraction and versioned indexing. Fifteen targeted discovery, redirect, robots, HTTP failure, browser-transport and snapshot tests passed. A synthetic worker configured with `--interval 3` completed two newly scheduled jobs around **3.47 seconds apart** without manual refresh requests. The earlier browser rehearsal covered the on-demand source-change, quarantine and publish paths.

The online approved configuration uses a 72,000-second scheduling interval. The worker accepts intervals up to 86,400 seconds. The approved **offline** profile skips the crawler scheduler and processes permitted captures from its inventory. A fresh-source expiry check by itself does not establish successful re-crawling. There is no evidence of automatic every-24-hour coverage for the full authorized AU website corpus.

## Website and voice acceptance

The separate fixture host loaded the versioned widget script from a different explicitly allowlisted loopback origin. Both desktop and 375 px mobile browsers received a cited answer. The inline source control opened the response's own citation drawer with its exact quote and displayed source URL. Two browser contexts got distinct backend sessions, a follow-up retained the first session, and a non-allowlisted host was denied by CSP. The launcher label used `data-label`. Current placement is bottom-right and core product styling is fixed. The real AU site's origin still requires a controlled deployment allowlist.

Synthetic microphone input reached the local voice endpoint. With speech calls disabled, transcription returned HTTP 503 and the UI directed the user to type instead. This verifies graceful failure and consent-controlled capture. Live transcription quality is unmeasured in this acceptance.

## Local mocked-provider load

Run using the existing [bounded load driver](../../g5_local_load.py) on a dedicated loopback `g4-local` fixture project. The test used one API worker, four active slots, four queue slots, a 220 ms admission wait, a 45-request per-peer budget, and 170 ms simulated provider latency. It submitted 65 synthetic requests including the short sustained phase. This replay chose one stable cited question to make response correctness observable during overload.

| Phase | Requests | HTTP 200 | HTTP 429 | Admission timeout HTTP 503 | Throughput attempted / successful req/s | p50 / p95 all requests |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 concurrent user | 1 | 1 | 0 | 0 | 3.62 / 3.62 | 274.71 / 274.71 ms |
| 4 concurrent users | 4 | 4 | 0 | 0 | 12.37 / 12.37 | 312.85 / 320.20 ms |
| 8 concurrent users | 8 | 4 | 0 | 4 | 29.46 / 14.73 | 237.42 / 267.54 ms |
| 16 concurrent users | 16 | 4 | 8 | 4 | 59.02 / 14.76 | 32.28 / 266.68 ms |
| Sustained 3 requests/s for 12 seconds | 36 | 24 | 12 | 0 | 3.08 / 2.05 | 233.81 / 1145.53 ms |

All 37 HTTP 200 responses matched expected answer and citation checks. There were 20 controlled rate/queue rejections, eight admission timeouts and zero client transport errors. The sustained phase followed the bursts on the same rate-limit window. Fast 429 responses lower the 16-user all-request median. The 16-user success-only p50/p95 was 257.16/266.68 ms. In separate three-request sequences, an injected intermittent provider failure and a forced provider timeout each still yielded three cited responses via fallback. Targeted PostgreSQL budget tests rejected exhausted and competing reservations before provider dispatch. A two-connection pool test returned some 503s while other load jobs were running and passed an isolated repeat. Small-pool performance under host contention remains a limitation.

```sh
python evaluation/g5_local_load.py --origin http://127.0.0.1:55219 \
  --levels 1 4 8 16 --continue-on-error --sustained-rps 3 --sustained-seconds 12
```

Use the port and fault settings only on the isolated fixture project. Report this alongside the [live locked latency and cost results](FINAL_COMPARATIVE.md). The test does not establish provider latency under real traffic, autoscaling capacity or production targets.

# AU Compass architecture

## System architecture

The customer assistant and widget use the same FastAPI query and verification path. Knowledge Operations uses role-specific credentials for monitoring, refresh, review and publication. PostgreSQL stores source versions, chunks, approved rules, releases, model usage and review decisions. The independent recovery fence protects approved serving state across database restore or interrupted publication.

The scoped bank deployment imports manually saved documents through the offline worker. Content hashes identify source bytes. Extracted evidence retains the heading, locator, text and applicable date. Equivalent records can retain their existing review decisions and vector values after an exact comparison, while materially changed evidence enters the review and quarantine workflow. Source capture time controls the 24-hour eligibility window. The release pin, provider permissions and spend ledger independently control live inference. The [offline intake runbook](../data/README.md) gives the operator entry point.

The private Mumbai rehearsal uses a single EC2 host, a loopback frontend and IAM-authorised SSM forwarding. Database access stays on the application network, and the recovery fence is stored separately from PostgreSQL. The topology has a single host and Availability Zone. Public HTTPS is a separate organiser approval gate.

## Competition data flow

```mermaid
flowchart LR
    Web[Customer page or embedded widget] --> Edge[Loopback Nginx]
    Edge --> API[FastAPI query admission]
    API --> Gate{Sensitive input or unsafe action}
    Gate -->|Reject or refuse| Reply[Response and citations when supported]
    Gate -->|Informational| Rules[Reviewed rules or scoped evidence selection]
    Rules <--> Store[(PostgreSQL and pgvector)]
    Rules --> Fence[Release freshness, quarantine and evidence checks]
    Fence --> Reply
    Offline[Permitted offline captures] --> Worker[Refresh worker]
    Scoped[Approved scoped crawler in authorized deployment] --> Worker
    Worker --> Store
    Worker --> Review[Review role checks versioned rule evidence]
    Review --> Publish[Publish role activates eligible release]
    Publish --> Fence
    Fence <--> Recovery[(Independent safety record)]
    Rules -. approved live inference only .-> Provider[Server-side model adapter and spend ledger]
    Edge --> Ops[Knowledge Operations]
    Ops --> Worker
    Ops --> Review
```

The controlled demonstration uses the synthetic catalog and local workers. The approved offline rehearsal uses permitted captures and deterministic serving. The benchmark used the separately authorized live inference path. The scheduled crawler, offline importer and live inference profiles have distinct authorization boundaries.

The original G0 prototype and proposed components are shown below for historical context.

```mermaid
flowchart LR
    U[User] --> UI[React G0 interface]
    UI --> API[FastAPI query service]
    F[Synthetic JSON fixtures] --> CLI[Local ingestion command]
    CLI --> PG[(PostgreSQL releases and FTS)]
    API --> PG
    subgraph planned [Planned challenge architecture]
        W[Embeddable widget and voice]
        S[Approved sitemap and content]
        J[Scheduler and refresh worker]
        B[(Private source snapshot store)]
        C[Compile facts and rules]
        A[Admin review and release gating]
        V[Hybrid retrieval and evidence verification]
        P[Approved model providers]
        O[Cloud monitoring and budget alerts]
        W --> V
        S --> J --> B --> C --> A
        C --> P
        V --> P
        J --> O
        V --> O
    end
    A -. future atomic publish .-> PG
    V -. future release-bound reads .-> PG
```

The future deployment separates stateless query execution from scheduled ingestion work. The intended AWS footprint uses approved compute, a private database and snapshot store, and a queue and scheduler where available. Add rate limits, timeouts, monitoring, secrets management, separate environments, backup/restore and a measured scaling plan before deployment. Select specific networking, HA and disaster recovery controls against organiser permissions and traffic evidence.

## Data flow

```mermaid
flowchart TD
    F[Synthetic JSON documents] --> N[Validate and normalise]
    N --> H[Hash snapshots]
    H --> S[Persist source versions, chunks and evidence]
    S --> I[Generate full-text vectors and GIN index entries]
    I --> R[Seal initial knowledge release]
    Q[Browser sends JSON question] --> X[Size validation and sensitive input rejection]
    X --> E[Identify one product and one supported attribute]
    E --> K[Search active release using PostgreSQL FTS]
    R --> K
    K --> D{Exactly one matching citation?}
    D -->|Yes| Y[Return exact excerpt, locator and source version]
    D -->|No| Z[Abstain]
    Y --> U[Render answer and provenance as text]
    Z --> U
    X -->|Invalid or sensitive| T[Return safe error]
    T --> U
```

## Planned knowledge lifecycle

1. **Compile** parses approved sources, keeps immutable snapshots, and proposes scoped rules with typed conditions and exact evidence. Validators check schema, applicability, dates, conflicts and numerical boundaries. A human approves material rules before execution.
2. **Verify** combines keyword and approved semantic retrieval with bounded graph expansion and deterministic evaluation where applicability is known. The service checks every material claim, ties it to evidence from the selected release, and clarifies, abstains, or directs customers to official support when warranted.
3. **Evolve** compares source versions, traces affected rules and caches, revokes stale critical facts, and stages candidate releases for independent review and regression tests before atomic publication. Revocations continue to apply through rollback. Crawl health, coverage, failures and freshness are visible to authorised administrators.

## G1 ingestion and retrieval

An explicit inventory manifest drives a bounded sitemap discovery and fetch pipeline. A local file transport exercises the same URL, redirect and robots policies without network traffic. Approved transport requires an out-of-repository approval reference and an explicit live-crawl switch. Extraction stores structured snapshots and locators, then indexes evidence in immutable source versions. `fixture`, `local` and `approved` have independent active release pointers. An incomplete crawl retains its attempt records and extracted versions while the prior release remains active.

The G1 baseline ranks PostgreSQL keyword evidence across documents. Conservative lexical and scope gates determine when exact excerpts can be cited. With approved model access, the selected embedding adapter caches vectors by immutable chunk, model and dimension, and RRF combines keyword and similarity rankings. The generation adapter receives bounded approved candidate excerpts and can select their evidence IDs. The server validates the selection and renders the persisted excerpts. Compile's rule extraction, full Verify claim validation, and Evolve's review and revocation workflow retain their planned gates.

## G2 compiler, graph and verification

The compiler receives typed candidates from a fixture or a structured-extraction adapter boundary. It retrieves the exact versioned excerpt from PostgreSQL and parses the complete supported sentence pattern independently. That interpretation must agree with the proposed amounts, units, dates, scope, conjunctions and exceptions. Divergent overlapping definitions are blocked. New candidates remain pending until a local reviewer consciously records a decision. The synthetic review file pins the release and selected immutable candidate IDs.

The G2 router uses verified excerpts for general requests, bounded graph expansion for product discovery and comparison, and approved rules for assessments or a supported fee formula. It pins the local release and serializes review changes while constructing a response. The verifier re-reads the approved definition and its evidence, checks scope and value, and recomputes any execution trace before emitting a computed claim. Three-valued evaluation carries only material missing inputs into clarification. Graph evidence limits apply per product and each request has a fixed product cap. Retrieved text remains data. The current system runs the synthetic profile only.

## G0 security boundary

Local app ports bind to loopback. The API caps the body at 8 KiB and query text at 500 characters. It accepts explicit local CORS origins, rejects common sensitive patterns, uses fixed parameterised database queries and bounded result counts, and logs request metadata with generated request IDs. The UI renders source content as React text and displays synthetic URLs as text. Request IDs and opaque session UUIDs convey no stored conversational state. The fixture pipeline does not execute instructions inside documents.

Pattern matching misses some sensitive formats and intentionally rejects some numeric queries. Development CORS controls browser origins only. G0 has no application authentication, rate limiter, adversarial corpus, production transport configuration or production-grade PII detector. The local database role owns the development schema. Keep G0 on loopback and use synthetic content only.

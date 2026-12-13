# AU Compass architecture

## System architecture

G0 runs the fixture ingestion command, PostgreSQL, FastAPI, and a standalone React client. The adjacent planned services are shown for context.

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

## G0 security boundary

Local app ports bind to loopback. The API caps the body at 8 KiB and query text at 500 characters. It accepts explicit local CORS origins, rejects common sensitive patterns, uses fixed parameterised database queries and bounded result counts, and logs request metadata with generated request IDs. The UI renders source content as React text and displays synthetic URLs as text. Request IDs and opaque session UUIDs convey no stored conversational state. The fixture pipeline does not execute instructions inside documents.

Pattern matching misses some sensitive formats and intentionally rejects some numeric queries. Development CORS controls browser origins only. G0 has no application authentication, rate limiter, adversarial corpus, production transport configuration or production-grade PII detector. The local database role owns the development schema. Keep G0 on loopback and use synthetic content only.

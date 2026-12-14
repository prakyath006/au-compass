# AU Compass UI/UX refinement

## Final brand-led redesign

The previous verified design is recoverable at local commit `8001dc5502be6fcdb20686df5bac8c59eb27ddd6`. The final design is running in a separate production-style Compose project at [customer](http://127.0.0.1:55194/), [knowledge operations](http://127.0.0.1:55194/?admin=1), and [widget demonstration](http://127.0.0.1:55194/demo.html). The previous review stack remains at port `55183`. Both use synthetic fixtures.

### Design references and decisions

- AU Bank’s personal banking site groups entry points by products and services. The AU 0101 case study emphasises finding familiar banking tasks on mobile. AU Compass puts search beside a compact editorial photograph, with product comparison, eligibility, balances and fees, and banking terms as distinct entry points below. The photograph was generated for AU Compass and encoded as a local WebP. [AU Bank website](https://www.au.bank.in/) · [Ungrammary case study](https://www.ungrammary.com/work/ausmallfinancebank-fintech-uxuidesign-casestudy)
- AU Bank’s public brand guidance explains its purple and orange palette and requires prior written permission to use the official logo. The prototype applies its own purple, orange and warm neutral palette using the AU Compass mark. The customer console and the neutral demonstration host retain the visible hackathon disclosure. [AU Bank brand identity and logo terms](https://www.au.bank.in/about-us/our-brand-identity)
- The operations view uses compact secondary navigation and dense, readable lists. Desktop groups six destinations in a sidebar. Mobile uses a horizontally scrollable navigation row with single-line labels. The design uses a source table and dedicated activity, approval, release, and audit sections. [Linear interface refresh](https://linear.app/now/behind-the-latest-design-refresh) · [Vercel dashboard navigation](https://vercel.com/changelog/dashboard-navigation-redesign-rollout)

### Visual comparison

The previous welcome screen put a solid purple hero and a separate composer around a permanent conversation rail. The new welcome screen makes search part of the introduction and moves history into a compact disclosure. Comparison cells align the same source attributes across products. The operations overview replaces equally weighted cards with a summary strip, a lifecycle linked to the latest recorded refresh, and a source table. The neutral widget host uses the same typography and accent palette as the assistant. The iframe has its own close control and independently scrollable messages.

| View | Previous refinement | Final desktop | Final laptop | Final mobile |
| --- | --- | --- | --- | --- |
| Customer welcome | [Desktop](screenshots/after-welcome-desktop.png) | [Desktop](brand-screenshots/welcome-desktop.png) | [Laptop](brand-screenshots/welcome-laptop.png) | [Mobile](brand-screenshots/welcome-mobile.png) |
| Conversation and comparison | [Desktop](screenshots/after-customer-desktop.png) · [Mobile](screenshots/after-customer-mobile.png) | [Desktop](brand-screenshots/comparison-desktop.png) | [Laptop](brand-screenshots/comparison-laptop.png) | [Mobile](brand-screenshots/comparison-mobile.png) |
| Knowledge Operations | [Desktop](screenshots/after-admin-desktop.png) · [Mobile](screenshots/after-admin-mobile.png) | [Desktop](brand-screenshots/operations-desktop.png) | [Laptop](brand-screenshots/operations-laptop.png) | [Mobile](brand-screenshots/operations-mobile.png) |
| Embedded widget | [Desktop](screenshots/after-widget-desktop.png) · [Mobile](screenshots/after-widget-mobile.png) | [Desktop](brand-screenshots/widget-desktop.png) | [Laptop](brand-screenshots/widget-laptop.png) | [Mobile](brand-screenshots/widget-mobile.png) |
| Eligibility and rule checks | | [Desktop](brand-screenshots/eligibility-desktop.png) | | [Mobile](brand-screenshots/eligibility-mobile.png) |
| Fee calculation | | [Desktop](brand-screenshots/fee-calculation-desktop.png) | | [Mobile](brand-screenshots/fee-calculation-mobile.png) |
| Expanded evidence | | [Desktop](brand-screenshots/expanded-evidence-desktop.png) | | [Mobile](brand-screenshots/expanded-evidence-mobile.png) |
| Policy change, rule approval, release lifecycle | | [Policy change](brand-screenshots/policy-change-desktop.png) · [Rule review](brand-screenshots/rule-approval-desktop.png) · [Lifecycle after activation](brand-screenshots/release-lifecycle-desktop.png) | | [Rule review](brand-screenshots/rule-approval-mobile.png) |

### Evidence and limitations

- Customer evidence links use the claim citation IDs or rule evidence IDs supplied by the API. Comparison rows use source locators to align attributes. Financial values retain the backend’s text and precision. For an explicit minimum-balance question, the client can lead with the single claim backed by that locator while keeping the other claims as published conditions. Eligibility shows each evaluated condition and links to the cited rule text for alternatives and exceptions.
- The current API supplies flat three-valued checks, amounts, claim text, and cited excerpts. A richer calculation explanation would require the API to expose typed formula inputs and explicit rule grouping. The redesign preserves the supporting source language and presents the returned amount and evaluated inputs.
- The lifecycle shows reported refresh state, change count, candidate, regression results, review state, and activation where those records exist. The initial overview accurately shows that its last no-change job produced no candidate. The displayed source and queue counts reflect the endpoint’s bounded result sets.
- Edge captures use 1440 × 900, 1280 × 800, and 390 × 844. The final capture runner measured page widths and widget frame widths. Source inventory tables use contained horizontal scrolling on narrow screens. Keyboard checks cover native controls, numbered citations, and return of focus after Escape or the widget’s own close button. Sampled body, muted, purple, orange-button, warm-accent, success, error, and focus colour combinations measured at least 6.38:1. Hindi text and synthetic microphone paths were exercised. Physical-device and dedicated screen-reader sessions remain unverified.

### Final verification and Git status

| Check | Result |
| --- | --- |
| Production-style Compose | Release frontend, backend, PostgreSQL/pgvector and fixture worker ran locally. The migration and fixture initializer completed. The production build served the original WebP and the three review routes on port `55194`. |
| Backend pytest | **49 passed** across isolated databases. The G0/G1/G5 and database-error cohort ran 31 tests, G2 ran 9, G3 ran 3, and G4 ran 6. |
| Edge Playwright | **11 passed**. G0 3, G1 1, G2 1, G3 3, and G4 including focused UI checks 3. G3 and G4 used the production-style Compose frontend. The G3 cross-origin stack allowed just the configured loopback demo in addition to its own origin. The unlisted host test was blocked. |
| Operator rehearsal | A refresh user queued the change (HTTP 202). A reviewer approved six synthetic rules. A publisher activated the candidate (HTTP 200), and the server rejected activation of obsolete knowledge through rollback (HTTP 409). The new release remained active. Sign-out returned to the token prompt. |
| Static checks | TypeScript, Vite production build, Docker frontend build, `node --check` for the standalone widget, Ruff lint and format check, and `git diff --check` passed. The frontend has no separate lint command. |

The report links 22 final screenshots. The final changes are uncommitted on `feature/ui-ux-refinement` above the local recovery commit `8001dc5`. `main` remains at `0948061598592dad45f786a688ea420f555aba56`. Backend code, dependency declarations, lockfiles, and the release security configuration match the recovery checkpoint. No merge, push, cloud provisioning, live banking ingestion, or paid model calls occurred.

### Previous refinement verification

The refinement runs the verified G0–G5A application against synthetic fixtures. It starts from published commit `0948061598592dad45f786a688ea420f555aba56`. The review used the master engineering specification and the shortlisted Idea Phase presentation, including the guided customer journey, embedded widget, and knowledge operations concepts. Compile, Verify and Evolve continue to use the existing backend.

## Baseline and changes

The baseline was captured from the production-style Docker Compose release, where Nginx served the production frontend and proxied requests to FastAPI backed by PostgreSQL and pgvector. Edge showed a form-first customer interface that placed the answer below the composer, dense evidence lists, and conversation history after the response. The operations page gave release, refresh, and audit panels similar visual weight. The narrow widget scrolled the composer out of view after a response, and its host page had little surrounding content to demonstrate integration.

- **Customer and shared design**. [`main.tsx`](../../../frontend/src/main.tsx), [`answer.tsx`](../../../frontend/src/answer.tsx), [`brand.tsx`](../../../frontend/src/brand.tsx), [`styles.css`](../../../frontend/src/styles.css), and [`voice.tsx`](../../../frontend/src/voice.tsx) use deep purple navigation, restrained orange accents, and neutral surfaces. The customer view has a topic picker, accessible composer, conversation history, and follow-up suggestions. Where the API returns suitable data, comparison cards group cited claims, eligibility and fee cards render the supplied rule trace, and expandable evidence shows excerpts, exact locators, source versions, timestamps, and the release ID.
- **Knowledge operations**. [`admin.tsx`](../../../frontend/src/admin.tsx) groups active-release and worker status, coverage, refresh impact, policy changes, approvals, regression checks, quarantine, release transitions, and audit events. The six Knowledge CI/CD stages explain the workflow. Counts come from the returned records and are labelled as the records shown. The server continues to enforce separate permissions for monitoring, refresh, review, and publication.
- **Embedded widget and host**. [`v1.js`](../../../frontend/public/widget/v1.js) retains the isolated shadow root and sandboxed frame. The launcher supports keyboard operation, and Escape from the frame returns focus to the launcher. The fictional [Harbour Banking demo](../../../frontend/integration/demo.html) shows the widget beside host navigation and controls. The default release Content Security Policy remains same-origin. A temporary test deployment explicitly allowed one loopback host to exercise cross-origin integration.

## Browser evidence

The paired screenshots use the same synthetic comparison question for customer, read-only monitor view for operations, and Maple Savings question in the widget. Each image is a viewport capture. Long lists remain scrollable; the customer and widget composers stay available below the message stream.

| Viewport | Customer | Knowledge operations | Widget |
| --- | --- | --- | --- |
| 1440 × 900 | [Before](screenshots/before-customer-desktop.png) · [After](screenshots/after-customer-desktop.png) | [Before](screenshots/before-admin-desktop.png) · [After](screenshots/after-admin-desktop.png) | [Before](screenshots/before-widget-desktop.png) · [After](screenshots/after-widget-desktop.png) |
| 1280 × 800 | [Before](screenshots/before-customer-laptop.png) · [After](screenshots/after-customer-laptop.png) | [Before](screenshots/before-admin-laptop.png) · [After](screenshots/after-admin-laptop.png) | [Before](screenshots/before-widget-laptop.png) · [After](screenshots/after-widget-laptop.png) |
| 390 × 844 | [Before](screenshots/before-customer-mobile.png) · [After](screenshots/after-customer-mobile.png) | [Before](screenshots/before-admin-mobile.png) · [After](screenshots/after-admin-mobile.png) | [Before](screenshots/before-widget-mobile.png) · [After](screenshots/after-widget-mobile.png) |

Additional captures show the [customer welcome](screenshots/after-welcome-desktop.png) and a [release awaiting rule review in the reviewer role](screenshots/after-admin-pending-desktop.png).

### Customer

Browser tests exercised persisted evidence, table locators, grouped comparisons, eligibility clarification, unsupported-attribute abstention, rejection of sensitive input, and literal rendering of source markup. A synthetic Juniper Savings fee calculation returned `INR 80.00` with the provided balance displayed in the expandable trace. The mobile test verified keyboard expansion of citations, continued access to the composer, restarting a conversation, and the absence of horizontal page overflow. The capture run also measured no page-width overflow in any of the nine final interface and size combinations.

### Knowledge operations

The G4 production release showed persisted citations and enforced monitor-only access. A separate Edge rehearsal used fixture credentials for the refresh, review, and publish roles. The UI submitted a refresh (HTTP 202), approved six pending rules, and activated the candidate (HTTP 200). The server refused a rollback to the obsolete release (HTTP 409) and retained the active candidate. Sign-out returned the dashboard to the token prompt. The G3 knowledge lifecycle rehearsal also passed on a separate synthetic stack.

### Widget and accessibility

The same-origin widget worked in the production release. In the scoped cross-origin test, the permitted host queried the API and kept its controls usable. The server blocked the unlisted hostname variant under `frame-ancestors`. Edge verified keyboard opening, Escape dismissal inside the iframe, return of focus, and full fit at 375 × 700. Native controls expose language, question, microphone, and citation labels. The stylesheet provides visible keyboard focus and a reduced-motion rule. Nine sampled text, status, and focus colour pairs measured at least 6.15:1. Hindi controls and text rendered in Edge. Recorded voice used a synthetic device in the G3 test, and the permission-denied test verified that manual input remained available.

## Regression results

| Check | Result |
| --- | --- |
| Production-style Compose | Release frontend built and ran with Nginx, FastAPI, PostgreSQL/pgvector, and the fixture refresh worker. The initializer exited successfully and the backend and frontend health checks passed. |
| Backend pytest | **49 passed** across isolated databases. G0/G1/G5 and database-error tests 31, G2 9, G3 3, G4 6. The initial shared-database run failed because modules expected different seeds and active releases. Separate fresh databases and the corresponding fixture setup resolved the failures. |
| Edge Playwright | **11 passed** across G0 (3), G1 (1), G2 (1), G3 (3), and G4 with the two focused UI tests (3). G3 and G4 used the production-style Compose frontend. The other profiles used the refined frontend with their corresponding local backends. |
| Build and lint | TypeScript `tsc --noEmit`, Vite production build, Docker frontend build, standalone widget `node --check`, Ruff check and format check, and `git diff --check` passed. The frontend has no separate lint script. |

## Limits and Git status

The verification used Edge on Windows and synthetic banking fixtures. Live AU content, paid model calls, real transcription, physical mobile devices, and a dedicated screen reader session were outside this verification. Fixture responses can contain source excerpts in English even when the Hindi controls are selected. The product comparison view depends on the API supplying attributable claims. The calculation view uses the backend trace and cited rule text, without recomputing or inferring missing formula parameters.

The changes are local and uncommitted on `feature/ui-ux-refinement`. `main` remains at the published checkpoint. Application logic on the backend, API contracts, dependency lockfiles, and the release security configuration are unchanged. No merge or push was performed.

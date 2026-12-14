# AU Compass UI/UX refinement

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

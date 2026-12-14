# Third-party dependency notices

This inventory accompanies the AU Compass source release. Third-party components retain their upstream copyrights and licences. The [Python lockfile](backend/uv.lock) and [npm lockfile](frontend/package-lock.json) identify the exact versions and resolved sources of dependencies downloaded during setup. Prebuilt containers, cached wheels, and compiled frontend bundles have their own distribution requirements.

| Component | Upstream licence |
| --- | --- |
| PyMuPDF 1.28.2 and its MuPDF engine | [GNU AGPLv3 or commercial terms from Artifex](https://pymupdf.io/licensing) |
| psycopg and psycopg-binary 3.3.10 | [LGPL-3.0-only](https://github.com/psycopg/psycopg/blob/master/LICENSE.txt) |
| Alembic, Beautiful Soup, FastAPI, Pydantic, Pydantic Settings, SQLAlchemy | MIT |
| HTTPX, Protego, Uvicorn | BSD-3-Clause |
| Boto3, OpenAI Python SDK | Apache-2.0 |
| defusedxml | Python Software Foundation License |
| React and React DOM | [MIT](https://github.com/facebook/react/blob/main/LICENSE) |
| Vite, Tailwind CSS | MIT |
| TypeScript, Playwright | Apache-2.0 |
| PostgreSQL and pgvector | [PostgreSQL License](https://www.postgresql.org/about/licence/) · [pgvector licence text](https://github.com/pgvector/pgvector/blob/master/LICENSE) |

Transitive dependencies carry their own terms. Examples include Botocore and s3transfer under Apache-2.0, certifi under MPL-2.0, and tqdm under MPL-2.0 and MIT. The provider SDK licences apply to the SDK code. OpenAI and AWS services and models are subject to their respective service terms. Developer tooling is listed in the lockfiles. The source release uses synthetic fixtures and development evaluation cases.

Before distributing built artifacts, inventory the packages and bundled native libraries actually shipped, including base image layers. Include upstream copyright and licence texts, Apache `NOTICE` content where required, and any required source for MPL-covered files. For a build distributed under the AGPL option for PyMuPDF, provide Corresponding Source under AGPLv3 §6. For a hosted deployment, provide the applicable prominent offer of source for the running version under §13. For a distributed combined work that includes psycopg or psycopg-binary, include GPLv3 and LGPLv3 texts and a prominent library notice, preserve the ability to reverse engineer for debugging library modifications, and satisfy LGPLv3 §4's library replacement or relinking conditions. [AGPLv3 text](https://www.gnu.org/licenses/agpl-3.0.txt) · [LGPLv3 text](https://spdx.org/licenses/LGPL-3.0-only.html) · [Apache-2.0 text](https://www.apache.org/licenses/LICENSE-2.0) · [MPL-2.0 text](https://www.mozilla.org/en-US/MPL/2.0/)

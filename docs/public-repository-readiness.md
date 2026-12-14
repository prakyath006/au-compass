# Public repository readiness for G6

The organiser requires a publicly accessible GitHub repository at submission, complete source code, an implementation-focused PowerPoint presentation, measured results and demo screenshots. A hosted demonstration is optional. The repository remains private during G3.

- Get team approval and confirm organiser permission for every published document, dataset, screenshot and source excerpt.
- Audit the complete Git history and tracked release tree for credentials, restricted references, captured audio, query logs, private operational artifacts and local configuration. Review omissions from the audit before any visibility change.
- Include source, setup instructions, reproducible public fixtures, evaluation commands, third-party credits and compatible licences.
- Base presentation metrics on the recorded execution environment and sample sizes. Label synthetic demonstrations and provider gaps in screenshots and results.
- Verify the final visibility and evaluator access after the team authorises publication. If hosting is approved, verify the demo URL and document its access and operating limits.

## G4 preliminary review

- The release tree contains synthetic fixtures and source code. Keep organiser references, approved manifests, downloaded content, operational URLs, database dumps, logs, voice recordings and generated evaluation artifacts in private runtime storage. Organiser permission for ingestion does not establish permission to redistribute website content.
- The lockfile contains licence metadata for 164 npm package entries. The inspected React and tooling dependencies predominantly use MIT or Apache-2.0. The Python review flagged PyMuPDF’s AGPL/commercial dual licensing and psycopg’s declared LGPL-3.0-only expression for team review before choosing the repository and deployment distribution terms. A transitive audit, notices and a dependency disposition are still needed. [PyMuPDF licensing](https://pymupdf.readthedocs.io/en/latest/about.html) · [Psycopg project metadata](https://pypi.org/project/psycopg/)
- Repeat the history/working-tree scan against the exact G6 commit and verify release archives, containers, screenshots, and benchmark artifacts separately before approval.

# Contributing to AU Compass

## Branch workflow

Keep `main` ready for integration. Start each change from the latest `main` and do development on a short-lived branch.

```sh
git switch main
git pull --ff-only origin main
git switch -c feature/descriptive-name
```

Suggested branches are `feature/ai-engine`, `feature/data-pipeline`, and `feature/frontend`. The team will confirm workstream ownership before assigning responsibilities.

Coordinate before changing shared contracts, schemas, fixtures, or files another teammate is editing. Limit each branch to its stated scope. Keep unrelated formatting and refactoring in separate pull requests. Discuss overlapping edits and resolve conflicts with the teammates involved. Avoid force-pushing shared branches.

## Commits and pull requests

- Check `git status` and `git diff`, stage specific files, and review `git diff --cached` before committing.
- Use focused commits with imperative subjects that describe the change, such as `docs: clarify knowledge release approval`.
- Push your branch and open a pull request targeting `main`. Describe the purpose, affected contracts or dependencies, and the checks you ran.
- Ask a teammate to review. Resolve feedback and obtain approval before merging. Use pull requests for all changes to `main`.
- Before merging, run the checks relevant to the change. As checks become available, run the applicable lint, type, unit, integration, and build checks. Record results and flag any checks that could not be run. For documentation changes, review links and formatting.

## Credentials and local files

- Keep credentials in approved local environment files, AWS profiles, or an approved secret store. Use placeholders in any tracked `.env.example`.
- Keep API keys, AWS credentials, customer data, logs containing sensitive values, and the contents of `references/` out of commits, pull requests, and review comments.
- If a credential is exposed, revoke or rotate it promptly and coordinate cleanup with the team.

## Dependencies

- Discuss additions or version changes with the team and explain them in the pull request.
- Use the agreed toolchain and commit the dependency manifest and corresponding lockfile together when dependencies change. Review the lockfile diff for unrelated changes.

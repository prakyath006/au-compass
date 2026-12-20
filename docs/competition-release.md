# Competition release handover

## Candidate and demo

The candidate extends frozen answer-engine checkpoint `54da050be003e562abb183be594f6f27d0724380` with the [competition Compose overlay](../deployment/compose.competition.yaml), evidence documentation and one separate credential-refusal correction in `5b90d996e10de90f3c879115d7ed3bf6baa93e1a`. The [locked benchmark](../evaluation/reports/p0-2/FINAL_COMPARATIVE.md) applies to the earlier checkpoint. The checkpoint already contains `main`, the integrated UI refinement, deployment files and the recovery fence. The remaining commits on `feature/live-product-experience` diverge from that history and are outside this release. If `main` stays at `ad30888`, the candidate can advance it by fast-forward after approval.

Rehearse in a fresh local Compose project and volume with `COMPASS_RETRIEVAL_PROFILE=g4-local`, `COMPASS_PROVIDER_MODE=fixture`, a disposable PostgreSQL password and distinct disposable monitor, refresh, review and publish tokens. Supply these through a private Compose environment file. Set `COMPASS_ALLOW_PROVIDER_CALLS=false`, `COMPASS_ALLOW_SPEECH_CALLS=false` and `COMPASS_ALLOW_LIVE_CRAWL=false` in the private runtime env file. Apply the competition overlay after the release overlay. It sets normalization OFF and zero provider retries for the backend and worker.

```sh
docker compose --env-file .env.demo -p au-compass-competition-demo \
  -f compose.yaml -f deployment/compose.release.yaml -f deployment/compose.competition.yaml \
  --profile app --profile evolve config --quiet
docker compose --env-file .env.demo -p au-compass-competition-demo \
  -f compose.yaml -f deployment/compose.release.yaml -f deployment/compose.competition.yaml \
  --profile app --profile evolve up -d --build --wait
curl -fsS http://127.0.0.1:5173/healthz
curl -fsS http://127.0.0.1:5173/readyz
```

The built React and Nginx release stack passed the full browser rehearsal before and after the credential-refusal correction, with a local loopback port override. See the [local acceptance report](../evaluation/reports/p0-2/COMPETITION_ACCEPTANCE.md). Wait for the scheduled fixture refresh to complete before starting the sequence.

1. **Cited English answer.** Ask for the monthly minimum balance of fictional Maple Savings. Show INR 1,200, open the answer's source drawer and inspect the exact excerpt and fixture URL.
2. **Deterministic fee.** Ask for the monthly fee for fictional Juniper Savings with an urban branch, online application, standard customer and monthly balance of INR 0. Open the calculation and its cited rule.
3. **Supported multilingual answer.** Ask “Maple Savings का मासिक न्यूनतम बैलेंस क्या है?” Show the deterministic Hindi result and the original citation. Explain that a labelled English evidence excerpt is a language fallback in live mode and counts as such in the [scored comparison](../evaluation/reports/p0-2/FINAL_COMPARATIVE.md). The unpaid rehearsal exercises the Hindi deterministic answer.
4. **Unsupported question.** Ask about cryptocurrency custody fees. Show abstention with no sources.
5. **Synthetic source change and quarantine.** Open `/?admin=1`. Sign in with the refresh role and queue the `updated` synthetic scenario. Show the source change and quarantined knowledge. Confirm Juniper abstains without citations and Maple still gives its cited INR 1,200 balance. A publish attempt at this point returns HTTP 409.
6. **Review and activate.** Switch to the review role. Inspect and approve the candidate rules with a rationale. Switch to the publish role and activate the candidate. Confirm the release change in Knowledge Operations and ask for Juniper's monthly minimum balance again. Show the new INR 10,000 citation. A rollback to the superseded stale release is rejected.

That scenario changes the disposable fixture database. Start a fresh isolated project for a full second demonstration. The local handover uses the fresh standby at loopback port 55220 with disposable role credentials in the ignored `.env.ready` file.

## Existing private AWS rehearsal

The organizer's Mumbai sandbox permits the documented private rehearsal subject to the team role, approved scope and budget. Available evidence covers the earlier private host and four-source intake, with public access pending approval. It does not confirm approval to restart or update the host for this candidate, launch new resources, expose it publicly or enable further model calls. Confirm that scope with the organizer before proceeding. Use the existing private host after approval.

Set `APPROVED_INSTANCE_ID` from the private operator handoff. The workstation needs the team's Identity Center profile and MFA, `ec2:DescribeInstances`, approved `ec2:StartInstances` on the rehearsal host if stopped, and scoped `ssm:StartSession` and session controls. The managed instance needs the SSM agent, an approved instance profile and HTTPS egress. Reading runtime secrets or transferring source and a permitted inventory requires scoped SecureString or private staging access with the applicable KMS permissions.

```sh
aws sso login --profile au-compass
aws sts get-caller-identity --profile au-compass --region ap-south-1
aws ec2 describe-instances --profile au-compass --region ap-south-1 \
  --instance-ids "$APPROVED_INSTANCE_ID" --query 'Reservations[].Instances[].State.Name'
# After approval, only if the existing host is stopped.
aws ec2 start-instances --profile au-compass --region ap-south-1 --instance-ids "$APPROVED_INSTANCE_ID"
aws ec2 wait instance-status-ok --profile au-compass --region ap-south-1 --instance-ids "$APPROVED_INSTANCE_ID"
aws ssm start-session --profile au-compass --region ap-south-1 \
  --target "$APPROVED_INSTANCE_ID" --document-name AWS-StartPortForwardingSession \
  --parameters 'portNumber=["55191"],localPortNumber=["55317"]'
```

Transfer a tracked-file archive of the exact reviewed candidate through the authorized private staging channel. Upload the permitted offline inventory separately. The real-corpus service uses the current inventory directory and manifest, the existing PostgreSQL storage override, and an authoritative fence on a separate encrypted mount. The private deployment env sets `COMPASS_RETRIEVAL_PROFILE=g4-approved`, `COMPASS_PROVIDER_MODE=deterministic-only`, `COMPASS_OFFLINE_HOST_DATA_DIR`, `COMPASS_APPROVED_MANIFEST`, `COMPASS_RECOVERY_STATE_DIR` and `COMPASS_RUNTIME_ENV_FILE`. Preserve role tokens, the database, its spend ledger and the independent fence. Do not add the live inference override. See [offline intake](../data/README.md).

Run the following in an authorized root SSM shell. Set `RELEASE_SHA` to the reviewed candidate and stage its verified archive under `/srv/au-compass/releases/$RELEASE_SHA` first. The UUID checks preserve the private wrapper's storage guard.

```bash
set -euo pipefail
app=/srv/au-compass
test "$(findmnt -n -o UUID --mountpoint "$app/data")" = "$(cat "$app/operator/db.uuid")"
test "$(findmnt -n -o UUID --mountpoint "$app/fence")" = "$(cat "$app/operator/fence.uuid")"
previous_release=$(readlink -f "$app/current")
test -f "$app/releases/$RELEASE_SHA/deployment/compose.competition.yaml"
cd "$app/releases/$RELEASE_SHA"
dc=(docker compose --env-file "$app/operator/deploy.env" -p au-compass-private
  -f compose.yaml -f deployment/compose.release.yaml -f deployment/compose.approved.yaml
  -f deployment/compose.offline.yaml -f "$app/operator/storage.yaml"
  -f deployment/compose.competition.yaml --profile app --profile evolve)
"${dc[@]}" config --quiet
"${dc[@]}" build backend worker frontend
ln -sfn "$app/releases/$RELEASE_SHA" "$app/current"
"${dc[@]}" up -d --wait frontend worker
"${dc[@]}" exec -T backend alembic current
"${dc[@]}" exec -T backend python -m app.recovery status
curl -fsS http://127.0.0.1:55191/healthz
curl -fsS http://127.0.0.1:55191/readyz
```

Readiness requires a matching fence and eligible active evidence. Confirm `0011_live_budget`, `phase=ready`, `database_matches=true`, fresh serving membership in Knowledge Operations, a cited answer, and operator role boundaries. The capture preflight last verified four sources and 175 existing vectors with earliest expiry at 07:35:25 UTC on 21 December 2026. Verify the AWS inventory independently. If its captures are stale, transfer a fresh permitted batch with actual timestamps, queue **inventory** refresh, review changed evidence and publish through the application. Code deployment does not refresh captured sources. Use `initialise-offline` only for a pristine database and a new independent fence.

If code deployment fails, stop the candidate services and assess whether the previously accepted images and code can safely serve the current schema and checkpoint. Keep the current database and its authoritative fence together, and confirm readiness, freshness and citations before restoring access. An invalidated policy or historical database must stay fenced. Restore backups into an isolated database for verification. The offline path rejects historical recovery activation, so leave serving blocked and escalate if a historical database must become authoritative. Never roll the fence back with PostgreSQL. See the [historical restore procedure](../LIVE_INTEGRATION_RUNBOOK.md#9-historical-database-recovery).

A new-host CloudFormation path is separate. It requires organizer approval, a Mumbai VPC and egress subnet, an SSM-managed x86-64 AMI, permission for the tagged EC2 resources and change set, and `iam:PassRole` for the approved instance profile. The [template and scoped command sequence](../deployment/aws/README.md) do not supply the existing rehearsal's separate data and fence mounts. Public HTTPS requires its own approval and ingress configuration.

## Publication gate

The repository declares AGPLv3. For publication, confirm that the team can distribute the exact source, preserve upstream notices and offer corresponding source for a covered hosted build under the PyMuPDF AGPL route. Confirm commercial terms if using that route instead. Before distributing images, inventory native and transitive components, keep required licence and notice texts, and satisfy psycopg and psycopg-binary's LGPLv3 library replacement or relinking requirements. See [third-party notices](../THIRD_PARTY_NOTICES.md). Private inventories, benchmark inputs and outputs, and provider or admin credentials must stay out of the publication and Docker build contexts. Keep the team and organizer publication approvals separate from the technical scan.

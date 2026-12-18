# Mumbai console rehearsal

Run this procedure only after the rehearsal is authorised and a release SHA has passed the required acceptance gate. Use the existing AWS sandbox and deploy the immutable accepted revision. This handoff does not launch infrastructure. The legacy CloudFormation recipe in [README.md](README.md) is an alternative for accounts with an authorised workload role and Session Manager.

## Local demo rehearsal on EC2

1. Sign in with Identity Center and MFA and select Mumbai (`ap-south-1`). In **EC2 → Network & Security → Key Pairs**, import the public half of a dedicated passphrase-protected SSH key. Create a security group in the authorised VPC with inbound TCP 22 from the approved operator IPv4 `/32`. Use an approved subnet with outbound HTTPS for package, image and repository access. Launch one x86-64 Amazon Linux instance as **`t3a.large`**, with **Standard** CPU credit mode, **IMDSv2 required**, a 24 GiB encrypted gp3 root and a distinct 40 GiB encrypted gp3 data disk. Add owner and project tags. Keep the four-hour `$5` planning envelope and check Mumbai rates and current budget before launch. An instance profile is unnecessary for the private rehearsal.
2. Validate the host fingerprint through the operator's trusted console workflow. SSH with the dedicated key, without forwarding the agent. Mount the data volume by filesystem UUID at `/srv/au-compass/data`. Before starting Compose, verify `findmnt --mountpoint /srv/au-compass/data`. Use a named Docker volume backed by the encrypted data mount, for example with the local driver and `type: none`, `o: bind`, `device: /srv/au-compass/data/pgdata`. Mount and verify the volume before every restart. Give Docker access only to authorised operators.
3. Install Docker Engine, the Compose plugin and Git using approved package sources. Check out the agreed `ACCEPTED_SHA` in a release directory and verify `git rev-parse HEAD`. Create the ignored `.env.deploy` with a random URL-safe `POSTGRES_PASSWORD`, `COMPASS_RETRIEVAL_PROFILE=g4-local` and `COMPASS_PROVIDER_MODE=fixture`. Use a separate `.env.runtime` with restrictive file permissions for runtime flags and distinct role tokens. Set `COMPASS_ALLOW_PROVIDER_CALLS=false`, `COMPASS_ALLOW_SPEECH_CALLS=false`, `COMPASS_ALLOW_LIVE_CRAWL=0` and `COMPASS_PROVIDER_RETRIES=0`. Maintain a Compose override named `compose.aws-storage.yaml` containing the bind-backed `pgdata` volume. Leave the frontend on host loopback and PostgreSQL unexposed.

   ```bash
   git rev-parse HEAD
   findmnt --mountpoint /srv/au-compass/data
   dc() { docker compose -p au-compass-rehearsal --env-file .env.deploy -f compose.yaml -f deployment/compose.release.yaml -f compose.aws-storage.yaml --profile app --profile evolve "$@"; }
   dc config --quiet
   dc up -d --build --wait db backend frontend worker
   curl --fail http://127.0.0.1:5173/readyz
   ```

4. On the workstation, use the SSH tunnel and open `http://127.0.0.1:55190/`, `/?admin=1` and `/?embed=1` on the same origin. Check model mode, `Illustrative dataset`, readiness, RBAC, cited answers and refresh. Review operations alerts and structured logs with the monitor role. The tunnel is suitable for the private rehearsal. Judge-facing hosted access requires separate approval, a trusted HTTPS endpoint and explicit widget `frame-ancestors` origins. Keep admin and database access private.

   ```bash
   ssh -o ForwardAgent=no -i ~/.ssh/au-compass-rehearsal -N -L 55190:127.0.0.1:5173 ec2-user@APPROVED_HOST
   ```

## Persistence, refresh and operators

- Before updating, take a PostgreSQL custom-format backup to the encrypted staging directory, checksum it, and verify it by restoring to an isolated database. Copy approved backup artifacts over SSH and upload from the operator workstation with short-lived SSO credentials to the authorised private, encrypted S3 prefix. Define retention and a restore owner. The host does not need permanent AWS credentials. For unattended backup or CloudWatch log delivery, obtain a scoped workload identity or organiser-provided service. Until then use the app's monitor role, native EC2 metrics and local logs with short retention.
- For an update, check out the next accepted SHA, confirm both mounts, validate Compose without printing interpolated secrets, run the migration/initialise job, and rebuild and restart against the retained data volume. Confirm readiness, release ID, citation health, role isolation and telemetry before reopening access. Keep the previous image revision and retain a tested PostgreSQL recovery artifact. A database or code rollback must preserve the active quarantine and applicable safety checkpoint.
- After source approval, start an independent `g4-approved` project with `deployment/compose.approved.yaml`. Use a private manifest and a separately mounted authoritative fence directory with an expected filesystem UUID. A separate encrypted EBS volume within the same availability zone can survive host replacement for a single-host rehearsal. It does not establish multi-AZ recovery. Before any approved-corpus restore, reconcile against the current independent fence and follow the recovery activation and human review procedure. Halt approved traffic if the checkpoint is missing or uncertain. S3 backups and PostgreSQL snapshots are not the authoritative fence. See the [approved intake and recovery runbook](../../LIVE_INTEGRATION_RUNBOOK.md) and [the first authorised data canary](../../evaluation/reports/live-product/REAL_DATA_CANARY.md).
- Stop using `dc stop` for a short pause. EBS, retained snapshots, private S3 copies, retained logs and any allocated Elastic IP can continue to accrue charges. At the end, run `dc down` without deleting volumes, export permitted evidence, then remove the dedicated EC2/network/storage resources only after the retention owner verifies exactly what can be removed. Keep the approved fence as required for later recovery. Recheck tagged inventory and spending with the sandbox operator.

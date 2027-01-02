Status: Active | Applies to: 2.0.0-rc.3 | Verified against commit: a68eae4 | Date: 2027-01-01

# Release verification checklist

Create a fresh record for each candidate. The header identifies the reference backend revision. Record the candidate SHA, branch, date, reviewer, release mode, environment and evidence location separately. Mark each item **PASS**, **FAIL**, **BLOCKED** or **NOT MEASURED** and attach the command, exit code and relevant redacted output. Explain every skip.

## Development candidate

- [ ] Confirm the intended repository and branch. Review `git status --short --branch`, staged changes and `git diff --cached --check`. Keep secrets, generated logs and research data outside the proposed changes unless an evidence file was explicitly reviewed.
- [ ] Run the [local checks](ci-cd.md) with the hashed lock, isolated credentials and a migrated disposable PostgreSQL database. Record Python, Node and database versions.
- [ ] Verify Ruff, mypy, backend tests, scripts tests, model artifact checks and documentation audit. Keep quick-check results separate from a full run.
- [ ] Check the secret scan, Bandit, Python dependency audit and npm audit. Record remaining advisories, affected versions and remediation status. A failed scan remains a failed check.
- [ ] Verify migration from the previous schema using representative test rows. Rehearse restoration in an isolated database and verify the restored records, ownership and document storage references.
- [ ] Confirm a fresh image starts without host source mounts. Run `python scripts/verify_backend_image.py <local-image-tag>` against the candidate image. Verify the non-root user can write uploads and that the packaged model loads.
- [ ] Run frontend type checking, linting, component tests, production build and proxy container checks. Run the browser journeys with the Firebase Auth emulator and a disposable database. Check mobile and desktop layouts, keyboard use and expired sessions.
- [ ] After an authorized push, compare `git rev-parse HEAD` with `git ls-remote origin refs/heads/dev3`. Record the CI run URL and every job outcome for that SHA. Resolve regressions before claiming a clean run.

## Product behavior and evidence

- [ ] Verify manual budgets with prediction unavailable. Check decimal rounding, contingency, saved rates and replay. Compare the same estimate across the saved record, UI, PDF, JSON and shared view.
- [ ] Compare planned and capacity-derived schedules. Check shortfalls, staffing bounds, risk flags, scope source, size uncertainty and assumptions after saving and reloading.
- [ ] Confirm weak or empty requirements require review. Test document ownership, deletion, duplicate submissions, expired shares, password protection and revocation.
- [ ] Exercise anonymous, viewer, editor, administrator and cross-owner access. Verify history import confirmation, duplicate handling and withdrawal of training consent.
- [ ] For a model change, inspect the model promotion report and the exact artifact and dataset hashes. Record held-out error, PRED(25), interval coverage and width by source and in aggregate. Record failed targets. Keep an unqualified model out of promotion.

## Deployment decision

- [ ] Identify the authorized target, operator, immutable build, release mode and rollback owner. Confirm backup and restoration evidence, migration compatibility, secret handling and storage configuration. Resolve blocking failures before deployment.
- [ ] Obtain explicit deployment approval and a target-specific runbook. The legacy staging and production jobs are disabled. Development pushes and tags confer no production approval.
- [ ] Agree on monitoring thresholds, rollback criteria and a safe observation window before any traffic change. Keep this section open when deployment is outside the approved scope.

## After an authorized deployment

- [ ] Verify `/api/v1/live` returns the live process status. Check `/api/v1/ready` for database, authentication and advertised capabilities in the selected release mode. Verify prediction readiness separately when required.
- [ ] Repeat an authorized test journey with disposable records. Confirm isolation, persistence, export consistency and cleanup. Never submit test outcomes as training evidence.
- [ ] Record the workload, duration, hardware, concurrency, throughput, p95 latency, rejections and unexpected errors. Distinguish a readiness probe from an application load test and use actual monitoring for availability claims.
- [ ] Document the decision to continue or roll back, the person responsible and the observed outcome. If a rollback occurs, recheck readiness and data integrity after recovery.

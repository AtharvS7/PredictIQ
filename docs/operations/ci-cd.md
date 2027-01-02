Status: Active | Applies to: 2.0.0-rc.3 | Verified against commit: a68eae4 | Date: 2027-01-01

# Continuous integration and release checks

The header identifies the backend baseline for this guide. Use the exact commit and run logs for each candidate's verification record. A push to `dev3` starts development checks. It grants no deployment approval.

## What runs in GitHub Actions

`.github/workflows/ci.yml` runs on pushes to any branch and on pull requests targeting `main`, `dev`, `dev2` or `dev3`. A newer run on the same ref can cancel a previous run. Compare the run's commit SHA with the candidate before interpreting results.

| Job or group | What to inspect |
|---|---|
| Quick checks | Model integrity and historical metrics, documentation and the release script with `--skip-slow`. The evidence artifact covers only the selected checks. |
| Backend lint and tests | Ruff and mypy precede the Linux suite with migrated PostgreSQL 18 and the separate Windows smoke suite. Check the coverage report and any skips. |
| Frontend checks and build | Type checking, linting, component tests and dependency audit precede the production build. |
| Security scan | Secret scan, Python lockfile audit, Bandit and scripts tests. A failed audit still fails the job even when later checks run. |
| Docker build | The job builds the current backend and runs `scripts/verify_backend_image.py` before building and checking the frontend container. Inspect the image test separately from host tests. |
| Browser acceptance | Playwright runs against Chromium. The authenticated journey uses a migrated test database and the Firebase Auth emulator. Its prediction fixture tests the API contract, not model accuracy. |

The Docker job runs independently of the other jobs. Its backend check uses a temporary internal network and disposable PostgreSQL. It exercises migration upgrade, rollback to `007_estimate_actuals`, re-upgrade, non-root startup, writable uploads, liveness, readiness and OpenAPI access. The configured emulator address allows SDK initialization. Only the separate authenticated journey checks token exchange.

## Local development

Run commands at the repository root from an isolated Python environment. Install the hashed backend dependencies and the check tools listed in `ci.yml`. Install Node dependencies with `npm --prefix frontend ci` when checking the UI. Keep real customer data, credentials and production database URLs out of test environments.

| Command | Scope |
|---|---|
| `python scripts/release_gate.py --skip-slow` | Omits the backend test suite, frontend tests, frontend build and container smoke test. |
| `python scripts/release_gate.py --backend-only` | Runs backend and repository checks, including the local container model check. |
| `python scripts/release_gate.py --frontend-only` | Runs UI and shared repository checks. |
| `python scripts/release_gate.py --json` | Runs the full local selection and emits a machine-readable report. |

For database tests, set `PREDICTIQ_TEST_DATABASE_URL` to a disposable local PostgreSQL database. From `backend/`, set `APP_ENV=test` and point `DATABASE_URL` at that same database for `python -m alembic upgrade head`. Verify the target first. Return to the repository root before running the gate. Missing database integration coverage blocks the full backend check.

The local gate writes `.tools/RELEASE_EVIDENCE.md`. Preserve the report with the candidate SHA before another invocation overwrites it. Use `--allow-uncommitted` only for work in progress. Compare protected branch references with the baseline constants in `scripts/release_gate.py`. These checks cannot establish server-side branch protection settings.

## Model and deployment decisions

- `model-promotion.yml` runs manually or on changes to the production model directory. It checks integrity, training/export agreement and held-out performance. Passing the historical floors alone does not qualify a new model.
- `security-weekly.yml` runs scheduled dependency scans and also runs on pushes to `main`. Review alerts and audit artifacts separately from CI.
- `operations.yml` is a manual, bounded readiness probe for the configured `PREDICTIQ_API_BASE_URL`. Only use it with authorization for that target. It cannot establish monthly uptime.
- Both legacy deployment jobs in `cd-staging.yml` and `cd-production.yml` are disabled. A merge, tag or manual workflow request will not run those jobs. Confirm any separately configured hosting integration before releasing.

Use the [release checklist](release-checklist.md) to record results, unresolved issues and the deployment decision.

# PredictIQ dev3 backend verification

**Status: Development checks. Commercial release blocked.**

This record covers the 010 schema and the changes following `fb1ab0cd012390614c36c4ce8cf7be17cedfac45`. No deployed artifacts, historical reports or research records were replaced.

## Calculations and data

- **PASS** With five people, six months, 100% utilisation and 152 hours per person-month, capacity is 4,560 hours. The RC3 fixtures at 100 and 1,000 FP give 1,092.9 and 7,338.8 hours. Both previously produced 26 weeks and risk 5. The corrected central durations are 6.2 and 41.8 weeks. The larger plan is short by 2,778.8 hours and needs at least nine staff under ideal parallelism. Dependencies and specialist bottlenecks can extend these durations.
- **PASS** The USD 75/hour costs are 81,967.50 and 550,410.00. Cost uses decimal half-up rounding. Rounded cumulative phase shares conserve the total. Task budgets apply contingency to labour once. Proposal prices add labour overhead and fixed costs, then apply target margin, discount and tax in that order. Milestones reconcile to the final selling price. An approval is internal and sends nothing to a client.
- **PASS** The PostgreSQL test covers ownership, idempotent replay, duplicate estimates, document provenance and share redaction. A private extraction snapshot is deliberately absent from public results. History is limited to 20 recent eligible outcomes. Bulk import expects oldest rows first and requires separate confirmation. Workspace consent is additional to personal training consent. Calibration preview is an in-sample calculation.
- **PASS** The isolated PostgreSQL 18 rehearsal preserved six legacy tables through upgrade and rollback. The restored database matched all 12 tables and the current outcomes view. Synthetic document bytes matched. The measured database restore took 2.645 seconds in one local rehearsal. This does not establish a production recovery objective.

## Model decision

**FAIL for model promotion.** See the [disjoint evaluation](../../backend/ml/reports/loso_disjoint_v1.md). Macro MdAPE was 57.81% against a target below 35%. PRED(25) was 19.67% against a target above 45%. Coverage was 78.09% against a 75–85% target. The mean of source median widths was 8,850 hours. The prior overlapping protocol measured 56.31%, 20.21% and 80.04%. The different protocol prevents attributing the difference to a model change. The application retains the pinned RC3 model for planning. Use `RELEASE_MODE=manual_budget` for task budgeting without predictions.

**NOT MEASURED** on new organisations, modern projects or independently labelled requirements. The 18 real SRS fixtures measure processing robustness. Human review is still required. No new labelled data or commercial data permissions were supplied. Scanned text requires external preparation by the document owner. Local issue and time adapters accept exports only and never authenticate with or send data to other services.

## Reproduction

Use a fresh virtual environment, the hashed lock, and an isolated PostgreSQL database. Point both database variables at the disposable database before migrating. Use a single thread for OpenMP and OpenBLAS on constrained hosts. Keep the repository and backend directories on the Python import path.

```powershell
python -m pip install --require-hashes -r backend/requirements.lock.txt
python -m pip install -c backend/requirements.lock.txt pytest pytest-asyncio pytest-cov mypy ruff types-requests pip-audit bandit
Push-Location backend
python -m alembic upgrade head
python -m pytest tests -q --disable-warnings
python -m mypy app/
Pop-Location
ruff check backend/app backend/ml --select E,W,F,I --ignore E501,E402
python -m pytest scripts/tests -q
python scripts/check_metrics_floor.py
python -m backend.ml.eval.run_s02_validation --check-targets
python -m pip_audit -r backend/requirements.lock.txt --no-deps --disable-pip
docker build -f Dockerfile.backend -t predictiq-dev3:check-010 .
python scripts/verify_backend_image.py predictiq-dev3:check-010
```

## Local observations

- **PASS** Python 3.13.15 on Windows, 879 backend tests, 10 warnings and 88% application coverage. Mypy reported no issues across 58 source files. The pre-change locked offline suite had 805 passes, one currency fallback failure and six skips without PostgreSQL. The earlier Python 3.12.2 environment had 806 passes and six skips.
- **PASS** A subsequent fix preserves historical null results in owner JSON exports. A focused run of `test_legacy_export.py`, `test_api_integration.py` and `test_request_hardening.py` passed 69 tests with three warnings, including three new export regressions. The focused run overlaps the full suite. Ruff and mypy passed again.
- **PASS** A second focused run of `test_legacy_proposals.py`, `test_planning.py` and `test_planning_postgres.py` passed 15 tests with three warnings. This includes nine new checks for missing or incomplete historical inputs to pricing and comparison. These cases now return HTTP 409 and ask the owner to refresh the estimate.
- **PASS** Docker with isolated PostgreSQL 16 completed upgrade through 010, downgrade to 007 and re-upgrade. The non-root service started, wrote a temporary upload, reported liveness, database and model readiness and exposed 60 OpenAPI operations. This verifies SDK initialization only. The separate emulator journey exercises Firebase authentication.
- **FAIL** The package audit returned one remaining [Pillow advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) after seven dependency updates reduced 70 findings to one. The upstream advisory lists no patched version at review time. No direct use of the affected ImageMath operations was found in the application or ML sources. Keep the audit active.
- **FAIL** A Windows loopback burst of 100 separate Firebase emulator accounts requesting the empty estimates list returned 100 HTTP 200 responses, 0 unexpected 5xx and 68.51 requests/s over 1.46 seconds. P95 was 1,409 ms against the 500 ms target. The 8 GB host was also building a Docker image. A separate single synthetic journey measured 687 ms for manual estimation, 5,691 ms for Markdown extraction and 1,267 ms for PDF generation. Single samples cannot establish p95.
- **FAIL** A second burst after consolidating middleware and simplifying the list query also returned 100 HTTP 200 responses with zero rejects or unexpected 5xx. P95 was 3,141 ms, with 30.59 requests/s over 3.27 seconds. The image build was paused. Auth was emulated on loopback, database pools were warm, and new test accounts had empty histories. This run does not establish a speedup. Manual estimation took 1,459 ms, extraction 7,567 ms and PDF generation 253 ms in the preceding journey. Reproduce with the Firebase Auth emulator on 127.0.0.1 port 9099, demo-predictiq, and `python scripts/verify_local_planning.py --load` against the migrated local predictiq_test database.
- **PASS** The script suite passed 72 tests and eight subtests. Three frontend image checks were skipped because no current frontend test image was supplied. The pre-push scan, documentation audit and high-severity Bandit scan passed.
- **NOT MEASURED** Sustained production throughput, 99.9% monthly availability, human-labelled extraction precision and accessibility. No live deployment was performed.

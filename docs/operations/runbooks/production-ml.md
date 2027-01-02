Status: Active | Applies to: 2.0.0-rc.3 | Verified against commit: a68eae4 | Date: 2027-01-01

# Production ML verification and candidate evaluation

**Promotion is blocked.** Keep the pinned RC3 bundle in `backend/ml/artifacts/production_v2/`. The [disjoint evaluation](../../../backend/ml/reports/loso_disjoint_v1.md) measured 57.81% macro MdAPE, 19.67% PRED(25) and 78.09% coverage of the nominal 80% interval. The coverage target passed. Both accuracy targets failed. Treat RC3 outputs as planning estimates. For task budgets without prediction, set `RELEASE_MODE=manual_budget`.

## Prepare the environment

Run the following PowerShell commands from the repository root in a fresh Python 3.13 virtual environment. Use the same session throughout. Record the revision and Python version with the results.

```powershell
git rev-parse HEAD
python --version
python -m pip install --require-hashes -r backend/requirements.lock.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }
$env:OMP_NUM_THREADS = "1"
$env:OPENBLAS_NUM_THREADS = "1"
```

## Check the pinned bundle and historical evidence

```powershell
python scripts/check_metrics_floor.py
if ($LASTEXITCODE -ne 0) { throw "Investigate the pinned bundle and historical evidence" }
```

The check verifies artifact integrity, serving invariants and the saved metrics against [the frozen floors](../../../backend/ml/metrics_floor.json). It requires the [RC3 model report](../../../backend/ml/reports/model_report.json) and [R09 SRS results](../../evidence/r09_srs_results.json). It also checks the CP07 baseline file when present. A pass confirms the recorded evidence meets the historical checks. It provides no new estimate of accuracy.

The older RC3 evaluation reused fitting rows for calibration. Preserve its report for comparison. If a check fails, inspect the revision, hashes and missing or invalid evidence before proceeding. Do not regenerate historical reports or change the floors to resolve a failure.

## Export a candidate and check prediction parity

Use a unique directory for each run. Keep the candidate manifest, parameters and validation report together.

```powershell
$run = ".tools/ml-runs/$([guid]::NewGuid())"
Write-Output $run
python -m backend.ml.artifacts.train_production --output-dir "$run/bundle"
if ($LASTEXITCODE -ne 0) { throw "Candidate export or prediction parity failed" }
```

The trainer verifies the dataset hash and 915 records in `backend/ml/data/projects_v2.csv`. It fits a monotone power law using functional size in FP to predict effort in person-hours. By default, seed 42 reserves 20% of rows for calibration. The Mondrian size groups are below 150 FP, 150 through 750 FP inclusive, and above 750 FP.

The trainer writes `model_params.json` and `manifest.json` outside the approved bundle. It reloads the exported parameters and compares all five quantiles with the fitted estimator at every dataset size and at boundary probes. This checks serialization parity. The production loader continues to require the approved manifest.

## Evaluate promotion eligibility

```powershell
python -m backend.ml.eval.run_s02_validation --check-targets --report-dir "$run/evidence"
if ($LASTEXITCODE -ne 0) { throw "Promotion blocked. Inspect the log and $run/evidence" }
```

The evaluator independently refits the default model recipe for each of six held-out sources. Within each fold, fitting and calibration rows are disjoint. It does not load the exported bundle. A custom training recipe requires a matching evaluation before any promotion decision.

Review `$run/evidence/loso_disjoint_v1.json`, including its `summary`, `targets` and per-source results. A measured target failure writes the report before returning a nonzero exit code. A missing report means the check is incomplete. Keep both the log and the evidence. Avoid `--write-report` during routine runs because it targets the tracked report directory.

All checks must pass, including the frozen macro and pooled floors, the legacy 55% macro MdAPE ceiling, the 56.5% LOSO ceiling, macro MdAPE below 35%, macro PRED(25) above 45%, and nominal 80% macro coverage between 75% and 85% inclusive. Omitting `--check-targets` still enforces the thresholds.

The [model promotion workflow](../../../.github/workflows/model-promotion.yml) runs on manual dispatch and on pushes or pull requests that change the production bundle. It checks eligibility and attempts to archive the validation report even on failure. It does not deploy a model. A successful check still requires a separate review of the candidate, evidence and proposed changes to the approved manifest pin before release.

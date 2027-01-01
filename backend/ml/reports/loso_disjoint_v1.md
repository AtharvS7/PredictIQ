# Unseen-source evaluation, protocol 1

**Decision — FAIL for promotion.** Keep the pinned RC3 artifact unchanged. Treat predictions as planning estimates. The independent source tests do not support an accuracy promise.

## Reproduction

Run in the repository root using the backend dependency lock. This measurement used Python 3.13.15, NumPy 2.5.3, pandas 3.0.5 and scikit-learn 1.8.0, with one OpenMP and one OpenBLAS thread. The base revision was `fb1ab0c` plus the new evaluator. The [machine-readable report](loso_disjoint_v1.json) includes both dataset hashes, partition counts, source-level row bootstrap intervals, errors, interval widths, size buckets and the pass/fail decision for each threshold.

```powershell
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
python -m backend.ml.eval.run_s02_validation --check-targets
```

The gate exits unsuccessfully if **any** threshold fails. Add `--write-report` to regenerate the protocol 1 JSON. Historical [RC3 evidence](model_report.json) and the original quality floors remain separate. To exercise JSON export without replacing the deployed model, run `python -m backend.ml.artifacts.train_production --output-dir .tools/new-candidate` using a new empty directory. The trainer compares all five served quantiles against its fitted estimator for every project size and boundary probes.

## Results

Macro scores weight each held-out source equally. Width is the mean of the six median outer interval widths. Pooled results weight all 915 observations equally.

| Size-only estimator | Macro MdAPE | PRED(25) | Coverage of nominal 80% interval | Width in hours |
|---|---:|---:|---:|---:|
| Robust monotone power law | 57.81% | 19.67% | 78.09% | 8,850 |
| Median effort | 73.42% | 13.43% | 73.46% | 11,191 |
| Median productivity | 57.27% | 18.11% | 78.12% | 9,315 |
| Albrecht nominal | 57.50% | 19.50% | 77.08% | 8,540 |
| Log-linear | 57.50% | 19.50% | 77.08% | 8,540 |
| Monotone boosting | 57.68% | 18.38% | 78.57% | 8,701 |
| Median quantile regression | 58.88% | 18.74% | 77.24% | 8,830 |

The primary estimator missed the 35% MdAPE target by 22.81 percentage points and the 45% PRED(25) target by 25.33 points. It also exceeded the legacy 55% limit and the frozen 56.5% LOSO ceiling. Macro coverage passed the 75–85% band, but per-source coverage ranged from 50.00% to 91.94%. Pooled MdAPE was 60.48%, PRED(25) was 20.33%, coverage was 76.28% and median width was 6,838 hours. No challenger achieved both accuracy targets.

## What changed

The historical 56.31% macro MdAPE, 20.21% PRED(25) and 80.04% coverage used calibration rows already seen by the estimator. In this run each source was held out once. Within each remaining training fold, seed 42 reserved the first 20% of shuffled rows, rounded down, exclusively for calibration. Every candidate used identical fit and calibration partitions. Only size was used as a predictor. Model choices were fixed before evaluation. The corrected conformal rank uses the one-based order statistic `ceil((n + 1) * (1 - alpha))`, which changes coverage relative to exploratory runs. Exchangeability across sources remains uncertain.

For history simulation, 50 random orderings of each held-out source split the first k projects from the remaining projects. The global fit and variance estimates exclude that source. At k = 5, paired mean macro MdAPE went from 57.76% to 48.73%. Source is a proxy for organization and random order is a sensitivity check. Prospective evidence requires dated, consented customer outcomes.

The dataset contains no duplicate exact size and effort pairs. Related records, commercial reuse rights, original quotation-time availability of final size, and representativeness for modern projects remain unverified. Only five records exceed 4,100 FP, although the observed range is 9–18,137.48 FP. No production throughput, memory or uptime claims follow from this experiment.

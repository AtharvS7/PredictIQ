"""Compare size-only estimators under disjoint, source-held-out validation.

Run from the repository root with python -m backend.ml.eval.run_s02_validation.
The historical RC3 report and frozen quality floors are read-only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.services.org_calibration import OrgCalibrationService
from backend.ml.calibration.conformal import MondrianConformalPredictor
from backend.ml.eval.baselines import (
    AlbrechtNominalPredictor,
    LogLinearBaseline,
    MedianDummyPredictor,
    MedianProductivityPredictor,
)
from backend.ml.eval.metrics import mae, mdape, pred25, pred_k, rmse
from backend.ml.eval.protocol import DEFAULT_DATASET_PATH as DATASET_PATH
from backend.ml.eval.protocol import (
    LeaveOneSourceOutSplitter,
    load_dataset,
    verified_dataset_sha256,
)
from backend.ml.eval.run_r07_challengers import LogSizeQuantileRegression
from backend.ml.track1.models import MonotonePowerLaw
from backend.ml.track2.models import MonotoneHistGradientBoosting

REPORT_OUTPUT_PATH = DATASET_PATH.parents[1] / "reports" / "loso_disjoint_v1.json"
FLOOR_PATH = DATASET_PATH.parents[1] / "metrics_floor.json"
MODELS = {
    "MonotonePowerLaw": MonotonePowerLaw,
    "MedianDummy": MedianDummyPredictor,
    "MedianProductivity": MedianProductivityPredictor,
    "AlbrechtNominal": AlbrechtNominalPredictor,
    "LogLinear": LogLinearBaseline,
    "MonotoneBoost": MonotoneHistGradientBoosting,
    "LogMedianQuantile": LogSizeQuantileRegression,
}


def split_training(training: pd.DataFrame, seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reserve floor(20%) per fold. Preserve the handoff's seeded shuffle."""
    order = np.random.RandomState(seed).permutation(len(training))
    n_cal = len(training) // 5
    if n_cal < 4 or not training.project_id.is_unique:
        raise ValueError("Too few calibration rows or duplicate projects.")
    return training.iloc[order[n_cal:]], training.iloc[order[:n_cal]]


def _metrics(frame: pd.DataFrame) -> dict[str, float]:
    y, pred = frame.actual.to_numpy(), frame.p50.to_numpy()
    result = {
        "mdape": mdape(y, pred),
        "pred25": pred25(y, pred),
        "pred50": pred_k(y, pred, 0.50),
        "mae": mae(y, pred),
        "rmse": rmse(y, pred),
    }
    for pct, lo, hi in [(80, frame.p10, frame.p90), (50, frame.p25, frame.p75)]:
        result[f"conformal_{pct}_coverage"] = float(((lo <= y) & (y <= hi)).mean() * 100)
        result[f"median_width_{pct}"] = float((hi - lo).median())
    return result


def _bootstrap(frame: pd.DataFrame, seed: int) -> dict[str, list[float]]:
    """Conditional 95% intervals from 1000 within-source row resamples."""
    errors = (frame.p50 / frame.actual - 1).abs().to_numpy()
    samples = np.random.RandomState(seed).choice(errors, (1000, len(errors)))
    return {
        "mdape_ci95": np.percentile(100 * np.median(samples, axis=1), [2.5, 97.5]).tolist(),
        "pred25_ci95": np.percentile(100 * np.mean(samples <= 0.25, axis=1), [2.5, 97.5]).tolist(),
    }


def _history(
    model: MonotonePowerLaw, fit: pd.DataFrame, test: pd.DataFrame, seed: int
) -> dict[int, dict[str, float]]:
    """Simulate completed history on each held-out source with a paired control.

    Variance components use the fit projects only. A source is a proxy for
    an organization, and the randomized order makes this a sensitivity study.
    """
    logs = np.log(fit.effort_hours / model.predict(fit[["size_value"]]))
    groups = logs.groupby(fit.source)
    variance_ratio = max(1e-4, float((logs - groups.transform("mean")).var())) / max(
        1e-4, float(groups.mean().var())
    )
    service = OrgCalibrationService(model.beta0_, model.b_, variance_ratio)
    actual = test.effort_hours.to_numpy()
    prediction = model.predict(test[["size_value"]])
    pairs = test[["size_value", "effort_hours"]].to_numpy()
    rng = np.random.RandomState(seed)
    trials = [rng.permutation(len(test)) for _ in range(50)]
    result = {}
    for k in (0, 1, 3, 5, 10, 20):
        if k >= len(test):
            continue
        scores = []
        for order in trials:
            subset = order[k:]
            ratio = service.calibrate(pairs[order[:k]].tolist()).scaling_ratio
            before, y = prediction[subset], actual[subset]
            after = np.maximum(1, ratio * before)
            scores.append([mdape(y, before), mdape(y, after), pred25(y, before), pred25(y, after)])
        keys = ("mdape_before", "mdape_after", "pred25_before", "pred25_after")
        result[k] = dict(zip(keys, np.mean(scores, axis=0).tolist(), strict=True))
    return result


def _summarize(frames: dict[str, pd.DataFrame], seed: int) -> dict[str, Any]:
    source_metrics = {s: _metrics(frame) for s, frame in frames.items()}
    pooled = pd.concat(frames.values(), ignore_index=True)
    macro = pd.DataFrame(source_metrics).mean(axis=1).to_dict()
    summary = {f"macro_{k}": v for k, v in macro.items()}
    summary.update({f"pooled_{k}": v for k, v in _metrics(pooled).items()})
    return {
        "summary": summary,
        "per_source_breakdown": {
            source: {"n": len(frame), **source_metrics[source], **_bootstrap(frame, seed)}
            for source, frame in frames.items()
        },
    }


def promotion_checks(summary: dict[str, float]) -> dict[str, bool]:
    """Apply independent fixed thresholds to prospective validation results."""
    config = json.loads(FLOOR_PATH.read_text(encoding="utf-8"))
    floors = config["floors"]
    loso = config["loso_cross_validation_floors"]
    checks = {
        "legacy_mdape_max_55": summary["macro_mdape"] / 100 <= 0.55,
        "loso_mdape": summary["macro_mdape"] <= loso["macro_mdape_max_pct"],
        "loso_pred25": summary["macro_pred25"] >= loso["macro_pred25_min_pct"],
        "macro_mdape_below_35": summary["macro_mdape"] < 35,
        "macro_pred25_above_45": summary["macro_pred25"] > 45,
        "macro_coverage80_75_to_85": 75 <= summary["macro_conformal_80_coverage"] <= 85,
    }
    for scope in ("macro", "pooled"):
        checks[f"{scope}_mdape"] = summary[f"{scope}_mdape"] <= floors[f"{scope}_mdape_max"]
        checks[f"{scope}_pred25"] = summary[f"{scope}_pred25"] >= floors[f"{scope}_pred25_min"]
        for level in (50, 80):
            key = f"conformal_{level}_coverage"
            checks[f"{scope}_{key}"] = summary[f"{scope}_{key}"] >= floors[f"{key}_min"]
    return checks


def run_loso_evaluation(df: pd.DataFrame, random_state: int = 42) -> dict[str, Any]:
    if df[["project_id", "source"]].isna().any().any() or not df.project_id.is_unique:
        raise ValueError("Missing source or invalid project IDs.")
    if df.source.nunique() < 3:
        raise ValueError("History simulation needs at least two training sources and a holdout.")
    frames: dict[str, dict[str, pd.DataFrame]] = {name: {} for name in MODELS}
    partitions, history = {}, {}
    for fold in LeaveOneSourceOutSplitter(sorted(df.source.unique())).split_df(df):
        fit, cal = split_training(fold.train_df, random_state)
        src, test = fold.fold_name, fold.test_df
        partitions[src] = {"fit": len(fit), "calibration": len(cal), "test": len(test)}
        for name, factory in MODELS.items():
            estimator = factory()
            estimator.fit(fit[["size_value"]], fit.effort_hours.to_numpy())
            calibrator = MondrianConformalPredictor(estimator=estimator)
            calibrator.calibrate(cal[["size_value"]], cal.effort_hours.to_numpy())
            predictions = calibrator.predict_quantiles(test[["size_value"]])
            frames[name][src] = pd.DataFrame({
                "actual": test.effort_hours.to_numpy(),
                "fp": test.size_value.to_numpy(),
                **predictions,
            })
            if name == "MonotonePowerLaw":
                history[src] = _history(estimator, fit, test, random_state)

    results = {name: _summarize(group, random_state) for name, group in frames.items()}
    primary = results.pop("MonotonePowerLaw")
    pooled = pd.concat(frames["MonotonePowerLaw"].values(), ignore_index=True)
    buckets = pd.cut(pooled.fp, [0, 100, 500, 1500, np.inf], right=False)
    summary = primary["summary"]
    return {
        "metadata": {
            "evaluation_protocol": "loso_disjoint_v1",
            "primary": "MonotonePowerLaw",
            "total_records": len(df),
            "sources": sorted(df.source.unique()),
            "split_seed": random_state,
            "partition_counts": partitions,
            "calibration": "Disjoint 20% of training fold, Mondrian log-residual rank ceil((n+1)*(1-alpha)).",
            "inputs": ["size_value"],
            "units": "Errors and coverage in percent, MAE, RMSE and widths in hours.",
            "bootstrap": "1000 row resamples per test source, conditional on fitted estimator.",
            "history": "50 random orders per source, paired holdout at each k, variance from fit only. No temporal claim.",
            "duplicate_size_effort_pairs": int(df.duplicated(["size_value", "effort_hours"]).sum()),
            "available_fields": df.count().to_dict(),
        },
        **primary,
        "baselines_comparison": results,
        "size_bucket_breakdown": {
            str(group): {"n": len(rows), **_metrics(rows)}
            for group, rows in pooled.groupby(buckets, observed=True)
        },
        "org_calibration_by_k": {
            k: pd.DataFrame([row[k] for row in history.values() if k in row]).mean().to_dict()
            for k in sorted(set().union(*history.values()))
        },
        "targets": promotion_checks(summary),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-targets", action="store_true", help="Compatibility flag. Promotion checks always run.")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--write-report", action="store_true", help="Write the versioned evaluation report")
    output.add_argument("--report-dir", type=Path, help="Save current evidence separately from stored reports")
    args = parser.parse_args()
    dataset_hash = verified_dataset_sha256(DATASET_PATH)
    report = run_loso_evaluation(load_dataset(DATASET_PATH))
    report["metadata"]["dataset_sha256_crlf"] = dataset_hash
    report["metadata"]["dataset_sha256_lf"] = hashlib.sha256(
        DATASET_PATH.read_bytes().replace(b"\r\n", b"\n")
    ).hexdigest()
    print(json.dumps({k: report[k] for k in ("summary", "targets")}, indent=2))
    if args.write_report or args.report_dir:
        destination = args.report_dir or REPORT_OUTPUT_PATH.parent
        destination.mkdir(parents=True, exist_ok=True)
        (destination / REPORT_OUTPUT_PATH.name).write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n"
        )
    failed = [name for name, passed in report["targets"].items() if not passed]
    if failed:
        raise SystemExit("Promotion blocked by measured validation targets: " + ", ".join(failed))


if __name__ == "__main__":
    main()

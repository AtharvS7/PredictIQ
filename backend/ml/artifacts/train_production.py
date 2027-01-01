"""Fit an unpromoted size-only candidate and validate its JSON serving round trip.

Usage: python -m backend.ml.artifacts.train_production --output-dir <new-directory>
The reviewed production bundle is immutable. Promotion is a separate decision.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import sklearn

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.ml.artifacts.loader import (
    DEFAULT_PRODUCTION_ARTIFACTS_DIR,
    EXPECTED_DATASET_RECORDS,
    compute_canonical_json_sha256,
    load_production_model,
)
from backend.ml.calibration.conformal import (
    MONDRIAN_BUCKETS,
    SIZE_BUCKET_THRESHOLDS,
    MondrianConformalPredictor,
)
from backend.ml.eval.protocol import (
    DEFAULT_DATASET_PATH,
    load_dataset,
    verified_dataset_sha256,
)
from backend.ml.track1.models import BANNED_FEATURES, MonotonePowerLaw

PRODUCTION_MODEL_VERSION = "2.0.0-rc.3"
CANDIDATE_VERSION = "2.0.0-rc.4-candidate"
ARCHITECTURE = "MonotonePowerLaw + MondrianConformal"


def train_and_bundle_production_model(
    dataset_path: Path | str | None = None,
    output_dir: Path | str | None = None,
    alpha: float = 0.20,
    cal_size: float = 0.20,
    random_state: int = 42,
) -> tuple[MonotonePowerLaw, MondrianConformalPredictor, dict[str, Any]]:
    """Build a candidate without overwriting any approved or historical files."""
    if output_dir is None:
        raise ValueError("Provide an explicit candidate output directory.")
    out = Path(output_dir).resolve()
    if out.is_relative_to(DEFAULT_PRODUCTION_ARTIFACTS_DIR.resolve()) or (out.exists() and any(out.iterdir())):
        raise ValueError("Choose a new or empty candidate directory outside the approved bundle.")
    if alpha != 0.20 or not 0 < cal_size < 1:
        raise ValueError("Serving requires an 80% nominal interval and a disjoint calibration split.")

    path = Path(dataset_path or DEFAULT_DATASET_PATH)
    dataset_sha = verified_dataset_sha256(path)
    df = load_dataset(path)
    if len(df) != EXPECTED_DATASET_RECORDS:
        raise ValueError("Dataset records mismatch.")
    model = MonotonePowerLaw()
    cal = MondrianConformalPredictor(estimator=model, alpha=alpha, cal_size=cal_size, random_state=random_state)
    cal.fit(df[["size_value"]], df["effort_hours"])
    fitted = cal.estimator_
    parameters = {"base_marginal": {"a": fitted.a_, "b": fitted.b_, "beta0": fitted.beta0_}}
    calibration = {
        "conformal_80": {"nominal_coverage": 0.8, "global_quantile": cal.global_quantile_,
                         "bucket_quantiles": cal.bucket_quantiles_},
        "conformal_50": {"nominal_coverage": 0.5, "global_quantile": cal.global_quantile_50_,
                         "bucket_quantiles": cal.bucket_quantiles_50_},
        "bucket_thresholds": list(SIZE_BUCKET_THRESHOLDS),
        "buckets": list(MONDRIAN_BUCKETS),
    }
    params = {
        "model_version": CANDIDATE_VERSION,
        "architecture": ARCHITECTURE,
        "parameters": parameters,
        "calibration": calibration,
    }
    digest = compute_canonical_json_sha256(params)
    manifest = {
        "model_version": CANDIDATE_VERSION,
        "dataset_sha256": dataset_sha,
        "dataset_records": len(df),
        "fit_rows": len(df) - len(cal.cal_scores_),
        "calibration_rows": len(cal.cal_scores_),
        "architecture": ARCHITECTURE,
        "model_sha256": digest,
        "file_hashes": {"model_params.json": digest},
        "allowed_inputs": ["size_fp"],
        "banned_features": sorted(BANNED_FEATURES),
        "environment": {"python": sys.version.split()[0], "scikit-learn": sklearn.__version__,
                        "numpy": np.__version__, "pandas": pd.__version__},
        "model_parameters": parameters,
        "calibration_spec": {
            **calibration["conformal_80"],
            "alpha": alpha,
            "score_type": "log_residual",
            "cal_size": cal_size,
            "random_state": random_state,
            "rank_method": "ceil((n+1)*(1-alpha))",
        },
    }
    out.mkdir(parents=True, exist_ok=True)
    for name, payload in (("model_params.json", params), ("manifest.json", manifest)):
        with (out / name).open("x", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, indent=2, allow_nan=False)
            f.write("\n")
    bundle = load_production_model(out, expected_manifest_hash=compute_canonical_json_sha256(manifest))
    sizes = np.r_[df["size_value"].values, [149.99, 150, 750, 750.01]]
    served = bundle.predict_quantiles(sizes)
    for key, expected in cal.predict_quantiles(sizes).items():
        np.testing.assert_array_equal(expected, served[key])
    return fitted, cal, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--random-state", type=int, default=42)
    parser.add_argument("--cal-size", type=float, default=0.2)
    parser.add_argument("--alpha", type=float, default=0.2)
    args = parser.parse_args()
    _, _, manifest = train_and_bundle_production_model(
        args.dataset, args.output_dir, args.alpha, args.cal_size, args.random_state
    )
    print(f"Candidate {manifest['model_version']} verified: {manifest['model_sha256']}")


if __name__ == "__main__":
    main()

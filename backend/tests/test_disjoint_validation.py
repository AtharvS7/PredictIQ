"""Source isolation, release gates and reproducible artifact round trips."""

import json

import numpy as np
import pytest

from backend.ml.artifacts.loader import (
    APPROVED_MANIFEST_SHA256,
    DEFAULT_PRODUCTION_ARTIFACTS_DIR,
    compute_canonical_json_sha256,
    load_production_model,
)
from backend.ml.artifacts.train_production import train_and_bundle_production_model
from backend.ml.calibration.conformal import (
    MondrianConformalPredictor,
    compute_conformal_quantile,
)
from backend.ml.eval import run_s02_validation as evaluator
from backend.ml.eval.protocol import (
    DEFAULT_DATASET_PATH,
    LeaveOneSourceOutSplitter,
    load_dataset,
    verified_dataset_sha256,
)
from backend.ml.eval.run_s02_validation import promotion_checks, split_training


def test_disjoint_partitions_cover_every_project():
    data = load_dataset()
    seen = set()
    for fold in LeaveOneSourceOutSplitter().split_df(data):
        fit, calibration = split_training(fold.train_df, 42)
        test = fold.test_df
        assert len(calibration) == len(fold.train_df) // 5
        assert not set(fit.project_id).intersection(calibration.project_id)
        assert not set(fold.train_df.source).intersection(test.source)
        assert set(fit.project_id) | set(calibration.project_id) | set(test.project_id) == set(data.project_id)
        assert not seen.intersection(test.project_id)
        seen.update(test.project_id)
    assert seen == set(data.project_id)


def test_calibration_rejects_overlap_and_undersized_splits():
    frame = load_dataset()
    y = frame.effort_hours
    with pytest.raises(ValueError, match="overlap"):
        MondrianConformalPredictor().fit(frame, y, X_cal=frame.copy(), y_cal=y.copy())
    with pytest.raises(ValueError, match="separate calibration"):
        MondrianConformalPredictor(cal_size=0).fit(frame, y)
    with pytest.raises(ValueError, match="Too few"):
        split_training(frame.head(19), 42)


def test_finite_sample_rank_and_small_group():
    # ceil(11 * .8) = 9. np.quantile(..., method="higher") would select 10.
    assert compute_conformal_quantile(np.arange(10, 0, -1), 0.20) == 9
    with pytest.raises(ValueError, match="Too few"):
        compute_conformal_quantile(np.arange(3), 0.20)
    for invalid in (np.nan, np.inf, -1):
        with pytest.raises(ValueError):
            compute_conformal_quantile(np.array([1, 2, 3, 4, invalid]), 0.20)


def test_dataset_pin_handles_only_line_end_changes(tmp_path):
    path = tmp_path / "data.csv"
    lf = DEFAULT_DATASET_PATH.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(lf)
    digest = verified_dataset_sha256(path)
    path.write_bytes(lf.replace(b"\n", b"\r\n"))
    assert verified_dataset_sha256(path) == digest
    path.write_bytes(lf + b" ")
    with pytest.raises(ValueError, match="mismatch"):
        verified_dataset_sha256(path)


def test_release_gate_preserves_original_error_limit_and_independent_targets():
    stats = {
        "macro_mdape": 55.0, "pooled_mdape": 55.0, "macro_pred25": 45.0,
        "pooled_pred25": 40.0, "macro_conformal_80_coverage": 80,
        "pooled_conformal_80_coverage": 80, "macro_conformal_50_coverage": 50,
        "pooled_conformal_50_coverage": 50,
    }
    assert promotion_checks(stats)["legacy_mdape_max_55"]
    assert not promotion_checks({**stats, "macro_mdape": 55.001})["legacy_mdape_max_55"]
    assert not promotion_checks(stats)["macro_pred25_above_45"]
    assert not promotion_checks({**stats, "macro_mdape": 35})["macro_mdape_below_35"]
    assert all(promotion_checks({**stats, "macro_mdape": 34.9, "macro_pred25": 45.01}).values())


@pytest.mark.parametrize("args", [[], ["--check-targets"]])
def test_evaluation_cli_fails_on_legacy_threshold_even_without_flags(monkeypatch, args):
    monkeypatch.setattr("sys.argv", ["run_s02_validation", *args])
    monkeypatch.setattr(evaluator, "run_loso_evaluation", lambda df: {
        "metadata": {}, "summary": {"macro_mdape": 56.0}, "targets": {"legacy_mdape_max_55": False},
    })
    with pytest.raises(SystemExit, match="legacy_mdape_max_55"):
        evaluator.main()


def test_candidate_export_and_production_immutability(tmp_path):
    assert load_production_model().manifest_sha256 == APPROVED_MANIFEST_SHA256
    with pytest.raises(ValueError, match="outside the approved bundle"):
        train_and_bundle_production_model(output_dir=DEFAULT_PRODUCTION_ARTIFACTS_DIR)
    _, calibrated, manifest = train_and_bundle_production_model(output_dir=tmp_path)
    assert manifest["fit_rows"] == 732 and manifest["calibration_rows"] == 183
    bundle = load_production_model(tmp_path, expected_manifest_hash=compute_canonical_json_sha256(manifest))
    assert bundle.model_version.endswith("-candidate")
    assert json.loads((tmp_path / "manifest.json").read_text()) == manifest
    sizes = [9, 149, 150, 750, 751, 18137.48]
    for key, expected in calibrated.predict_quantiles(sizes).items():
        np.testing.assert_array_equal(bundle.predict_quantiles(sizes)[key], expected)
    with pytest.raises(ValueError):
        train_and_bundle_production_model(output_dir=tmp_path)

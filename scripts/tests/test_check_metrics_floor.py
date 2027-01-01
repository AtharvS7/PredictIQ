"""
Unit tests for scripts/check_metrics_floor.py (Checkpoint S09).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts import check_metrics_floor
from scripts.check_metrics_floor import (
    DEFAULT_FLOOR_FILE,
    run_checks,
    verify_artifact_integrity,
    verify_empirical_benchmark_evidence,
    verify_serving_invariants,
)


def test_floor_specification_file_exists():
    """Verify that backend/ml/metrics_floor.json exists and has valid structure."""
    assert DEFAULT_FLOOR_FILE.exists(), f"Missing floor file: {DEFAULT_FLOOR_FILE}"
    config = json.loads(DEFAULT_FLOOR_FILE.read_text(encoding="utf-8"))
    assert config["contract_version"] == "2.0.0-rc.3"
    assert "dataset" in config
    assert "loso_cross_validation_floors" in config
    assert "serving_invariants" in config
    assert config["serving_invariants"]["min_prediction_hours"] == 1.0


def test_artifact_integrity_check():
    """Verify that Gate 1 passes against actual production bundle."""
    config = json.loads(DEFAULT_FLOOR_FILE.read_text(encoding="utf-8"))
    res = verify_artifact_integrity(config)
    assert res.status == "PASS"
    assert "Zero pickle" in res.message


def test_serving_invariants_check():
    """Verify that Gate 2 passes with monotonic predictions."""
    config = json.loads(DEFAULT_FLOOR_FILE.read_text(encoding="utf-8"))
    res = verify_serving_invariants(config)
    assert res.status == "PASS"
    assert "strict size monotonicity" in res.message


def test_empirical_benchmark_evidence_check():
    """Verify that Gate 3 passes with recorded benchmark outputs."""
    config = json.loads(DEFAULT_FLOOR_FILE.read_text(encoding="utf-8"))
    res = verify_empirical_benchmark_evidence(config)
    assert res.status == "PASS"
    assert res.details["LogLinear"]["macro_mdape"] == pytest.approx(56.14026476041045)
    assert res.details["RC3"]["macro_mdape"] == pytest.approx(56.30618036928511)


@pytest.mark.parametrize("broken", ["missing_r09", "missing_report", "missing_score", "nonfinite", "tampered_data"])
def test_missing_or_corrupted_evidence_fails_closed(tmp_path: Path, monkeypatch, broken):
    config = json.loads(DEFAULT_FLOOR_FILE.read_text(encoding="utf-8"))
    r09 = Path("docs/evidence/r09_srs_results.json")
    report = Path("backend/ml/reports/model_report.json")
    dataset = Path("backend/ml/data/projects_v2.csv")
    for file in (r09, report, dataset):
        if (file == r09 and broken == "missing_r09") or (file == report and broken == "missing_report"):
            continue
        (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(check_metrics_floor.PROJECT_ROOT / file, tmp_path / file)
    if broken in ("missing_score", "nonfinite"):
        data = json.loads((tmp_path / report).read_text(encoding="utf-8"))
        if broken == "missing_score":
            del data["summary"]["macro_pred25"]
        else:
            data["summary"]["macro_pred25"] = float("nan")
        (tmp_path / report).write_text(json.dumps(data), encoding="utf-8")
    if broken == "tampered_data":
        with (tmp_path / dataset).open("ab") as stream:
            stream.write(b" ")
    monkeypatch.setattr(check_metrics_floor, "PROJECT_ROOT", tmp_path)
    assert verify_empirical_benchmark_evidence(config).status == "FAIL"


def test_run_checks_end_to_end():
    """Verify that all gates pass end-to-end."""
    all_pass, results = run_checks(DEFAULT_FLOOR_FILE)
    assert all_pass is True
    assert len(results) == 3
    assert all(r.status == "PASS" for r in results)

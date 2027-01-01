"""Regression checks against the original RC3 arithmetic and database writes."""
import io
import json
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.services.cost_calculator import (
    calculate_phase_breakdown,
    labour_cost,
    plan_capacity,
)
from app.services.estimate_service import estimate_service
from app.services.export_service import generate_pdf_report
from app.services.pricing import Milestone, Terms, price


def test_capacity_and_rounding():
    assert labour_cost(0.1, 10.05) == 1.01
    plan = plan_capacity(5, 6, 100, 2280, 4560, 50)["capacity"]
    assert plan["available_hours"] == 2280
    assert plan["fits_central"] and not plan["fits_upper"]
    assert plan["upper_shortfall_hours"] == 2280
    assert plan["upper_minimum_team"] == 10
    for bad in (0, 101, float("nan")):
        with pytest.raises(ValueError):
            plan_capacity(1, 1, 1, 2, 3, bad)
    for cost in ("0.01", "0.03", "81967.50", "550410.00"):
        phases = calculate_phase_breakdown(1092.9, float(cost), 6.2)
        for key, expected in (("effort_hours", "1092.9"), ("cost_usd", cost), ("duration_weeks", "6.2")):
            assert sum(Decimal(str(p[key])) for p in phases) == Decimal(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("fp,hours,cost,months,staff,shortfall,risk", [
    (100, 1092.9, 81967.50, 1.44, 2, 0, "Low"),
    (1000, 7338.8, 550410, 9.66, 9, 2778.8, "Critical"),
])
async def test_rc3_roundtrip(monkeypatch, fp, hours, cost, months, staff, shortfall, risk):
    pool = AsyncMock()
    pool.fetch.return_value = []
    saved = {"id": uuid4(), "created_at": "2026-12-31", "user_id": "owner",
             "project_name": "Controlled scope", "status": "complete"}
    pool.fetchrow.return_value = saved
    bounds = {"p10": fp - 1, "p50": fp, "p90": fp + 2}
    result = await estimate_service.run_estimation(
        "owner", None, "Controlled scope", "Web App", 5, 6, "Medium", "Agile", 75,
        [], 10, size_fp=fp, size_source="nlp", size_uncertainty=bounds, db_pool=pool,
    )
    out = result.outputs
    assert out.effort_likely_hours == hours and out.cost_likely_usd == cost
    assert out.capacity["available_hours"] == 4560
    assert out.capacity["central_months"] == months
    assert out.capacity["shortfall_hours"] == shortfall
    assert out.capacity["minimum_team"] == staff
    assert out.risk_level == risk
    assert out.timeline_likely_weeks == round(hours * 4.33 / 760, 1)
    args = pool.fetchrow.await_args.args
    saved.update(inputs_json=args[4], outputs_json=args[5], model_version=args[11])
    monkeypatch.setattr("app.services.estimate_service.get_db", AsyncMock(return_value=pool))
    fetched = await estimate_service.get_estimate(str(saved["id"]), "owner")
    assert result == fetched
    assert fetched.inputs.size_source == "nlp"
    assert fetched.inputs.size_uncertainty == bounds
    assert fetched.size["source"] == "nlp"
    assert json.loads(args[5])["snapshot"]["fx"]["rate"] == 1


def test_billing_no_double_contingency():
    terms = Terms(infrastructure_usd=50, overhead_pct=10, margin_pct=20, discount_pct=10, tax_pct=18)
    splits = [Milestone(name=str(i), percent=p) for i, p in enumerate((33, 33, 34))]
    result = price(Decimal("2090.00"), terms, splits)
    assert result["engineering_cost_usd"] == "2349.00"
    assert result["list_usd"] == "2936.25"
    assert result["net_usd"] == "2642.62"
    assert result["total_usd"] == "3118.29"
    assert sum(Decimal(m["amount_usd"]) for m in result["billing"]) == Decimal("3118.29")


def test_pdf_labels_and_precision():
    import pdfplumber

    def extract(outputs):
        report = generate_pdf_report({"outputs": outputs}, "INR", 1.0)
        with pdfplumber.open(io.BytesIO(report)) as pdf:
            return " ".join(p.extract_text() for p in pdf.pages)

    legacy = extract({"confidence_pct": 71, "cost_likely_usd": 12345678.91})
    assert "Legacy heuristic confidence 71%" in legacy
    assert "INR 1,23,45,678.91" in legacy
    assert "Nominal interval target" not in legacy
    current = extract({"nominal_interval_coverage": 0.8, "confidence_pct": 71})
    assert "Nominal interval target 80%" in current and "71%" not in current

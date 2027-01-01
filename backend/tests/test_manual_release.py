"""A manual release must stay independent of all model artifacts."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import firebase_admin
from app.api.v1 import budgets, health
from app.core.security import CurrentUser, get_current_user
from fastapi.testclient import TestClient


def test_manual_budget_with_installed_model(monkeypatch):
    import main

    monkeypatch.setattr(health.settings, "RELEASE_MODE", "manual_budget")
    monkeypatch.setattr(main, "init_firebase", Mock())
    monkeypatch.setattr(main, "init_db_pool", AsyncMock())
    monkeypatch.setattr(main, "close_db_pool", AsyncMock())
    monkeypatch.setattr(firebase_admin, "get_app", lambda: object())
    monkeypatch.setattr("app.services.role_sync.reconcile_roles", AsyncMock())
    check = Mock(return_value=True)
    monkeypatch.setattr(health.ml_service, "is_ready", check)
    monkeypatch.setattr(health.ml_service, "get_model_info", Mock(side_effect=AssertionError))
    monkeypatch.setattr("app.services.benchmark.load_benchmark_data", Mock(side_effect=AssertionError))
    monkeypatch.setattr("app.api.v1.estimates.get_db", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr("app.api.v1.history.get_db", AsyncMock(side_effect=AssertionError))
    pool = AsyncMock()
    pool.fetchval.return_value = 1
    pool.fetchrow.side_effect = lambda query, owner, inputs: {
        "id": uuid4(), "created_at": datetime.now(timezone.utc), "inputs_json": inputs,
    }
    monkeypatch.setattr(health, "get_db", AsyncMock(return_value=pool))
    monkeypatch.setattr(budgets, "get_db", AsyncMock(return_value=pool))
    monkeypatch.setitem(main.app.dependency_overrides, get_current_user,
                        lambda: CurrentUser(id="planner", role="editor"))
    with TestClient(main.app) as client:
        ready = client.get("/api/v1/ready")
        assert ready.status_code == 200
        assert ready.json()["capabilities"] == {"manual_budget": True, "automatic_prediction": False}
        assert ready.json()["model_mode"] == "disabled"
        assert ready.json()["model_loaded"] is False
        for endpoint, body in (
            ("manual", {"project_name": "Example", "size_fp": 100}),
            ("analyze", {"document_id": str(uuid4())}),
            ("calibration-preview", []),
            ("bulk-import", []),
        ):
            response = client.post("/api/v1/estimates/" + endpoint, json=body)
            assert response.status_code == 503
            assert response.json()["detail"] == "Prediction service is unavailable"
        assert client.get("/api/v1/history/calibration").status_code == 503
        budget = client.post("/api/v1/budgets", json={"project_name": "Plan", "tasks": [
            {"name": "Design", "low_hours": 1, "likely_hours": 2, "high_hours": 3, "hourly_rate_usd": 75},
        ]})
        assert budget.status_code == 201
        assert budget.json()["totals"]["likely_cost_usd"] == "150.00"
    check.assert_not_called()

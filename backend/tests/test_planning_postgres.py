"""End-to-end API contracts on a disposable migrated database."""
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest
from app.api.v1 import budgets, estimates, export, shared
from app.core import database
from app.core.security import CurrentUser, get_current_user
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.integration
def test_scenario_and_proposal_lifecycle(monkeypatch):
    url = os.getenv("PREDICTIQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires isolated migrated PostgreSQL")
    owner = "planning-test-" + uuid4().hex
    user = CurrentUser(id=owner, role="editor")

    @asynccontextmanager
    async def lifespan(app):
        pool = await asyncpg.create_pool(url, min_size=1, max_size=3)
        monkeypatch.setattr(database, "_pool", pool)
        try:
            yield
        finally:
            await pool.execute("DELETE FROM proposals WHERE user_id=$1", owner)
            await pool.execute("DELETE FROM share_links WHERE estimate_id IN (SELECT id FROM estimates WHERE user_id=$1)", owner)
            await pool.execute("DELETE FROM estimates WHERE user_id=$1", owner)
            await pool.execute("DELETE FROM budgets WHERE user_id=$1", owner)
            await pool.close()

    app = FastAPI(lifespan=lifespan)
    for module in (estimates, budgets, shared, export):
        app.include_router(module.router)
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as client:
        params = {"project_name": "Regression", "size_fp": 100, "request_id": str(uuid4()),
                  "size_uncertainty": {"p10": 80, "p90": 105}}
        response = client.post("/estimates/manual", json=params)
        assert response.status_code == 200, response.text
        saved = response.json()
        path = "/estimates/" + saved["estimate_id"]
        assert client.post("/estimates/manual", json=params).json() == saved
        assert client.post("/estimates/manual", json=dict(params, size_fp=101)).status_code == 409
        assert client.get(path).json() == saved
        duplicate = client.post(path + "/duplicate").json()["id"]
        assert client.get("/estimates/" + duplicate).json()["outputs"] == saved["outputs"]
        for page, count in [(1, 1), (2, 1), (3, 0)]:
            listing = client.get("/estimates", params={"per_page": 1, "page": page}).json()
            assert listing["total"] == 2 and len(listing["estimates"]) == count
        assert client.get("/estimates", params={"project_type": "Not present"}).json()["total"] == 0
        downloaded = client.get(path + "/export/json").json()
        assert downloaded["outputs_json"] == saved["outputs"]
        assert client.get(path + "/export/pdf").content.startswith(b"%PDF")
        comparison = {"estimate_ids": [duplicate, saved["estimate_id"]]}
        assert len(client.post("/scenarios/compare", json=comparison).json()) == 2
        terms = {"client": "Example", "reference": "A1", "valid_until": "2099-01-01",
                 "milestones": [{"name": "Delivery", "percent": 100}], "terms": {},
                 "assumptions": [], "exclusions": [], "estimate_id": saved["estimate_id"]}
        made = client.post("/proposals", json=terms)
        assert made.status_code == 201, made.text
        assert made.json()["snapshot"]["prices"]["likely"]["total_usd"] == "81967.50"
        assert client.post("/proposals", json=terms).status_code == 409
        approve = "/proposals/" + made.json()["id"] + "/approve"
        user.role = "viewer"
        assert client.post(approve).status_code == 403
        user.role = "editor"
        user.id = "other-" + owner
        assert client.post(approve).status_code == 404
        assert client.get("/proposals").json() == []
        assert client.post("/scenarios/compare", json=comparison).status_code == 404
        user.id = owner
        assert client.post(approve).json()["approved_by"] == owner
        assert client.post(approve).status_code == 404
        assert client.post("/proposals", json=dict(terms, previous_version=1)).json()["version"] == 2
        task = {"name": "Review", "role": "QA", "low_hours": 1, "likely_hours": 2,
                "high_hours": 3, "hourly_rate_usd": 100}
        budget = client.post("/budgets", json={
            "project_name": "Separate budget", "tasks": [task], "contingency_pct": 10,
        }).json()
        budget_terms = dict(terms, estimate_id=None, reference="B1", budget_id=budget["id"])
        for invalid in ({"terms": {"margin_pct": 100}}, {"valid_until": "2000-01-01"},
                        {"milestones": [{"name": "Delivery", "percent": 99}]}):
            assert client.post("/proposals", json=budget_terms | invalid).status_code == 422
        user.id = "other-" + owner
        assert client.post("/proposals", json=budget_terms).status_code == 404
        user.id = owner
        priced = client.post("/proposals", json=budget_terms).json()
        snapshot = priced["snapshot"]
        assert snapshot["source"]["tasks"][0]["role"] == "QA"
        assert snapshot["prices"]["likely"]["total_usd"] == "220.00"
        assert client.delete("/budgets/" + budget["id"]).status_code == 204
        assert client.get("/proposals?reference=B1").json()[0]["snapshot"] == snapshot

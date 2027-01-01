"""Private history and workspace boundaries, backed by disposable PostgreSQL."""
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest
from app.api.v1 import actuals, auth, estimates, history, shared, workspaces
from app.core import database
from app.core.security import CurrentUser, get_current_user
from app.schemas.actual import ActualCreate
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

PROJECT = {"project_name": "Complete", "actual_hours": 1500.0, "size_fp": 100.0}


def batch(*projects, workspace_id=None):
    return {
        "idempotency_key": str(uuid4()),
        "confirmed_completed": True,
        "consent_for_training": True,
        "projects": list(projects),
        "workspace_id": workspace_id,
        "workspace_consent": workspace_id is not None,
    }


@pytest.mark.parametrize("change", [
    {"confirmed_completed": False}, {"consent_for_training": "true"},
    {"workspace_id": str(uuid4())}, {"workspace_consent": True},
    {"projects": [PROJECT, dict(PROJECT, project_name="  COMPLETE  ")]},
    {"projects": [dict(PROJECT, size_fp=True)]},
    {"projects": [dict(PROJECT, actual_hours=float("inf"))]},
    {"projects": [dict(PROJECT, completed_at="2999-01-01")]},
    {"projects": [dict(PROJECT, project_name="secret\x00")]},
])
def test_invalid_import_rejected(change):
    with pytest.raises(ValidationError):
        history.Confirmation.model_validate({**batch(PROJECT), **change})


@pytest.mark.parametrize("change", [
    {"consent_for_training": "yes"}, {"delivery": {"qa_hours": 51}},
    {"delivery": {"started_at": "2026-01-02", "completed_at": "2026-01-01"}},
])
def test_actuals_require_explicit_consent_and_valid_delivery(change):
    with pytest.raises(ValidationError):
        ActualCreate.model_validate({"actual_effort_hours": 50, **change})


def test_csv_preview_rejects_duplicate_headers_and_flags_repeat_projects(monkeypatch):
    from unittest.mock import AsyncMock

    app = FastAPI()
    app.include_router(estimates.router)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="test")
    pool = AsyncMock()
    pool.fetch.return_value = []
    monkeypatch.setattr(database, "_pool", pool)
    with TestClient(app) as client:
        url = "/estimates/bulk-import"
        headers = {"Content-Type": "text/csv"}
        malformed = "Project_Name,size_fp, SIZE_FP ,actual_hours\nA,2,3,5\n"
        assert client.post(url, content=malformed, headers=headers).status_code == 422
        csv = "project_name,size_fp,actual_hours\nTest,2,5\nTEST,2,10\nOther,2\n"
        result = client.post(url, content=csv, headers=headers)
        assert result.status_code == 200, result.text
        data = result.json()
        assert data["valid_count"] == data["calibration_preview"]["k_projects"] == 1
        assert [e["row_index"] for e in data["errors"]] == [2, 3]
        assert data["valid_records"][0]["actual_hours"] == 5
    pool.execute.assert_not_awaited()


@pytest.fixture
def journey(monkeypatch):
    dsn = os.getenv("PREDICTIQ_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Requires isolated migrated PostgreSQL")
    owner, member = "owner-" + uuid4().hex, "member-" + uuid4().hex
    actor = CurrentUser(id=owner)

    @asynccontextmanager
    async def lifespan(app):
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3)
        monkeypatch.setattr(database, "_pool", pool)
        try:
            yield
        finally:
            ids = [owner, member]
            await pool.execute("DELETE FROM workspaces WHERE owner_id=ANY($1::text[])", ids)
            await pool.execute("DELETE FROM completed_projects WHERE owner_id=ANY($1::text[])", ids)
            await pool.execute("DELETE FROM history_batches WHERE owner_id=ANY($1::text[])", ids)
            await pool.execute("DELETE FROM share_links WHERE estimate_id IN (SELECT id FROM estimates WHERE user_id=$1)", owner)
            await pool.execute("DELETE FROM estimates WHERE user_id=$1", owner)
            await pool.execute("DELETE FROM profiles WHERE id=ANY($1::text[])", ids)
            await pool.close()

    app = FastAPI(lifespan=lifespan)
    for module in (auth, actuals, estimates, history, shared, workspaces):
        app.include_router(module.router)
    with TestClient(app) as client:
        assert client.get("/history").status_code in (401, 403)
        app.dependency_overrides[get_current_user] = lambda: actor
        yield client, actor, owner, member


@pytest.mark.integration
def test_workspace_permissions_and_atomic_history(journey):
    client, actor, owner, member = journey
    confirm = "/estimates/bulk-import/confirm"
    actor.role = "viewer"
    assert client.post(confirm, json=batch(PROJECT)).status_code == 403
    assert client.post("/workspaces", json={"name": "team"}).status_code == 403
    actor.role = "editor"
    wid = client.post("/workspaces", json={"name": "team"}).json()["id"]
    team = f"/workspaces/{wid}"
    preview = f"/history/calibration?workspace_id={wid}"
    assert client.post(team + "/invitations", json={"user_id": member, "role": "viewer"}).status_code == 201
    actor.id = member
    actor.role = "admin"
    assert client.get(preview).status_code == 404
    assert client.post(team + "/accept").status_code == 204
    payload = batch(PROJECT, workspace_id=wid)
    assert client.post(confirm, json=payload).status_code == 403
    assert client.get(team + "/members").status_code == 403
    actor.id = owner
    actor.role = "editor"
    assert client.patch(team + "/members/" + member, json={"role": "editor"}).status_code == 204
    actor.id = member
    assert client.post(confirm, json=payload).json() == {"inserted": 1, "replayed": False}
    assert client.post(confirm, json=payload).json() == {"inserted": 1, "replayed": True}
    assert client.post(confirm, json={**payload, "projects": [dict(PROJECT, actual_hours=42)]}).status_code == 409
    conflict = batch(PROJECT, dict(PROJECT, project_name="another"), workspace_id=wid)
    assert client.post(confirm, json=conflict).status_code == 409
    records = client.get("/history").json()
    assert len(records) == 1
    entry = "/history/" + records[0]["id"]
    assert client.get("/history/calibration").json()["k_projects"] == 0
    assert client.get(preview).json()["k_projects"] == 1
    actor.id = owner
    assert client.get("/history").json() == []
    assert client.get(preview).json()["k_projects"] == 0
    assert client.delete(entry).status_code == 404
    assert client.delete(team + "/members/" + member).status_code == 204
    assert client.get(team + "/events").json()[0]["action"] == "removed"
    actor.id = member
    assert client.get(preview).status_code == 404
    assert client.delete(entry + "/consent").status_code == 204
    assert client.delete(entry).status_code == 204
    actor.id = owner
    assert client.get(preview).json()["k_projects"] == 0


@pytest.mark.integration
def test_workspace_uses_only_consenting_contributors_and_suppresses_individual_fit(journey):
    client, actor, owner, member = journey
    observer = "observer-" + uuid4().hex
    wid = client.post("/workspaces", json={"name": "Team"}).json()["id"]
    team = f"/workspaces/{wid}"
    preview = f"/history/calibration?workspace_id={wid}"
    confirm = "/estimates/bulk-import/confirm"
    for uid in (observer, member):
        assert client.post(team + "/invitations", json={"user_id": uid, "role": "editor"}).status_code == 201
        actor.id = uid
        assert client.post(team + "/accept").status_code == 204
        actor.id = owner
    participant = batch(PROJECT, workspace_id=wid)
    assert client.post(confirm, json=dict(participant, workspace_consent=False)).status_code == 422
    assert client.post(confirm, json=participant).status_code == 200
    actor.id = member
    assert client.get(preview).json()["k_projects"] == 0
    additional = batch(dict(PROJECT, project_name="Another"), workspace_id=wid)
    assert client.post(confirm, json=additional).status_code == 200
    assert client.get(preview).json()["k_projects"] == 1
    record = client.get("/history").json()[0]
    assert record["workspace_consent"] is True
    actor.id = observer
    assert client.get(preview).json()["k_projects"] == 2
    assert client.get("/history").json() == []
    # A proposed batch would push all but one other contribution outside the window.
    proposed = [dict(PROJECT, project_name=f"New {i}") for i in range(19)]
    response = client.post(f"/estimates/bulk-import?workspace_id={wid}", json=proposed)
    assert response.json()["calibration_preview"]["k_projects"] == 19
    actor.id = member
    assert client.delete(f"/history/{record['id']}/consent").status_code == 204
    assert client.get("/history").json()[0]["workspace_consent"] is False
    actor.id = observer
    assert client.get(preview).json()["k_projects"] == 0


@pytest.mark.integration
def test_outcomes_authorization_withdrawal_and_dashboard(journey):
    client, actor, owner, member = journey

    async def seed():
        pool = database._pool
        rows = await pool.fetch(
            """INSERT INTO estimates(user_id, project_name, outputs_json, effort_likely_hours, cost_likely_usd)
               SELECT $1, 'demo', '{"effort_min_hours":80,"effort_max_hours":120,"capacity":{"fits_central":false}}',
                      100,1000 FROM generate_series(1,21) RETURNING id""", owner,
        )
        await pool.execute("INSERT INTO estimates(user_id, project_name, status) VALUES ($1,'deleted','deleted')", owner)
        await pool.execute(
            """INSERT INTO share_links(estimate_id, token, expires_at)
               VALUES ($1, $2, NOW()+INTERVAL '1 day')""", rows[0]["id"], uuid4().hex,
        )
        return str(rows[0]["id"])

    estimate = client.portal.call(seed)
    actual = f"/estimates/{estimate}/actuals"
    shares = f"/estimates/{estimate}/shares"
    link = client.get(shares).json()[0]
    assert link["active"] and "token" not in link and "password_hash" not in link
    revoke = shares + "/" + link["id"]
    body = {"actual_effort_hours": 100, "functional_size_delivered": 20, "consent_for_training": True,
            "notes": "private notes", "delivery": {"completed_at": "2025-01-01", "qa_hours": 50}}
    assert client.post(actual, json=body).status_code == 201
    assert client.get("/history/calibration").json()["k_projects"] == 1
    actor.id = member
    assert client.get("/dashboard").json()["total_estimates"] == 0
    assert client.delete(actual).status_code == 404
    assert client.delete(revoke).status_code == 404
    actor.role = "admin"
    exported = client.get("/admin/actuals/export").json()
    assert any(item["year"] == 2025 and item["notes"] == "" for item in exported)
    delegated = client.post(actual, json=body)
    assert delegated.status_code == 201
    assert not delegated.json()["consent_for_training"]
    actor.id = owner
    actor.role = "editor"
    assert client.delete(revoke).status_code == 204
    assert client.get(shares).json() == []
    assert client.get("/history/calibration").json()["k_projects"] == 0
    assert client.post(actual, json={**body, "actual_effort_hours": 200}).status_code == 201
    assert client.get("/history/calibration").json()["k_projects"] == 1
    summary = client.get("/dashboard?timezone=Asia/Kolkata").json()
    assert summary["total_estimates"] == 21
    assert summary["total_cost_usd"] == 21000
    assert summary["capacity_alerts"] == 21
    assert summary["effort_mdape_pct"] == 50
    assert summary["observed_coverage_pct"] == 0
    assert summary["coverage_samples"] == 1
    assert client.get("/dashboard?timezone=unknown").status_code == 422
    actor.role = "viewer"
    assert client.delete(actual + "/consent").status_code == 204
    assert client.get("/history/calibration").json()["k_projects"] == 0
    actor.role = "editor"
    assert client.delete(actual).status_code == 204
    assert client.get("/dashboard").json()["observed_coverage_pct"] is None

@pytest.mark.integration
def test_concurrent_first_auth_reports_one_new_profile(journey):
    import asyncio

    client, actor, _, _ = journey

    async def sync_profiles():
        return await asyncio.gather(*(auth.firebase_auth(actor) for _ in range(8)))

    responses = client.portal.call(sync_profiles)
    assert sum(response.is_new for response in responses) == 1


@pytest.mark.integration
def test_bulk_retry_does_not_restore_withdrawn_consent(journey):
    client, _, _, _ = journey
    payload = batch(PROJECT)
    route = "/estimates/bulk-import/confirm"
    assert client.post(route, json=payload).json()["inserted"] == 1
    record = client.get("/history").json()[0]["id"]
    assert client.get("/history/calibration").json()["k_projects"] == 1
    assert client.delete(f"/history/{record}/consent").status_code == 204
    assert client.post(route, json=payload).json()["replayed"] is True
    assert client.get("/history/calibration").json()["k_projects"] == 0
    assert client.delete(f"/history/{record}").status_code == 204
    assert client.post(route, json=payload).json()["replayed"] is True
    assert not client.get("/history").json()


@pytest.mark.integration
@pytest.mark.parametrize("team", [False, True])
def test_calibration_preview_matches_persisted_selection(journey, team):
    client, actor, owner, member = journey
    wid = client.post("/workspaces", json={"name": "Sample"}).json()["id"] if team else None
    params = {"workspace_id": wid} if wid else {}
    route = "/estimates/bulk-import"
    if team:
        actor.id = member
        assert client.post(route, params=params, json=[PROJECT]).status_code == 404
        actor.id = owner

    # Reverse lexical order to detect reliance on the write lock ordering.
    projects = [dict(PROJECT, project_name=f"Delivery {100 - i}", actual_hours=1000 + i * 100)
                for i in range(23)]
    projects[-1]["project_name"] = "".join(chr(0x20000 + i) for i in range(255))
    for group in (projects[:22], projects[22:]):
        preview = client.post(route, params=params, json=group)
        assert preview.status_code == 200, preview.text
        data = preview.json()
        assert data["valid_count"] == len(group)
        assert data["history_limit"] == 20 and data["source_order"] == "oldest_first"
        assert data["workspace_id"] == wid
        proposed = data["calibration_preview"]
        assert proposed["evaluation"] == "in_sample" and proposed["k_projects"] == 20
        assert client.post(route + "/confirm", json=batch(*data["valid_records"], **params)).status_code == 200
        saved = client.get("/history/calibration", params=params).json()
        assert all(saved[key] == value for key, value in proposed.items())

    expected = history.ml_service.calibration_service().calibrate(projects[-20:][::-1])
    assert saved["scaling_ratio"] == expected.scaling_ratio
    assert [r["project"]["actual_hours"] for r in client.get("/history").json()] == [
        p["actual_hours"] for p in reversed(projects)
    ]
    assert client.post(route + "/confirm", json=batch(projects[-1], **params)).status_code == 409

"""Local adapter fixtures contain no real provider data or credentials."""

import json

import pytest
from app.api.v1.connectors import router
from app.core.security import CurrentUser, get_current_user
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="fixture", role="editor")
    with TestClient(app) as session:
        yield session


def submit(client, source, payload):
    return client.post("/connectors/preview", json={
        "source": source, "payload": payload if isinstance(payload, str) else json.dumps(payload),
    })


@pytest.mark.parametrize("source,fixture,expected_hours", [
    ("jira", {"issues": [{"key": "TEST-1", "fields": {
        "summary": "Login", "status": {"name": "Open"}, "timeoriginalestimate": 5400,
        "timespent": 36000, "description": "private description",
    }}]}, "1.50"),
    ("github", [{"id": 12, "title": "Login", "body": "private description", "state": "open"},
                {"id": 13, "title": "PR", "pull_request": {}}], None),
    ("azure", {"value": [{"id": 2, "fields": {"System.Title": "Login",
                                               "Microsoft.VSTS.Scheduling.OriginalEstimate": 2.5}}]}, "2.5"),
    ("notion", {"results": [{"id": "page", "properties": {
        "Name": {"type": "title", "title": [{"plain_text": "Log"}, {"plain_text": "in"}]},
    }}]}, None),
    ("csv", "\ufeffexternal_id,title,role,planned_hours\r\nT1,Login,QA,0.00\r\n", "0.00"),
])
def test_review_only_issue_import(client, source, fixture, expected_hours):
    response = submit(client, source, fixture)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["review_required"] and not data["time_totals"]
    assert data["excluded_pull_requests"] == int(source == "github")
    assert len(data["tasks"]) == 1
    assert data["tasks"][0]["title"] == "Login"
    assert data["tasks"][0]["planned_hours"] == expected_hours
    assert "private description" not in response.text


def test_time_entries_sum_exactly_without_labelling_completed_work(client):
    payload = 'entry_id,project_name,hours\n1,"A, Inc",0.1\n2,B,4.25\n3,"A, Inc",0.2\n'
    data = submit(client, "time_csv", payload).json()
    assert data["tasks"] == []
    assert data["time_totals"] == [
        {"project_name": "A, Inc", "entries": 2, "logged_hours": "0.3"},
        {"project_name": "B", "entries": 1, "logged_hours": "4.25"},
    ]


@pytest.mark.parametrize("source,payload", [
    ("time_csv", "entry_id,project_name,hours\n1,A,2\n1,A,3"),
    ("time_csv", "entry_id,project_name,hours\n1,A,-1"),
    ("time_csv", "entry_id,project_name,hours\n1,A,0.001"),
    ("csv", "external_id,title,title\n1,A,B"),
    ("csv", "external_id,title\n1,A,extra"),
    ("csv", "external_id,title\n1,A\n2"),
    ("csv", "external_id,title\n" + "".join(f"{i},Task\n" for i in range(1001))),
    ("jira", [{"key": "sensitive-project", "fields": {"summary": "Test", "timeoriginalestimate": True}}]),
    ("github", [{"id": 1, "title": "Task"}, {"id": 1, "title": "Task"}]),
    ("github", "https://example.invalid/issues"),
    ("azure", []),
    ("notion", [{"id": "sensitive-project", "properties": {}}]),
])
def test_malformed_or_ambiguous_export_never_partially_imported(client, source, payload):
    response = submit(client, source, payload)
    assert response.status_code == 422
    assert "sensitive-project" not in response.text


def test_role_required(client):
    client.app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="reader", role="viewer")
    assert submit(client, "csv", "external_id,title\n1,Task").status_code == 403
    client.app.dependency_overrides.clear()
    assert submit(client, "csv", "external_id,title\n1,Task").status_code in (401, 403)

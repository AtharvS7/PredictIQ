"""Local, read-only adapters for user-supplied issue and time exports."""

import csv
import io
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_ROWS = 1000
Source = Literal["jira", "github", "azure", "notion", "csv", "time_csv"]


class ExportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Source
    payload: str = Field(min_length=1, max_length=1_000_000)


class Task(BaseModel):
    external_id: str
    title: str
    status: str | None = None
    role: str | None = None
    planned_hours: Decimal | None = None


class TimeTotal(BaseModel):
    project_name: str
    entries: int
    logged_hours: Decimal


class Preview(BaseModel):
    source: Source
    review_required: Literal[True] = True
    tasks: list[Task] = Field(default_factory=list)
    time_totals: list[TimeTotal] = Field(default_factory=list)
    excluded_pull_requests: int = 0


def _text(value, *, required=True) -> str | None:
    if not required and value in ("", None):
        return None
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 200 or "\x00" in value:
        raise ValueError("Invalid text field")
    return value.strip()


def _hours(value) -> Decimal:
    # Do not accept scientific notation, negative values or silently rounded entries.
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,2})?", str(value)):
        raise ValueError("Invalid decimal hours")
    hours = Decimal(str(value))
    if hours > 100000:
        raise ValueError("Hour limit exceeded")
    return hours


def _csv(payload: str, time: bool):
    reader = csv.DictReader(io.StringIO(payload.removeprefix("\ufeff"), newline=""), strict=True)
    columns = reader.fieldnames or []
    mandatory = {"entry_id", "project_name", "hours"} if time else {"external_id", "title"}
    optional = set() if time else {"status", "planned_hours", "role"}
    if len(columns) != len(set(columns)) or not mandatory <= set(columns) <= mandatory | optional:
        raise ValueError("Unexpected CSV columns")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError("Unexpected number of CSV columns")
        yield row


def _issues(source: Source, payload: str):
    if source == "csv":
        yield from _csv(payload, False)
        return
    records = json.loads(payload)
    if isinstance(records, dict):
        key = {"jira": "issues", "azure": "value", "notion": "results"}.get(source)
        records = records.get(key)
    if not isinstance(records, list):
        raise ValueError("Expected a list")
    yield from records


def _issue(source: Source, row: dict) -> Task:
    status = planned = role = None
    if source == "jira":
        external_id = row["key"]
        fields = row["fields"]
        title = fields["summary"]
        status = (fields.get("status") or {}).get("name")
        seconds = fields.get("timeoriginalestimate")
        if seconds is not None:
            if type(seconds) is not int or not 0 <= seconds <= 360000000:
                raise ValueError("Invalid Jira original estimate")
            planned = (Decimal(seconds) / 3600).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    elif source == "github":
        # Use the global issue ID because issue numbers repeat across repositories.
        external_id, title, status = row["id"], row["title"], row.get("state")
    elif source == "azure":
        external_id = row["id"]
        fields = row["fields"]
        title, status = fields["System.Title"], fields.get("System.State")
        original = fields.get("Microsoft.VSTS.Scheduling.OriginalEstimate")
        if original is not None:
            planned = _hours(original)
    elif source == "notion":
        external_id = row["id"]
        parts = next(p["title"] for p in row["properties"].values() if p.get("type") == "title")
        title = "".join(part["plain_text"] for part in parts)
    else:
        external_id, title = row["external_id"], row["title"]
        status, role = row.get("status"), row.get("role")
        if row.get("planned_hours"):
            planned = _hours(row["planned_hours"])
    if type(external_id) is int and external_id > 0:
        external_id = str(external_id)
    return Task(external_id=_text(external_id), title=_text(title), status=_text(status, required=False),
                role=_text(role, required=False), planned_hours=planned)


def preview_export(body: ExportInput) -> Preview:
    """Reject ambiguous or partial rows. Neither forecasts nor time logs are training labels."""
    result = Preview(source=body.source)
    seen: set[str] = set()
    totals: dict[str, TimeTotal] = {}
    time = body.source == "time_csv"
    rows = _csv(body.payload, True) if time else _issues(body.source, body.payload)
    for index, row in enumerate(rows, 1):
        if index > MAX_ROWS or not isinstance(row, dict):
            raise ValueError("Invalid export rows")
        if time:
            external_id = _text(row["entry_id"])
            name = _text(row["project_name"])
            hours = _hours(row["hours"])
            if hours <= 0:
                raise ValueError("Expected positive time entries")
            if name not in totals:
                totals[name] = TimeTotal(project_name=name, entries=0, logged_hours=Decimal(0))
            total = totals[name]
            total.entries += 1
            total.logged_hours += hours
            if total.logged_hours > 1000000:
                raise ValueError("Project hour limit exceeded")
        elif body.source == "github" and "pull_request" in row:
            result.excluded_pull_requests += 1
            continue
        else:
            task = _issue(body.source, row)
            external_id = task.external_id
            result.tasks.append(task)
        if external_id in seen:
            raise ValueError("Duplicate identifier")
        seen.add(external_id)
    if not seen:
        raise ValueError("No eligible records")
    result.time_totals = list(totals.values())
    return result

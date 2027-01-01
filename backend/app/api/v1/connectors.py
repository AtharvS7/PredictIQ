"""Authenticated previews of local exports. No network access or persistence."""

import csv

from fastapi import APIRouter, Depends, HTTPException, Response

from app.core.security import require_role
from app.services.connectors import ExportInput, Preview, preview_export

router = APIRouter(prefix="/connectors", tags=["Local export previews"])


@router.post("/preview", response_model=Preview, dependencies=[Depends(require_role("editor"))])
def preview(body: ExportInput, response: Response):
    """Review up to 1,000 issues or time entries without saving or training.

    Paste Jira issues, GitHub issues, Azure work items or Notion pages as JSON.
    Task CSV requires external_id,title and optionally status,role,planned_hours.
    Time CSV requires entry_id,project_name,hours. Use unique project names.
    """
    response.headers["Cache-Control"] = "no-store"
    try:
        return preview_export(body)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, StopIteration, csv.Error):
        raise HTTPException(422, "Check the export format, row limit and unique identifiers.") from None

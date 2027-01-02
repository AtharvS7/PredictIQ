"""Incomplete, owned historical rows need a refresh before pricing or comparison."""
from datetime import date
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1 import proposals
from app.core.security import CurrentUser
from app.services.pricing import Proposal


def legacy_row(outputs):
    return {
        "id": uuid4(), "project_name": "Legacy", "version": 1, "model_version": None,
        "inputs_json": '{"hourly_rate_usd":75}', "outputs_json": outputs,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, "null", "[]", "{}", '{"capacity":{"hours":1},"risk_level":3}'])
async def test_proposal_requires_complete_results(stored):
    pool = AsyncMock()
    row = legacy_row(stored)
    pool.fetchrow.return_value = row
    body = Proposal.model_validate({
        "reference": "Demo", "client": "Sample", "valid_until": date.max, "terms": {},
        "assumptions": [], "exclusions": [], "estimate_id": row["id"],
        "milestones": [{"name": "Delivery", "percent": 100}],
    })
    with pytest.raises(HTTPException) as error:
        await proposals.build_snapshot(pool, body, "owner")
    assert error.value.status_code == 409
    assert "Refresh" in error.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, "null", "[]", "{}"])
async def test_comparison_rejects_missing_results(monkeypatch, stored):
    pool = AsyncMock()
    rows = [legacy_row('{"cost_likely_usd":75}'), legacy_row(stored)]
    pool.fetch.return_value = rows
    monkeypatch.setattr(proposals, "get_db", AsyncMock(return_value=pool))
    body = proposals.Comparison(estimate_ids=[row["id"] for row in rows])
    with pytest.raises(HTTPException) as error:
        await proposals.compare(body, CurrentUser(id="owner"))
    assert error.value.status_code == 409
    assert "Refresh" in error.value.detail

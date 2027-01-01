"""Regression tests for owner exports of nullable historical rows."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.api.v1 import export


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, "null", {"request_digest": "private", "cost": 12}])
async def test_export_preserves_missing_outputs_and_redacts_digest(monkeypatch, stored):
    estimate_id, user_id = uuid4(), uuid4()
    pool = AsyncMock()
    pool.fetchrow.return_value = {"id": estimate_id, "outputs_json": stored}
    monkeypatch.setattr(export, "get_db", AsyncMock(return_value=pool))
    response = await export.export_json(estimate_id, SimpleNamespace(id=user_id))
    assert pool.fetchrow.call_args.args[1:] == (estimate_id, user_id)
    assert json.loads(response.body) == {
        "id": str(estimate_id),
        "outputs_json": {"cost": 12} if isinstance(stored, dict) else None,
    }
    if isinstance(stored, dict):
        assert stored["request_digest"] == "private"

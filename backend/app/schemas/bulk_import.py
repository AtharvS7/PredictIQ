"""Pydantic schemas for Bulk Project Import and Calibration (Checkpoint S06)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BulkProjectItem(BaseModel):
    """Single historical project record for bulk import."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    project_name: str = Field(..., min_length=1, max_length=255, description="Project or system name")
    size_fp: float = Field(..., gt=0.0, le=100000, strict=True, description="Delivered size in FP")
    actual_hours: float = Field(..., ge=0.01, le=1000000, strict=True, description="Delivered person-hours")
    platform: str | None = Field(None, max_length=100)
    tech_stack: str | None = Field(None, max_length=200)
    dev_type: str | None = Field(None, max_length=100)
    completed_at: date | None = None
    notes: str | None = Field(None, max_length=2000)

    def project_key(self) -> str:
        """Repeated engagements are keyed by completion date, independent of corrected hours."""
        return json.dumps([" ".join(self.project_name.casefold().split()), self.completed_at], default=str)

    @field_validator("*", mode="before")
    @classmethod
    def valid_text(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Invalid control character")
        return value

    @field_validator("completed_at")
    @classmethod
    def completed_date(cls, value):
        if value and value > datetime.now(UTC).date():
            raise ValueError("Completion date cannot be in the future")
        return value


class BulkImportRequest(BaseModel):
    """Request payload containing a list of project items for bulk import."""

    projects: list[BulkProjectItem] = Field(..., min_length=1, description="List of completed projects")


class BulkImportRowError(BaseModel):
    """Validation error encountered in a specific row or item."""

    row_index: int
    project_name: str | None = None
    reason: str


class CalibrationPreviewSummary(BaseModel):
    """Empirical Bayes calibration preview result."""

    evaluation: Literal["in_sample"] = "in_sample"
    k_projects: int
    shrinkage_weight: float
    global_a: float
    calibrated_a: float
    exponent_b: float
    scaling_ratio: float
    mdape_before: float
    mdape_after: float
    relative_gain_pct: float
    pred25_before: float
    pred25_after: float


class BulkImportResponse(BaseModel):
    """Response returned upon completing a bulk import."""

    total_submitted: int
    workspace_id: UUID | None = None
    history_limit: int
    source_order: Literal["oldest_first"] = "oldest_first"
    valid_count: int
    valid_records: list[BulkProjectItem] = Field(default_factory=list)
    error_count: int
    errors: list[BulkImportRowError] = Field(default_factory=list)
    calibration_preview: CalibrationPreviewSummary

"""
Pydantic schemas for project actuals (Actuals Flywheel — CP06).
"""
from datetime import date, datetime, timezone
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)


class Delivery(BaseModel):
    """Optional, private outcome metadata. Never fed back as quotation-time features."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    started_at: date | None = None
    completed_at: date | None = None
    team_mix: str | None = Field(None, max_length=500)
    experience: str | None = Field(None, max_length=500)
    tech_stack: str | None = Field(None, max_length=500)
    integrations: int | None = Field(None, ge=0, le=10000)
    qa_hours: float | None = Field(None, ge=0, le=1_000_000)
    ai_assistance: str | None = Field(None, max_length=500)
    domain: str | None = Field(None, max_length=200)
    methodology: str | None = Field(None, max_length=200)
    infrastructure: str | None = Field(None, max_length=500)
    scope_changes: str | None = Field(None, max_length=2000)

    @field_validator("*")
    @classmethod
    def valid_text(cls, value):
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Invalid control character")
        return value

    @model_validator(mode="after")
    def dates_ordered(self):
        today = datetime.now(timezone.utc).date()
        if (self.completed_at or today) > today or (self.started_at or date.min) > (self.completed_at or today):
            raise ValueError("Delivery dates must be ordered and in the past")
        return self


class ActualCreate(BaseModel):
    """Payload for submitting actual delivered project metrics."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    delivery: Delivery | None = None

    actual_effort_hours: float = Field(
        ...,
        gt=0,
        le=1_000_000,
        description="Delivered effort in person-hours. Must be strictly positive.",
    )
    actual_cost_usd: float | None = Field(
        None,
        ge=0,
        le=100_000_000,
        description="Delivered project cost in USD.",
    )
    actual_duration_months: float | None = Field(
        None,
        ge=0,
        le=240,
        description="Delivered calendar duration in months.",
    )
    team_size: int | None = Field(
        None,
        ge=1,
        le=1000,
        description="Delivered core team size.",
    )
    functional_size_delivered: float | None = Field(
        None,
        ge=0,
        le=100_000,
        description="Delivered functional size (e.g. Function Points).",
    )
    notes: str | None = Field(
        None,
        max_length=5000,
        description="Delivery notes or retrospective insights.",
    )
    consent_for_training: StrictBool = Field(
        False,
        description="Explicit user consent to include anonymized data in model retraining.",
    )

    @model_validator(mode="after")
    def valid_delivery(self):
        if self.notes and "\x00" in self.notes:
            raise ValueError("Invalid control character")
        if self.delivery and (self.delivery.qa_hours or 0) > self.actual_effort_hours:
            raise ValueError("QA hours cannot exceed total delivered hours")
        return self


class ActualResponse(BaseModel):
    """Response model for recorded project actuals."""

    id: UUID
    estimate_id: UUID
    actual_effort_hours: float
    actual_cost_usd: float | None = None
    actual_duration_months: float | None = None
    team_size: int | None = None
    functional_size_delivered: float | None = None
    notes: str | None = None
    consent_for_training: bool
    created_at: datetime
    created_by_user_id: str
    delivery: Delivery | None = None
    consent_updated_at: datetime | None = None


class ProjectsV2ExportItem(BaseModel):
    """Format compatible with projects_v2 dataset for consented actuals."""

    project_id: str
    source: str = "actuals_flywheel"
    year: int | None = None
    size_value: float | None = None
    size_unit: str | None = None
    effort_hours: float
    duration_months: float | None = None
    team_size: int | None = None
    platform: str | None = None
    language: str | None = None
    dev_type: str | None = None
    notes: str | None = None

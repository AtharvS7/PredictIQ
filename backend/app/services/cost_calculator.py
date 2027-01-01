"""
PredictIQ Cost Calculator Service
Implements the 3-layer estimation pipeline:
Layer 1: Function Point Estimation
Layer 2: Production ML Prediction (via ml_service)
Layer 3: Parametric Cost Conversion
"""
from decimal import ROUND_HALF_UP, Decimal
from math import ceil, isfinite

import structlog

HOURS_PER_PERSON_MONTH = 152

def labour_cost(hours: float, rate: float) -> float:
    return float((Decimal(str(hours)) * Decimal(str(rate))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    ))


def plan_capacity(team_size: int, duration_months: float, low: float, central: float, high: float, utilisation_pct: float = 100) -> dict:
    """Ideal parallel delivery at constant productivity. Deadlines are constraints."""
    if not all(map(isfinite, (team_size, duration_months, low, central, high, utilisation_pct))):
        raise ValueError("Capacity inputs must be finite")
    if not 0 < utilisation_pct <= 100 or team_size < 1 or duration_months <= 0 or not 0 <= low <= central <= high:
        raise ValueError("Expected positive capacity and ordered, nonnegative effort")
    per_person = Decimal(HOURS_PER_PERSON_MONTH) * Decimal(str(utilisation_pct)) / 100
    monthly = float(per_person * team_size)
    per_deadline = per_person * Decimal(str(duration_months))
    capacity = float(per_deadline * team_size)
    plan = {
        "hours_per_person_month": HOURS_PER_PERSON_MONTH,
        "available_hours": round(capacity, 2),
        "shortfall_hours": round(max(0, central - capacity), 2),
        "upper_shortfall_hours": round(max(0, high - capacity), 2),
        "minimum_team": ceil(Decimal(str(central)) / per_deadline),
        "upper_minimum_team": ceil(Decimal(str(high)) / per_deadline),
        "utilisation_pct": utilisation_pct,
        "planned_weeks": round(duration_months * 4.33, 1),
        "central_months": round(central / monthly, 2),
        "assumptions": "Ideal parallel work at constant productivity. Dependencies, onboarding and specialist bottlenecks can extend delivery.",
        "fits_central": central <= capacity,
        "fits_upper": high <= capacity,
    }
    return {
        "capacity": plan,
        **{f"timeline_{label}_weeks": max(0.1, round(hours * 4.33 / monthly, 1))
           for label, hours in (("min", low), ("likely", central), ("max", high))}
    }


logger = structlog.get_logger()

# Standard functional complexity weights
COMPLEXITY_WEIGHTS = {
    "simple": 5,
    "medium": 10,
    "complex": 20,
    "epic": 35,
}

# Value Adjustment Factor by complexity level
VAF_MAP = {
    "Low": 0.75,
    "Medium": 0.90,
    "High": 1.05,
    "Very High": 1.20,
}

# Phase breakdown ratios (industry standard)
PHASE_RATIOS = {
    "Discovery & Requirements": 0.10,
    "UI/UX Design": 0.12,
    "Backend Development": 0.30,
    "Frontend Development": 0.22,
    "QA & Testing": 0.18,
    "Deployment & DevOps": 0.08,
}


def compute_functional_size(feature_count: int, integration_count: int = 2) -> float:
    """Single source of truth for functional size calculation:
    size_fp = round(feature_count * 8 + integration_count * 5)
    Shared with the frontend rule in estimateUtils.ts and NLP sizing config.
    """
    safe_features = max(0, int(feature_count or 0))
    safe_integrations = max(0, int(integration_count or 0))
    return float(round(safe_features * 8 + safe_integrations * 5))


def estimate_function_points(
    feature_count: int = 10,
    complexity: str = "Medium",
    external_inputs: int = 5,
    external_outputs: int = 3,
    external_inquiries: int = 4,
    internal_logical_files: int = 4,
    external_interface_files: int = 2,
    tech_stack_count: int = 3,
) -> float:
    """[DEPRECATED / UNUSED in estimation pipeline]
    Legacy IFPUG Function Point approximation with phantom component additions.
    Kept only for backwards compatibility with legacy tests. Primary estimation path
    now uses compute_functional_size(feature_count, integration_count) or user-provided size_fp.
    """
    # Assign complexity tiers to features
    if complexity in ("Low",):
        tier_dist = {"simple": 0.6, "medium": 0.3, "complex": 0.1, "epic": 0.0}
    elif complexity in ("Medium",):
        tier_dist = {"simple": 0.3, "medium": 0.4, "complex": 0.25, "epic": 0.05}
    elif complexity in ("High",):
        tier_dist = {"simple": 0.1, "medium": 0.3, "complex": 0.4, "epic": 0.2}
    else:  # Very High
        tier_dist = {"simple": 0.05, "medium": 0.2, "complex": 0.4, "epic": 0.35}

    # Calculate raw FP from features
    raw_fp = sum(
        int(feature_count * pct) * COMPLEXITY_WEIGHTS[tier]
        for tier, pct in tier_dist.items()
    )

    # Add standard functional sizing components
    raw_fp += external_inputs * 4
    raw_fp += external_outputs * 5
    raw_fp += external_inquiries * 4
    raw_fp += internal_logical_files * 7
    raw_fp += external_interface_files * 5

    # Extra complexity from tech stack diversity
    raw_fp += tech_stack_count * 3

    # Apply Value Adjustment Factor
    vaf = VAF_MAP.get(complexity, 0.90)
    size_fp = raw_fp * vaf

    # Clamp to dataset range (83-1849 in training data, but allow some flex)
    size_fp = max(50, min(size_fp, 3000))

    logger.info(
        "function_points_estimated",
        raw_fp=raw_fp,
        vaf=vaf,
        size_fp=round(size_fp, 1),
    )
    return round(size_fp, 1)


def calculate_cost(
    effort_hours_likely: float,
    effort_hours_min: float,
    effort_hours_max: float,
    hourly_rate_usd: float = 75.0,
    effort_hours_p25: float | None = None,
    effort_hours_p75: float | None = None,
) -> dict:
    """
    Layer 3: Convert effort hours to monetary cost.

    Returns:
        Dictionary with min, likely, max costs in USD, plus optional p25/p75.
    """
    res = {
        "cost_min_usd": labour_cost(effort_hours_min, hourly_rate_usd),
        "cost_likely_usd": labour_cost(effort_hours_likely, hourly_rate_usd),
        "cost_max_usd": labour_cost(effort_hours_max, hourly_rate_usd),
    }
    if effort_hours_p25 is not None:
        res["cost_p25_usd"] = labour_cost(effort_hours_p25, hourly_rate_usd)
    if effort_hours_p75 is not None:
        res["cost_p75_usd"] = labour_cost(effort_hours_p75, hourly_rate_usd)
    return res


def calculate_cost_v2(
    effort_hours: dict[str, float],
    hourly_rate: float = 75.0,
    currency: str = "USD",
) -> dict:
    """Convert effort hours quantiles to monetary cost adhering to api_estimate_v2 contract."""
    p10_eff = float(effort_hours["p10"])
    p50_eff = float(effort_hours["p50"])
    p90_eff = float(effort_hours["p90"])
    res = {
        "p10": labour_cost(p10_eff, hourly_rate),
        "p50": labour_cost(p50_eff, hourly_rate),
        "p90": labour_cost(p90_eff, hourly_rate),
        "currency": currency,
        "rate": float(hourly_rate),
    }
    if "p25" in effort_hours:
        res["p25"] = labour_cost(float(effort_hours["p25"]), hourly_rate)
    if "p75" in effort_hours:
        res["p75"] = labour_cost(float(effort_hours["p75"]), hourly_rate)
    return res


def calculate_timeline(
    duration_months: float,
    team_size: int,
) -> dict:
    """
    Calculate project timeline in weeks.
    Applies non-linear team coordination scaling.

    Returns:
        Dictionary with min, likely, max timeline in weeks.
    """
    base_weeks = duration_months * 4.33

    # Team scaling: additional personnel increase communication overhead
    team_scaling_factor = 1.0 / (0.5 + (team_size / 10))
    timeline_likely = max(4, base_weeks * team_scaling_factor)
    timeline_min = timeline_likely * 0.80
    timeline_max = timeline_likely * 1.35

    return {
        "timeline_min_weeks": round(timeline_min, 1),
        "timeline_likely_weeks": round(timeline_likely, 1),
        "timeline_max_weeks": round(timeline_max, 1),
    }


def calculate_phase_breakdown(
    effort_hours_likely: float,
    cost_likely_usd: float,
    timeline_likely_weeks: float,
) -> list[dict]:
    """
    Break down effort and cost by project phase.

    Returns:
        List of phase breakdown dictionaries.
    """
    # Differences of rounded cumulative shares conserve every cent and tenth.
    breakdown = []
    share = Decimal(0)
    previous = {"effort_hours": Decimal(0), "cost_usd": Decimal(0), "duration_weeks": Decimal(0)}
    totals = {"effort_hours": effort_hours_likely, "cost_usd": cost_likely_usd,
              "duration_weeks": timeline_likely_weeks}
    for phase, ratio in PHASE_RATIOS.items():
        share += Decimal(str(ratio))
        values = {}
        for key, total in totals.items():
            unit = Decimal("0.01" if key == "cost_usd" else "0.1")
            subtotal = (Decimal(str(total)) * share).quantize(unit, rounding=ROUND_HALF_UP)
            values[key] = float(subtotal - previous[key])
            previous[key] = subtotal
        breakdown.append({"phase": phase, **values, "pct_of_total": round(ratio * 100, 0)})
    return breakdown


def build_feature_vector_params(
    project_type: str,
    team_size: int,
    duration_months: float,
    complexity: str,
    tech_stack: list[str],
    feature_count: int = 10,
) -> dict:
    """
    Build the full parameter dict needed for estimation.
    Combines functional FP calculation with user inputs.
    """
    # Estimate function points
    size_fp = estimate_function_points(
        feature_count=feature_count,
        complexity=complexity,
        tech_stack_count=len(tech_stack),
    )

    return {
        "project_type": project_type,
        "team_size": team_size,
        "duration_months": duration_months,
        "complexity": complexity,
        "tech_stack": tech_stack,
        "size_fp": size_fp,
        "feature_count": feature_count,
    }

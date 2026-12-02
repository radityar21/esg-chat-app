"""
=============================================================================
Lambda #4: ValidationFn
=============================================================================
Spec Reference: §7 (VAL-NUM-01 to VAL-NUM-07, VAL-STR-01 to VAL-STR-09,
                     VAL-PRH-01 to VAL-PRH-05), REQ-VAL-01 to REQ-VAL-07

Purpose:
    Validates generated section JSON against 21 validation rules.
    Runs AFTER SectionGenFn, BEFORE assembly.

Input:
    {
        "section_content": {...},
        "source_metrics": {...},
        "framework": "GRI_305",
        "section_id": "GRI_305_S1_2024",
        "execution_id": "arn:...",
        "retry_count": 0
    }

Output (REQ-VAL-07 contract):
    {
        "section_id": "GRI_305_S1_2024",
        "validation_outcome": "PASS" | "WARN" | "RETRY" | "FAIL",
        "structural_results": {...},
        "numeric_results": {...},
        "prohibited_content_results": {...},
        "warnings": [],
        "errors": [],
        "retry_count": 0,
        "timestamp": "...",
        "execution_id": "..."
    }

Deployment:
    Runtime: Python 3.11, Memory: 512 MB, Timeout: 60s
    Role: ESG-Validation-ExecutionRole
=============================================================================
"""

from __future__ import annotations

import json
import os
import re
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# =============================================================================
# TOLERANCES (§7.1)
# =============================================================================

TOLERANCE_TCO2E: float = 0.001        # VAL-NUM-01, VAL-NUM-02, VAL-NUM-07
TOLERANCE_PCT: float = 0.05           # VAL-NUM-03
TOLERANCE_YOY: float = 0.1            # VAL-NUM-04
TOLERANCE_INTENSITY: float = 0.000001 # VAL-NUM-05

# =============================================================================
# REQ-VAL-05: Whitelisted values (years, GWP constants, PCAF scores)
# These may appear in narrative without being in DATA INPUT
# =============================================================================

WHITELISTED_VALUES: set[float] = {
    # Years
    2020, 2021, 2022, 2023, 2024, 2025, 2026, 2027, 2028, 2029, 2030, 2035, 2050, 2060,
    # GWP constants
    29.8, 273.0,
    # PCAF scores
    1.0, 1.5, 2.0, 3.0, 4.0, 5.0,
    # PCAF confidence factors
    0.45, 0.60, 0.75, 0.90, 1.00,
    # Common percentages
    100.0, 0.0,
    # Grid EF
    0.7886,
}

# =============================================================================
# PROHIBITED PATTERNS (§7.3)
# =============================================================================

CALCULATION_PHRASES = re.compile(
    r"\b(calculated as|computed by|we estimate|approximately|roughly|"
    r"we calculate|divided by|multiplied by)\b",
    re.IGNORECASE
)

# VAL-PRH-04: Including "I" — case-sensitive standalone only (not in "Scope I")
FIRST_PERSON = re.compile(r"\b(we|our|us|my|ourselves)\b", re.IGNORECASE)
FIRST_PERSON_I = re.compile(r"(?<![A-Z])\bI\b(?!\w)")  # Standalone "I" not after uppercase (avoids "Scope I")

MARKETING_LANGUAGE = re.compile(
    r"\b(industry.leading|best.in.class|world.class|cutting.edge|"
    r"pioneering|unparalleled|groundbreaking|revolutionary)\b",
    re.IGNORECASE
)

URL_PATTERN = re.compile(r"https?://\S+")

# VAL-PRH-03: "according to [source]" check
ACCORDING_TO_PATTERN = re.compile(r"according to\s+([^,.]+)", re.IGNORECASE)

# Numeric extraction (REQ-VAL-01). Calibrated: a number is read as a whole token (12480.5, 12,480.5 and the
# Indonesian 12.480,5 all parse), an optional million scale (M, million, juta) is honoured, and the unit may be
# written tCO2e or tCO₂e. The old pattern read "22024814.173 tCO2e" as 814.173 and skipped every "tCO₂e".
NUMERIC_PATTERN = re.compile(
    r"(?<![\w.,])(\d+(?:[.,]\d+)*)\s*(?:(million|juta|mn|M)\s*)?"
    r"(t\s?CO(?:2|₂)-?e|%|MWh|GJ|IDR|per FTE|per employee|per IDR billion)",
    re.IGNORECASE,
)
FACTUAL_ONLY_UNITS = {"%", "idr"}  # in advisory text (proposals, targets) these may be new; emission figures may not

# VAL-NUM-08: anything called the total of all scopes must be derived_metrics.total_tco2e
TOTAL_PHRASE = re.compile(
    r"(total[^.;:\n]{0,40}?(scope\s*1\s*\+\s*2\s*\+\s*3|scope\s*1,?\s*2,?\s*(?:and|dan|&)\s*3|all scopes|seluruh scope|ghg emissions|emisi grk)"
    r"|jumlah emisi grk|total emisi grk|total ghg emissions)",
    re.IGNORECASE,
)
# VAL-NUM-09: the PCAF score is on a 1-5 scale
PCAF_WRONG_SCALE = re.compile(r"pcaf[^.\n]{0,80}?(out of 4|dari 4|/\s*4(?:\.0)?\b|1\s*[-–]\s*4\b|of 4\.0)|"
                              r"(out of 4(?:\.0)?|dari 4(?:\.0)?)[^.\n]{0,40}?pcaf", re.IGNORECASE)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Validate section content against 21 rules per §7.

    Args:
        event: Input with section_content, source_metrics, framework.
        context: Lambda context.

    Returns:
        REQ-VAL-07 compliant response dict.
    """
    logger.info("ValidationFn invoked")

    section_content: dict = event.get("section_content")
    content_s3_key: str = event.get("content_s3_key", "")
    content_s3_bucket: str = event.get("content_s3_bucket", "")

    # Fetch from S3 if content not inline (payload offloading)
    if not section_content and content_s3_key:
        try:
            import boto3 as _boto3
            _s3 = _boto3.client("s3")
            resp = _s3.get_object(Bucket=content_s3_bucket, Key=content_s3_key)
            section_content = json.loads(resp["Body"].read().decode("utf-8"))
        except Exception as e:
            logger.error(f"Failed to fetch section from S3: {content_s3_key} - {str(e)}")
            section_content = {}

    if not section_content:
        section_content = {}

    source_metrics: dict = event["source_metrics"]
    framework: str = event["framework"]
    section_id: str = event.get("section_id", "unknown")
    execution_id: str = event.get("execution_id", "local-test")
    retry_count: int = event.get("retry_count", 0)

    structural_results: dict[str, Any] = {}
    numeric_results: dict[str, Any] = {"total_claims_checked": 0, "passed": 0, "failed": 0, "failures": []}
    prohibited_results: dict[str, Any] = {"fabricated_numbers": [], "calculation_phrases": [], "first_person": [], "urls": [], "marketing": []}
    warnings: list[dict] = []
    errors: list[dict] = []

    # =========================================================================
    # PHASE 1: STRUCTURAL VALIDATION (REQ-VAL-03: runs FIRST)
    # =========================================================================

    # VAL-STR-01: Valid JSON
    if not isinstance(section_content, dict):
        structural_results["json_valid"] = False
        return _build_response(section_id, "RETRY", structural_results, numeric_results, prohibited_results, warnings,
                               [{"rule": "VAL-STR-01", "detail": "Not a valid JSON object"}], retry_count, execution_id)
    structural_results["json_valid"] = True

    # VAL-STR-02: Required keys
    required_keys = {"section_id", "title", "paragraphs", "tables", "key_metrics", "footnotes", "framework_references"}
    present_keys = set(section_content.keys())
    missing_keys = required_keys - present_keys
    structural_results["required_keys_present"] = len(missing_keys) == 0
    if missing_keys:
        errors.append({"rule": "VAL-STR-02", "detail": f"Missing: {sorted(missing_keys)}"})

    # VAL-STR-03: section_id format
    sid = section_content.get("section_id", "")
    sid_valid = bool(re.match(r"^[A-Z0-9_]+_[A-Z0-9]+_\d{4}$", sid))
    structural_results["section_id_format_valid"] = sid_valid
    if not sid_valid:
        warnings.append({"rule": "VAL-STR-03", "detail": f"section_id format: {sid}"})

    # VAL-STR-04: Paragraph count
    paragraphs = section_content.get("paragraphs", [])
    structural_results["paragraph_count"] = len(paragraphs) if isinstance(paragraphs, list) else 0
    if not isinstance(paragraphs, list) or len(paragraphs) == 0:
        warnings.append({"rule": "VAL-STR-04", "detail": "Empty or invalid paragraphs"})

    # VAL-STR-05: Paragraph type enum
    valid_types = {"narrative", "methodology", "footnote", "forward_looking", "marker"}  # marker: <<<TIER_BREAK>>> of the executive summary
    invalid_types = []
    for i, p in enumerate(paragraphs if isinstance(paragraphs, list) else []):
        ptype = p.get("paragraph_type", "")
        if ptype not in valid_types:
            invalid_types.append((i, ptype))
    structural_results["all_paragraph_types_valid"] = len(invalid_types) == 0
    if invalid_types:
        errors.append({"rule": "VAL-STR-05", "detail": f"Invalid types: {invalid_types[:3]}"})

    # VAL-STR-06: Tables for quantitative sections
    tables = section_content.get("tables", [])
    quant_sections = {"scope1", "scope2", "scope3_pcaf", "intensity", "summary"}
    sec_type = _extract_section_type(sid)
    has_tables = isinstance(tables, list) and len(tables) > 0
    structural_results["tables_present"] = has_tables
    if sec_type in quant_sections and not has_tables:
        errors.append({"rule": "VAL-STR-06", "detail": "No tables for quantitative section"})

    # VAL-STR-07: Table column consistency
    table_consistent = True
    for i, table in enumerate(tables if isinstance(tables, list) else []):
        headers = table.get("headers", [])
        for j, row in enumerate(table.get("rows", [])):
            if len(row) != len(headers):
                table_consistent = False
                errors.append({"rule": "VAL-STR-07", "detail": f"Table {i} row {j}: {len(row)} cols vs {len(headers)}"})
                break
    structural_results["table_columns_consistent"] = table_consistent

    # VAL-STR-08: key_metrics
    key_metrics = section_content.get("key_metrics", [])
    structural_results["key_metrics_present"] = isinstance(key_metrics, list) and len(key_metrics) > 0
    if sec_type in quant_sections and not structural_results["key_metrics_present"]:
        errors.append({"rule": "VAL-STR-08", "detail": "No key_metrics for quantitative section"})

    # VAL-STR-09: data_sources_used
    data_sources = section_content.get("data_sources_used", [])
    structural_results["data_sources_present"] = len(data_sources) > 0
    if not structural_results["data_sources_present"]:
        warnings.append({"rule": "VAL-STR-09", "detail": "data_sources_used is empty"})

    # VAL-STR-10: advisory_recommendations (WARN only — non-blocking)
    advisory = section_content.get("advisory_recommendations", [])
    structural_results["advisory_present"] = isinstance(advisory, list) and len(advisory) >= 2
    if not structural_results["advisory_present"]:
        warnings.append({"rule": "VAL-STR-10", "detail": "advisory_recommendations missing or < 2 entries"})

    # If structural FAIL, stop
    if errors:
        return _build_response(section_id, "FAIL", structural_results, numeric_results, prohibited_results, warnings, errors, retry_count, execution_id)

    # =========================================================================
    # PHASE 2: NUMERIC VALIDATION (REQ-VAL-01)
    # =========================================================================
    all_text = _extract_all_text(section_content)            # narrative + tables (unchanged scope, for VAL-PRH)
    factual_text = _extract_factual_text(section_content)    # every reported figure, incl. KPI cards and insight boxes
    advisory_text = _extract_advisory_text(section_content)  # recommendations, actions, forward-looking text
    allowed_values = _build_allowed_values(source_metrics)
    gs = _summary_of(source_metrics)

    total_checked = 0
    passed = 0
    failures = []

    for text, advisory in ((factual_text, False), (advisory_text, True)):
        for value_str, scale, unit in NUMERIC_PATTERN.findall(text):
            parsed = _parse_token(value_str)
            if parsed is None:
                continue
            value, decimals = parsed
            if advisory and unit.lower() in FACTUAL_ONLY_UNITS:
                continue  # a proposed target percentage is advice, not a reported figure
            total_checked += 1
            # REQ-VAL-05: Skip whitelisted values
            if not scale and value in WHITELISTED_VALUES:
                passed += 1
                continue
            if _matches(value, decimals, 1e6 if scale else 1.0, allowed_values):
                passed += 1
            else:
                failures.append({"value": value * (1e6 if scale else 1.0), "unit": unit, "rule": "VAL-NUM-01",
                                 "scope": "advisory" if advisory else "factual"})

    numeric_results["total_claims_checked"] = total_checked
    numeric_results["passed"] = passed
    numeric_results["failed"] = len(failures)
    numeric_results["failures"] = failures[:10]  # Cap at 10

    if failures:
        # Single mismatch → RETRY; multiple → FAIL
        if len(failures) <= 1 and retry_count == 0:
            return _build_response(section_id, "RETRY", structural_results, numeric_results, prohibited_results, warnings, errors, retry_count, execution_id)
        else:
            errors.append({"rule": "VAL-NUM-01", "detail": f"{len(failures)} fabricated/mismatched values"})

    # VAL-NUM-02: Scope 1 component sum (source_metrics is the whole DATA INPUT: the figures live in ghg_summary)
    s1 = gs.get("scope1_tco2e")
    s1_n = gs.get("scope1_natgas_tco2e")
    s1_d = gs.get("scope1_diesel_tco2e")
    if all(v is not None for v in [s1, s1_n, s1_d]):
        if abs(s1 - (s1_n + s1_d)) > TOLERANCE_TCO2E:
            errors.append({"rule": "VAL-NUM-02", "detail": "Source data: natgas + diesel != scope1_tco2e"})

    # VAL-NUM-03: Percentage tolerance
    pct_claims = re.findall(r"(?<![\w.,])(\d+\.\d+)\s*%", factual_text)
    for pct_str in pct_claims:
        pct_val = float(pct_str)
        if pct_val in WHITELISTED_VALUES:
            continue
        if not _value_in_allowed(pct_val, allowed_values, TOLERANCE_PCT):
            if pct_val not in (0.0, 100.0):
                warnings.append({"rule": "VAL-NUM-03", "detail": f"Percentage {pct_val}% not in source (±{TOLERANCE_PCT})"})

    # VAL-NUM-04: YoY consistency. A percentage directly followed (same clause) by a YoY keyword must be one of the
    # pre-computed YoY values. The old check compared every percentage in the text with the total YoY only.
    yoy_known = _yoy_values(source_metrics)
    if yoy_known:
        yoy_in_text = re.findall(r"(?<![\w.,])(-?\d+\.\d+)\s*%[^.;\n]{0,25}?(?:year.over.year|YoY|yoy|dibanding tahun sebelumnya)",
                                 factual_text, re.IGNORECASE)
        for yoy_str in yoy_in_text:
            yoy_val = abs(float(yoy_str))
            if not any(abs(yoy_val - abs(y)) <= TOLERANCE_YOY for y in yoy_known):
                errors.append({"rule": "VAL-NUM-04", "detail": f"YoY in text={yoy_val}, not one of the pre-computed YoY values"})

    # VAL-NUM-05: Intensity values
    prior = source_metrics.get("prior_year_summary") if isinstance(source_metrics.get("prior_year_summary"), dict) else {}
    intensities = [v for v in (gs.get("intensity_tco2e_per_idr_bn"), gs.get("intensity_tco2e_per_fte"),
                               prior.get("intensity_tco2e_per_idr_bn"), prior.get("intensity_tco2e_per_fte")) if isinstance(v, (int, float))]
    intensity_pattern = re.findall(r"(?<![\w.,])(\d+\.\d{4,})\s*(?:t\s?CO(?:2|₂)e\s?/\s?(?:IDR|FTE)|per IDR|per FTE)", factual_text)
    for int_str in intensity_pattern:
        int_val = float(int_str)
        match_found = any(abs(int_val - v) <= TOLERANCE_INTENSITY for v in intensities)
        if not match_found and int_val not in WHITELISTED_VALUES:
            errors.append({"rule": "VAL-NUM-05", "detail": f"Intensity {int_str} not matching source"})

    # VAL-NUM-06: PCAF gross vs weighted (ZERO TOLERANCE — no retry, direct to HumanReview)
    gross = gs.get("scope3_cat15_gross_tco2e")
    weighted = gs.get("scope3_cat15_weighted_tco2e")
    if gross is not None and weighted is not None:
        if weighted > gross:
            errors.append({
                "rule": "VAL-NUM-06",
                "detail": f"weighted ({weighted}) > gross ({gross})",
                "no_retry": True,  # Signal: HALT → HumanReviewState, no retry
            })

    # VAL-NUM-08: a figure called the total of all scopes must be the pre-computed total
    errors.extend(_check_totals(section_content, factual_text, source_metrics))

    # VAL-NUM-10: direction of a year-over-year change ("rose 11.37%" when the pre-computed change is -11.37)
    errors.extend(_check_direction(factual_text, source_metrics))

    # VAL-NUM-09: PCAF score scale
    scale_hits = PCAF_WRONG_SCALE.findall(factual_text + " " + advisory_text)
    if scale_hits:
        errors.append({"rule": "VAL-NUM-09", "detail": "PCAF data quality is on a 1-5 scale; the text uses a 1-4 scale"})

    # VAL-TIM-01: an action timeline that has already passed ("Q1 2025" in a report generated in 2026). Note, not a failure.
    past = _past_quarters(advisory_text + " " + " ".join(
        str(x.get("timeline", "")) for k in ("priority_actions", "top_recommendations", "advisory_recommendations")
        for x in (section_content.get(k) or []) if isinstance(x, dict)))
    if past:
        warnings.append({"rule": "VAL-TIM-01", "detail": "Past timeline: " + ", ".join(f"Q{q} {y}" for q, y in past[:4])})

    # VAL-NUM-07 (table figure not repeated in the text) was removed: tables present detail that the text need not repeat,
    # so the note flagged correct sections. Figures with a unit (in text, tables, KPI cards) are still checked by VAL-NUM-01.

    # =========================================================================
    # PHASE 3: PROHIBITED CONTENT (§7.3)
    # =========================================================================

    # VAL-PRH-02: Calculation phrases (anywhere: "approximately IDR 240,000" in an action is still an estimate)
    calc_matches = CALCULATION_PHRASES.findall(" ".join((all_text, factual_text, advisory_text)))
    if calc_matches:
        prohibited_results["calculation_phrases"] = calc_matches[:5]
        errors.append({"rule": "VAL-PRH-02", "detail": f"Calc language: {calc_matches[:3]}"})

    # VAL-PRH-03: External sources + URLs
    url_matches = URL_PATTERN.findall(all_text)
    if url_matches:
        prohibited_results["urls"] = url_matches[:3]
        errors.append({"rule": "VAL-PRH-03", "detail": f"External URLs: {url_matches[:3]}"})

    acc_matches = ACCORDING_TO_PATTERN.findall(all_text)
    if acc_matches:
        # Check if cited source is in RAG context (simplified: just flag)
        prohibited_results["unverified_citations"] = acc_matches[:3]
        warnings.append({"rule": "VAL-PRH-03", "detail": f"'According to' citations: {acc_matches[:3]}"})

    # VAL-PRH-04: First person (includes standalone "I")
    fp_matches = FIRST_PERSON.findall(all_text)
    fp_i_matches = FIRST_PERSON_I.findall(all_text)
    all_fp = fp_matches + fp_i_matches
    if all_fp:
        prohibited_results["first_person"] = all_fp[:5]
        errors.append({"rule": "VAL-PRH-04", "detail": f"First person: {all_fp[:5]}"})

    # VAL-PRH-05: Marketing language
    mkt_matches = MARKETING_LANGUAGE.findall(all_text)
    if mkt_matches:
        prohibited_results["marketing"] = mkt_matches[:3]
        errors.append({"rule": "VAL-PRH-05", "detail": f"Marketing: {mkt_matches[:3]}"})

    # =========================================================================
    # BUILD RESPONSE (REQ-VAL-07 contract)
    # =========================================================================
    outcome = _determine_outcome(errors, warnings)
    return _build_response(section_id, outcome, structural_results, numeric_results, prohibited_results, warnings, errors, retry_count, execution_id)


# =============================================================================
# RESPONSE BUILDER (REQ-VAL-07)
# =============================================================================

def _build_response(
    section_id: str,
    outcome: str,
    structural: dict,
    numeric: dict,
    prohibited: dict,
    warnings: list,
    errors: list,
    retry_count: int,
    execution_id: str,
) -> dict[str, Any]:
    """Build REQ-VAL-07 compliant response.

    Args:
        section_id: Section being validated.
        outcome: PASS, WARN, RETRY, or FAIL.
        structural: Structural validation results.
        numeric: Numeric validation results.
        prohibited: Prohibited content results.
        warnings: Warning list.
        errors: Error list.
        retry_count: Current retry count.
        execution_id: Step Functions execution ARN.

    Returns:
        Spec-compliant validation response dict.
    """
    return {
        "section_id": section_id,
        "validation_outcome": outcome,
        "structural_results": structural,
        "numeric_results": numeric,
        "prohibited_content_results": prohibited,
        "warnings": warnings,
        "errors": errors,
        "retry_count": retry_count,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "execution_id": execution_id,
    }


def _determine_outcome(errors: list, warnings: list) -> str:
    """Determine validation outcome.

    Args:
        errors: List of error dicts.
        warnings: List of warning dicts.

    Returns:
        One of PASS, WARN, FAIL, FAIL_NO_RETRY.
    """
    # Check for no-retry errors first (e.g., VAL-NUM-06 weighted > gross)
    if any(e.get("no_retry") for e in errors):
        return "FAIL_NO_RETRY"  # Step Functions → HumanReviewState immediately
    if errors:
        return "FAIL"
    if warnings:
        return "WARN"
    return "PASS"


# =============================================================================
# HELPERS
# =============================================================================

def _extract_all_text(section: dict) -> str:
    """Extract all text from section paragraphs and tables.

    Args:
        section: Section JSON dict.

    Returns:
        Concatenated text string.
    """
    parts = []
    for p in section.get("paragraphs", []):
        parts.append(p.get("text", ""))
    for table in section.get("tables", []):
        for row in table.get("rows", []):
            parts.extend(str(cell) for cell in row)
    return " ".join(parts)


_SKIP_KEYS = {"metadata", "data_sources_used", "framework_references", "section_id", "chart_id", "chart_type", "color", "colors",
              "severity", "priority", "trend", "paragraph_type", "source_column", "tier"}
_ADVISORY_KEYS = {"advisory_recommendations", "priority_actions", "top_recommendations"}


def _strings(obj: Any, out: list[str]) -> None:
    """Every text value (any depth). A {value, unit} pair is joined so "85.93" + "% of ..." reads as 85.93 %."""
    if isinstance(obj, dict):
        if "value" in obj and "unit" in obj and not isinstance(obj.get("value"), (dict, list)):
            out.append(f"{obj.get('value')} {obj.get('unit') or ''}")
        for k, v in obj.items():
            if k in _SKIP_KEYS or (k in ("value", "unit") and "unit" in obj and "value" in obj):
                continue
            if k == "data":  # chart data: series values are counts and shares of the chart, the captions are text
                continue
            _strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _strings(v, out)
    elif isinstance(obj, str):
        out.append(obj)


def _extract_factual_text(section: dict) -> str:
    """All reported figures: narrative, tables, key_metrics, kpi_highlights, insight and diagnostic boxes, charts, footnotes."""
    parts: list[str] = []
    for k, v in section.items():
        if k in _ADVISORY_KEYS or k in _SKIP_KEYS:
            continue
        if k == "paragraphs":
            _strings([p for p in v if isinstance(p, dict) and p.get("paragraph_type") != "forward_looking"] if isinstance(v, list) else v, parts)
            continue
        _strings(v, parts)
    return " ".join(parts)


def _extract_advisory_text(section: dict) -> str:
    """Recommendations, actions and forward-looking paragraphs: proposals may contain new targets, not new facts."""
    parts: list[str] = []
    for k in _ADVISORY_KEYS:
        _strings(section.get(k), parts)
    paras = section.get("paragraphs")
    if isinstance(paras, list):
        _strings([p for p in paras if isinstance(p, dict) and p.get("paragraph_type") == "forward_looking"], parts)
    return " ".join(parts)


def _summary_of(source_metrics: dict) -> dict:
    """ghg_summary when source_metrics is the whole DATA INPUT; the dict itself for flat (legacy) input."""
    gs = source_metrics.get("ghg_summary") if isinstance(source_metrics, dict) else None
    return gs if isinstance(gs, dict) and gs else (source_metrics if isinstance(source_metrics, dict) else {})


def _yoy_values(source_metrics: dict) -> list[float]:
    vals: list[float] = []
    gs = _summary_of(source_metrics)
    for k in ("yoy_change_pct", "vs_base_year_change_pct"):
        if isinstance(gs.get(k), (int, float)):
            vals.append(float(gs[k]))
    derived = source_metrics.get("derived_metrics") if isinstance(source_metrics, dict) else None
    for v in ((derived or {}).get("yoy_pct") or {}).values():
        if isinstance(v, (int, float)):
            vals.append(float(v))
    hr = source_metrics.get("hr_metrics") if isinstance(source_metrics, dict) else None
    for v in ((hr or {}).get("yoy_changes") or {}).values():
        if isinstance(v, (int, float)):
            vals.append(float(v))
    for r in (source_metrics.get("pcaf_sectors") or []) if isinstance(source_metrics, dict) else []:
        if isinstance(r, dict) and isinstance(r.get("yoy_change_emissions_pct"), (int, float)):
            vals.append(float(r["yoy_change_emissions_pct"]))
    return vals


UP_WORDS = r"increase[ds]?|increasing|rose|rising|grew|growing|higher|growth|up|naik|meningkat|kenaikan|peningkatan|bertambah|tumbuh|pertumbuhan"
DOWN_WORDS = (r"decrease[ds]?|decreasing|fell|falling|declined?|declining|lower|reduction|reduced|drop(?:ped)?|down|turun|menurun|"
              r"penurunan|berkurang|pengurangan")
DIRECTION_WORD = re.compile(rf"\b(?:(?P<up>{UP_WORDS})|(?P<down>{DOWN_WORDS}))\b", re.IGNORECASE)
SIGNED_PCT = re.compile(r"(?<![\w.,])(?P<sign>[+\-−]?)(?P<num>\d+(?:[.,]\d+)?)\s*%")


def _check_direction(text: str, source_metrics: dict) -> list[dict]:
    """VAL-NUM-10: a percentage that equals a pre-computed YoY value must carry the same direction. Checks an explicit sign
    (+4.07%) or, without a sign, the nearest direction word in the same clause (naik / turun, increase / decrease)."""
    known = _yoy_values(source_metrics)
    if not known:
        return []
    out: list[dict] = []
    for clause in re.split(r"(?<=[.;!?])\s+|\n|\s[—–]\s|,\s(?=(?:while|whereas|but|namun|sedangkan|sementara)\b)", text):
        words = [(m.start(), "up" if m.group("up") else "down") for m in DIRECTION_WORD.finditer(clause)]
        for m in SIGNED_PCT.finditer(clause):
            try:
                v = float(m.group("num").replace(",", "."))
            except ValueError:
                continue
            signs = {(y > 0) - (y < 0) for y in known if abs(abs(y) - v) <= TOLERANCE_YOY and y != 0}
            if len(signs) != 1:
                continue  # not a YoY figure, or ambiguous
            truth = signs.pop()
            if m.group("sign"):
                said = -1 if m.group("sign") in "-−" else 1
            else:
                near = [(abs(pos - m.start()), d) for pos, d in words if abs(pos - m.start()) <= 60]
                if not near:
                    continue
                said = 1 if min(near)[1] == "up" else -1
            if said != truth:
                out.append({"rule": "VAL-NUM-10", "match": m.group(0).strip(), "detail": f"{m.group(0).strip()} is described as {'an increase' if said > 0 else 'a decrease'}, "
                                                            f"but the pre-computed change is {'an increase' if truth > 0 else 'a decrease'}"})
                if len(out) >= 6:
                    return out
    return out


# A total claim only counts when it is about the CURRENT year's total of all scopes. These clauses are about something else.
_NOT_ALL_SCOPES = re.compile(
    r"operational|operasional|scope\s*1\s*(?:\+|and|dan|&)\s*(?:scope\s*)?2(?!\s*(?:\+|,|and|dan|&)\s*(?:scope\s*)?3)"
    r"|scope\s*1\s*(?:\+|and|dan|&)\s*(?:scope\s*)?2\s*only|tanpa scope\s*3|excluding scope\s*3",
    re.IGNORECASE)
_TARGET_OR_PROJECTION = re.compile(
    r"\btarget|\bgoal|\baim\b|ambition|would|\bwill\b|could|projected|projection|forecast|scenario|pathway|trajectory|"
    r"\bby 20[3-9]\d|\bin 20[3-9]\d|net.zero|\bakan\b|proyeksi|sasaran|skenario|lintasan|menjadi\s+\d",
    re.IGNORECASE)
_PRIOR_YEAR = re.compile(r"prior|previous|last year|preceding|baseline|base year|tahun (?:lalu|sebelumnya|dasar)|sebelumnya", re.IGNORECASE)
# Clause boundaries inside a sentence: the figure must belong to the clause that names the total
_CLAUSE_SPLIT = re.compile(r";|,\s*(?=(?:while|whereas|but|and|sementara|sedangkan|namun|dan)\b)|\b(?:while|whereas|sementara|sedangkan)\b",
                           re.IGNORECASE)


_QUARTER = re.compile(r"\b(?:Q|Kuartal\s*|Triwulan\s*)([1-4])\s*(20\d\d)\b", re.IGNORECASE)


def _past_quarters(text: str, today: Any = None) -> list[tuple[int, int]]:
    """Quarters in the text that ended before the current quarter."""
    from datetime import datetime as _dt, timezone as _tz
    now = today or _dt.now(_tz.utc).date()
    cur = (now.year, (now.month - 1) // 3 + 1)
    return list(dict.fromkeys((int(q), int(y)) for q, y in _QUARTER.findall(text or "") if (int(y), int(q)) < cur))


def _check_totals(section: dict, factual_text: str, source_metrics: dict) -> list[dict]:
    """VAL-NUM-08: a figure presented as the CURRENT year's total of all scopes must be total_tco2e
    (or total_location_based_tco2e when the clause says location-based).

    Not checked (they are not that claim): operational totals (Scope 1+2), targets and projections. A clause that names the
    prior year may also show the prior-year total. Only the first emission figure of the same clause is compared, so
    "total emissions fell 4.07%, while Scope 1 was 3,403 tCO2e" does not compare 3,403 with the total."""
    derived = (source_metrics.get("derived_metrics") or {}) if isinstance(source_metrics, dict) else {}
    tot, tot_loc = derived.get("total_tco2e"), derived.get("total_location_based_tco2e")
    if not isinstance(tot, (int, float)):
        try:
            from report_metrics import total_location, total_market
            gs = _summary_of(source_metrics)
            tot, tot_loc = total_market(gs), total_location(gs)
        except Exception:  # noqa: BLE001
            return []
    if tot is None:
        return []
    prior = derived.get("prior_year") or {}
    p_tot, p_loc = prior.get("total_tco2e"), prior.get("total_location_based_tco2e")
    year = source_metrics.get("reporting_year") if isinstance(source_metrics, dict) else None
    prior_year_re = re.compile(rf"\b{int(year) - 1}\b") if isinstance(year, int) or str(year or "").isdigit() else None

    out: list[dict] = []
    candidates: list[tuple[str, str]] = []
    for k in list(section.get("kpi_highlights") or []) + list(section.get("key_metrics") or []):
        if isinstance(k, dict):
            label = str(k.get("label", ""))
            candidates.append((label, f"{k.get('value')} {k.get('unit') or ''}"))
    for sentence in re.split(r"(?<=[.;])\s+|\n", factual_text):
        for clause in _CLAUSE_SPLIT.split(sentence):
            m = TOTAL_PHRASE.search(clause or "")
            if m:
                candidates.append((clause, clause[m.start():]))
    for label, text in candidates:
        if not TOTAL_PHRASE.search(label) or _NOT_ALL_SCOPES.search(label) or _TARGET_OR_PROJECTION.search(label):
            continue
        hit = next((h for h in NUMERIC_PATTERN.findall(text) if h[2].lower().startswith("t")), None)
        if not hit:
            continue
        parsed = _parse_token(hit[0])
        if parsed is None:
            continue
        value, decimals = parsed
        mult = 1e6 if hit[1] else 1.0
        location = bool(re.search(r"location|lokasi", label, re.IGNORECASE))
        targets = [tot] + ([tot_loc] if tot_loc is not None and location else [])
        if _PRIOR_YEAR.search(label) or (prior_year_re and prior_year_re.search(label)):
            targets += [v for v in (p_tot, p_loc if location else None) if isinstance(v, (int, float))]
        if not _matches(value, decimals, mult, set(targets)):
            shown = value * mult
            out.append({"rule": "VAL-NUM-08", "match": hit[0], "value": shown, "expected": tot,
                        "detail": f"Total {shown} tCO2e differs from total_tco2e {tot}"})
            break
    return out


def _parse_token(token: str) -> tuple[float, int] | None:
    """Parse one number token. Returns (value, decimals shown). Handles 12480.5, 12,480.5, 12.480,5 and 4,07."""
    t = token.strip()
    try:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", t) and (t.count(".") >= 2 or "," in t):
            whole, _, dec = t.partition(",")          # Indonesian: 22.024.814,173
            return float(whole.replace(".", "") + ("." + dec if dec else "")), len(dec)
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", t):
            dec = t.partition(".")[2]                 # English thousands: 22,024,814.173
            return float(t.replace(",", "")), len(dec)
        if re.fullmatch(r"\d+,\d+", t):
            dec = t.partition(",")[2]                 # Indonesian decimal comma: 4,07
            return float(t.replace(",", ".")), len(dec)
        if re.fullmatch(r"\d+(?:\.\d+)?", t):
            return float(t), len(t.partition(".")[2])
    except ValueError:
        return None
    return None


def _matches(value: float, decimals: int, multiplier: float, allowed: set[float]) -> bool:
    """True if the shown value equals an allowed value, exactly (±tolerance) or as that value rounded for display."""
    for av in allowed:
        base = av / multiplier
        if abs(value - base) <= TOLERANCE_TCO2E or abs(value - abs(base)) <= TOLERANCE_TCO2E:
            return True
        if decimals <= 6 and (round(base, decimals) == value or round(abs(base), decimals) == value):
            return True
    return False


def _extract_table_values(section: dict) -> set[float]:
    """Extract all numeric values from tables.

    Args:
        section: Section JSON dict.

    Returns:
        Set of float values found in table cells.
    """
    values = set()
    for table in section.get("tables", []):
        for row in table.get("rows", []):
            for cell in row:
                v = _parse_numeric(str(cell).replace(",", ""))
                if v is not None:
                    values.add(v)
    return values


def _add_variants(allowed: set[float], val: float) -> None:
    """Add a number and the display variants the narrative may legitimately use."""
    allowed.add(float(val))
    allowed.add(abs(float(val)))
    allowed.add(val * 1000)
    allowed.add(val / 1000)
    allowed.add(val * 100)
    for nd in (1, 2, 3, 4, 6):
        allowed.add(round(val, nd))


def _walk_numbers(obj: Any, out: list[float], groups: list[list[float]]) -> None:
    """Collect every numeric leaf (any depth) and the sibling numbers of each dict."""
    if isinstance(obj, dict):
        siblings = [float(v) for v in obj.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if siblings:
            groups.append(siblings)
        for v in obj.values():
            _walk_numbers(v, out, groups)
    elif isinstance(obj, list):
        # Column totals, running (top-N) totals and row shares for lists of records (e.g. pcaf_sectors, scope1_facilities)
        if obj and all(isinstance(r, dict) for r in obj):
            keys = {k for r in obj for k, v in r.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
            for k in keys:
                col = [float(r[k]) for r in obj if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool)]
                total = sum(col)
                out.append(total)
                run = 0.0
                for v in col:
                    run += v
                    out.append(round(run, 6))
                if total:
                    out.extend(round(v / total * 100, nd) for v in col for nd in (1, 2))
        for v in obj:
            _walk_numbers(v, out, groups)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.append(float(obj))


def _build_allowed_values(source_metrics: dict) -> set[float]:
    """Build set of allowed numeric values from source metrics (REQ-VAL-04).

    Calibrated (docs/VALIDATION_FALSE_POSITIVES.md): walks nested structures, and also allows
    component/total percentages the model may derive from sibling values. Set VALIDATOR_CALIBRATION=off
    to restore the legacy top-level-only behaviour.
    """
    allowed: set[float] = set(WHITELISTED_VALUES)
    if os.environ.get("VALIDATOR_CALIBRATION", "on").lower() == "off":
        for key, val in source_metrics.items():
            if isinstance(val, (int, float)) and val is not None:
                _add_variants(allowed, val)
        return allowed

    leaves: list[float] = []
    groups: list[list[float]] = []
    _walk_numbers(source_metrics, leaves, groups)
    for v in leaves:
        _add_variants(allowed, v)
    for sib in groups:
        if len(sib) > 40:
            continue
        for a in sib:
            for b in sib:
                if b and a != b and 0 <= a / b <= 1.0001:
                    pct = a / b * 100
                    allowed.add(round(pct, 1))
                    allowed.add(round(pct, 2))
        if len(sib) <= 16:  # sums of 2 or 3 sibling figures (e.g. Scope 1 + Scope 2, three sector shares)
            n = len(sib)
            for i in range(n):
                for j in range(i + 1, n):
                    allowed.add(round(sib[i] + sib[j], 6))
                    for k in range(j + 1, n):
                        allowed.add(round(sib[i] + sib[j] + sib[k], 6))
    return allowed


def _value_in_allowed(value: float, allowed: set[float], tolerance: float) -> bool:
    """Check if value exists in allowed set within tolerance.

    Args:
        value: Value to check.
        allowed: Set of allowed values.
        tolerance: Acceptable difference.

    Returns:
        True if value matches any allowed value within tolerance.
    """
    for av in allowed:
        if abs(value - av) <= tolerance:
            return True
    return False


def _parse_numeric(value_str: str) -> float | None:
    """Parse numeric string to float.

    Args:
        value_str: String potentially containing a number.

    Returns:
        Float value or None if not parseable.
    """
    try:
        return float(value_str.replace(",", "").replace("%", ""))
    except (ValueError, TypeError, AttributeError):
        return None


def _extract_section_type(section_id: str) -> str:
    """Extract section type from section_id.

    Args:
        section_id: Full section ID string.

    Returns:
        Section type string (scope1, scope2, etc.).
    """
    sid = section_id.lower()
    if "scope1" in sid or "_s1_" in sid:
        return "scope1"
    if "scope2" in sid or "_s2_" in sid:
        return "scope2"
    if "pcaf" in sid or "scope3" in sid:
        return "scope3_pcaf"
    if "intensity" in sid:
        return "intensity"
    if "summary" in sid:
        return "summary"
    return "unknown"

"""Fail closed when a model payload is sourced from a non-aggregated data zone."""

from __future__ import annotations

import re
from typing import Any


AGGREGATED_DATABASE = "esg_aggregated"
_FORBIDDEN_S3 = re.compile(r"s3://esg-data-(?:raw|curated)-", re.IGNORECASE)
_FORBIDDEN_DATABASE = re.compile(r"\besg_(?:raw|curated)\.", re.IGNORECASE)
_ZONE_KEYS = {"source_zone", "data_zone", "zone"}
_FORBIDDEN_ZONES = {"raw", "curated"}


def _violations(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in _ZONE_KEYS and str(item).lower() in _FORBIDDEN_ZONES:
                found.add("source zone")
            _violations(item, found)
        return
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _violations(item, found)
        return
    if isinstance(value, str):
        if _FORBIDDEN_S3.search(value):
            found.add("S3 source")
        if _FORBIDDEN_DATABASE.search(value):
            found.add("database reference")


def assert_llm_data_boundary(source_database: str, payload: Any) -> None:
    """Reject raw or curated sources without including payload contents in the error."""
    found: set[str] = set()
    if source_database != AGGREGATED_DATABASE:
        found.add("database")
    _violations(payload, found)
    if found:
        kinds = ", ".join(sorted(found))
        raise ValueError(f"LLM data boundary rejected non-aggregated input ({kinds})")

"""esg-data-adjust: writes approved data corrections to esg.data_adjustment. Invoked only by the platform Lambda after
a maker-checker approval (lambda/platform_api/adjustments.py).

    {"action": "insert", "rows": [{...}]}                          insert approved corrections
    {"action": "revoke", "ids": [...], "by": "...", "at": "...", "year": 2024}   mark corrections as revoked

The database user (secret ADJUST_SECRET_ARN) may only SELECT, INSERT and UPDATE this one table; it cannot read or change
the source tables' data beyond what SELECT on this table allows, and nothing is ever deleted.
"""

from __future__ import annotations

import os
import re
from typing import Any

from _shared import rds_conn

SECRET = os.environ.get("ADJUST_SECRET_ARN", "")
KINDS = {"activity_replace", "activity_add", "metric_set"}
COLUMNS = ("adjustment_id", "request_id", "kind", "status", "alert_id", "entity_id", "facility_id", "activity_id", "activity_type", "unit",
           "reporting_month", "quantity", "original_quantity", "is_estimated", "pillar", "topic", "metric", "dimension", "value", "standard_ref",
           "reason", "evidence_ref", "requested_by", "requested_at", "approved_by", "approved_at", "reporting_year")
ADJ_ID = re.compile(r"^ADJ-[a-f0-9]{10}-\d{1,3}$")
MAX_ROWS = 60


def _check(row: dict[str, Any]) -> dict[str, Any]:
    if not ADJ_ID.match(str(row.get("adjustment_id", ""))):
        raise ValueError("invalid adjustment_id")
    if row.get("kind") not in KINDS or row.get("status") != "approved":
        raise ValueError("invalid kind or status")
    year = int(row["reporting_year"])
    if not 2000 <= year <= 2100:
        raise ValueError("invalid reporting_year")
    for k in ("entity_id", "reason", "requested_by", "requested_at", "approved_by", "approved_at"):
        if not row.get(k):
            raise ValueError(f"{k} is required")
    if row.get("requested_by") == row.get("approved_by"):
        raise ValueError("maker and checker must differ")
    out = {c: row.get(c) for c in COLUMNS}
    out["is_estimated"] = bool(row.get("is_estimated"))
    for c in ("reporting_month",):
        out[c] = None if out[c] is None else int(out[c])
    for c in ("quantity", "original_quantity", "value"):
        out[c] = None if out[c] is None else float(out[c])
    return out


def insert(rows: list[dict[str, Any]], connect=None) -> dict[str, Any]:
    if not rows or len(rows) > MAX_ROWS:
        raise ValueError(f"between 1 and {MAX_ROWS} rows")
    checked = [_check(r) for r in rows]
    conn = (connect or (lambda: rds_conn.connect(SECRET)))()
    try:
        conn.run("BEGIN")
        sql = f"INSERT INTO esg.data_adjustment ({', '.join(COLUMNS)}) VALUES ({', '.join(':' + c for c in COLUMNS)})"
        for r in checked:
            conn.run(sql, **r)
        conn.run("COMMIT")
    except Exception:
        conn.run("ROLLBACK")
        raise
    finally:
        conn.close()
    return {"ok": True, "inserted": len(checked)}


def revoke(ids: list[str], by: str, at: str, year: int, connect=None) -> dict[str, Any]:
    if not ids or len(ids) > MAX_ROWS or not all(ADJ_ID.match(str(i)) for i in ids):
        raise ValueError("invalid ids")
    if not by or not at:
        raise ValueError("by and at are required")
    conn = (connect or (lambda: rds_conn.connect(SECRET)))()
    try:
        n = 0
        for i in ids:
            conn.run("UPDATE esg.data_adjustment SET status = 'revoked', revoked_by = :by, revoked_at = :at "
                     "WHERE adjustment_id = :id AND reporting_year = :y AND status = 'approved'", by=by, at=at, id=i, y=int(year))
            n += conn.row_count or 0
    finally:
        conn.close()
    return {"ok": True, "revoked": n}


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    try:
        if event.get("action") == "insert":
            return insert(list(event.get("rows") or []))
        if event.get("action") == "revoke":
            return revoke(list(event.get("ids") or []), str(event.get("by") or ""), str(event.get("at") or ""), int(event.get("year") or 0))
        raise ValueError("action must be insert or revoke")
    except Exception as exc:  # noqa: BLE001 - the caller shows the message to the administrator
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}

"""Data corrections made in the app, with maker-checker approval.

Flow
    1. An administrator opens a correctable data alert and asks for a suggestion (``suggest``): estimated months for a
       gap, the facility's usual level for an outlier, an empty value for a metric that was not reported.
    2. They edit the values, give a reason and evidence and submit a request (``request``). Requests wait in
       s3://<output bucket>/data-adjustments/requests-<year>.json.
    3. Another administrator or a master approves it (``decide``; the maker can never approve their own request). The
       rows are written to the source database table esg.data_adjustment by the esg-data-adjust Lambda (it can only
       write that table) and a data sync of that table starts.
    4. After the sync the ledger views apply the rows (sql/ddl/06_group_data.sql). The source tables are never changed.
       A correction stops applying by itself when the source is fixed.
    Approved corrections can be revoked (``revoke``); that is also written to the database and synced.

The server rebuilds the rows from the alert and only takes the edited numbers from the client, so a request cannot
point at another facility or activity than the alert it fixes.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any, Callable

from . import agent_api, common, datahub

try:
    import esg_metric_catalog as cat
except ImportError:  # pragma: no cover
    from _shared import esg_metric_catalog as cat  # type: ignore

WRITER_FN = os.environ.get("DATA_ADJUST_FUNCTION", "esg-data-adjust")
REQ_ID = re.compile(r"^ADJ-[a-f0-9]{10}$")
MAX_ROWS = 60
Query = Callable[[str], list[dict[str, Any]]]
class WriteError(Exception):
    """The database write of an approved correction failed. Shown to the administrator; the request stays pending."""


now = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # noqa: E731


def _key(year: int) -> str:
    return f"data-adjustments/requests-{int(year)}.json"


def _load(year: int) -> dict[str, Any]:
    return common.s3_get(_key(year)) or {"requests": []}


def _save(year: int, d: dict[str, Any]) -> None:
    common.s3_put(_key(year), d)


def _writer(payload: dict[str, Any]) -> dict[str, Any]:
    """Invoke esg-data-adjust (in the VPC). Raises WriteError with its message on failure."""
    import json

    r = common.client("lambda").invoke(FunctionName=WRITER_FN, Payload=json.dumps(payload, default=str).encode())
    body = json.loads(r["Payload"].read() or b"{}")
    if r.get("FunctionError") or not body.get("ok"):
        raise WriteError(f"The database write failed: {str(body.get('error') or body.get('errorMessage') or body)[:300]}")
    return body


def _sync(year: int, user: str) -> str | None:
    """Start a sync of esg.data_adjustment through the AgentCore orchestrator (no downstream ETL needed: the ledger is a view)."""
    try:
        job = agent_api.start_runtime_job({"mode": "start", "pipeline": "data_sync", "reporting_year": int(year), "tables": ["data_adjustment"],
                                           "run_etl": False}, user)
        return job.get("job_id")
    except Exception:  # noqa: BLE001 - the correction is stored; the next sync applies it
        return None


# ── suggestions ───────────────────────────────────────────────────────────────────────────────────
def _alert(year: int, alert_id: str) -> dict[str, Any]:
    if not datahub.ALERT_ID.match(alert_id or ""):
        raise ValueError("invalid alert id")
    a = next((x for x in datahub.data_alerts(datahub.bundle(year))["alerts"] if x["id"] == alert_id), None)
    if not a:
        raise LookupError(f"alert {alert_id} is not raised for {year} any more")
    if not a.get("correctable"):
        raise ValueError("This alert cannot be corrected in the app (the data is not collected at all). Ask the data owner to deliver it, then sync.")
    return a


def _records(year: int, activity_type: str, facilities: list[str], q: Query) -> list[dict[str, Any]]:
    if activity_type not in cat.ACTIVITY_LABELS:
        raise ValueError("unknown activity type")
    fids = [f for f in facilities if datahub.FACILITY_ID.match(f)][:MAX_ROWS]
    if not fids:
        return []
    ids = ", ".join(f"'{f}'" for f in fids)  # validated ids only
    return q(f"""SELECT facility_id, entity_id, activity_id, reporting_month, quantity, unit, adjustment_id
                 FROM esg_curated.activity_effective
                 WHERE reporting_year = {int(year)} AND activity_type = '{activity_type}' AND facility_id IN ({ids})""")


def build_rows(year: int, a: dict[str, Any], q: Query) -> list[dict[str, Any]]:
    """Rows a correction of alert ``a`` would write, with suggested values. Keys identify each row."""
    if a["kind"] == "missing_metric":
        meta = cat.BY_ID[a["metric"]]
        return [{"key": "metric", "kind": "metric_set", "entity_id": a["entity_id"], "metric": a["metric"], "dimension": "total", "pillar": meta["pillar"],
                 "topic": meta["topic"], "standard_ref": meta["ref"], "unit": meta["unit"], "label": meta["label"], "value": None, "suggested": None,
                 "is_estimated": False, "note": "Enter the value delivered by the data owner."}]
    act = a["activity_type"]
    label = cat.ACTIVITY_LABELS.get(act, act)
    if a["kind"] == "outlier":
        recs = _records(year, act, [a["facility_id"]], q)
        other = [float(r["quantity"]) for r in recs if int(r["reporting_month"]) != a["month"]]
        cur = next((r for r in recs if int(r["reporting_month"]) == a["month"]), None)
        if not cur:
            raise LookupError("the record behind this alert no longer exists")
        avg = sum(other) / len(other) if other else None
        return [{"key": cur["activity_id"], "kind": "activity_replace", "entity_id": cur["entity_id"], "facility_id": cur["facility_id"], "activity_id": cur["activity_id"],
                 "activity_type": act, "label": label, "unit": cur["unit"], "reporting_month": a["month"], "original_quantity": float(cur["quantity"]),
                 "quantity": round(avg, 3) if avg else None, "suggested": round(avg, 3) if avg else None, "is_estimated": True,
                 "note": f"Recorded {float(cur['quantity']):,.1f} {cur['unit']}; average of the other months {avg or 0:,.1f}. Replace with the correct value from the source document, or keep the estimate."}]
    if a["kind"] == "missing_months":
        facilities = [a["facility_id"]] if a.get("facility_id") else list(a.get("facilities") or [])
        recs = _records(year, act, facilities, q)
        rows = []
        for fid in facilities:
            mine = [r for r in recs if r["facility_id"] == fid]
            if not mine:
                continue
            have = {int(r["reporting_month"]) for r in mine}
            avg = sum(float(r["quantity"]) for r in mine) / len(mine)
            for m in sorted(set(range(1, 13)) - have):
                rows.append({"key": f"{fid}-{m}", "kind": "activity_add", "entity_id": mine[0]["entity_id"], "facility_id": fid, "activity_type": act, "label": label,
                             "unit": mine[0]["unit"], "reporting_month": m, "quantity": round(avg, 3), "suggested": round(avg, 3), "is_estimated": True,
                             "note": f"Average of the {len(mine)} reported months."})
        return rows[:MAX_ROWS]
    raise ValueError("This alert cannot be corrected in the app.")


def suggest(p: dict[str, Any], q: Query | None = None) -> dict[str, Any]:
    year = common.year_param(p)
    a = _alert(year, str(p.get("alert_id") or ""))
    rows = build_rows(year, a, q or datahub._athena)
    pending = [r for r in _load(year)["requests"] if r["alert_id"] == a["id"] and r["status"] == "pending"]
    return {"year": year, "alert": {k: a.get(k) for k in ("id", "kind", "title", "detail", "severity")}, "rows": rows,
            "pending": [r["id"] for r in pending], "note": "Values are suggestions. Corrections are applied after another administrator approves them."}


# ── requests ──────────────────────────────────────────────────────────────────────────────────────
def _num(v: Any, what: str) -> float:
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what}: enter a number") from None
    if n != n or n < 0 or n > 1e15:
        raise ValueError(f"{what}: the value must be zero or positive")
    return n


def request(p: dict[str, Any], q: Query | None = None) -> dict[str, Any]:
    year = common.year_param(p)
    actor, actor_id = str(p.get("_actor") or ""), str(p.get("_actor_id") or "")
    a = _alert(year, str(p.get("alert_id") or ""))
    reason = str(p.get("reason") or "").strip()
    if len(reason) < 5:
        raise ValueError("Give a reason (at least 5 characters).")
    edits = p.get("rows") or {}
    if not isinstance(edits, dict):
        raise ValueError("rows must map row keys to values")
    d = _load(year)
    if any(r["alert_id"] == a["id"] and r["status"] == "pending" for r in d["requests"]):
        raise ValueError("A correction for this alert is already waiting for approval.")
    rows = []
    for r in build_rows(year, a, q or datahub._athena):
        e = edits.get(r["key"])
        if e is None or (isinstance(e, dict) and e.get("skip")):
            continue
        e = e if isinstance(e, dict) else {"value": e}
        field = "value" if r["kind"] == "metric_set" else "quantity"
        r[field] = _num(e.get(field, e.get("value")), f"{r['label']} {('month ' + str(r['reporting_month'])) if r.get('reporting_month') else ''}".strip())
        r["is_estimated"] = bool(e.get("is_estimated", r["is_estimated"]))
        rows.append({k: v for k, v in r.items() if k not in ("label", "suggested", "note", "key")})
    if not rows:
        raise ValueError("Choose at least one row to correct.")
    rid = f"ADJ-{uuid.uuid4().hex[:10]}"
    req = {"id": rid, "year": year, "alert_id": a["id"], "alert_title": a["title"], "kind": a["kind"], "status": "pending", "rows": rows,
           "reason": reason[:500], "evidence_ref": str(p.get("evidence_ref") or "")[:200], "requested_by": actor, "requested_by_id": actor_id,
           "requested_at": now(), "history": [{"at": now(), "by": actor, "action": "requested"}]}
    d["requests"] = [req] + d["requests"][:499]
    _save(year, d)
    return {"ok": True, "request_id": rid, "message": f"Correction {rid} submitted ({len(rows)} row(s)). Another administrator must approve it."}


def _find(d: dict[str, Any], rid: str) -> dict[str, Any]:
    if not REQ_ID.match(rid or ""):
        raise ValueError("invalid request id")
    r = next((x for x in d["requests"] if x["id"] == rid), None)
    if not r:
        raise LookupError("request not found")
    return r


def decide(p: dict[str, Any], writer: Callable[[dict[str, Any]], dict[str, Any]] | None = None, sync: Callable[[int, str], Any] | None = None) -> dict[str, Any]:
    """Approve, reject (another administrator) or withdraw (the maker) a pending request."""
    from .users import Forbidden

    year = common.year_param(p)
    actor, actor_id = str(p.get("_actor") or ""), str(p.get("_actor_id") or "")
    decision = str(p.get("decision") or "")
    if decision not in ("approve", "reject", "withdraw"):
        raise ValueError("decision must be approve, reject or withdraw")
    d = _load(year)
    r = _find(d, str(p.get("request_id") or ""))
    if r["status"] != "pending":
        raise ValueError(f"This request is already {r['status']}.")
    mine = r["requested_by_id"] == actor_id
    if decision == "withdraw" and not mine:
        raise Forbidden("Only the person who submitted the correction can withdraw it.")
    if decision in ("approve", "reject") and mine:
        raise Forbidden("You cannot approve or reject your own correction (maker-checker). Ask another administrator.")
    note = str(p.get("note") or "")[:300]
    if decision == "approve":
        at = now()
        rows = [{**row, "adjustment_id": f"{r['id']}-{i + 1}", "request_id": r["id"], "status": "approved", "alert_id": r["alert_id"], "reason": r["reason"],
                 "evidence_ref": r["evidence_ref"] or None, "requested_by": r["requested_by"], "requested_at": r["requested_at"], "approved_by": actor,
                 "approved_at": at, "reporting_year": year} for i, row in enumerate(r["rows"])]
        (writer or _writer)({"action": "insert", "rows": rows})
        r["sync_job"] = (sync or _sync)(year, actor_id)
        r.update({"status": "approved", "decided_by": actor, "decided_at": at, "decision_note": note})
    else:
        r.update({"status": "rejected" if decision == "reject" else "withdrawn", "decided_by": actor, "decided_at": now(), "decision_note": note})
    r["history"].append({"at": now(), "by": actor, "action": r["status"], "note": note})
    _save(year, d)
    msg = {"approve": "Approved and written to the database. A sync of the corrections table is running; press Refresh in a few minutes.",
           "reject": "Rejected.", "withdraw": "Withdrawn."}[decision]
    return {"ok": True, "status": r["status"], "message": msg}


def revoke(p: dict[str, Any], writer: Callable[[dict[str, Any]], dict[str, Any]] | None = None, sync: Callable[[int, str], Any] | None = None) -> dict[str, Any]:
    year = common.year_param(p)
    actor, actor_id = str(p.get("_actor") or ""), str(p.get("_actor_id") or "")
    d = _load(year)
    r = _find(d, str(p.get("request_id") or ""))
    if r["status"] != "approved":
        raise ValueError("Only approved corrections can be revoked.")
    reason = str(p.get("note") or "").strip()
    if len(reason) < 5:
        raise ValueError("Say why the correction is revoked (at least 5 characters).")
    (writer or _writer)({"action": "revoke", "ids": [f"{r['id']}-{i + 1}" for i in range(len(r["rows"]))], "by": actor, "at": now(), "year": year})
    r["sync_job"] = (sync or _sync)(year, actor_id)
    r.update({"status": "revoked", "revoked_by": actor, "revoked_at": now()})
    r["history"].append({"at": now(), "by": actor, "action": "revoked", "note": reason[:300]})
    _save(year, d)
    return {"ok": True, "status": "revoked", "message": "Revoked. The original data applies again after the sync."}


def list_requests(p: dict[str, Any], b: dict[str, Any] | None = None) -> dict[str, Any]:
    """Requests of the year, with the state of their rows in the data lake (applied, superseded by the source, revoked)."""
    year = common.year_param(p)
    actor_id = str(p.get("_actor_id") or "")
    try:
        b = b or datahub.bundle(year)
        lake = {r["adjustment_id"]: r["state"] for r in b.get("adjustments", [])}
    except Exception:  # noqa: BLE001 - the list must show even if the lake cannot be read
        lake = {}
    out = []
    for r in _load(year)["requests"]:
        ids = [f"{r['id']}-{i + 1}" for i in range(len(r["rows"]))]
        states = [lake.get(i) for i in ids]
        lake_state = None
        if r["status"] in ("approved", "revoked"):
            lake_state = ("waiting_for_sync" if not any(states) else "applied" if "applied" in states
                          else "superseded" if "superseded" in states else "revoked")
        out.append({**{k: v for k, v in r.items() if k != "requested_by_id"}, "mine": r["requested_by_id"] == actor_id, "lake_state": lake_state,
                    "can_decide": r["status"] == "pending" and r["requested_by_id"] != actor_id})
    counts = {s: sum(1 for r in out if r["status"] == s) for s in ("pending", "approved", "rejected", "withdrawn", "revoked")}
    return {"year": year, "requests": out, "counts": counts}

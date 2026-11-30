"""Data alert follow-up and maker-checker corrections, end to end on DuckDB: the same view SQL as Athena decides
whether a correction applies, and the alerts are recomputed from the effective data."""
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "lambda"), str(ROOT / "lambda" / "_shared"), str(ROOT / "scripts"), str(Path(__file__).resolve().parent)]
import datahub_local as L  # noqa: E402
from data_adjust import handler as W  # noqa: E402
from platform_api import adjustments as A, common, datahub, users  # noqa: E402
from test_platform_api import FakeS3  # noqa: E402

MAKER = {"_actor": "andhika@x.co", "_actor_id": "sub-maker"}
CHECKER = {"_actor": "support@x.co", "_actor_id": "sub-checker"}
COLS = [c for c in W.COLUMNS]


@pytest.fixture()
def env(monkeypatch):
    con = L.connect()
    q = L.query_fn(con)
    s3 = FakeS3()
    monkeypatch.setattr(common, "s3_get", s3.get)
    monkeypatch.setattr(common, "s3_put", s3.put)
    monkeypatch.setattr(datahub, "_athena", q)
    monkeypatch.setattr(datahub, "bundle", lambda year, refresh=False: datahub.load_bundle(year, q))
    synced = []

    def writer(payload):  # stands in for esg-data-adjust + the sync of the table into the lake
        if payload["action"] == "insert":
            for r in payload["rows"]:
                row = W._check(r)
                con.execute(f"INSERT INTO esg_raw.data_adjustment ({', '.join(COLS)}) VALUES ({', '.join('?' for _ in COLS)})", [row[c] for c in COLS])
        else:
            for i in payload["ids"]:
                con.execute("UPDATE esg_raw.data_adjustment SET status = 'revoked', revoked_by = ?, revoked_at = ? WHERE adjustment_id = ?", [payload["by"], payload["at"], i])
        return {"ok": True}

    monkeypatch.setattr(A, "_writer", writer)
    monkeypatch.setattr(A, "_sync", lambda year, user: synced.append(year) or "job-1")
    return {"con": con, "q": q, "synced": synced}


def ids(year=2024):
    return {a["id"]: a for a in datahub.alerts({"year": year})["alerts"]}


def test_alert_status_counts_and_reopens_when_the_numbers_change(env):
    al = ids()
    out = next(i for i in al if i.startswith("OUT-MFN-F011"))
    high_before = datahub.alerts({"year": 2024})["counts"]["medium"]
    datahub.set_alert_status({"year": 2024, "alert_id": out, "status": "acknowledged", "note": "asked the branch", "owner": "Fleet team", "due": "2025-01-31", **MAKER})
    a = ids()[out]
    assert a["status"] == "acknowledged" and a["owner"] == "Fleet team" and a["by"] == "andhika@x.co"
    datahub.set_alert_status({"year": 2024, "alert_id": out, "status": "accepted", **MAKER})
    assert datahub.alerts({"year": 2024})["counts"]["medium"] == high_before - 1  # accepted alerts are not open
    store = common.s3_get(datahub._status_key(2024))
    store[out]["fingerprint"] = "changed"
    common.s3_put(datahub._status_key(2024), store)
    assert ids()[out]["status"] == "open" and ids()[out]["reopened"] is True
    with pytest.raises(ValueError):
        datahub.set_alert_status({"year": 2024, "alert_id": out, "status": "done"})
    with pytest.raises(LookupError):
        datahub.set_alert_status({"year": 2024, "alert_id": "GAP-XXX-F999-paper_a4", "status": "resolved"})


def test_suggestions_per_alert_kind(env):
    al = ids()
    gap = next(a for a in al.values() if a["id"].startswith("GAP-SYR-") and a["activity_type"] == "electricity_grid")
    s = A.suggest({"year": 2024, "alert_id": gap["id"]}, env["q"])
    assert [r["reporting_month"] for r in s["rows"]] == [10, 11, 12] and all(r["kind"] == "activity_add" and r["quantity"] > 0 for r in s["rows"])
    out = next(a for a in al.values() if a["id"].startswith("OUT-MFN-F011"))
    r = A.suggest({"year": 2024, "alert_id": out["id"]}, env["q"])["rows"][0]
    assert r["kind"] == "activity_replace" and r["original_quantity"] > 5 * r["quantity"]
    m = A.suggest({"year": 2024, "alert_id": "MET-ENT-MFN-employees_with_disability"}, env["q"])["rows"][0]
    assert m["kind"] == "metric_set" and m["value"] is None and m["unit"] == "people"
    with pytest.raises(ValueError):
        A.suggest({"year": 2024, "alert_id": "NC-ENT-SEK-refrigerant_r410a"}, env["q"])  # not collected at all: fix at the source


def test_maker_checker_applies_corrections_and_alerts_clear(env):
    al = ids()
    gap = next(a for a in al.values() if a["id"].startswith("GAP-SYR-") and a["activity_type"] == "electricity_grid")
    out = next(a for a in al.values() if a["id"].startswith("OUT-MFN-F011"))
    met = "MET-ENT-MFN-employees_with_disability"
    before = datahub.ledger({"year": 2024}, datahub.bundle(2024))["totals"]

    sg = A.suggest({"year": 2024, "alert_id": gap["id"]}, env["q"])["rows"]
    A.request({"year": 2024, "alert_id": gap["id"], "reason": "Meter migration, estimated from Jan-Sep", "rows": {r["key"]: {"quantity": r["quantity"]} for r in sg}, **MAKER}, env["q"])
    ro = A.suggest({"year": 2024, "alert_id": out["id"]}, env["q"])["rows"][0]
    A.request({"year": 2024, "alert_id": out["id"], "reason": "Fuel card statement shows a typo", "rows": {ro["key"]: {"quantity": 1100, "is_estimated": False}}, **MAKER}, env["q"])
    A.request({"year": 2024, "alert_id": met, "reason": "Delivered by HR by email", "rows": {"metric": {"value": 14}}, "evidence_ref": "HR-2024-17", **MAKER}, env["q"])
    with pytest.raises(ValueError, match="already waiting"):
        A.request({"year": 2024, "alert_id": met, "reason": "again please", "rows": {"metric": {"value": 1}}, **MAKER}, env["q"])

    reqs = A.list_requests({"year": 2024, **MAKER})["requests"]
    assert len(reqs) == 3 and all(r["status"] == "pending" and r["mine"] and not r["can_decide"] for r in reqs)
    with pytest.raises(users.Forbidden):
        A.decide({"year": 2024, "request_id": reqs[0]["id"], "decision": "approve", **MAKER})  # never your own
    for r in reqs:
        A.decide({"year": 2024, "request_id": r["id"], "decision": "approve", **CHECKER})
    assert env["synced"] == [2024, 2024, 2024]

    now_ids = ids()
    assert gap["id"] not in now_ids and out["id"] not in now_ids and met not in now_ids
    after = datahub.ledger({"year": 2024}, datahub.bundle(2024))["totals"]
    assert after["s2_location"] > before["s2_location"]  # three estimated months added
    assert after["s1"] < before["s1"]  # the 10x fuel entry replaced by the real value
    m = {r["id"]: r for r in datahub.metrics({"year": 2024})["metrics"]}["employees_with_disability"]
    assert {x["entity_id"]: x for x in m["entities"]}["ENT-MFN"]["value"] == 14
    d = datahub.facility_detail({"year": 2024, "facility_id": "MFN-F011"}, env["q"])
    fixed = [x for x in d["records"] if x["adjustment_id"]]
    assert len(fixed) == 1 and fixed[0]["quantity"] == 1100 and fixed[0]["source_quantity"] == ro["original_quantity"]
    states = {r["alert_id"]: r["lake_state"] for r in A.list_requests({"year": 2024})["requests"]}
    assert set(states.values()) == {"applied"}

    # the source is corrected later: the replacement stops applying by itself
    env["con"].execute("UPDATE esg_raw.activity_data SET quantity = 1050 WHERE activity_id = ?", [ro["activity_id"]])
    states = {r["alert_id"]: r["lake_state"] for r in A.list_requests({"year": 2024})["requests"]}
    assert states[out["id"]] == "superseded"

    # revoking the gap estimate brings the alert back
    gap_req = next(r for r in A.list_requests({"year": 2024})["requests"] if r["alert_id"] == gap["id"])
    with pytest.raises(ValueError):
        A.revoke({"year": 2024, "request_id": gap_req["id"], "note": "", **CHECKER})
    A.revoke({"year": 2024, "request_id": gap_req["id"], "note": "Invoices arrived, waiting for the source load", **CHECKER})
    assert gap["id"] in ids()


def test_reject_and_withdraw(env):
    met = "MET-ENT-MFN-employees_with_disability"
    A.request({"year": 2024, "alert_id": met, "reason": "From HR", "rows": {"metric": {"value": 9}}, **MAKER}, env["q"])
    rid = A.list_requests({"year": 2024})["requests"][0]["id"]
    with pytest.raises(users.Forbidden):
        A.decide({"year": 2024, "request_id": rid, "decision": "withdraw", **CHECKER})
    A.decide({"year": 2024, "request_id": rid, "decision": "reject", "note": "Source document missing", **CHECKER})
    assert A.list_requests({"year": 2024})["requests"][0]["status"] == "rejected" and met in ids()
    with pytest.raises(ValueError):
        A.request({"year": 2024, "alert_id": met, "reason": "x", "rows": {"metric": {"value": 9}}, **MAKER}, env["q"])  # reason too short
    with pytest.raises(ValueError):
        A.request({"year": 2024, "alert_id": met, "reason": "negative", "rows": {"metric": {"value": -3}}, **MAKER}, env["q"])


class FakeConn:
    def __init__(self):
        self.calls, self.row_count = [], 1

    def run(self, sql, **kw):
        self.calls.append((sql, kw))

    def close(self):
        pass


def test_writer_lambda_checks_rows_and_uses_a_transaction():
    row = {"adjustment_id": "ADJ-0123456789-1", "request_id": "ADJ-0123456789", "kind": "metric_set", "status": "approved", "entity_id": "ENT-MFN",
           "metric": "employees_with_disability", "dimension": "total", "value": 14, "reason": "HR", "requested_by": "a@x", "requested_at": "t",
           "approved_by": "b@x", "approved_at": "t", "reporting_year": 2024}
    c = FakeConn()
    assert W.insert([row], connect=lambda: c)["inserted"] == 1
    assert [s for s, _ in c.calls][0] == "BEGIN" and c.calls[-1][0] == "COMMIT" and ":adjustment_id" in c.calls[1][0]
    for bad in ({**row, "approved_by": "a@x"}, {**row, "adjustment_id": "x'; DROP"}, {**row, "kind": "delete"}):
        assert W.lambda_handler({"action": "insert", "rows": [bad]})["ok"] is False
    c2 = FakeConn()
    assert W.revoke(["ADJ-0123456789-1"], "b@x", "t", 2024, connect=lambda: c2)["revoked"] == 1
    assert "status = 'approved'" in c2.calls[0][0]

"""PII control evidence: synthetic run, history, PDF report, data boundary and HTTP roles."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

LAMBDA = Path(__file__).resolve().parents[2] / "lambda"
sys.path[:0] = [str(LAMBDA), str(LAMBDA / "_shared"), str(Path(__file__).parent)]

from platform_api import common, governance, pii_evidence  # noqa: E402
import data_boundary  # noqa: E402
import simple_pdf  # noqa: E402


class Store:
    def __init__(self):
        self.d = {}

    def get(self, key, bucket=None):
        return self.d.get(key)

    def put(self, key, body, bucket=None):
        import json
        self.d[key] = json.loads(json.dumps(body))


@pytest.fixture()
def store(monkeypatch):
    s = Store()
    monkeypatch.setattr(common, "s3_get", s.get)
    monkeypatch.setattr(common, "s3_put", s.put)
    monkeypatch.setattr(governance.pii_guard, "guardrail_check", lambda text, source="INPUT": {"enabled": True, "action": "GUARDRAIL_INTERVENED"})
    return s


def test_run_reports_what_the_default_policy_leaves_unmasked_and_keeps_no_raw_value(store):
    m = pii_evidence.run({"_actor": "admin@x.co"})
    # default policy: bank account and card detectors are optional (off); employee ids are not a sensitive key
    assert m["residual_types"] == ["BANK_ACCOUNT", "CARD", "EMPLOYEE_ID"] and m["application_masking"] == "partial"
    assert m["data_boundary"] == "passed" and m["evidence_storage"] == "passed" and m["status"] == "partial"
    blob = str(store.d)
    assert not any(v in blob for v in pii_evidence.SYNTHETIC_VALUES)  # only counts and hashes are stored
    assert store.d["governance/pii-evidence/latest.json"]["run_id"] == m["run_id"]


def test_everything_masked_and_guardrail_intervened_is_passed(store, monkeypatch):
    findings = governance.pii_guard.mask_payload(pii_evidence.SYNTHETIC_PAYLOAD, "tokenize")[1]
    monkeypatch.setattr(governance.pii_guard, "mask_payload", lambda p, mode: ({"all": "[REDACTED]"}, findings))
    assert pii_evidence.run({})["status"] == "passed"


def test_history_is_newest_first(store):
    a = pii_evidence.run({"_actor": "a"})
    b = pii_evidence.run({"_actor": "b"})
    h = pii_evidence.history({})
    assert [r["run_id"] for r in h["runs"]] == [b["run_id"], a["run_id"]] and h["runs"][0]["guardrail"] == "passed"


def test_guardrail_not_configured_is_partial(store, monkeypatch):
    monkeypatch.setattr(governance.pii_guard, "guardrail_check", lambda text, source="INPUT": {"enabled": False})
    assert pii_evidence.run({})["status"] == "partial"


def test_boundary_rejects_raw_and_curated():
    data_boundary.assert_llm_data_boundary("esg_aggregated", {"a": 1})
    for db, payload in (("esg_raw", {}), ("esg_aggregated", {"source_zone": "curated"}), ("esg_aggregated", {"q": "SELECT * FROM esg_raw.hr_metrics"})):
        with pytest.raises(ValueError):
            data_boundary.assert_llm_data_boundary(db, payload)


def test_pdf_is_valid_and_lists_controls(store):
    m = pii_evidence.run({"_actor": "admin@x.co"})
    pdf = pii_evidence.render_pdf(m)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF") and b"Application masking" in pdf and b"PASSED" in pdf


def test_report_rejects_bad_run_id(store):
    with pytest.raises(ValueError):
        pii_evidence.report({"run_id": "../../etc"})


def test_simple_pdf_wraps_long_text_onto_more_pages():
    pdf = simple_pdf.build([("para", "word " * 3000)])
    assert pdf.count(b"/Type /Page ") >= 2

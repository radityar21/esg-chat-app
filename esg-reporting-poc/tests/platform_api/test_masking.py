"""Masking policy: the floor cannot be removed, optional and own detectors, validation, loosening needs confirmation,
publish is master-only."""
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "lambda"), str(Path(__file__).resolve().parents[2] / "lambda" / "_shared"), str(Path(__file__).resolve().parent)]
from platform_api import common, handler, masking as M  # noqa: E402
from test_platform_api import FakeS3, _http  # noqa: E402

P = M.pii_guard
TEXT = "Bapak Budi Santoso, NIK 3201012345670001, rekening 1234 5678 90, kartu 4111 1111 1111 1111, tinggal di Jl. Melati Indah No. 5, ID pegawai EMP-004211."


@pytest.fixture(autouse=True)
def s3(monkeypatch):
    f = FakeS3()
    monkeypatch.setattr(common, "s3_get", f.get)
    monkeypatch.setattr(common, "s3_put", f.put)
    return f


def test_default_policy_is_the_floor():
    out, found = P.mask_text(TEXT, policy=P.DEFAULT_POLICY)
    assert "3201012345670001" not in out and "Budi" not in out
    assert "1234 5678 90" in out and "Melati" in out and "EMP-004211" in out  # optional and own detectors are off by default
    assert {f["type"] for f in found} == {"NIK", "PERSON"}


def test_floor_cannot_be_switched_off():
    pol = P.normalize_policy({"modes": {"NIK": "off", "PERSON": "redact"}})
    assert pol["modes"]["NIK"] == "token" and pol["modes"]["PERSON"] == "redact"
    out, _ = P.mask_text(TEXT, policy=pol)
    assert "3201012345670001" not in out and "Bapak [REDACTED]" in out


def test_optional_and_own_detectors():
    pol = {"optional": {"BANK_ACCOUNT": True, "CARD": True, "ADDRESS": True},
           "custom": [{"name": "EMPLOYEE_ID", "pattern": r"\bEMP-\d{6}\b", "mode": "redact"}]}
    out, found = P.mask_text(TEXT, policy=pol)
    for raw in ("1234 5678 90", "4111 1111 1111 1111", "Melati Indah", "EMP-004211"):
        assert raw not in out, raw
    assert "rekening [BANK_ACCOUNT_" in out and "[REDACTED]" in out
    assert {"BANK_ACCOUNT", "CARD", "ADDRESS", "EMPLOYEE_ID"} <= {f["type"] for f in found}
    assert "4111 1111 1111 1112" in P.mask_text("kartu 4111 1111 1111 1112", policy=pol)[0]  # fails the Luhn check: not a card


def test_validation_rejects_dangerous_or_invalid_patterns():
    bad = [{"name": "X", "pattern": "a+"}, {"name": "NIK", "pattern": "abc"}, {"name": "BAD_RX", "pattern": "(unclosed"},
           {"name": "SLOW", "pattern": "(a+)+$"}, {"name": "EMPTY", "pattern": "x*"}]
    problems = M.validate({"custom": bad, "modes": {"EMAIL": "off"}})
    assert len(problems) == 6
    ok = {"custom": [{"name": "PROJECT", "keywords": ["Project Garuda", "Proyek Nusa"], "mode": "token"}]}
    assert M.validate(ok) == [] and ok["custom"][0]["pattern"].startswith("(?i)")
    assert "[PROJECT_" in P.mask_text("Status Project Garuda minggu ini", policy=ok)[0]


def test_draft_preview_publish_and_loosening():
    d = M.save_draft({"policy": {"optional": {"ADDRESS": True}, "modes": {"NIK": "redact"}}, "note": "stricter", "_actor": "andhika@x"})
    assert d["saved"] and d["version"] == "v1" and d["loosening"] == []
    pv = M.preview({"text": TEXT, "version": "v1"})
    assert "Melati" in pv["live"]["masked"] and "Melati" not in pv["candidate"]["masked"]
    assert M.publish({"version": "v1", "_actor": "raditya@x"})["published"]
    assert json.loads(json.dumps(common.s3_get(P.POLICY_KEY)))["optional"]["ADDRESS"] is True
    d2 = M.save_draft({"policy": {}, "note": "back to default"})
    assert set(d2["loosening"]) == {"NIK (national ID): redact -> token", "ADDRESS: turned off"}
    r = M.publish({"version": d2["version"]})
    assert r["published"] is False and r["loosening"]
    assert M.publish({"version": d2["version"], "confirm_loosening": True})["published"]
    assert M.get_policy()["published"] == d2["version"]


def test_publish_is_master_only_and_drafts_are_admin_only():
    body = {"policy": {"optional": {"CARD": True}}, "note": "cards"}
    assert handler.lambda_handler(_http("POST", "/governance/masking-policy/draft", body, groups="[viewer]"))["statusCode"] == 403
    r = handler.lambda_handler(_http("POST", "/governance/masking-policy/draft", body, groups="[admin]"))
    assert r["statusCode"] == 200 and json.loads(r["body"])["saved"]
    assert handler.lambda_handler(_http("POST", "/governance/masking-policy/publish", {"version": "v1"}, groups="[admin]"))["statusCode"] == 403
    assert handler.lambda_handler(_http("POST", "/governance/masking-policy/publish", {"version": "v1"}, groups="[master-administrator]"))["statusCode"] == 200
    assert handler.lambda_handler(_http("GET", "/governance/masking-policy", groups="[viewer]"))["statusCode"] == 200

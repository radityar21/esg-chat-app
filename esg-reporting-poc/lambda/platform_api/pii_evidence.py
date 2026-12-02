"""PII control evidence (UU PDP): run a synthetic control test, keep every run, and produce a PDF evidence report.

Only fixed synthetic data is used; no employee record is read. What is stored is a privacy-safe manifest: counts per
detector, pass/fail per control, a SHA-256 of the input. Raw values are never written.

Store (output bucket, retained like other governance records; not under the 14-day operational prefixes):
    governance/pii-evidence/runs/<run_id>.json      one manifest per run
    governance/pii-evidence/index.json             newest-first list of run summaries (history)
    governance/pii-evidence/latest.json            the newest manifest
    governance/pii-evidence/reports/<run_id>.pdf   evidence report, built on first download

Endpoints: POST /governance/pii-evidence/run [admin] · GET .../latest · GET .../history · GET .../report?run_id=
"""

from __future__ import annotations

import os
import re
from typing import Any

from . import common, governance

try:
    from data_boundary import assert_llm_data_boundary
    import simple_pdf
except ImportError:  # pragma: no cover
    from _shared.data_boundary import assert_llm_data_boundary  # type: ignore
    from _shared import simple_pdf  # type: ignore

DEFAULT_PREFIX = "governance/pii-evidence"
HISTORY_LIMIT = 200
RUN_ID_RE = re.compile(r"^[0-9a-f\-]{36}$")


def _prefix() -> str:
    return os.environ.get("PII_EVIDENCE_PREFIX", DEFAULT_PREFIX).strip("/")


# Fixed synthetic test data. Each value belongs to one detector category, so a value that survives masking tells which
# category needs remediation (residual_types).
SYNTHETIC_PAYLOAD: dict[str, Any] = {
    "employee": {
        "name": "Budi Uji Sintetis",
        "nik": "3201012345670001",
        "npwp": "12.345.678.9-012.345",
        "email": "budi.synthetic@example.test",
        "phone": "0812-3456-7890",
        "address": "Jl. Melati Uji No. 5",
        "employee_id": "EMP-004211",
    },
    "note": "Bapak Budi Uji Sintetis memiliki rekening 1234 5678 90 dan kartu 4111 1111 1111 1111.",
    "nested": [{"description": "Hubungi audit.synthetic@example.test atau 0813-2222-3333."}],
}
SYNTHETIC_VALUES: dict[str, str] = {
    "Budi Uji Sintetis": "PERSON", "3201012345670001": "NIK", "12.345.678.9-012.345": "NPWP",
    "budi.synthetic@example.test": "EMAIL", "0812-3456-7890": "PHONE", "Jl. Melati Uji No. 5": "ADDRESS",
    "EMP-004211": "EMPLOYEE_ID", "1234 5678 90": "BANK_ACCOUNT", "4111 1111 1111 1111": "CARD",
    "audit.synthetic@example.test": "EMAIL_TEXT", "0813-2222-3333": "PHONE_TEXT",
}
CONTROL_LABELS = {
    "application_masking": "Application masking",
    "guardrail": "Bedrock Guardrail",
    "data_boundary": "Report-generation data boundary",
    "evidence_storage": "Evidence storage",
}


def _boundary_self_test() -> str:
    """The report generator must accept the aggregated zone and reject raw / curated provenance."""
    try:
        assert_llm_data_boundary("esg_aggregated", {"source_zone": "aggregated", "metric": 1})
    except ValueError:
        return "failed"
    try:
        assert_llm_data_boundary("esg_raw", {"source_zone": "raw"})
    except ValueError:
        return "passed"
    return "failed"


def guardrail_status(guardrail: dict[str, Any] | None) -> str:
    g = guardrail or {}
    if not g.get("enabled") or g.get("action") == "not_configured":
        return "not_configured"
    return "passed" if g.get("action") == "GUARDRAIL_INTERVENED" else "failed"


def _status(manifest: dict[str, Any]) -> str:
    if manifest["application_masking"] == "failed" or manifest["data_boundary"] == "failed":
        return "failed"
    if manifest["application_masking"] == "passed" and guardrail_status(manifest["guardrail"]) == "passed" \
            and manifest.get("evidence_storage") == "passed":
        return "passed"
    return "partial"


def _summary(m: dict[str, Any]) -> dict[str, Any]:
    return {k: m.get(k) for k in ("run_id", "created_at", "actor", "status", "policy_version", "application_masking",
                                  "data_boundary", "evidence_storage", "residual_value_count")} | \
        {"guardrail": guardrail_status(m.get("guardrail")), "detections": sum((m.get("detector_counts") or {}).values())}


def run(params: dict[str, Any]) -> dict[str, Any]:
    _masked, manifest = governance.build_pii_evidence(
        SYNTHETIC_PAYLOAD, "tokenize", str(params.get("_actor") or params.get("_actor_id") or "unknown"),
        expected_values=list(SYNTHETIC_VALUES), value_types=SYNTHETIC_VALUES)
    policy_index = common.s3_get("governance/masking-policy/index.json") or {}
    manifest["policy_version"] = str(policy_index.get("published") or "default")
    manifest["data_boundary"] = _boundary_self_test()
    prefix = _prefix()
    key = f"{prefix}/runs/{manifest['run_id']}.json"
    try:
        manifest["evidence_storage"] = "passed"
        manifest["status"] = _status(manifest)
        common.s3_put(key, manifest)
        stored = common.s3_get(key) or {}
        if stored.get("input_sha256") != manifest["input_sha256"]:
            raise RuntimeError("read-back mismatch")
    except Exception:  # noqa: BLE001 - the run still returns, marked as not stored
        manifest["evidence_storage"] = "failed"
        manifest["status"] = _status(manifest)
        return manifest
    common.s3_put(f"{prefix}/latest.json", manifest)
    index = common.s3_get(f"{prefix}/index.json") or {"runs": []}
    index["runs"] = ([_summary(manifest)] + [r for r in index.get("runs", []) if r.get("run_id") != manifest["run_id"]])[:HISTORY_LIMIT]
    common.s3_put(f"{prefix}/index.json", index)
    return manifest


def latest(_params: dict[str, Any] | None = None) -> dict[str, Any]:
    return common.s3_get(f"{_prefix()}/latest.json") or {"status": "not_tested"}


def history(params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        limit = max(1, min(int((params or {}).get("limit", 30)), HISTORY_LIMIT))
    except (TypeError, ValueError):
        raise ValueError("limit must be a number") from None
    runs = (common.s3_get(f"{_prefix()}/index.json") or {}).get("runs", [])
    return {"runs": runs[:limit], "total": len(runs)}


# ── PDF evidence report ───────────────────────────────────────────────────────────────────────────
TONE = {"passed": "green", "partial": "amber", "not_configured": "amber", "failed": "red", "not_tested": "slate"}
WORD = {"passed": "PASSED", "partial": "PARTIAL", "not_configured": "NOT CONFIGURED", "failed": "FAILED", "not_tested": "NOT TESTED"}
EXPLAIN = {
    "application_masking": "Every synthetic identifier (name, NIK, NPWP, email, phone, address, employee id, bank account, "
                           "card) is replaced by a token before any model call. Passed = no synthetic value survived.",
    "guardrail": "Amazon Bedrock Guardrails is applied as a second layer and must intervene on the unmasked synthetic text.",
    "data_boundary": "The report generator rejects any input that comes from the raw or curated data zones. This confirms the "
                     "application check; it is not proof of an account-wide IAM deny on those zones.",
    "evidence_storage": "The manifest was written to the evidence store and read back unchanged.",
}


def render_pdf(m: dict[str, Any]) -> bytes:
    status = m.get("status", "not_tested")
    controls = [("application_masking", m.get("application_masking")), ("guardrail", guardrail_status(m.get("guardrail"))),
                ("data_boundary", m.get("data_boundary")), ("evidence_storage", m.get("evidence_storage"))]
    blocks: list[tuple[Any, ...]] = [
        ("title", "PII control evidence report"),
        ("subtitle", "ESG Intelligence Platform · synthetic control test (UU PDP technical controls)"),
        ("status", "Overall result", WORD.get(status, status.upper()), TONE.get(status, "slate")),
        ("heading", "Run"),
        ("kv", "Run id", m.get("run_id", "")), ("kv", "Executed at (UTC)", m.get("created_at", "")),
        ("kv", "Executed by", m.get("actor", "")), ("kv", "Masking policy version", m.get("policy_version", "")),
        ("kv", "Masking mode", m.get("mode", "")), ("kv", "Test data", "Fixed synthetic payload; no employee record is used"),
        ("kv", "Input SHA-256", m.get("input_sha256", "")),
        ("heading", "Controls"),
    ]
    for key, st in controls:
        blocks.append(("status", CONTROL_LABELS[key], WORD.get(st or "not_tested", str(st).upper()), TONE.get(st or "not_tested", "slate")))
        blocks.append(("small", EXPLAIN[key]))
    counts = m.get("detector_counts") or {}
    blocks.append(("heading", "Detections on the synthetic payload"))
    if counts:
        for k, v in sorted(counts.items()):
            blocks.append(("kv", str(k), str(v)))
    else:
        blocks.append(("para", "No detections were recorded."))
    residual = m.get("residual_types") or []
    blocks.append(("kv", "Synthetic values surviving masking", str(m.get("residual_value_count", 0))))
    if residual:
        blocks.append(("para", "Categories to remediate: " + ", ".join(residual)))
    blocks += [("rule",), ("small", "This document records technical control evidence produced by an automated test. It is not a legal "
                                    "compliance certificate. Only counts and hashes are stored; raw synthetic values are not retained.")]
    return simple_pdf.build(blocks, footer=f"PII control evidence · run {m.get('run_id', '')}")


def report(params: dict[str, Any]) -> dict[str, Any]:
    run_id = str((params or {}).get("run_id") or "")
    prefix = _prefix()
    if run_id:
        if not RUN_ID_RE.match(run_id):
            raise ValueError("invalid run id")
        manifest = common.s3_get(f"{prefix}/runs/{run_id}.json")
    else:
        manifest = common.s3_get(f"{prefix}/latest.json")
    if not manifest or not manifest.get("run_id"):
        raise ValueError("no control test has been recorded yet")
    key = f"{prefix}/reports/{manifest['run_id']}.pdf"
    s3 = common.client("s3")
    try:
        s3.head_object(Bucket=common.OUTPUT_BUCKET, Key=key)
    except Exception:  # noqa: BLE001 - not built yet
        s3.put_object(Bucket=common.OUTPUT_BUCKET, Key=key, Body=render_pdf(manifest), ContentType="application/pdf")
    url = s3.generate_presigned_url("get_object", Params={"Bucket": common.OUTPUT_BUCKET, "Key": key,
                                                          "ResponseContentDisposition": f'attachment; filename="pii-evidence-{manifest["run_id"][:8]}.pdf"'},
                                    ExpiresIn=900)
    return {"download_url": url, "run_id": manifest["run_id"]}

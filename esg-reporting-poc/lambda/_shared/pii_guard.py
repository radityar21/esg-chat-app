"""PII detection and masking for HR / employee data before it reaches an LLM (UU PDP No. 27/2022).

Design:
  * Deterministic, dependency-free detectors (NIK, NPWP, phone, email, honorific names, roster names).
  * Column-aware policy for structured records (identifiers tokenized, salary and birth date generalized).
  * Pseudonymization uses HMAC-SHA256 with ``PII_TOKEN_SECRET`` so tokens are stable across runs but not
    reversible without the secret. A reversible vault is intentionally out of scope.
  * Optional Amazon Bedrock Guardrails pass via ``PII_GUARDRAIL_ID`` / ``PII_GUARDRAIL_VERSION`` as a second layer.

Findings never contain the raw values, only type and position counts, so they are safe to log.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from typing import Any

_secret_cache: bytes | None = None


def _secret() -> bytes:
    """HMAC key for pseudonyms. Order: PII_TOKEN_SECRET (tests, local) -> Secrets Manager (PII_TOKEN_SECRET_ARN).
    With PII_REQUIRE_SECRET=1 (set in every deployed component) a missing secret is an error, never a weak default."""
    global _secret_cache
    if _secret_cache is not None:
        return _secret_cache
    value = os.environ.get("PII_TOKEN_SECRET")
    arn = os.environ.get("PII_TOKEN_SECRET_ARN")
    if not value and arn:
        import boto3  # lazy: keeps the module importable without AWS

        value = boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]
    if not value:
        if os.environ.get("PII_REQUIRE_SECRET") == "1":
            raise RuntimeError("PII token secret is not configured (PII_TOKEN_SECRET_ARN)")
        value = "dev-only-secret-change-me"
    _secret_cache = value.encode()
    return _secret_cache

NIK_RE = re.compile(r"(?<!\d)\d{16}(?!\d)")
NPWP_RE = re.compile(r"(?<!\d)\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<!\d)(?:\+62|0)8\d{1,2}[-\s]?\d{3,4}[-\s]?\d{3,4}(?!\d)")
HONORIFIC_RE = re.compile(r"\b(Bapak|Ibu|Sdr\.?|Sdri\.?|Pak|Bu|Mr\.?|Ms\.?|Mrs\.?)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+){0,2})")

# Ordered: more specific first so a 16-digit NIK is not mistaken for something else
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("NIK", NIK_RE), ("NPWP", NPWP_RE), ("EMAIL", EMAIL_RE), ("PHONE", PHONE_RE),
]

# Structured-record policy: key (lowercase) -> strategy
SENSITIVE_KEYS: dict[str, str] = {
    "nik": "tokenize", "ktp": "tokenize", "npwp": "tokenize",
    "name": "pseudonym", "employee_name": "pseudonym", "nama": "pseudonym", "full_name": "pseudonym",
    "phone": "redact", "email": "redact", "address": "redact", "alamat": "redact",
    "salary": "band_salary", "gaji": "band_salary", "base_salary": "band_salary",
    "dob": "age_band", "birth_date": "age_band", "date_of_birth": "age_band", "tanggal_lahir": "age_band",
    "health_condition": "category", "incident_detail": "category",
}

CLASSIFICATION: dict[str, tuple[str, str]] = {
    # key -> (sensitivity label, UU PDP category)
    "nik": ("Restricted", "identifier"), "npwp": ("Restricted", "identifier"),
    "name": ("Restricted", "general personal data"), "salary": ("Restricted", "specific (financial)"),
    "health_condition": ("Restricted", "specific (health)"), "incident_detail": ("Restricted", "specific (health)"),
    "dob": ("Confidential", "general personal data"), "phone": ("Confidential", "contact"),
    "email": ("Confidential", "contact"), "gender": ("Internal", "general personal data"),
}


# ── masking policy (configured in the app: Governance > PII masking) ─────────────────────────────
# The floor never changes: the built-in detectors are always on. A policy can only add to it (optional detectors, own
# patterns) or switch a detector from token to redact. The Bedrock guardrail is a separate layer, set in CDK.
BUILTIN = ("NIK", "NPWP", "EMAIL", "PHONE", "PERSON")
_LUHN_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
OPTIONAL: dict[str, tuple[re.Pattern[str], str]] = {
    "BANK_ACCOUNT": (re.compile(r"(?i)\b(?:no\.?\s*rek(?:ening)?|rekening|rek\.|account(?:\s*no\.?)?|acc\.?\s*no\.?)\s*[:#]?\s*(\d[\d\- ]{7,20}\d)"),
                     "Bank account numbers after 'rekening', 'no. rek', 'account no'"),
    "CARD": (_LUHN_CARD, "Payment card numbers (13-19 digits, Luhn check)"),
    "ADDRESS": (re.compile(r"\b(?:Jl\.?|Jalan|Gg\.?|Gang|Komplek|Perum(?:ahan)?)\s+[A-Z][^\n,;]{2,60}?(?:\s+No\.?\s*\d+[A-Za-z]?)?(?=[,;\n.]|$)"),
                "Street addresses (Jl./Jalan/Gang/Komplek/Perumahan ...)"),
}
DEFAULT_POLICY: dict[str, Any] = {"modes": {k: "token" for k in BUILTIN}, "optional": {k: False for k in OPTIONAL}, "custom": []}
POLICY_KEY = "governance/masking-policy/live.json"
_policy_cache: dict[str, Any] = {"at": 0.0, "policy": None}


def _luhn(digits: str) -> bool:
    d = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(d)):
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def normalize_policy(p: dict[str, Any] | None) -> dict[str, Any]:
    """Fill gaps from the default and enforce the floor (built-ins on). Unknown keys are dropped."""
    p = p or {}
    modes = {k: ("redact" if (p.get("modes") or {}).get(k) == "redact" else "token") for k in BUILTIN}
    optional = {k: bool((p.get("optional") or {}).get(k)) for k in OPTIONAL}
    custom = []
    for c in (p.get("custom") or [])[:20]:
        try:
            custom.append({"name": str(c["name"]), "pattern": str(c["pattern"]), "mode": "redact" if c.get("mode") == "redact" else "token",
                           "rx": re.compile(str(c["pattern"]))})
        except (KeyError, re.error, TypeError):
            continue  # an invalid stored pattern is skipped, never fatal
    return {"modes": modes, "optional": optional, "custom": custom}


def load_policy() -> dict[str, Any]:
    """Live policy from S3 (MASKING_POLICY_BUCKET), cached 60 s. Without the bucket, or on any error: the default."""
    bucket = os.environ.get("MASKING_POLICY_BUCKET")
    if not bucket:
        return normalize_policy(DEFAULT_POLICY)
    if _policy_cache["policy"] is not None and time.time() - _policy_cache["at"] < 60:
        return _policy_cache["policy"]
    try:
        import boto3

        body = boto3.client("s3").get_object(Bucket=bucket, Key=POLICY_KEY)["Body"].read()
        pol = normalize_policy(json.loads(body))
    except Exception:  # noqa: BLE001 - no policy published yet, or S3 unreachable: the default (floor) still masks
        pol = normalize_policy(DEFAULT_POLICY)
    _policy_cache.update(at=time.time(), policy=pol)
    return pol


def token(kind: str, value: str, n: int = 4) -> str:
    digest = hmac.new(_secret(), f"{kind}:{value}".encode(), hashlib.sha256).hexdigest().upper()
    return f"{kind}_{digest[:n]}"


def mask_text(text: str, mode: str = "tokenize", roster: list[str] | None = None,
              policy: dict[str, Any] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Mask PII inside free text. Returns (masked_text, findings).
    ``mode="redact"`` redacts everything; otherwise each detector follows the policy (live policy when not given)."""
    if not isinstance(text, str) or not text:
        return text, []
    pol = normalize_policy(policy) if policy is not None else load_policy()
    findings: list[dict[str, Any]] = []
    out = text

    def _redact(kind: str, custom_mode: str | None = None) -> bool:
        if mode != "tokenize":
            return True
        return (custom_mode or pol["modes"].get(kind, "token")) == "redact"

    def _sub(kind: str, custom_mode: str | None = None):
        def repl(m: re.Match[str]) -> str:
            findings.append({"type": kind, "length": len(m.group(0))})
            return "[REDACTED]" if _redact(kind, custom_mode) else f"[{token(kind, m.group(0))}]"
        return repl

    for kind, rx in _PATTERNS:
        out = rx.sub(_sub(kind), out)
    if pol["optional"].get("BANK_ACCOUNT"):
        def _acct(m: re.Match[str]) -> str:
            findings.append({"type": "BANK_ACCOUNT", "length": len(m.group(1))})
            t = "[REDACTED]" if _redact("BANK_ACCOUNT") else f"[{token('BANK_ACCOUNT', re.sub(r'[^0-9]', '', m.group(1)))}]"
            return m.group(0)[: m.start(1) - m.start(0)] + t
        out = OPTIONAL["BANK_ACCOUNT"][0].sub(_acct, out)
    if pol["optional"].get("CARD"):
        def _card(m: re.Match[str]) -> str:
            if not _luhn(m.group(0)):
                return m.group(0)
            return _sub("CARD")(m)
        out = OPTIONAL["CARD"][0].sub(_card, out)
    if pol["optional"].get("ADDRESS"):
        out = OPTIONAL["ADDRESS"][0].sub(_sub("ADDRESS"), out)
    for c in pol["custom"]:
        out = c["rx"].sub(_sub(c["name"], c["mode"]), out)
    for name in sorted(roster or [], key=len, reverse=True):
        if name and name in out:
            out = re.sub(re.escape(name), _sub("PERSON"), out)

    def _honorific(m: re.Match[str]) -> str:
        findings.append({"type": "PERSON", "length": len(m.group(2))})
        t = "[REDACTED]" if _redact("PERSON") else f"[{token('PERSON', m.group(2))}]"
        return f"{m.group(1)} {t}"

    out = HONORIFIC_RE.sub(_honorific, out)
    return out, findings


def _band_salary(v: Any) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "[REDACTED]"
    lo = int(n // 10_000_000) * 10
    return f"IDR {lo}-{lo + 10}M"


def _age_band(v: Any, ref_year: int = 2025) -> str:
    m = re.match(r"(\d{4})", str(v))
    if not m:
        return "[REDACTED]"
    age = ref_year - int(m.group(1))
    lo = (age // 10) * 10
    return f"{lo}-{lo + 9}"


def _apply_strategy(strategy: str, key: str, value: Any, mode: str) -> Any:
    if strategy == "tokenize":
        return token(key.upper(), str(value)) if mode == "tokenize" else "[REDACTED]"
    if strategy == "pseudonym":
        return token("PERSON", str(value)) if mode == "tokenize" else "[REDACTED]"
    if strategy == "band_salary":
        return _band_salary(value)
    if strategy == "age_band":
        return _age_band(value)
    if strategy == "category":
        s = str(value).lower()
        return "None" if s in ("", "none", "tidak ada") else "Health event"
    return "[REDACTED]"


def mask_payload(obj: Any, mode: str = "tokenize", roster: list[str] | None = None,
                 _report: dict[str, int] | None = None) -> tuple[Any, dict[str, int]]:
    """Recursively mask dict/list/str structures. Returns (masked, {type: count})."""
    report = _report if _report is not None else {}
    if isinstance(obj, dict):
        res = {}
        for k, v in obj.items():
            strat = SENSITIVE_KEYS.get(str(k).lower())
            if strat and v not in (None, ""):
                res[k] = _apply_strategy(strat, str(k).lower(), v, mode)
                report[f"field:{str(k).lower()}"] = report.get(f"field:{str(k).lower()}", 0) + 1
            else:
                res[k], _ = mask_payload(v, mode, roster, report)
        return res, report
    if isinstance(obj, list):
        return [mask_payload(x, mode, roster, report)[0] for x in obj], report
    if isinstance(obj, str):
        masked, found = mask_text(obj, mode, roster)
        for f in found:
            report[f["type"]] = report.get(f["type"], 0) + 1
        return masked, report
    return obj, report


def classify_columns(columns: list[str]) -> list[dict[str, str]]:
    out = []
    for c in columns:
        label, cat = CLASSIFICATION.get(c.lower(), ("Internal", "non-personal"))
        strat = SENSITIVE_KEYS.get(c.lower(), "keep")
        out.append({"column": c, "sensitivity": label, "category": cat, "strategy": strat})
    return out


def guardrail_check(text: str, source: str = "INPUT") -> dict[str, Any]:
    """Second layer: Bedrock Guardrails ApplyGuardrail. No-op unless PII_GUARDRAIL_ID is configured."""
    gid = os.environ.get("PII_GUARDRAIL_ID")
    if not gid:
        return {"enabled": False}
    import boto3  # lazy: keeps the module importable in tests

    client = boto3.client("bedrock-runtime")
    resp = client.apply_guardrail(
        guardrailIdentifier=gid,
        guardrailVersion=os.environ.get("PII_GUARDRAIL_VERSION", "DRAFT"),
        source=source,
        content=[{"text": {"text": text}}],
    )
    return {"enabled": True, "action": resp.get("action"), "outputs": resp.get("outputs", [])}

"""Masking policy managed in the app: administrators prepare a draft, a master administrator publishes it.

What a policy can change (lambda/_shared/pii_guard.py enforces the floor):
    built-in detectors (NIK, NPWP, email, phone, person names)   always on; token or redact
    optional detectors (bank account, payment card, address)      on or off
    own patterns (regex or keyword list)                          up to 20
The Bedrock guardrail is configured in CDK (infra/stacks/platform_stack.py) and is not changed here.

Store (output bucket):
    governance/masking-policy/index.json     versions, published version
    governance/masking-policy/v<N>.json      policy of each version
    governance/masking-policy/live.json      the published policy, read by every component (cached 60 s)
"""

from __future__ import annotations

import re
import time
from typing import Any

from . import common

try:
    import pii_guard
except ImportError:  # pragma: no cover
    from _shared import pii_guard  # type: ignore

PREFIX = "governance/masking-policy"
NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,19}$")
NESTED = re.compile(r"\([^)]*[+*][^)]*\)\s*[+*{]")  # (a+)+ style patterns can take exponential time
now = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # noqa: E731
LABELS = {"NIK": "NIK (national ID)", "NPWP": "NPWP (tax ID)", "EMAIL": "Email address", "PHONE": "Phone number", "PERSON": "Person names (with Bapak/Ibu/... or roster)"}


def _index() -> dict[str, Any]:
    idx = common.s3_get(f"{PREFIX}/index.json")
    if idx:
        return idx
    return {"published": "v0", "versions": [{"version": "v0", "status": "published", "author": "default", "created_at": None,
                                             "note": "Default: built-in detectors, tokens, no optional detectors"}]}


def _policy(version: str) -> dict[str, Any]:
    if version == "v0":
        return pii_guard.DEFAULT_POLICY
    return (common.s3_get(f"{PREFIX}/{version}.json") or {}).get("policy") or pii_guard.DEFAULT_POLICY


def _public(p: dict[str, Any]) -> dict[str, Any]:
    n = pii_guard.normalize_policy(p)
    return {"modes": n["modes"], "optional": n["optional"], "custom": [{k: c[k] for k in ("name", "pattern", "mode")} for c in n["custom"]]}


def validate(p: dict[str, Any]) -> list[str]:
    """Problems that block saving. An empty list means the policy is valid."""
    problems = []
    if not isinstance(p, dict):
        return ["policy must be an object"]
    for k, v in (p.get("modes") or {}).items():
        if k not in pii_guard.BUILTIN or v not in ("token", "redact"):
            problems.append(f"modes: {k}={v} is not allowed (built-in detectors are always on; choose token or redact)")
    for k in (p.get("optional") or {}):
        if k not in pii_guard.OPTIONAL:
            problems.append(f"optional: unknown detector {k}")
    custom = p.get("custom") or []
    if len(custom) > 20:
        problems.append("at most 20 own patterns")
    names = set()
    for c in custom:
        name, mode = str(c.get("name") or ""), c.get("mode", "token")
        kw = c.get("keywords")
        pattern = str(c.get("pattern") or "")
        if kw is not None:  # keyword list -> exact, case-insensitive alternation
            words = [str(w).strip() for w in (kw if isinstance(kw, list) else str(kw).split(",")) if str(w).strip()]
            if not words or len(words) > 50 or any(len(w) > 60 for w in words):
                problems.append(f"{name or '?'}: 1-50 keywords of at most 60 characters")
                continue
            pattern = "(?i)\\b(?:" + "|".join(re.escape(w) for w in words) + ")\\b"
            c["pattern"] = pattern
        if not NAME.match(name) or name in pii_guard.BUILTIN or name in pii_guard.OPTIONAL or name in names:
            problems.append(f"{name or '?'}: name must be 2-20 capital letters, digits or _, and unique")
        names.add(name)
        if mode not in ("token", "redact"):
            problems.append(f"{name}: mode must be token or redact")
        if not 2 <= len(pattern) <= 300:
            problems.append(f"{name}: pattern must be 2-300 characters")
            continue
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            problems.append(f"{name}: invalid regular expression ({exc})")
            continue
        if NESTED.search(pattern):
            problems.append(f"{name}: nested repetition like (a+)+ is not allowed (it can hang the masking)")
            continue
        if rx.fullmatch("") is not None or rx.search("") is not None:
            problems.append(f"{name}: the pattern matches empty text")
            continue
        sample = ("Bapak Andi 0812-3456-7890 andi@x.co 3201012345670001 " * 200) + "a" * 5000
        t0 = time.perf_counter()
        rx.findall(sample)
        if time.perf_counter() - t0 > 0.2:
            problems.append(f"{name}: the pattern is too slow on long text")
    return problems


def loosening(new: dict[str, Any], live: dict[str, Any]) -> list[str]:
    """Changes that make masking weaker than the live policy. Allowed, but the master must confirm them."""
    n, l_ = _public(new), _public(live)
    out = [f"{LABELS.get(k, k)}: redact -> token" for k in pii_guard.BUILTIN if l_["modes"][k] == "redact" and n["modes"][k] == "token"]
    out += [f"{k}: turned off" for k in pii_guard.OPTIONAL if l_["optional"][k] and not n["optional"][k]]
    names = {c["name"]: c for c in n["custom"]}
    for c in l_["custom"]:
        if c["name"] not in names:
            out.append(f"{c['name']}: removed")
        elif c["mode"] == "redact" and names[c["name"]]["mode"] == "token":
            out.append(f"{c['name']}: redact -> token")
        elif names[c["name"]]["pattern"] != c["pattern"]:
            out.append(f"{c['name']}: pattern changed (check it still matches everything it did)")
    return out


def get_policy(_p: dict[str, Any] | None = None) -> dict[str, Any]:
    idx = _index()
    return {"published": idx["published"], "live": _public(_policy(idx["published"])),
            "versions": [{**v, "policy": _public(_policy(v["version"]))} for v in reversed(idx["versions"])],
            "builtin": [{"id": k, "label": LABELS[k]} for k in pii_guard.BUILTIN],
            "optional": [{"id": k, "label": d} for k, (_rx, d) in pii_guard.OPTIONAL.items()],
            "note": "Built-in detectors are always on. The Bedrock guardrail (email, phone, name, address) is set in CDK and applies in addition."}


def save_draft(p: dict[str, Any]) -> dict[str, Any]:
    policy = p.get("policy") or {}
    problems = validate(policy)
    if problems:
        return {"saved": False, "problems": problems}
    idx = _index()
    n = max(int(v["version"][1:]) for v in idx["versions"]) + 1
    version = f"v{n}"
    common.s3_put(f"{PREFIX}/{version}.json", {"version": version, "policy": _public(policy)})
    idx["versions"].append({"version": version, "status": "draft", "author": str(p.get("_actor") or "")[:120], "created_at": now(),
                            "note": str(p.get("note") or "")[:300]})
    common.s3_put(f"{PREFIX}/index.json", idx)
    live = _policy(idx["published"])
    return {"saved": True, "version": version, "loosening": loosening(policy, live)}


def publish(p: dict[str, Any]) -> dict[str, Any]:
    """Master administrators only (checked by the handler)."""
    version = str(p.get("version") or "")
    idx = _index()
    entry = next((v for v in idx["versions"] if v["version"] == version), None)
    if not entry:
        raise ValueError(f"unknown version {version!r}")
    new, live = _policy(version), _policy(idx["published"])
    weaker = loosening(new, live)
    if weaker and not p.get("confirm_loosening"):
        return {"published": False, "loosening": weaker, "message": "This version masks less than the live one. Confirm to publish it anyway."}
    common.s3_put(pii_guard.POLICY_KEY, _public(new))
    for v in idx["versions"]:
        if v["status"] == "published":
            v["status"] = "archived"
    entry.update({"status": "published", "published_at": now(), "published_by": str(p.get("_actor") or "")[:120], "loosening": weaker})
    idx["published"] = version
    common.s3_put(f"{PREFIX}/index.json", idx)
    return {"published": True, "version": version, "message": "Published. Every component uses it within a minute."}


def preview(p: dict[str, Any]) -> dict[str, Any]:
    """Mask a sample text with the live policy and with a candidate (unsaved or saved) policy."""
    text = str(p.get("text") or "")[:5000]
    cand = p.get("policy")
    if cand is None and p.get("version"):
        cand = _policy(str(p["version"]))
    problems = validate(cand) if cand is not None else []
    live = pii_guard.normalize_policy(_policy(_index()["published"]))
    a, fa = pii_guard.mask_text(text, "tokenize", policy=live)
    out = {"live": {"masked": a, "findings": len(fa)}}
    if cand is not None and not problems:
        b, fb = pii_guard.mask_text(text, "tokenize", policy=pii_guard.normalize_policy(cand))
        out["candidate"] = {"masked": b, "findings": len(fb), "loosening": loosening(cand, _policy(_index()["published"]))}
    out["problems"] = problems
    return out

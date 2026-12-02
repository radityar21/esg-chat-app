"""Targeted repair of a generated section: change only the fragments that failed validation.

Regenerating a whole section to fix two numbers took 40-110 s per attempt and up to 12k output tokens. Instead:

  find_fragments(section, offending_values, rules)  the strings / small records that contain the problem, with their path
  apply_fragments(section, fragments)               write the model's corrected fragments back at the same paths
  scrub(section, offending_values, rules, lang)     no model at all: drop the sentences / items that still fail

Pure functions, unit-testable. Used by section_gen (modes "patch" and "scrub").
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

SKIP_KEYS = {"metadata", "data_sources_used", "framework_references", "section_id", "chart_id", "chart_type", "color", "colors",
             "severity", "priority", "trend", "paragraph_type", "source_column", "tier", "data"}

NUM_TOKEN = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)*)\s*(million|juta|mn|M)?\b", re.IGNORECASE)
CALC = re.compile(r"\b(calculated as|computed by|we estimate|approximately|roughly|we calculate|divided by|multiplied by)\b", re.IGNORECASE)
FIRST_PERSON = re.compile(r"\b(we|our|us|my|ourselves)\b", re.IGNORECASE)
MARKETING = re.compile(r"\b(industry.leading|best.in.class|world.class|cutting.edge|pioneering|unparalleled|groundbreaking|revolutionary)\b",
                       re.IGNORECASE)
TOTAL = re.compile(r"total|jumlah emisi", re.IGNORECASE)
PCAF_SCALE = re.compile(r"(out of 4(?:\.0)?|dari 4(?:\.0)?|/\s*4(?:\.0)?\b|1\s*[-–]\s*4\b|of 4\.0)", re.IGNORECASE)
DIRECTION = re.compile(r"\b(increase[ds]?|rose|grew|higher|growth|up|naik|meningkat|kenaikan|peningkatan|bertambah|tumbuh|"
                       r"decrease[ds]?|fell|declined?|lower|reduction|drop(?:ped)?|down|turun|menurun|penurunan|berkurang)\b", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9\"'(•\-])|\n+")


def parse_number(token: str) -> float | None:
    t = token.strip()
    try:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", t) and (t.count(".") >= 2 or "," in t):
            whole, _, dec = t.partition(",")
            return float(whole.replace(".", "") + ("." + dec if dec else ""))
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", t):
            return float(t.replace(",", ""))
        if re.fullmatch(r"\d+,\d+", t):
            return float(t.replace(",", "."))
        if re.fullmatch(r"\d+(?:\.\d+)?", t):
            return float(t)
    except ValueError:
        return None
    return None


def _numbers_in(text: str) -> list[float]:
    out = []
    for tok, scale in NUM_TOKEN.findall(text or ""):
        v = parse_number(tok)
        if v is not None:
            out.append(v * (1e6 if scale else 1.0))
    return out


def _hits_value(text: str, values: list[float]) -> bool:
    if not values:
        return False
    for n in _numbers_in(text):
        for v in values:
            if abs(n - v) <= max(0.001, abs(v) * 1e-9) or abs(n - abs(v)) <= 0.001:
                return True
    return False


# The scrub (no model) only removes what is unambiguous: untraceable figures, banned wording, the wrong PCAF scale.
# Totals and YoY directions need a rewrite, never a deletion.
SCRUB_RULES = {"VAL-NUM-01", "VAL-PRH-02", "VAL-PRH-04", "VAL-PRH-05", "VAL-NUM-09"}


def _matcher(values: list[float], rules: set[str], snippets: list[str] | None = None):
    """Predicate: does this text contain something the validator rejected?"""
    snips = [s for s in (snippets or []) if s]

    def bad(text: str) -> bool:
        if not isinstance(text, str) or not text:
            return False
        if _hits_value(text, values):
            return True
        if any(s in text for s in snips):
            return True
        if "VAL-PRH-02" in rules and CALC.search(text):
            return True
        if "VAL-PRH-04" in rules and FIRST_PERSON.search(text):
            return True
        if "VAL-PRH-05" in rules and MARKETING.search(text):
            return True
        if "VAL-NUM-08" in rules and TOTAL.search(text) and _numbers_in(text):
            return True
        if "VAL-NUM-09" in rules and "pcaf" in text.lower() and PCAF_SCALE.search(text):
            return True
        if not snips and ("VAL-NUM-10" in rules or "VAL-NUM-04" in rules) and "%" in text and DIRECTION.search(text):
            return True
        return False
    return bad


def _walk(obj: Any, path: list[Any], out: list[tuple[list[Any], Any]]) -> None:
    if isinstance(obj, dict):
        if "value" in obj and ("unit" in obj or "label" in obj) and not isinstance(obj.get("value"), (dict, list)):
            out.append((path, obj))  # KPI card / key metric: one record
            return
        for k, v in obj.items():
            if k in SKIP_KEYS:
                continue
            _walk(v, path + [k], out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _walk(v, path + [i], out)
    elif isinstance(obj, str):
        out.append((path, obj))


def find_fragments(section: dict[str, Any], offending_values: list[Any] | None, rules: list[str] | None,
                   limit: int = 25, snippets: list[str] | None = None) -> list[dict[str, Any]]:
    values = [float(v) for v in (offending_values or []) if isinstance(v, (int, float)) and not isinstance(v, bool)]
    bad = _matcher(values, set(rules or []), snippets)
    leaves: list[tuple[list[Any], Any]] = []
    _walk(section, [], leaves)
    out = []
    for path, val in leaves:
        text = json.dumps(val, ensure_ascii=False) if isinstance(val, dict) else val
        if bad(text):
            out.append({"path": path, "value": val})
        if len(out) >= limit:
            break
    return out


def _set(obj: Any, path: list[Any], value: Any) -> bool:
    cur = obj
    for p in path[:-1]:
        try:
            cur = cur[p]
        except (KeyError, IndexError, TypeError):
            return False
    try:
        old = cur[path[-1]]
    except (KeyError, IndexError, TypeError):
        return False
    if isinstance(old, str) and not isinstance(value, str):
        return False
    if isinstance(old, dict) and not isinstance(value, dict):
        return False
    cur[path[-1]] = value
    return True


def apply_fragments(section: dict[str, Any], fragments: list[dict[str, Any]], allowed_paths: list[list[Any]]) -> tuple[dict[str, Any], int]:
    """Write corrected fragments back. Only paths that were sent out may be changed (the model cannot touch anything else)."""
    out = copy.deepcopy(section)
    allowed = {json.dumps(p) for p in allowed_paths}
    n = 0
    for f in fragments or []:
        path = f.get("path")
        if not isinstance(path, list) or json.dumps(path) not in allowed:
            continue
        if _set(out, path, f.get("value")):
            n += 1
    return out, n


SCRUB_NOTE = {
    "en": "Some statements whose figures could not be traced to the source data were removed automatically; confirm before publishing.",
    "id": "Beberapa pernyataan dengan angka yang tidak dapat ditelusuri ke data sumber dihapus otomatis; konfirmasi sebelum dipublikasikan.",
}


def _scrub_text(text: str, bad) -> str:
    parts = [p for p in SENTENCE.split(text) if p is not None]
    kept = [p for p in parts if not bad(p)]
    out = " ".join(s.strip() for s in kept if s.strip())
    return out


def scrub(section: dict[str, Any], offending_values: list[Any] | None, rules: list[str] | None, lang: str = "en") -> tuple[dict[str, Any], int]:
    """Remove what still fails without calling a model. Returns (section, number of changes)."""
    values = [float(v) for v in (offending_values or []) if isinstance(v, (int, float)) and not isinstance(v, bool)]
    bad = _matcher(values, set(rules or []) & SCRUB_RULES)
    out = copy.deepcopy(section)
    changes = 0

    def clean(obj: Any) -> Any:
        nonlocal changes
        if isinstance(obj, dict):
            if "value" in obj and ("unit" in obj or "label" in obj) and not isinstance(obj.get("value"), (dict, list)):
                if bad(json.dumps(obj, ensure_ascii=False)):
                    changes += 1
                    return None
                return obj
            res = {}
            for k, v in obj.items():
                if k in SKIP_KEYS:
                    res[k] = v
                    continue
                nv = clean(v)
                if nv is None and v is not None and not isinstance(v, str):
                    continue  # a removed record inside a dict field
                res[k] = nv if nv is not None else ""
            return res
        if isinstance(obj, list):
            res = []
            for v in obj:
                nv = clean(v)
                if nv is None or (isinstance(v, dict) and v.get("paragraph_type") and not str(nv.get("text", "")).strip()):
                    changes += 1 if nv is not None else 0
                    continue
                if isinstance(nv, str) and not nv.strip() and isinstance(v, str) and v.strip():
                    continue
                res.append(nv)
            return res
        if isinstance(obj, str):
            if not bad(obj):
                return obj
            changes += 1
            if "VAL-NUM-09" in (rules or []):
                obj = PCAF_SCALE.sub("on a 1-5 scale", obj)
                if not bad(obj):
                    return obj
            return _scrub_text(obj, bad)
        return obj

    out = clean(out)
    if changes:
        notes = out.setdefault("footnotes", [])
        if isinstance(notes, list):
            notes.append(SCRUB_NOTE["id" if lang == "id" else "en"])
    return out, changes

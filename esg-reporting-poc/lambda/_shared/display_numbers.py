"""Display format for numbers in the report documents (DOCX and PPTX).

The model and DATA INPUT write numbers plainly (22024812.812, 239.400139) so the numeric validation can match them. This
module only changes how they are SHOWN, after validation:

    English    22,024,813 · 239.40 · 4.07% · KPI cards 22.02 million
    Indonesian 22.024.813 · 239,40 · 4,07% · KPI cards 22,02 juta

Rules: values of 1,000 and more get thousands separators and no decimals; smaller values keep at most two decimals (three
significant digits below 1). Years, section numbers, standard and paragraph references (GRI 305-4, ISO 14064, ESRS E1-6.53,
POJK 51/2017), ranges and dates are left unchanged. Formatting is idempotent, so text that is already formatted is kept.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

# A number in running text: plain (22024812.812) or already grouped in the English style (22,024,812.812)
_NUM = re.compile(r"(?<![\w.,/\-−])([-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\w]|[.,]\d|[-/]\d)")
# Words after which a number is a reference or an identifier, not a quantity
_REF_WORDS = {
    "iso", "gri", "pojk", "seojk", "ojk", "uu", "no", "nomor", "number", "ifrs", "esrs", "sasb", "pspk", "pcaf", "scope", "category",
    "kategori", "cat", "para", "tables", "figures", "vol", "volume", "annexes", "rev", "paragraph", "paragraf", "paragraphs", "page", "pages", "halaman", "hal", "table", "tabel", "figure",
    "gambar", "section", "sections", "bagian", "bab", "chapter", "appendix", "lampiran", "v", "version", "versi", "ar", "tier", "pasal",
    "article", "annex", "ayat", "sdg", "tcfd", "sbti", "fy", "q", "phase", "fase", "tahap", "step", "langkah",
}
# the word before the number, also across a list of references ("Tables 2.2, 2.3", "para 29 and 33")
_PREV_WORD = re.compile(r"([A-Za-z]+)\.?\s*(?:[\d.()a-z]+\s*(?:,|and|dan|&|or|atau)\s*)*$")
_COMPACT = {"en": [(1e12, "trillion", "T"), (1e9, "billion", "B"), (1e6, "million", "M")],
            "id": [(1e12, "triliun", "T"), (1e9, "miliar", "M"), (1e6, "juta", "jt")]}


def _lang(lang: Any) -> str:
    return "id" if str(lang or "").lower() == "id" else "en"


def _localize(s: str, lang: str) -> str:
    """English-style '22,024,813.40' to the Indonesian '22.024.813,40'."""
    if lang != "id":
        return s
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _decimals(raw: str) -> int:
    return len(raw.split(".", 1)[1]) if "." in raw else 0


def _digits(a: float, raw_decimals: int) -> int:
    if a >= 1000:
        return 0
    if a >= 1:
        return min(raw_decimals, 2)
    if a == 0:
        return 0
    return min(raw_decimals, max(2, 2 - int(math.floor(math.log10(a)))))


def _is_year(v: float, raw: str) -> bool:
    return "." not in raw and "," not in raw and 1900 <= v <= 2100 and float(v).is_integer()


def number(v: Any, lang: str = "en", raw: str | None = None, keep: bool = False) -> str:
    """One numeric value in the display format. keep=True keeps every decimal (emission factors). Non-numbers are returned as text."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return "" if v is None else str(v)
    if math.isnan(v) or math.isinf(v):
        return str(v)
    raw = raw if raw is not None else (str(v) if isinstance(v, int) else repr(float(v)))
    if "e" in raw.lower():  # repr of very large/small floats
        raw = f"{v:.6f}".rstrip("0")
    if _is_year(float(v), raw):
        return raw
    nd = _decimals(raw) if keep and abs(v) < 1000 else _digits(abs(float(v)), _decimals(raw))
    s = f"{v:,.{nd}f}"
    if s in ("-0", "-0.00"):
        s = s[1:]
    return _localize(s, _lang(lang))


def parse(s: Any) -> tuple[float, str] | None:
    """(value, raw) for a plain or English-grouped numeric string such as '22,024,812.812' or '-1.79'; None otherwise."""
    if isinstance(s, bool):
        return None
    if isinstance(s, (int, float)):
        return float(s), (str(s) if isinstance(s, int) else repr(float(s)))
    t = str(s).strip().replace("−", "-")
    if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", t):
        return None
    raw = t.replace(",", "").lstrip("+")
    try:
        return float(raw), raw
    except ValueError:
        return None


def compact(v: Any, lang: str = "en", short: bool = False) -> str:
    """KPI-card format: 22.02 million / 22,02 juta for values of a million and more, otherwise number()."""
    p = parse(v)
    if p is None:
        return "" if v is None else str(v)
    val, raw = p
    lang = _lang(lang)
    for limit, word, abbr in _COMPACT[lang]:
        if abs(val) >= limit:
            s = _localize(f"{val / limit:,.2f}", _lang(lang))
            return (f"{s} {abbr}" if lang == "id" else f"{s}{abbr}") if short else f"{s} {word}"
    return number(int(val) if raw.lstrip("-").isdigit() else val, lang, raw)


def _skip(text: str, m: re.Match[str]) -> bool:
    start = m.start(1)
    before = text[:start]
    raw = m.group(1)
    if not before.strip() and "." in raw and "," not in raw and re.match(r"\s+[A-Z]", text[m.end(1):]):
        return True  # leading section number of a title ("1.4 GHG intensity")
    w = _PREV_WORD.search(before[-40:])
    return bool(w and w.group(1).lower() in _REF_WORDS)


def text(s: Any, lang: str = "en", keep: bool = False) -> Any:
    """Every quantity in a piece of running text in the display format. Non-strings are returned unchanged."""
    if not isinstance(s, str) or not any(c.isdigit() for c in s):
        return s
    lang = _lang(lang)

    def sub(m: re.Match[str]) -> str:
        if _skip(s, m):
            return m.group(0)
        raw = m.group(1).replace("−", "-")
        p = parse(raw)
        if p is None:
            return m.group(0)
        val, plain = p
        if _is_year(val, raw):
            return m.group(0)
        out = number(int(val) if "." not in plain else val, lang, plain, keep)
        return ("−" + out.lstrip("-")) if m.group(1).startswith("−") else out

    return _NUM.sub(sub, s)


def cell(v: Any, lang: str = "en", keep: bool = False) -> str:
    """A table cell: numbers by number(), text by text(). keep=True keeps every decimal."""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return number(v, lang, keep=keep)
    if v is None:
        return ""
    p = parse(v)
    if p is not None:
        val, raw = p
        return number(int(val) if "." not in raw else val, lang, raw, keep)
    return text(str(v), lang, keep)


# Fields of a section JSON that hold running text
_TEXT_KEYS = ("text", "headline", "body", "action", "expected_impact", "timeline", "description", "rationale", "recommendation",
              "title", "impact", "trend_value", "change", "note", "peer_reference")


def _walk_text(obj: Any, lang: str) -> Any:
    if isinstance(obj, str):
        return text(obj, lang)
    if isinstance(obj, list):
        return [_walk_text(x, lang) for x in obj]
    if isinstance(obj, dict):
        return {k: (_walk_text(v, lang) if k in _TEXT_KEYS or isinstance(v, (list, dict)) else v) for k, v in obj.items()}
    return obj


def content(c: dict[str, Any] | None, lang: str = "en") -> dict[str, Any] | None:
    """A display copy of a section JSON, formatted once. Charts, ids and references keep their raw values (charts are plotted from them)."""
    if not isinstance(c, dict):
        return c
    out = copy.deepcopy(c)
    for k in ("paragraphs", "insight_box", "diagnostic", "priority_actions", "top_recommendations", "advisory_recommendations", "footnotes"):
        if k in out and out[k] is not None:
            out[k] = _walk_text(out[k], lang)
    # kpi_highlights are formatted where the cards are drawn (they also come from code, not only from the model)
    for km in out.get("key_metrics") or []:
        if isinstance(km, dict) and "value" in km:
            km["value"] = cell(km["value"], lang)
    return out

"""Review notes printed INTO the report: which sections failed validation, why, and what the repair loop tried.

Without this the DOCX looked final even when sections were included with validation errors; the notes only
existed in the web timeline and the SNS e-mail. Text follows the report language (en / id).
"""

from __future__ import annotations

import re
from typing import Any

try:
    import display_numbers as _dn
except ImportError:  # pragma: no cover
    from _shared import display_numbers as _dn  # type: ignore

BAD = {"FAIL", "RETRY", "FAIL_NO_RETRY"}

TEXT = {
    "en": {
        "box_title": "NEEDS REVIEW BEFORE PUBLISHING",
        "box_intro": "This section did not pass automated validation and was included as a draft.",
        "values": "Figures that could not be traced to the source data",
        "tried": "Automatic repair tried",
        "stopped": "Stopped because",
        "missing_title": "NOT GENERATED",
        "missing_body": "This section could not be generated automatically and must be written manually before publishing.",
        "appendix": "Review Notes",
        "appendix_intro": ("Status of every section after automated validation. Sections marked 'Needs review' are included as drafts and "
                           "the detail column says what failed; figures in brackets could not be traced to the source data. For "
                           "'Passed with notes' the detail column lists the notes to check."),
        "headers": ["Section", "Status", "Detail", "Automatic repair"],
        "st_ok": "Passed", "st_warn": "Passed with notes", "st_review": "Needs review", "st_missing": "Not generated",
        "warn_repaired": "corrected by the automatic repair; check the corrected text",
        "none": "—",
        "pptx": "{n} of {total} sections need review before publishing. See the Review Notes appendix in the DOCX.",
        "pptx_ok": "All sections passed automated validation.",
    },
    "id": {
        "box_title": "PERLU DIREVIEW SEBELUM DIPUBLIKASIKAN",
        "box_intro": "Section ini tidak lolos validasi otomatis dan dimasukkan sebagai draf.",
        "values": "Angka yang tidak dapat ditelusuri ke data sumber",
        "tried": "Perbaikan otomatis yang sudah dicoba",
        "stopped": "Dihentikan karena",
        "missing_title": "TIDAK BERHASIL DIBUAT",
        "missing_body": "Section ini tidak berhasil dibuat secara otomatis dan perlu ditulis manual sebelum dipublikasikan.",
        "appendix": "Lampiran: Catatan Review",
        "appendix_intro": ("Status setiap section setelah validasi otomatis. Section berstatus 'Perlu review' dimasukkan sebagai draf dan "
                           "kolom detail menjelaskan apa yang gagal; angka dalam kurung tidak dapat ditelusuri ke data sumber. Untuk "
                           "'Lolos dengan catatan', kolom detail berisi catatan yang perlu dicek."),
        "headers": ["Section", "Status", "Detail", "Perbaikan otomatis"],
        "st_ok": "Lolos", "st_warn": "Lolos dengan catatan", "st_review": "Perlu review", "st_missing": "Tidak berhasil dibuat",
        "warn_repaired": "dikoreksi oleh perbaikan otomatis; cek teks yang dikoreksi",
        "none": "—",
        "pptx": "{n} dari {total} section perlu direview sebelum dipublikasikan. Lihat Lampiran Catatan Review di DOCX.",
        "pptx_ok": "Semua section lolos validasi otomatis.",
    },
}

# Plain-language reason per validation rule
RULE_TEXT = {
    "en": {
        "VAL-NUM-01": "contains figures that are not in the source data",
        "VAL-NUM-02": "source data inconsistency: natural gas + diesel does not equal Scope 1 (ETL problem)",
        "VAL-NUM-04": "a year-over-year change does not match the pre-computed value",
        "VAL-NUM-05": "an intensity value does not match the source",
        "VAL-NUM-06": "source data inconsistency: weighted financed emissions exceed gross (ETL problem)",
        "VAL-NUM-08": "a figure is presented as the total of Scope 1+2+3 but is not the computed total",
        "VAL-NUM-08v": "a figure is presented as the total of Scope 1+2+3 but is not the computed total (written: {shown} tCO₂e; computed total: {expected} tCO₂e)",
        "VAL-NUM-09": "the PCAF data quality score is described on the wrong scale (it is 1-5)",
        "VAL-NUM-10": "a year-over-year change is described in the wrong direction (increase vs decrease)",
        "VAL-PRH-02": "uses estimating or calculation language",
        "VAL-PRH-03": "contains a URL or an unverified external source",
        "VAL-PRH-04": "uses first-person wording",
        "VAL-PRH-05": "uses marketing language",
        "VAL-STR": "the section structure is incomplete",
        "VAL-STR-01": "the generated output is not a valid section (no readable content)",
        "VAL-STR-02": "required parts are missing: {parts}",
        "VAL-STR-05": "some parts have the wrong format: {parts}",
        "VAL-STR-06": "the data table is missing (required for a quantitative section)",
        "VAL-STR-07": "a table has rows with the wrong number of columns",
        "VAL-STR-08": "the key metrics are missing (required for a quantitative section)",
    },
    "id": {
        "VAL-NUM-01": "memuat angka yang tidak ada di data sumber",
        "VAL-NUM-02": "data sumber tidak konsisten: gas alam + solar tidak sama dengan Scope 1 (masalah ETL)",
        "VAL-NUM-04": "perubahan year-over-year tidak sama dengan nilai yang sudah dihitung",
        "VAL-NUM-05": "nilai intensitas tidak sama dengan data sumber",
        "VAL-NUM-06": "data sumber tidak konsisten: emisi terbobot lebih besar dari gross (masalah ETL)",
        "VAL-NUM-08": "ada angka yang disebut total Scope 1+2+3 tetapi bukan total yang dihitung",
        "VAL-NUM-08v": "ada angka yang disebut total Scope 1+2+3 tetapi bukan total yang dihitung (tertulis: {shown} tCO₂e; total yang dihitung: {expected} tCO₂e)",
        "VAL-NUM-09": "skor kualitas data PCAF ditulis dengan skala yang salah (seharusnya 1-5)",
        "VAL-NUM-10": "perubahan year-over-year ditulis dengan arah yang salah (naik vs turun)",
        "VAL-PRH-02": "memakai bahasa estimasi atau perhitungan",
        "VAL-PRH-03": "memuat URL atau sumber eksternal yang tidak terverifikasi",
        "VAL-PRH-04": "memakai sudut pandang orang pertama",
        "VAL-PRH-05": "memakai bahasa pemasaran",
        "VAL-STR": "struktur section tidak lengkap",
        "VAL-STR-01": "hasil yang dibuat bukan section yang valid (tidak ada isi yang terbaca)",
        "VAL-STR-02": "bagian wajib tidak ada: {parts}",
        "VAL-STR-05": "format beberapa bagian salah: {parts}",
        "VAL-STR-06": "tabel data tidak ada (wajib untuk section kuantitatif)",
        "VAL-STR-07": "ada tabel dengan jumlah kolom per baris yang tidak sama",
        "VAL-STR-08": "key metrics tidak ada (wajib untuk section kuantitatif)",
    },
}

# Notes behind "Passed with notes": validator warnings, in plain language
WARN_TEXT = {
    "en": {
        "VAL-STR-03": "the section id has an unexpected format",
        "VAL-STR-04": "some paragraphs are empty",
        "VAL-STR-09": "the data sources used are not listed",
        "VAL-STR-10": "fewer than two advisory recommendations",
        "VAL-NUM-03": "a percentage could not be matched to the source data{vals}",
        "VAL-NUM-07": "a table figure is not mentioned in the text{vals}",
        "VAL-PRH-03": "cites an outside source with 'according to'",
        "VAL-TIM-01": "an action timeline is already in the past{vals}",
        "_other": "validator note: {detail}",
    },
    "id": {
        "VAL-STR-03": "format id section tidak sesuai",
        "VAL-STR-04": "ada paragraf yang kosong",
        "VAL-STR-09": "sumber data yang dipakai tidak dicantumkan",
        "VAL-STR-10": "rekomendasi advisory kurang dari dua",
        "VAL-NUM-03": "ada persentase yang tidak dapat dicocokkan dengan data sumber{vals}",
        "VAL-NUM-07": "ada angka tabel yang tidak disebut di teks{vals}",
        "VAL-PRH-03": "mengutip sumber luar dengan 'according to'",
        "VAL-TIM-01": "ada timeline aksi yang sudah lewat{vals}",
        "_other": "catatan validator: {detail}",
    },
}

# Section parts named in VAL-STR-02 / VAL-STR-05, in reader terms
PART_TEXT = {
    "en": {"section_id": "section id", "title": "title", "paragraphs": "body text", "tables": "data tables", "key_metrics": "key metrics",
           "footnotes": "footnotes", "framework_references": "framework references", "data_sources_used": "data sources"},
    "id": {"section_id": "id section", "title": "judul", "paragraphs": "isi teks", "tables": "tabel data", "key_metrics": "key metrics",
           "footnotes": "catatan kaki", "framework_references": "referensi framework", "data_sources_used": "sumber data"},
}


def lang_of(value: Any) -> str:
    return "id" if str(value or "").lower() == "id" else "en"


def t(lang: str, key: str) -> str:
    return TEXT[lang_of(lang)][key]


def _fmt(v: Any) -> str:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    return str(v)


def assess(section_data: dict[str, Any] | None) -> dict[str, Any]:
    """Status of one included section: ok, warn or review, with reasons and the untraceable values."""
    if not section_data:
        return {"state": "missing", "reasons": [], "values": []}
    val = section_data.get("validation_result") or {}
    outcome = val.get("validation_outcome")
    status = section_data.get("status")
    rules: list[str] = []
    errors: list[dict[str, str]] = []
    for e in val.get("errors") or []:
        r = str(e.get("rule", ""))
        if r and r not in rules:
            rules.append(r)
        if r:
            errors.append({"rule": r, "detail": str(e.get("detail") or ""), "value": e.get("value"), "expected": e.get("expected")})
    warnings = [{"rule": str(w.get("rule", "")), "detail": str(w.get("detail") or "")} for w in val.get("warnings") or [] if w.get("rule")]
    values = [f.get("value") for f in ((val.get("numeric_results") or {}).get("failures") or []) if f.get("value") is not None]
    if outcome in BAD or (status == "INCLUDED_WITH_WARNINGS" and not outcome):
        state = "review"
    elif outcome == "WARN" or status == "INCLUDED_WITH_WARNINGS":
        state = "warn"
    else:
        state = "ok"
    return {"state": state, "rules": rules, "errors": errors, "warnings": warnings, "values": values}


_PARTS_RE = re.compile(r"'([a-z_]+)'")
_VALS_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?%?")


def _parts(lang: str, detail: str) -> str:
    names = PART_TEXT[lang_of(lang)]
    found = [names.get(k, k.replace("_", " ")) for k in _PARTS_RE.findall(detail or "")]
    return ", ".join(dict.fromkeys(found)) or ("unknown" if lang_of(lang) == "en" else "tidak diketahui")


def reasons(lang: str, rules: list[str], errors: list[dict[str, str]] | None = None) -> list[str]:
    """Plain-language reason per failed rule. With the validator's error details, structure problems name what is missing."""
    table = RULE_TEXT[lang_of(lang)]
    detail = {e["rule"]: e.get("detail", "") for e in (errors or [])}
    missing = set(_PARTS_RE.findall(detail.get("VAL-STR-02", "")))
    # "required parts are missing: key metrics" already says what VAL-STR-08 / VAL-STR-06 would repeat
    covered = {"VAL-STR-08"} if "key_metrics" in missing else set()
    covered |= {"VAL-STR-06"} if "tables" in missing else set()
    out: list[str] = []
    for r in rules:
        if r in covered:
            continue
        text = table.get(r) or (table["VAL-STR"] if r.startswith("VAL-STR") else r)
        if "{parts}" in text:
            text = text.format(parts=_parts(lang, detail.get(r, ""))) if r in detail else table["VAL-STR"]
        if r == "VAL-NUM-08":  # name the figure that was written and the computed total
            e8 = next((e for e in errors or [] if e.get("rule") == r), {})
            shown, expected = e8.get("value"), e8.get("expected")
            if shown is None:
                nums = re.findall(r"-?\d+(?:\.\d+)?", e8.get("detail", ""))
                shown, expected = (float(nums[0]), float(nums[1])) if len(nums) >= 2 else (None, None)
            if isinstance(shown, (int, float)) and isinstance(expected, (int, float)):
                # English grouping here; the document converts it to the report language once (display_numbers)
                text = table["VAL-NUM-08v"].format(shown=_dn.number(shown, "en"), expected=_dn.number(expected, "en"))
        if text not in out:
            out.append(text)
    return out


def notes(lang: str, warnings: list[dict[str, str]] | None) -> list[str]:
    """The notes behind 'Passed with notes' (validator warnings), with the figure concerned where there is one."""
    table = WARN_TEXT[lang_of(lang)]
    out: list[str] = []
    for w in warnings or []:
        r, d = w.get("rule", ""), w.get("detail", "")
        if r in table:
            vals = _VALS_RE.findall(d) if r in ("VAL-NUM-03", "VAL-NUM-07") else ([d.split(": ", 1)[-1]] if r == "VAL-TIM-01" and d else [])
            text = table[r].format(vals=f" ({vals[0]})" if vals else "")
        else:
            text = table["_other"].format(detail=d[:120] or r)
        if text not in out:
            out.append(text)
    return out


# The repair loop writes English labels and stop reasons; Indonesian reports translate the known ones
ID_TERMS = {
    "Corrected prompt, fast model": "prompt dikoreksi, model cepat",
    "Corrected prompt, stronger model": "prompt dikoreksi, model lebih kuat",
    "Only source numbers allowed, fast model": "hanya angka sumber, model cepat",
    "Only source numbers allowed, stronger model": "hanya angka sumber, model lebih kuat",
    "AI-written correction hint, stronger model": "petunjuk koreksi dari AI, model lebih kuat",
    "Short safe text, figures only in tables": "teks pendek aman, angka hanya di tabel",
    "the repair budget for this run is used up": "budget perbaikan untuk run ini sudah habis",
    "the repair budget for this section is used up": "budget perbaikan untuk section ini sudah habis",
    "every applicable strategy has been tried": "semua strategi yang relevan sudah dicoba",
    "only source-data problems remain": "yang tersisa hanya masalah data sumber",
    "attempt ceiling reached": "batas jumlah percobaan tercapai",
    "the same untraceable numbers came back; they are not in the source data, so a person has to decide":
        "angka yang sama tetap muncul dan tidak ada di data sumber, jadi perlu keputusan manusia",
}


def _tr(lang: str, text: str) -> str:
    return ID_TERMS.get(text, text) if lang_of(lang) == "id" else text


def repair_line(lang: str, note: dict[str, Any] | None) -> tuple[str, str]:
    """(tried, stopped) text from the healer's review note for this section, in the report language."""
    if not note:
        return "", ""
    tried = ", ".join(dict.fromkeys(_tr(lang, str(x)) for x in (note.get("tried") or []) if x))
    return tried, _tr(lang, str(note.get("stop_reason") or ""))


def pptx_line(lang: str, sections: list[dict[str, Any]], excluded: list[dict[str, Any]]) -> str:
    states = [assess(s)["state"] for s in sections]
    n = sum(1 for s in states if s == "review") + len(excluded)
    total = len(sections) + len(excluded)
    return t(lang, "pptx").format(n=n, total=total) if n else t(lang, "pptx_ok")


def fmt_values(values: list[Any], limit: int = 8) -> str:
    vals = [_fmt(v) for v in values[:limit]]
    return ", ".join(vals) + (" …" if len(values) > limit else "")

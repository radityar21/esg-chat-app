"""Review notes printed INTO the report: which sections failed validation, why, and what the repair loop tried.

Without this the DOCX looked final even when sections were included with validation errors; the notes only
existed in the web timeline and the SNS e-mail. Text follows the report language (en / id).
"""

from __future__ import annotations

from typing import Any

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
        "appendix_intro": ("Status of every section after automated validation. Sections marked 'Needs review' are included as drafts; "
                           "figures listed in the detail column could not be traced to the source data."),
        "headers": ["Section", "Status", "Detail", "Automatic repair"],
        "st_ok": "Passed", "st_warn": "Passed with notes", "st_review": "Needs review", "st_missing": "Not generated",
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
        "appendix_intro": ("Status setiap section setelah validasi otomatis. Section berstatus 'Perlu review' dimasukkan sebagai draf; "
                           "angka pada kolom detail tidak dapat ditelusuri ke data sumber."),
        "headers": ["Section", "Status", "Detail", "Perbaikan otomatis"],
        "st_ok": "Lolos", "st_warn": "Lolos dengan catatan", "st_review": "Perlu review", "st_missing": "Tidak berhasil dibuat",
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
        "VAL-NUM-09": "the PCAF data quality score is described on the wrong scale (it is 1-5)",
        "VAL-NUM-10": "a year-over-year change is described in the wrong direction (increase vs decrease)",
        "VAL-PRH-02": "uses estimating or calculation language",
        "VAL-PRH-03": "contains a URL or an unverified external source",
        "VAL-PRH-04": "uses first-person wording",
        "VAL-PRH-05": "uses marketing language",
        "VAL-STR": "the section structure is incomplete",
    },
    "id": {
        "VAL-NUM-01": "memuat angka yang tidak ada di data sumber",
        "VAL-NUM-02": "data sumber tidak konsisten: gas alam + solar tidak sama dengan Scope 1 (masalah ETL)",
        "VAL-NUM-04": "perubahan year-over-year tidak sama dengan nilai yang sudah dihitung",
        "VAL-NUM-05": "nilai intensitas tidak sama dengan data sumber",
        "VAL-NUM-06": "data sumber tidak konsisten: emisi terbobot lebih besar dari gross (masalah ETL)",
        "VAL-NUM-08": "ada angka yang disebut total Scope 1+2+3 tetapi bukan total yang dihitung",
        "VAL-NUM-09": "skor kualitas data PCAF ditulis dengan skala yang salah (seharusnya 1-5)",
        "VAL-NUM-10": "perubahan year-over-year ditulis dengan arah yang salah (naik vs turun)",
        "VAL-PRH-02": "memakai bahasa estimasi atau perhitungan",
        "VAL-PRH-03": "memuat URL atau sumber eksternal yang tidak terverifikasi",
        "VAL-PRH-04": "memakai sudut pandang orang pertama",
        "VAL-PRH-05": "memakai bahasa pemasaran",
        "VAL-STR": "struktur section tidak lengkap",
    },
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
    for e in val.get("errors") or []:
        r = str(e.get("rule", ""))
        if r and r not in rules:
            rules.append(r)
    values = [f.get("value") for f in ((val.get("numeric_results") or {}).get("failures") or []) if f.get("value") is not None]
    if outcome in BAD or (status == "INCLUDED_WITH_WARNINGS" and not outcome):
        state = "review"
    elif outcome == "WARN" or status == "INCLUDED_WITH_WARNINGS":
        state = "warn"
    else:
        state = "ok"
    return {"state": state, "rules": rules, "values": values}


def reasons(lang: str, rules: list[str]) -> list[str]:
    table = RULE_TEXT[lang_of(lang)]
    out: list[str] = []
    for r in rules:
        text = table.get(r) or (table["VAL-STR"] if r.startswith("VAL-STR") else r)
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

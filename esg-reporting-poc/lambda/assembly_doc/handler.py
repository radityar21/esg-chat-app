"""
=============================================================================
Lambda #5: AssemblyDocFn — Phase 1 Upgrade
=============================================================================
Spec Reference: §8 (REQ-ASSY-01 to REQ-ASSY-14), SPEC-CHARTS, SPEC-STYLING,
                SPEC-MARKDOWN-PARSER

Purpose:
    Assembles validated section JSONs into a formatted DOCX report.
    CON-ASSY-01: Zero LLM invocations — deterministic assembly only.

Phase 1 Additions:
    - Waterfall, stacked_bar, bar_with_line chart types
    - Full markdown parser (headings, bold, italic, lists, blockquotes, HR)
    - Figure numbering (auto-increment)
    - Chart data validation (hybrid — cross-check vs source metrics)
    - Improved styling consistency (color palette from SPEC-STYLING)

Deployment:
    Runtime: Python 3.11, Memory: 2048 MB, Timeout: 300s
    Role: ESG-AssemblyDoc-ExecutionRole
    Layers: esg-python-docx:2, esg-matplotlib-layer:4
=============================================================================
"""

from __future__ import annotations

import gc
import json
import os
import re
import logging
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

import boto3
from docx import Document
from docx.shared import Pt, Cm, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# =============================================================================
# CONFIGURATION
# =============================================================================

ACCOUNT_ID: str = "061039769766"
DEFAULT_OUTPUT_BUCKET: str = f"esg-output-reports-{ACCOUNT_ID}"

# =============================================================================
# COLOR PALETTE (SPEC-STYLING §3)
# =============================================================================

COLORS = {
    "primary": RGBColor(0x1B, 0x3A, 0x6B),       # Dark navy
    "secondary": RGBColor(0x3D, 0x60, 0x94),     # Medium blue
    "tertiary": RGBColor(0x4A, 0x7A, 0xB5),      # Light blue
    "accent_bg": RGBColor(0xF2, 0xF6, 0xFA),     # Light blue-grey bg
    "positive": RGBColor(0x2E, 0x7D, 0x32),      # Green
    "negative": RGBColor(0xC6, 0x28, 0x28),      # Red
    "neutral": RGBColor(0x75, 0x75, 0x75),        # Grey
    "highlight": RGBColor(0xFF, 0x8F, 0x00),      # Amber
    "white": RGBColor(0xFF, 0xFF, 0xFF),
    "footer": RGBColor(0x80, 0x80, 0x80),
    "table_alt": RGBColor(0xF2, 0xF6, 0xFC),
}

# Hex versions for matplotlib
CHART_COLORS_HEX = {
    "primary": "#1B3A6B",
    "secondary": "#3D6094",
    "tertiary": "#4A7AB5",
    "accent": "#F2F6FA",
    "positive": "#2E7D32",
    "negative": "#C62828",
    "neutral": "#757575",
    "highlight": "#FF8F00",
    "scope1": "#1B3A6B",
    "scope2": "#3D6094",
    "scope3": "#4A7AB5",
}
PIE_COLORS = ["#1B3A6B", "#3D6094", "#4A7AB5", "#7BA7CC", "#A8CCE0", "#D4E6F1"]

# §8.1: Document styling
STYLE: dict[str, Any] = {
    "font_body": "Arial",
    "font_heading": "Arial",
    "font_size_body": 11,
    "font_size_h1": 18,
    "font_size_h2": 14,
    "font_size_h3": 12,
    "font_size_header_footer": 9,
    "font_size_table": 9,
    "font_size_footnote": 9,
    "font_size_framework_ref": 9,
    "page_width": Inches(8.27),
    "page_height": Inches(11.69),
    "margin": Cm(2.54),
    "line_spacing": 1.15,
    "spacing_after_body_pt": 8,
    "spacing_before_h1_pt": 24,
    "spacing_after_h1_pt": 12,
    "spacing_before_h2_pt": 18,
    "spacing_after_h2_pt": 8,
}

# REQ-ASSY-09: Section ordering per framework
SECTION_ORDER: dict[str, list[str]] = {
    "GRI_305": ["summary", "scope1", "scope2", "scope3_pcaf", "intensity", "reduction", "social"],
    "IFRS_S2": ["summary", "governance", "scope1", "scope2", "scope3_pcaf", "intensity", "targets", "social"],
    "CSRD_ESRS_E1": ["summary", "governance", "targets", "scope1", "scope2", "scope3_pcaf", "intensity", "reduction", "social", "double_materiality"],
    "OJK_PSPK": ["summary", "governance", "scope1", "scope2", "scope3_pcaf", "intensity", "reduction", "social"],
    "MULTI_FRAMEWORK": ["summary", "scope1", "scope2", "scope3_pcaf", "intensity", "reduction", "governance", "targets", "scenario", "social", "double_materiality"],
}

PAGE_BREAK_BEFORE: set[str] = {"summary", "scope1", "scope2", "scope3_pcaf", "social", "governance"}

# Unified report structure
DOCUMENT_STRUCTURE_UNIFIED = [
    {"type": "heading1", "text": "Environmental Performance"},
    {"type": "section", "ids": ["scope1_unified", "scope2_unified", "scope3_pcaf_unified", "intensity_unified", "reduction_unified"]},
    {"type": "heading1", "text": "Social Performance"},
    {"type": "section", "ids": ["social_unified"]},
    {"type": "heading1", "text": "Governance & Strategy"},
    {"type": "section", "ids": ["governance_unified", "targets_unified", "scenario_unified"]},
]

LEGACY_DOCUMENT_STRUCTURE: dict[str, list[dict]] = {
    "GRI_305": [
        {"type": "heading1", "text": "GHG Emissions Disclosures"},
        {"type": "sections", "ids": ["scope1", "scope2", "scope3_pcaf", "intensity", "reduction"]},
        {"type": "heading1", "text": "Social Disclosures"},
        {"type": "sections", "ids": ["social"]},
    ],
    "IFRS_S2": [
        {"type": "heading1", "text": "Governance & Strategy"},
        {"type": "sections", "ids": ["governance", "targets"]},
        {"type": "heading1", "text": "Climate-Related Metrics"},
        {"type": "sections", "ids": ["scope1", "scope2", "scope3_pcaf", "intensity"]},
        {"type": "heading1", "text": "Social Disclosures"},
        {"type": "sections", "ids": ["social"]},
    ],
    "CSRD_ESRS_E1": [
        {"type": "heading1", "text": "Governance & Transition Plan"},
        {"type": "sections", "ids": ["governance", "targets"]},
        {"type": "heading1", "text": "ESRS E1 Climate Change Disclosures"},
        {"type": "sections", "ids": ["scope1", "scope2", "scope3_pcaf", "intensity", "reduction"]},
        {"type": "heading1", "text": "Social Disclosures"},
        {"type": "sections", "ids": ["social"]},
    ],
    "OJK_PSPK": [
        {"type": "heading1", "text": "Tata Kelola Keberlanjutan"},
        {"type": "sections", "ids": ["governance"]},
        {"type": "heading1", "text": "Pengungkapan Emisi GRK"},
        {"type": "sections", "ids": ["scope1", "scope2", "scope3_pcaf", "intensity", "reduction"]},
        {"type": "heading1", "text": "Kinerja Sosial"},
        {"type": "sections", "ids": ["social"]},
    ],
}

s3_client = boto3.client("s3")

# Figure/Table counters (module-level, reset per invocation)
_figure_counter: int = 0
_table_counter: int = 0

# DATA INPUT of the run (Athena result incl. derived_metrics). Set per invocation. Every figure that assembly writes
# itself (KPI cards, OJK table, methodology factors, PPTX charts) comes from here, never from constants.
_DATA_INPUT: dict = {}
_DATA_DATE: str = ""
_VALIDATED = re.compile(r"((?:Validated|Divalidasi|Tervalidasi|Validasi)\s*:\s*)[^|\n]*", re.IGNORECASE)


def _provenance(text: str) -> str:
    """The 'Validated:' date of a DATA PROVENANCE footnote comes from the run, not from the model (it guessed dates)."""
    if not isinstance(text, str) or not _DATA_DATE or "PROVENANCE" not in text.upper():
        return text
    return _VALIDATED.sub(lambda m: f"{m.group(1)}{_DATA_DATE} ", text).replace("  |", " |").rstrip()

try:
    from report_metrics import build_derived, headline_kpis, pct_change
except ImportError:  # pragma: no cover - shared module is staged next to handler.py by build_all
    from _shared.report_metrics import build_derived, headline_kpis, pct_change  # type: ignore
try:
    from esg_domain import GWP, SCOPE1_FACTOR_SOURCES, SCOPE1_GAS_FACTORS
except ImportError:  # pragma: no cover
    from _shared.esg_domain import GWP, SCOPE1_FACTOR_SOURCES, SCOPE1_GAS_FACTORS  # type: ignore

NOT_SET = "Not set"
NOT_CAPTURED = "Not yet captured"
_PLACEHOLDER_ID = {"Not yet captured": "Belum tercatat", "Not set": "Belum ditetapkan"}  # shown in Indonesian reports

try:
    import review_notes as rv
except ImportError:  # pragma: no cover
    from _shared import review_notes as rv  # type: ignore
try:
    import display_numbers as dn
except ImportError:  # pragma: no cover
    from _shared import display_numbers as dn  # type: ignore

# Fixed document labels in the report language (the section text itself comes from the model in that language)
_LABELS_ID = {
    "Environmental Performance": "Kinerja Lingkungan", "Social Performance": "Kinerja Sosial", "Governance & Strategy": "Tata Kelola & Strategi",
    "GHG Emissions Disclosures": "Pengungkapan Emisi GRK", "Social Disclosures": "Pengungkapan Sosial",
    "Climate-Related Metrics": "Metrik Terkait Iklim", "Governance & Transition Plan": "Tata Kelola & Rencana Transisi",
    "ESRS E1 Climate Change Disclosures": "Pengungkapan ESRS E1 Perubahan Iklim", "Executive Summary": "Ringkasan Eksekutif",
    "Strategic Brief": "Ringkasan Strategis", "Detailed Performance Summary": "Ringkasan Kinerja Rinci",
    "Top Strategic Recommendations": "Rekomendasi Strategis Utama", "Framework references": "Referensi framework",
    "KEY INSIGHT": "INSIGHT UTAMA", "DIAGNOSTIC ANALYSIS": "ANALISIS DIAGNOSTIK", "Root Causes:": "Akar masalah:",
    "Risk Implications:": "Implikasi risiko:", "Priority Actions": "Aksi Prioritas", "Expected": "Dampak yang diharapkan",
    "Figure": "Gambar", "Table": "Tabel", "Source": "Sumber", "Page ": "Halaman ", "ESG Report": "Laporan ESG",
}
_LABELS_EN = {  # OJK layout headings are written in Indonesian; an English report shows them in English
    "Tata Kelola Keberlanjutan": "Sustainability Governance", "Pengungkapan Emisi GRK": "GHG Emissions Disclosures",
    "Kinerja Sosial": "Social Performance",
}


def _L(text: str) -> str:  # noqa: N802 - short on purpose, used inline in many add_run calls
    return (_LABELS_ID if _LANG == "id" else _LABELS_EN).get(text, text)
try:
    import report_catalog as _catalog
except ImportError:  # pragma: no cover
    try:
        from _shared import report_catalog as _catalog  # type: ignore
    except ImportError:
        _catalog = None

# Per invocation: sections that could not be generated, repair notes from the AgentCore loop, report language
_EXCLUDED: list = []
_REPAIR_NOTES: dict = {}
_LANG: str = "en"


def _tid_of(section_data: dict) -> str:
    tid = str(section_data.get("template_id") or "")
    if tid:
        return tid
    sid = str(section_data.get("section_id") or "").lower()
    return sid


def _label_for(tid: str) -> str:
    base = tid[:-8] if tid.endswith("_unified") else tid
    if _catalog is not None:
        meta = getattr(_catalog, "SECTIONS", {}).get(tid) or getattr(_catalog, "SECTIONS", {}).get(base)
        if meta and meta.get("label"):
            return meta["label"]
    return base.replace("_", " ").title()


def _note_for(section_data: dict) -> dict | None:
    tid = _tid_of(section_data)
    return _REPAIR_NOTES.get(tid) or next((v for k, v in _REPAIR_NOTES.items() if k and k in tid), None)


def _boxed(doc: Document, title: str, lines: list[str], bg: str = "FFEBEE") -> None:
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = table.rows[0].cells[0]
    _set_cell_shading(cell, bg)
    p = cell.paragraphs[0]
    r = p.add_run(f"⚠ {title}")
    r.font.size = Pt(9)
    r.font.bold = True
    r.font.color.rgb = COLORS["negative"]
    for line in lines:
        if line:
            q = cell.add_paragraph()
            rr = q.add_run(line)
            rr.font.size = Pt(9)
    doc.add_paragraph()


def _add_review_callout(doc: Document, section_data: dict) -> None:
    """Red box under the heading of a section that was included despite failing validation."""
    a = rv.assess(section_data)
    if a["state"] != "review":
        return
    lines = [rv.t(_LANG, "box_intro")]
    rs = rv.reasons(_LANG, a.get("rules") or [], a.get("errors"))
    if rs:
        lines.append("• " + "; ".join(rs) + ".")
    if a.get("values"):
        lines.append(f"• {rv.t(_LANG, 'values')}: {rv.fmt_values(a['values'])}")
    tried, stopped = rv.repair_line(_LANG, _note_for(section_data))
    if tried:
        lines.append(f"• {rv.t(_LANG, 'tried')}: {tried}.")
    if stopped:
        lines.append(f"• {rv.t(_LANG, 'stopped')}: {stopped}.")
    _boxed(doc, rv.t(_LANG, "box_title"), [dn.text(x, _LANG) for x in lines])


def _add_missing_section(doc: Document, tid: str, level: int = 2) -> None:
    h = doc.add_heading(_label_for(tid), level=level)
    _style_heading(h, level=level)
    _boxed(doc, rv.t(_LANG, "missing_title"), [rv.t(_LANG, "missing_body")])


def _excluded_ids() -> list[str]:
    return [str(e.get("template_id") or e.get("section_id") or "") for e in _EXCLUDED if (e.get("template_id") or e.get("section_id"))]


def _add_review_appendix(doc: Document, sections: list[dict]) -> None:
    """Appendix listing the review status of every section (included and not generated)."""
    rows = []
    for sd in sections:
        content = _load_section_content(sd) or {}
        a = rv.assess(sd)
        status = {"ok": rv.t(_LANG, "st_ok"), "warn": rv.t(_LANG, "st_warn"), "review": rv.t(_LANG, "st_review")}[a["state"]]
        if a["state"] == "review":
            detail = "; ".join(rv.reasons(_LANG, a.get("rules") or [], a.get("errors")))
        elif a["state"] == "warn":  # "Passed with notes": show the notes themselves
            detail = "; ".join(rv.notes(_LANG, a.get("warnings"))) or rv.t(_LANG, "warn_repaired")
        else:
            detail = rv.t(_LANG, "none")
        if a["state"] == "review" and a.get("values"):
            detail += f" ({rv.fmt_values(a['values'], 5)})"
        tried, stopped = rv.repair_line(_LANG, _note_for(sd))
        repair = "; ".join(x for x in (tried, stopped) if x) or rv.t(_LANG, "none")
        rows.append([str(content.get("title") or _label_for(_tid_of(sd))), status, detail, repair])
    for tid in _excluded_ids():
        tried, stopped = rv.repair_line(_LANG, _REPAIR_NOTES.get(tid))
        rows.append([_label_for(tid), rv.t(_LANG, "st_missing"), rv.t(_LANG, "missing_body"),
                     "; ".join(x for x in (tried, stopped) if x) or rv.t(_LANG, "none")])
    if not rows:
        return
    _page_break(doc)
    h = doc.add_heading(rv.t(_LANG, "appendix"), level=1)
    _style_heading(h, level=1)
    p = doc.add_paragraph(rv.t(_LANG, "appendix_intro"))
    _apply_paragraph_format(p)
    _add_esg_table(doc, {"caption": rv.t(_LANG, "appendix"), "headers": TEXT_HEADERS(_LANG), "rows": rows})


def TEXT_HEADERS(lang: str) -> list[str]:  # noqa: N802 - small accessor kept next to its only caller
    return list(rv.TEXT[rv.lang_of(lang)]["headers"])


def _detect_lang(sections: list[dict]) -> str:
    for sd in sections:
        content = _load_section_content(sd)
        if content:
            return rv.lang_of((content.get("metadata") or {}).get("language"))
    return "en"


def _derived() -> dict:
    d = _DATA_INPUT.get("derived_metrics")
    if isinstance(d, dict) and d:
        return d
    if _DATA_INPUT.get("ghg_summary"):
        return build_derived(_DATA_INPUT.get("ghg_summary"), _DATA_INPUT.get("prior_year_summary"))
    return {}


def _fmt_num(v, nd: int = 0) -> str:
    return NOT_CAPTURED if not isinstance(v, (int, float)) or isinstance(v, bool) else f"{v:,.{nd}f}"


def _fmt_change(cur, prior, pp: bool = False) -> str:
    if not isinstance(cur, (int, float)) or not isinstance(prior, (int, float)):
        return "—"
    if pp:
        return f"{cur - prior:+.2f}pp"
    ch = pct_change(cur, prior)
    return "—" if ch is None else f"{ch:+.2f}%"


# =============================================================================
# MARKDOWN PARSER (SPEC-MARKDOWN-PARSER)
# =============================================================================

_HEADING_PATTERN = re.compile(r'^(#{1,3})\s+(.+)$')
_BOLD_ITALIC_PATTERN = re.compile(r'\*\*\*(.+?)\*\*\*')
_BOLD_PATTERN = re.compile(r'\*\*(.+?)\*\*')
_ITALIC_PATTERN = re.compile(r'(?<!\*)\*([^*]+?)\*(?!\*)')
_BULLET_PATTERN = re.compile(r'^[\-\*•]\s+(.+)$')
_NUMBERED_PATTERN = re.compile(r'^\d+[\.\)]\s+(.+)$')
_BLOCKQUOTE_PATTERN = re.compile(r'^>\s*(.+)$')
_HR_PATTERN = re.compile(r'^-{3,}$')

_INLINE_PATTERNS = [
    ("bold_italic", re.compile(r'\*\*\*(.+?)\*\*\*')),
    ("bold", re.compile(r'\*\*(.+?)\*\*')),
    ("italic", re.compile(r'(?<!\*)\*([^*]+?)\*(?!\*)')),
]


def _tokenize_inline(text: str) -> list[tuple[str, str | None]]:
    """Tokenize text into (text, format_type) segments."""
    tokens = []
    remaining = text
    while remaining:
        earliest_match = None
        earliest_pos = len(remaining)
        earliest_format = None
        for fmt_name, pattern in _INLINE_PATTERNS:
            match = pattern.search(remaining)
            if match and match.start() < earliest_pos:
                earliest_match = match
                earliest_pos = match.start()
                earliest_format = fmt_name
        if earliest_match is None:
            tokens.append((remaining, None))
            break
        if earliest_pos > 0:
            tokens.append((remaining[:earliest_pos], None))
        tokens.append((earliest_match.group(1), earliest_format))
        remaining = remaining[earliest_match.end():]
    return tokens


def _add_formatted_paragraph(doc, text: str, style: str = "narrative") -> None:
    """Add paragraph with inline markdown formatting."""
    paragraph = doc.add_paragraph()
    _apply_paragraph_format(paragraph)
    tokens = _tokenize_inline(text)
    for token_text, token_format in tokens:
        run = paragraph.add_run(token_text)
        run.font.name = STYLE["font_body"]
        run.font.size = Pt(STYLE["font_size_body"])
        if token_format == "bold_italic":
            run.font.bold = True
            run.font.italic = True
        elif token_format == "bold":
            run.font.bold = True
        elif token_format == "italic":
            run.font.italic = True
        if style == "footnote":
            run.font.size = Pt(STYLE["font_size_footnote"])
            run.font.italic = True
            run.font.color.rgb = RGBColor(0x64, 0x64, 0x64)
        elif style == "methodology":
            run.font.italic = True


def _parse_markdown_to_docx(doc, markdown_text: str) -> None:
    """Master markdown parser — converts markdown text to DOCX elements."""
    lines = markdown_text.split('\n')
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        # Heading
        heading_match = _HEADING_PATTERN.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            text = heading_match.group(2).strip()
            h = doc.add_heading(text, level=min(level + 1, 3))  # ## → H3 (subsection)
            _style_heading(h, level=min(level + 1, 3))
            i += 1
            continue

        # Horizontal rule
        if _HR_PATTERN.match(stripped):
            _add_horizontal_rule(doc)
            i += 1
            continue

        # Blockquote
        bq_match = _BLOCKQUOTE_PATTERN.match(stripped)
        if bq_match:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.5)
            run = p.add_run(bq_match.group(1))
            run.font.italic = True
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            i += 1
            continue

        # Bullet list
        bullet_match = _BULLET_PATTERN.match(stripped)
        if bullet_match:
            p = doc.add_paragraph(style='List Bullet')
            tokens = _tokenize_inline(bullet_match.group(1))
            for token_text, token_format in tokens:
                run = p.add_run(token_text)
                run.font.name = STYLE["font_body"]
                run.font.size = Pt(STYLE["font_size_body"])
                if token_format == "bold":
                    run.font.bold = True
                elif token_format == "italic":
                    run.font.italic = True
            i += 1
            continue

        # Numbered list
        num_match = _NUMBERED_PATTERN.match(stripped)
        if num_match:
            p = doc.add_paragraph(style='List Number')
            tokens = _tokenize_inline(num_match.group(1))
            for token_text, token_format in tokens:
                run = p.add_run(token_text)
                run.font.name = STYLE["font_body"]
                run.font.size = Pt(STYLE["font_size_body"])
                if token_format == "bold":
                    run.font.bold = True
                elif token_format == "italic":
                    run.font.italic = True
            i += 1
            continue

        # Regular paragraph (group consecutive non-special lines)
        para_lines = []
        while i < len(lines):
            current = lines[i].strip()
            if not current:
                break
            if (_HEADING_PATTERN.match(current) or _HR_PATTERN.match(current) or
                _BULLET_PATTERN.match(current) or _NUMBERED_PATTERN.match(current) or
                _BLOCKQUOTE_PATTERN.match(current)):
                break
            para_lines.append(current)
            i += 1

        if para_lines:
            full_text = ' '.join(para_lines)
            _add_formatted_paragraph(doc, full_text)
            continue
        i += 1


# =============================================================================
# MAIN HANDLER
# =============================================================================

def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Assemble validated sections into DOCX and save to S3."""
    global _figure_counter, _table_counter
    _figure_counter = 0
    _table_counter = 0

    logger.info(f"AssemblyDocFn invoked: {len(event.get('sections', []))} sections")

    global _DATA_INPUT, _EXCLUDED, _REPAIR_NOTES, _LANG, _DATA_DATE
    _DATA_INPUT = event.get("data_input") if isinstance(event.get("data_input"), dict) else {}
    _EXCLUDED = [e for e in (event.get("excluded_sections") or []) if isinstance(e, dict)]
    _REPAIR_NOTES = event.get("review_notes") if isinstance(event.get("review_notes"), dict) else {}
    if not _DATA_INPUT:
        logger.warning("No data_input in the event: KPI cards fall back to the model output and data tables show 'Not yet captured'")

    sections: list[dict] = event["sections"]
    output_bucket: str = event.get("output_bucket", DEFAULT_OUTPUT_BUCKET)
    reporting_year: int = event["reporting_year"]
    bank_id: str = event.get("bank_id", "GENERIC_FI_001")
    framework: str = event.get("framework", "MULTI_FRAMEWORK")
    execution_id: str = event.get("execution_id", "local-test")

    ts_str = event.get("generation_timestamp")
    timestamp = datetime.fromisoformat(ts_str) if ts_str else datetime.now(timezone.utc)
    ts_short = timestamp.strftime("%Y%m%d_%H%M%S")
    # date printed as "Validated" in the provenance footnotes: when this run read the figures (athena_query), else today
    _DATA_DATE = str(_DATA_INPUT.get("data_as_of") or timestamp.strftime("%Y-%m-%d"))

    order = SECTION_ORDER.get(framework, SECTION_ORDER["MULTI_FRAMEWORK"])
    sections = _sort_sections(sections, order)
    _LANG = _detect_lang(sections)
    # a section that was excluded but later regenerated by the repair loop is not "missing"
    present = {_tid_of(s) for s in sections}
    _EXCLUDED = [e for e in _EXCLUDED if str(e.get("template_id") or e.get("section_id") or "") not in present]

    doc = Document()
    for section in doc.sections:
        section.page_width = STYLE["page_width"]
        section.page_height = STYLE["page_height"]
        section.top_margin = STYLE["margin"]
        section.bottom_margin = STYLE["margin"]
        section.left_margin = STYLE["margin"]
        section.right_margin = STYLE["margin"]
        section.different_first_page_header_footer = True

    _add_cover_page(doc, bank_id, framework, reporting_year, timestamp, execution_id)
    _add_toc(doc)

    # Header/Footer
    for section in doc.sections:
        header = section.header
        h_para = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
        h_para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        run = h_para.add_run(f"{bank_id} | Reporting Year {reporting_year}")
        run.font.name = STYLE["font_body"]
        run.font.size = Pt(STYLE["font_size_header_footer"])

        footer = section.footer
        f_para = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        f_para.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run_l = f_para.add_run(f"{_L('ESG Report')} {framework} {reporting_year}")
        run_l.font.name = STYLE["font_body"]
        run_l.font.size = Pt(STYLE["font_size_header_footer"])
        run_l.font.color.rgb = COLORS["footer"]
        f_para.add_run("\t\t")
        _add_page_number_field(f_para)

    # Assemble sections
    sections_assembled: int = 0
    is_unified = any("unified" in str(s.get("section_id", "")).lower() for s in sections)

    if is_unified:
        summary_data = next((s for s in sections if "summary" in str(s.get("section_id", "")).lower()), None)
        if summary_data:
            content = _load_section_content(summary_data)
            if content:
                _page_break(doc)
                sections_assembled += _render_executive_summary_2tier(doc, content, summary_data)
        elif any("summary" in x for x in _excluded_ids()):
            _page_break(doc)
            _add_missing_section(doc, "summary", level=1)

        for structure_item in DOCUMENT_STRUCTURE_UNIFIED:
            if structure_item["type"] == "heading1":
                if sections_assembled > 0:
                    _page_break(doc)
                heading = doc.add_heading(_L(structure_item["text"]), level=1)
                _style_heading(heading, level=1)
            elif structure_item["type"] == "section":
                for sec_id in structure_item["ids"]:
                    section_data = next(
                        (s for s in sections if sec_id in str(s.get("section_id", "")).lower()), None)
                    if section_data:
                        content = _load_section_content(section_data)
                        if content:
                            title = content.get("title", section_data.get("section_id", "Untitled"))
                            sub_heading = doc.add_heading(title, level=2)
                            _style_heading(sub_heading, level=2)
                            _add_review_callout(doc, section_data)
                            _render_section_content(doc, content, section_data)
                            sections_assembled += 1
                    elif sec_id in _excluded_ids():
                        _add_missing_section(doc, sec_id, level=2)
            # Memory cleanup every few sections
            if sections_assembled % 3 == 0:
                gc.collect()
    else:
        summary_data = next((s for s in sections if "summary" in str(s.get("section_id", "")).lower()), None)
        if summary_data:
            content = _load_section_content(summary_data)
            if content:
                _page_break(doc)
                sections_assembled += _render_executive_summary_2tier(doc, content, summary_data)

        legacy_structure = LEGACY_DOCUMENT_STRUCTURE.get(framework)
        if legacy_structure:
            for structure_item in legacy_structure:
                if structure_item["type"] == "heading1":
                    _page_break(doc)
                    heading = doc.add_heading(_L(structure_item["text"]), level=1)
                    _style_heading(heading, level=1)
                elif structure_item["type"] == "sections":
                    for sec_id in structure_item["ids"]:
                        section_data = next(
                            (s for s in sections if sec_id in str(s.get("section_id", "")).lower()
                             and "summary" not in str(s.get("section_id", "")).lower()), None)
                        if section_data:
                            content = _load_section_content(section_data)
                            if content:
                                title = content.get("title", section_data.get("section_id", "Untitled"))
                                sub_heading = doc.add_heading(title, level=2)
                                _style_heading(sub_heading, level=2)
                                _add_review_callout(doc, section_data)
                                _render_section_content(doc, content, section_data)
                                sections_assembled += 1
                        elif sec_id in _excluded_ids():
                            _add_missing_section(doc, sec_id, level=2)
        else:
            for section_data in sections:
                if "summary" in str(section_data.get("section_id", "")).lower():
                    continue
                content = _load_section_content(section_data)
                if not content:
                    continue
                sec_type = _extract_section_type(section_data.get("section_id", ""))
                if sec_type in PAGE_BREAK_BEFORE and sections_assembled > 0:
                    _page_break(doc)
                title = content.get("title", section_data.get("section_id", "Untitled"))
                heading = doc.add_heading(title, level=1)
                _style_heading(heading, level=1)
                _add_review_callout(doc, section_data)
                _render_section_content(doc, content, section_data)
                sections_assembled += 1
            for tid in _excluded_ids():
                _add_missing_section(doc, tid, level=1)

    if not is_unified and legacy_structure:
        # excluded sections that the legacy layout has no slot for
        slots = {i for item in legacy_structure if item["type"] == "sections" for i in item["ids"]}
        for tid in _excluded_ids():
            if tid not in slots and "summary" not in tid:
                _add_missing_section(doc, tid, level=1)
    if not is_unified and not summary_data and any("summary" in x for x in _excluded_ids()):
        _add_missing_section(doc, "summary", level=1)

    _add_review_appendix(doc, sections)
    _add_appendices(doc, sections, framework, reporting_year, bank_id)

    # Document properties
    props = doc.core_properties
    props.author = f"ESG Reporting System ({bank_id})"
    props.title = f"ESG Sustainability Report {reporting_year} - {framework}"
    props.subject = f"GHG Emissions Disclosure - {framework}"
    props.keywords = f"ESG, GHG, {framework}, {reporting_year}, PCAF, Scope1, Scope2, Scope3"
    props.comments = f"Generated by execution: {execution_id}"
    props.category = "ESG Sustainability Report"

    # Save + Upload
    filename = f"ESG_Report_{framework}_{reporting_year}_{ts_short}.docx"
    s3_key = f"reports/year={reporting_year}/{framework}/{filename}"
    tmp_path = f"/tmp/{filename}"

    _fill_toc(doc)
    doc.save(tmp_path)
    file_size_kb = round(os.path.getsize(tmp_path) / 1024, 1)

    s3_client.upload_file(
        Filename=tmp_path, Bucket=output_bucket, Key=s3_key,
        ExtraArgs={
            "ServerSideEncryption": "aws:kms",
            "Tagging": (
                f"esg:framework={framework}&esg:reporting_year={reporting_year}"
                f"&esg:bank_id={bank_id}&esg:execution_id={execution_id}"
                f"&esg:generated_at={timestamp.isoformat()}"
                f"&esg:sections_count={sections_assembled}&esg:file_size_kb={file_size_kb}"
                f"&esg:status=draft"
            ),
        },
    )

    s3_path = f"s3://{output_bucket}/{s3_key}"
    logger.info(f"✅ Report: {s3_path} ({file_size_kb} KB, {sections_assembled} sections, {_figure_counter} figures)")
    os.remove(tmp_path)

    # === PPTX Executive Summary Generation ===
    pptx_s3_path = ""
    try:
        pptx_s3_path = _generate_executive_pptx(
            sections=sections,
            output_bucket=output_bucket,
            reporting_year=reporting_year,
            framework=framework,
            bank_id=bank_id,
            execution_id=execution_id,
            timestamp=timestamp,
        )
        logger.info(f"✅ PPTX: {pptx_s3_path}")
    except Exception as e:
        logger.error(f"PPTX generation failed (non-blocking): {str(e)}")
        pptx_s3_path = ""

    return {
        "s3_path": s3_path,
        "s3_path_pptx": pptx_s3_path,
        "page_count": sections_assembled + 2,
        "file_size_kb": file_size_kb,
        "sections_assembled": sections_assembled,
        "figures_rendered": _figure_counter,
        "generation_timestamp": timestamp.isoformat(),
    }


# =============================================================================
# EXECUTIVE SUMMARY 2-TIER RENDERING (Phase 2)
# =============================================================================

def _render_executive_summary_2tier(doc: Document, content: dict, section_data: dict) -> int:
    """Render Executive Summary with 2-tier structure.

    Tier 1: C-Level Strategic Brief (KPIs, scorecard, charts, board actions)
    PAGE BREAK
    Tier 2: Detailed Performance Summary (tables, full narrative)

    Returns: 1 (sections_assembled count)
    """
    global _figure_counter, _table_counter
    content = dn.content(content, _LANG)

    paragraphs = content.get("paragraphs", [])
    tables = content.get("tables", [])
    charts = content.get("charts", [])

    # Find tier break marker
    tier_break_idx = None
    for i, para in enumerate(paragraphs):
        if "<<<TIER_BREAK>>>" in para.get("text", ""):
            tier_break_idx = i
            break

    # === TIER 0: Visual Dashboard (full-page infographic) ===
    heading = doc.add_heading(_L("Executive Summary"), level=1)
    _style_heading(heading, level=1)
    _add_review_callout(doc, section_data)

    if ENABLE_INFOGRAPHIC_PAGE:
        infographic_rendered = _render_exec_infographic(doc, content)
        if infographic_rendered:
            _page_break(doc)

    # === TIER 1: Strategic Narrative ===
    sub_h = doc.add_heading(_L("Strategic Brief"), level=2)
    _style_heading(sub_h, level=2)

    # KPI highlights (top of Tier 1): computed from DATA INPUT so every framework shows the same headline figures
    lang = str((content.get("metadata") or {}).get("language") or "en")
    kpi_highlights = headline_kpis(_DATA_INPUT, lang) or content.get("kpi_highlights", [])
    if kpi_highlights:
        _add_kpi_highlights(doc, kpi_highlights)

    # Tier 1 paragraphs (before TIER_BREAK)
    tier1_end = tier_break_idx if tier_break_idx is not None else len(paragraphs)
    for para in paragraphs[:tier1_end]:
        text = para.get("text", "").strip()
        if not text or "<<<TIER_BREAK>>>" in text:
            continue
        if text.startswith("⚡ PRIORITY ACTIONS:") or text.startswith("⚡"):
            # Parse priority actions from inline text
            lines = text.split("\n")
            actions = []
            for line in lines[1:]:  # Skip header line
                line = line.strip()
                if not line:
                    continue
                # Parse: "1. [High] Action text — rationale (timeline)"
                priority = "high"
                if "[High]" in line or "[high]" in line:
                    priority = "high"
                elif "[Medium]" in line or "[medium]" in line:
                    priority = "medium"
                elif "[Low]" in line or "[low]" in line:
                    priority = "low"
                # Clean up
                action_text = re.sub(r'^\d+[\.\)]\s*', '', line)
                action_text = re.sub(r'\[(High|Medium|Low|high|medium|low)\]\s*', '', action_text)
                if action_text:
                    actions.append({"action": action_text, "priority": priority, "timeline": ""})
            if actions:
                _add_priority_actions(doc, actions)
        elif text.startswith("⚠️ KEY INSIGHT:"):
            _add_insight_box(doc, {"headline": text.replace("⚠️ KEY INSIGHT:", "").strip(), "severity": "warning"})
        else:
            _parse_markdown_to_docx(doc, text)

    # Tier 1 tables (scorecard, risk matrix — tier=1). The ESG scorecard is computed here with fixed thresholds, so GRI,
    # IFRS and multi-framework reports rate the same data the same way; the model's own scorecard table is dropped.
    tier1_tables = [t for t in tables if t.get("tier") == 1 and not _is_scorecard(t)]
    score = _scorecard_table()
    if score:
        _table_counter += 1
        _add_esg_table(doc, score)
    for table_data in tier1_tables:
        _table_counter += 1
        _add_esg_table(doc, table_data)

    # Tier 1 charts (high-level overview)
    if charts:
        for chart_config in charts:
            _add_chart(doc, chart_config)

    # === PAGE BREAK between tiers ===
    if tier_break_idx is not None:
        _page_break(doc)

        # === TIER 2: Detailed Performance Summary ===
        sub_h2 = doc.add_heading(_L("Detailed Performance Summary"), level=2)
        _style_heading(sub_h2, level=2)

        # Tier 2 paragraphs (after TIER_BREAK)
        for para in paragraphs[tier_break_idx + 1:]:
            text = para.get("text", "").strip()
            if not text or "<<<TIER_BREAK>>>" in text:
                continue
            _parse_markdown_to_docx(doc, text)

        # Tier 2 tables (detailed performance — tier=2 or no tier specified)
        tier2_tables = [t for t in tables if t.get("tier", 2) == 2 and not (score and _is_scorecard(t))]
        for table_data in tier2_tables:
            _table_counter += 1
            _add_esg_table(doc, table_data)

    # Top recommendations
    top_recs = content.get("top_recommendations", [])
    if top_recs:
        doc.add_paragraph()
        p_header = doc.add_paragraph()
        run = p_header.add_run(_L("Top Strategic Recommendations"))
        run.font.bold = True
        run.font.size = Pt(STYLE["font_size_h3"])
        run.font.color.rgb = COLORS["secondary"]
        for rec in top_recs:
            _add_recommendation(doc, rec)

    # Framework references
    fw_refs = content.get("framework_references", [])
    if fw_refs:
        ref_text = _L("Framework references") + ": " + "; ".join(fw_refs)
        p = doc.add_paragraph()
        run = p.add_run(ref_text)
        run.font.size = Pt(STYLE["font_size_framework_ref"])
        run.font.italic = True
        run.font.color.rgb = COLORS["secondary"]

    # Footnotes
    footnotes = content.get("footnotes", [])
    if footnotes:
        _add_horizontal_rule(doc)
        for fn in footnotes:
            p = doc.add_paragraph(_provenance(fn))
            _style_paragraph_type(p, "footnote")

    logger.info(f"Executive Summary 2-tier rendered (tier_break at paragraph {tier_break_idx})")
    return 1


# =============================================================================
# EXECUTIVE SUMMARY INFOGRAPHIC PAGE (Option B — toggle via flag)
# =============================================================================

ENABLE_INFOGRAPHIC_PAGE: bool = False  # Disabled — executive visual lives in PPTX now


def _render_exec_infographic(doc: Document, content: dict) -> bool:
    """Render full-page matplotlib infographic dashboard for Executive Summary.

    Creates a single large figure with KPI cards + charts + metrics,
    embedded as one full-width image before the text content.

    Returns True if rendered, False if skipped (matplotlib unavailable or no data).
    """
    kpis = content.get("kpi_highlights", [])
    charts = content.get("charts", [])

    if not kpis and not charts:
        return False

    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        from matplotlib.gridspec import GridSpec
        import numpy as np
    except ImportError:
        return False

    # Figure: landscape format — executive dashboard style
    fig = plt.figure(figsize=(13.5, 7.8), facecolor='#FAFCFF')

    # === DARK NAVY HEADER BAND ===
    header_rect = mpatches.FancyBboxPatch((0, 0.88), 1, 0.12, transform=fig.transFigure,
                                            boxstyle="square", facecolor='#1B3A6B', edgecolor='none')
    fig.patches.append(header_rect)
    fig.text(0.04, 0.94, 'ESG Performance Dashboard', fontsize=20,
             fontweight='bold', ha='left', va='center', color='white')
    fig.text(0.04, 0.90, 'AI-Generated Executive Overview', fontsize=10,
             ha='left', va='center', color='#A8CCE0')
    fig.text(0.96, 0.92, 'FY2024', fontsize=14,
             fontweight='bold', ha='right', va='center', color='#FF8F00')

    gs = GridSpec(3, 4, figure=fig, hspace=0.45, wspace=0.35,
                  left=0.03, right=0.97, top=0.86, bottom=0.04)

    # === ROW 0: KPI Cards (colored gradient cards) ===
    kpi_bg_colors = ['#1B3A6B', '#2E7D32', '#E65100', '#4A148C']
    kpi_text_colors = ['white', 'white', 'white', 'white']
    kpi_accent = ['#4A7AB5', '#66BB6A', '#FF9800', '#9C27B0']

    for i, kpi in enumerate(kpis[:4]):
        ax = fig.add_subplot(gs[0, i])
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.axis('off')

        # Colored card background with subtle gradient effect
        bg_color = kpi_bg_colors[i % len(kpi_bg_colors)]
        card = mpatches.FancyBboxPatch((0.02, 0.02), 0.96, 0.96,
                                        boxstyle="round,pad=0.03",
                                        facecolor=bg_color, edgecolor='none',
                                        alpha=0.95)
        ax.add_patch(card)

        # Accent strip at top
        accent = mpatches.FancyBboxPatch((0.02, 0.85), 0.96, 0.13,
                                          boxstyle="round,pad=0.01",
                                          facecolor=kpi_accent[i % len(kpi_accent)],
                                          edgecolor='none', alpha=0.4)
        ax.add_patch(accent)

        # Value (large, bold)
        value_str = dn.compact(kpi.get("value", ""), _LANG)
        ax.text(0.5, 0.55, value_str, fontsize=22, fontweight='bold',
                ha='center', va='center', color='white')

        # Unit
        if kpi.get("unit"):
            ax.text(0.5, 0.33, kpi["unit"], fontsize=9, ha='center', va='center',
                    color='#D0D8E8')

        # Label (bottom)
        ax.text(0.5, 0.13, kpi.get("label", ""), fontsize=8, fontweight='bold',
                ha='center', va='center', color='#E0E8F0')

        # Trend badge (top right)
        if kpi.get("trend_value"):
            trend_color = '#FF5252' if kpi.get("trend") in ("up", "warning") else '#69F0AE'
            ax.text(0.85, 0.90, dn.text(kpi["trend_value"], _LANG), fontsize=9,
                    fontweight='bold', ha='center', va='center', color=trend_color,
                    bbox=dict(boxstyle='round,pad=0.2', facecolor='white', alpha=0.2, edgecolor='none'))

    # === ROW 1: Charts (2×2 grid with light bg panels) ===
    chart_data_list = []
    for chart in charts[:4]:
        data = chart.get("data", {})
        ctype = chart.get("chart_type", "")
        title = chart.get("title", "")
        if data:
            chart_data_list.append((ctype, data, title))

    chart_positions = [(1, slice(0, 2)), (1, slice(2, 4)), (2, slice(0, 2)), (2, slice(2, 4))]
    for idx in range(4):
        row, col = chart_positions[idx]
        ax = fig.add_subplot(gs[row, col])

        if idx < len(chart_data_list):
            # Light panel background
            ax.set_facecolor('#F0F4F8')
            _render_mini_chart(ax, chart_data_list[idx], np)
        else:
            # Empty slot — show placeholder with branding
            ax.set_facecolor('#F5F7FA')
            ax.axis('off')
            if idx == len(chart_data_list):
                # ESG Scorecard in empty slot
                ax.text(0.5, 0.85, "ESG Scorecard", fontsize=11, fontweight='bold',
                        ha='center', va='top', color=CHART_COLORS_HEX["primary"])
                tables = content.get("tables", [])
                scorecard_table = next((t for t in tables if "scorecard" in t.get("caption", "").lower()), None)
                if scorecard_table and scorecard_table.get("rows"):
                    for j, row_data in enumerate(scorecard_table["rows"][:3]):
                        y_pos = 0.6 - j * 0.22
                        dim = row_data[0] if len(row_data) > 0 else ""
                        rating = row_data[1] if len(row_data) > 1 else ""
                        driver = (row_data[2] if len(row_data) > 2 else "")[:35]
                        ax.text(0.1, y_pos, rating, fontsize=14, ha='left', va='center')
                        ax.text(0.25, y_pos, dim, fontsize=10, fontweight='bold',
                                ha='left', va='center', color='#333333')
                        ax.text(0.25, y_pos - 0.09, driver, fontsize=7,
                                ha='left', va='center', color='#666666')
            elif idx == len(chart_data_list) + 1:
                # Board Actions in empty slot
                ax.text(0.5, 0.88, "⚡ Board Actions", fontsize=11, fontweight='bold',
                        ha='center', va='top', color=CHART_COLORS_HEX["highlight"])
                # Amber background
                actions_bg = mpatches.FancyBboxPatch((0.03, 0.03), 0.94, 0.80,
                                                      boxstyle="round,pad=0.02",
                                                      facecolor='#FFF8E1', edgecolor='#FFB300',
                                                      linewidth=1.5, alpha=0.8)
                ax.add_patch(actions_bg)
                paragraphs = content.get("paragraphs", [])
                board_actions_text = []
                for para in paragraphs:
                    text = para.get("text", "")
                    if "PRIORITY ACTIONS" in text or text.startswith("⚡"):
                        lines = text.split("\n")
                        for line in lines[1:]:
                            line = line.strip()
                            if line and line[0:1].isdigit():
                                clean = re.sub(r'^\d+[\.\)]\s*', '', line)
                                clean = re.sub(r'\[(High|Medium|Low|high|medium|low)\]\s*', '', clean)
                                if clean:
                                    board_actions_text.append(clean[:55])
                for j, action in enumerate(board_actions_text[:3]):
                    y_pos = 0.62 - j * 0.2
                    ax.text(0.08, y_pos, f"●", fontsize=8, ha='left', va='center',
                            color=CHART_COLORS_HEX["primary"])
                    ax.text(0.14, y_pos, action, fontsize=8, ha='left', va='center',
                            color='#333333')
            else:
                ax.text(0.5, 0.5, "—", fontsize=14, ha='center', va='center', color='#CCC')

    # Save to buffer and embed
    buf = BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    buf.seek(0)

    # Add as full-width image
    doc.add_picture(buf, width=Inches(7.5))
    last_para = doc.paragraphs[-1]
    last_para.alignment = WD_ALIGN_PARAGRAPH.CENTER

    logger.info("INFOGRAPHIC: Executive Summary dashboard page rendered")
    return True


def _render_mini_chart(ax, chart_tuple: tuple, np) -> None:
    """Render a small chart in the infographic grid."""
    ctype, data, title = chart_tuple

    if ctype == "pie":
        labels = data.get("labels", data.get("categories", []))
        values = data.get("values", [])
        if not values and data.get("series"):
            values = data["series"][0].get("values", [])
        if labels and values and any(v > 0 for v in values):
            colors = data.get("colors", PIE_COLORS[:len(values)])
            ax.pie(values, labels=labels, autopct='%1.0f%%',
                   colors=colors[:len(values)], startangle=90,
                   textprops={'fontsize': 7})
        else:
            ax.axis('off')
            ax.text(0.5, 0.5, f"{title}\n(No data)", fontsize=8, ha='center', va='center', color='#999999')
            return
    elif ctype in ("bar", "grouped_bar", "stacked_bar"):
        categories = data.get("categories", data.get("x_labels", []))
        series = data.get("series", data.get("stacks", []))
        values_direct = data.get("values", [])
        # Handle case where LLM puts values directly (no series)
        if not series and values_direct and categories:
            series = [{"name": "", "values": values_direct}]
        if categories and series:
            x = np.arange(len(categories))
            if ctype == "stacked_bar" or data.get("stacks"):
                bottom = np.zeros(len(categories))
                colors = [CHART_COLORS_HEX["scope1"], CHART_COLORS_HEX["scope2"], CHART_COLORS_HEX["scope3"], CHART_COLORS_HEX["highlight"]]
                for i, s in enumerate(series[:4]):
                    vals = s.get("values", [])
                    if len(vals) < len(categories):
                        vals = vals + [0] * (len(categories) - len(vals))
                    ax.bar(x, vals[:len(categories)], bottom=bottom[:len(categories)],
                           label=s.get("name", ""), color=colors[i % len(colors)], width=0.5)
                    bottom[:len(categories)] += np.array(vals[:len(categories)])
                ax.legend(fontsize=6, loc='upper right')
            else:
                width = 0.8 / max(len(series), 1)
                colors = [CHART_COLORS_HEX["primary"], CHART_COLORS_HEX["secondary"], CHART_COLORS_HEX["tertiary"]]
                for i, s in enumerate(series[:3]):
                    offset = (i - len(series) / 2 + 0.5) * width
                    vals = s.get("values", [])
                    if len(vals) < len(categories):
                        vals = vals + [0] * (len(categories) - len(vals))
                    ax.bar(x + offset, vals[:len(categories)], width,
                           label=s.get("name", ""), color=colors[i % len(colors)])
                if len(series) > 1:
                    ax.legend(fontsize=6)
            ax.set_xticks(x)
            ax.set_xticklabels(categories, fontsize=7)
            ax.set_ylim(bottom=0)
        else:
            ax.axis('off')
            ax.text(0.5, 0.5, f"{title}\n(No data)", fontsize=8, ha='center', va='center', color='#999999')
            return
    elif ctype == "horizontal_bar":
        categories = data.get("categories", [])
        values = data.get("values", [])
        if not values and data.get("series"):
            values = data["series"][0].get("values", [])
        if categories and values:
            ax.barh(categories[:5], values[:5], color=CHART_COLORS_HEX["primary"])
            ax.tick_params(axis='y', labelsize=7)
        else:
            ax.axis('off')
            ax.text(0.5, 0.5, f"{title}\n(No data)", fontsize=8, ha='center', va='center', color='#999999')
            return
    else:
        # Unknown chart type — try as bar with values
        categories = data.get("categories", data.get("labels", data.get("x_labels", [])))
        values = data.get("values", [])
        if not values and data.get("series"):
            values = data["series"][0].get("values", [])
        if categories and values:
            x = np.arange(len(categories))
            ax.bar(x, values[:len(categories)], color=CHART_COLORS_HEX["primary"], width=0.5)
            ax.set_xticks(x)
            ax.set_xticklabels(categories, fontsize=7)
        else:
            ax.axis('off')
            ax.text(0.5, 0.5, f"{title}\n(No data)", fontsize=8, ha='center', va='center', color='#999999')
            return

    ax.set_title(title, fontsize=9, fontweight='bold', color=CHART_COLORS_HEX["primary"], pad=5)
    ax.tick_params(axis='both', labelsize=7)
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)


# =============================================================================
# SECTION CONTENT LOADING & RENDERING
# =============================================================================

def _load_section_content(section_data: dict) -> dict | None:
    """Load section content from S3 or inline."""
    section_result = section_data.get("section_result", {})
    content = section_data.get("content_json")

    s3_key = section_result.get("content_s3_key") or section_data.get("content_s3_key")
    s3_bucket = section_result.get("content_s3_bucket") or section_data.get("content_s3_bucket", DEFAULT_OUTPUT_BUCKET)

    if not content and s3_key:
        try:
            s3_resp = s3_client.get_object(Bucket=s3_bucket, Key=s3_key)
            content = json.loads(s3_resp["Body"].read().decode("utf-8"))
        except Exception as e:
            logger.warning(f"Failed to load section from S3: {s3_key} - {str(e)}")
            content = None

    if not content:
        content = section_result.get("content_json")

    return content


def _render_section_content(doc: Document, content: dict, section_data: dict) -> None:
    """Render full section content with insight layer, charts, markdown parsing."""
    global _figure_counter, _table_counter
    content = dn.content(content, _LANG)  # display format for numbers in the text (validation already ran on the raw text)

    # KPI Highlights
    kpi_highlights = content.get("kpi_highlights", [])
    if kpi_highlights:
        _add_kpi_highlights(doc, kpi_highlights)

    # Insight Box
    insight_box = content.get("insight_box")
    if insight_box and insight_box.get("headline"):
        _add_insight_box(doc, insight_box)

    # Paragraphs — with markdown parsing
    for para_data in content.get("paragraphs", []):
        text = para_data.get("text", "")
        if not text.strip():
            continue

        # Detect special advisory elements
        if text.startswith("⚠️ KEY INSIGHT:"):
            _add_insight_box(doc, {"headline": text.replace("⚠️ KEY INSIGHT:", "").strip(), "severity": "warning"})
            continue
        elif text.startswith("📊 DIAGNOSTIC ANALYSIS:"):
            _add_diagnostic_box(doc, text.replace("📊 DIAGNOSTIC ANALYSIS:", "").strip())
            continue
        elif text.startswith("⚡ PRIORITY ACTIONS:"):
            # Parse inline priority actions
            continue

        # Use markdown parser for regular text
        _parse_markdown_to_docx(doc, text)

    # Tables
    for table_data in content.get("tables", []):
        _table_counter += 1
        _add_esg_table(doc, table_data)

    # Charts (hybrid: use LLM-generated chart_data, validate if possible)
    charts_list = content.get("charts", [])
    if charts_list:
        for chart_config in charts_list:
            _add_chart(doc, chart_config)

    # Diagnostic
    diagnostic = content.get("diagnostic")
    if diagnostic and diagnostic.get("text"):
        _add_diagnostic_box(doc, diagnostic.get("text", ""), diagnostic.get("root_causes"), diagnostic.get("risk_implications"))

    # Priority Actions
    priority_actions = content.get("priority_actions", [])
    if priority_actions:
        _add_priority_actions(doc, priority_actions)

    # Top Recommendations (exec summary)
    top_recs = content.get("top_recommendations", [])
    if top_recs:
        doc.add_paragraph()
        p_header = doc.add_paragraph()
        run = p_header.add_run(_L("Top Strategic Recommendations"))
        run.font.bold = True
        run.font.size = Pt(STYLE["font_size_h3"])
        run.font.color.rgb = COLORS["secondary"]
        for rec in top_recs:
            _add_recommendation(doc, rec)

    # Framework references
    fw_refs = content.get("framework_references", [])
    if fw_refs:
        ref_text = _L("Framework references") + ": " + "; ".join(fw_refs)
        p = doc.add_paragraph()
        run = p.add_run(ref_text)
        run.font.size = Pt(STYLE["font_size_framework_ref"])
        run.font.italic = True
        run.font.color.rgb = COLORS["secondary"]

    # Footnotes
    footnotes = content.get("footnotes", [])
    if footnotes:
        _add_horizontal_rule(doc)
        for fn in footnotes:
            p = doc.add_paragraph(_provenance(fn))
            _style_paragraph_type(p, "footnote")

    # Memory cleanup
    gc.collect()


# =============================================================================
# CHART RENDERING (Phase 1: All chart types)
# =============================================================================

def _add_chart(doc: Document, chart_config: dict) -> None:
    """Generate chart from config and embed as PNG. Supports all chart types."""
    global _figure_counter
    title = chart_config.get("title", "Chart")
    chart_type = chart_config.get("chart_type", "bar")

    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as np

        # Apply global style
        plt.rcParams.update({
            'font.family': 'sans-serif',
            'font.sans-serif': ['Arial', 'DejaVu Sans'],
            'font.size': 9,
            'axes.titlesize': 11,
            'axes.titleweight': 'bold',
            'axes.spines.top': False,
            'axes.spines.right': False,
            'axes.grid': True,
            'grid.alpha': 0.3,
            'grid.linestyle': '--',
            'grid.color': '#CCCCCC',
        })

        data = chart_config.get("data", {})

        # Validate chart data exists before rendering
        has_data = False
        if chart_type == "pie":
            has_data = bool(data.get("labels")) and bool(data.get("values"))
        elif chart_type in ("bar", "grouped_bar"):
            has_data = bool(data.get("categories")) and bool(data.get("series"))
        elif chart_type == "horizontal_bar":
            has_data = (bool(data.get("categories")) and
                        (bool(data.get("series")) or bool(data.get("values"))))
        elif chart_type == "stacked_bar":
            has_data = (bool(data.get("x_labels") or data.get("categories")) and
                        bool(data.get("stacks") or data.get("series")))
        elif chart_type == "bar_with_line":
            has_data = bool(data.get("x_labels") or data.get("categories"))
        elif chart_type == "waterfall":
            has_data = bool(data.get("labels")) and bool(data.get("values"))
        else:
            has_data = bool(data)

        if not has_data:
            logger.warning(f"CHART_SKIP: '{title}' ({chart_type}) — no valid data, skipping")
            return

        fig, ax = plt.subplots(1, 1, figsize=(6.0, 4.0))

        if chart_type == "pie":
            _render_pie(ax, data)
        elif chart_type == "bar":
            _render_bar(ax, data, np)
        elif chart_type == "grouped_bar":
            _render_bar(ax, data, np)
        elif chart_type == "horizontal_bar":
            _render_horizontal_bar(ax, data)
        elif chart_type == "stacked_bar":
            _render_stacked_bar(ax, data, np)
        elif chart_type == "bar_with_line":
            _render_bar_with_line(ax, data, np, fig)
        elif chart_type == "waterfall":
            _render_waterfall(ax, data, np)
        else:
            # Fallback: try as bar
            _render_bar(ax, data, np)

        ax.set_title(title, fontsize=11, fontweight='bold', color=CHART_COLORS_HEX["primary"], pad=12)
        plt.tight_layout()

        buf = BytesIO()
        fig.savefig(buf, format='png', dpi=150, bbox_inches='tight', facecolor='white')
        plt.close(fig)
        buf.seek(0)

        doc.add_paragraph()
        doc.add_picture(buf, width=Inches(5.5))

        # Figure caption
        _figure_counter += 1
        cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = cap.add_run(f"{_L('Figure')} {_figure_counter}: {title}")
        run.font.size = Pt(9)
        run.font.italic = True
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

        # Insight caption (if provided)
        if chart_config.get("insight_caption"):
            cap2 = doc.add_paragraph()
            cap2.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run2 = cap2.add_run(chart_config["insight_caption"])
            run2.font.size = Pt(9)
            run2.font.italic = True
            run2.font.color.rgb = COLORS["neutral"]

        logger.info(f"CHART_RENDER: SUCCESS — Figure {_figure_counter}: '{title}' ({chart_type})")

    except ImportError as e:
        logger.error(f"CHART_RENDER: ImportError — {str(e)}")
    except Exception as e:
        logger.error(f"CHART_RENDER: {type(e).__name__}: {str(e)}")


def _render_pie(ax, data: dict) -> None:
    """Pie chart. Handles both labels/values format and series format."""
    labels = data.get("labels", [])
    values = data.get("values", [])

    # Fallback: if LLM used series format, extract from first series
    if not labels and data.get("series"):
        labels = data.get("categories", [])
        values = data["series"][0].get("values", []) if data["series"] else []
    # Fallback: if LLM used categories/values at top level
    if not labels and data.get("categories"):
        labels = data["categories"]

    colors = data.get("colors", PIE_COLORS[:len(values)])
    if not labels or not values or all(v == 0 for v in values):
        return
    wedges, texts, autotexts = ax.pie(
        values, labels=labels, autopct='%1.1f%%',
        colors=colors[:len(values)], startangle=90,
        textprops={'fontsize': 9})
    for autotext in autotexts:
        autotext.set_fontweight('bold')


def _render_bar(ax, data: dict, np) -> None:
    """Vertical bar / grouped bar."""
    categories = data.get("categories", [])
    series = data.get("series", [])
    if not categories or not series:
        return
    x = np.arange(len(categories))
    width = 0.8 / max(len(series), 1)
    colors = [CHART_COLORS_HEX["primary"], CHART_COLORS_HEX["secondary"],
              CHART_COLORS_HEX["tertiary"], CHART_COLORS_HEX["highlight"]]
    for i, s in enumerate(series):
        offset = (i - len(series) / 2 + 0.5) * width
        bar_color = s.get("color", colors[i % len(colors)])
        bars = ax.bar(x + offset, s["values"], width, label=s.get("name", ""), color=bar_color)
        # Value labels on top
        for bar in bars:
            height = bar.get_height()
            ax.annotate(f'{_format_chart_number(height, data.get("unit", ""))}',
                        xy=(bar.get_x() + bar.get_width() / 2, height),
                        xytext=(0, 3), textcoords="offset points",
                        ha='center', va='bottom', fontsize=8)
    ax.set_xticks(x)
    ax.set_xticklabels(categories, fontsize=9)
    if len(series) > 1:
        ax.legend(fontsize=8, loc='upper right')
    ax.set_ylim(bottom=0)


def _render_horizontal_bar(ax, data: dict) -> None:
    """Horizontal bar (sorted descending)."""
    categories = data.get("categories", [])
    series = data.get("series", [])
    if series:
        values = series[0].get("values", [])
        bar_color = series[0].get("color", CHART_COLORS_HEX["primary"])
    else:
        values = data.get("values", [])
        bar_color = CHART_COLORS_HEX["primary"]
    if not categories or not values:
        return
    # Truncate long labels
    labels = [c[:25] + "..." if len(c) > 25 else c for c in categories]
    ax.barh(labels, values, color=bar_color)
    for i, v in enumerate(values):
        ax.text(v, i, f' {_format_chart_number(v, data.get("unit", ""))}',
                va='center', fontsize=8)


def _render_stacked_bar(ax, data: dict, np) -> None:
    """Stacked bar chart."""
    x_labels = data.get("x_labels", data.get("categories", []))
    stacks = data.get("stacks", data.get("series", []))
    if not x_labels or not stacks:
        return
    x = np.arange(len(x_labels))
    bottom = np.zeros(len(x_labels))
    colors = [CHART_COLORS_HEX["scope1"], CHART_COLORS_HEX["scope2"],
              CHART_COLORS_HEX["scope3"], CHART_COLORS_HEX["highlight"]]
    for i, stack in enumerate(stacks):
        values = stack.get("values", [])
        color = stack.get("color", colors[i % len(colors)])
        ax.bar(x, values, bottom=bottom, label=stack.get("name", ""), color=color, width=0.6)
        bottom += np.array(values)
    # Total annotations
    for i, total in enumerate(bottom):
        ax.annotate(f'{_format_chart_number(total, data.get("unit", ""))}',
                    xy=(i, total), xytext=(0, 5), textcoords="offset points",
                    ha='center', fontsize=8, fontweight='bold')
    ax.set_xticks(x)
    ax.set_xticklabels(x_labels, fontsize=9)
    ax.legend(fontsize=8, loc='upper right')
    ax.set_ylim(bottom=0)


def _render_bar_with_line(ax, data: dict, np, fig) -> None:
    """Dual-axis: bar (left Y) + line (right Y)."""
    x_labels = data.get("x_labels", data.get("categories", []))
    bar_values = data.get("bar_values", [])
    line_values = data.get("line_values", [])
    if not x_labels:
        return
    x = np.arange(len(x_labels))
    # Bar on primary axis
    if bar_values:
        ax.bar(x, bar_values, color=CHART_COLORS_HEX["primary"], width=0.5,
               label=data.get("bar_label", data.get("bar_unit", "Absolute")))
        ax.set_ylabel(data.get("bar_unit", ""), fontsize=9)
        ax.set_ylim(bottom=0)
    # Line on secondary axis
    if line_values:
        ax2 = ax.twinx()
        ax2.plot(x, line_values, color=CHART_COLORS_HEX["highlight"], marker='o',
                 linewidth=2, label=data.get("line_label", data.get("line_unit", "Intensity")))
        ax2.set_ylabel(data.get("line_unit", ""), fontsize=9, color=CHART_COLORS_HEX["highlight"])
        ax2.tick_params(axis='y', labelcolor=CHART_COLORS_HEX["highlight"])
        # Value labels on line
        for i, v in enumerate(line_values):
            ax2.annotate(f'{v:.1f}', xy=(i, v), xytext=(0, 8),
                         textcoords="offset points", ha='center', fontsize=8,
                         color=CHART_COLORS_HEX["highlight"], fontweight='bold')
        ax2.spines['top'].set_visible(False)
    ax.set_xticks(x)
    ax.set_xticklabels(x_labels, fontsize=9)


def _render_waterfall(ax, data: dict, np) -> None:
    """Waterfall chart showing YoY emission changes decomposition."""
    labels = data.get("labels", [])
    values = data.get("values", [])
    types = data.get("types", [])
    if not labels or not values:
        return
    n = len(labels)
    # Compute running total and bar positions
    running = 0
    bottoms = []
    bar_values = []
    bar_colors = []
    for i in range(n):
        if types[i] == "total":
            bottoms.append(0)
            bar_values.append(values[i])
            bar_colors.append(CHART_COLORS_HEX["primary"])
            running = values[i]
        else:  # delta
            if values[i] >= 0:
                bottoms.append(running)
                bar_colors.append(CHART_COLORS_HEX["negative"])  # Increase = bad (red)
            else:
                bottoms.append(running + values[i])
                bar_colors.append(CHART_COLORS_HEX["positive"])  # Decrease = good (green)
            bar_values.append(abs(values[i]))
            running += values[i]

    x = np.arange(n)
    bars = ax.bar(x, bar_values, bottom=bottoms, color=bar_colors, width=0.6)

    # Connector lines
    for i in range(n - 1):
        top_current = bottoms[i] + bar_values[i]
        ax.plot([i + 0.3, i + 0.7], [top_current, top_current],
                color='#999999', linewidth=0.8, linestyle='--')

    # Value labels
    for i, bar in enumerate(bars):
        height = bar.get_height()
        y_pos = bottoms[i] + height
        prefix = "+" if types[i] == "delta" and values[i] > 0 else ""
        label = f"{prefix}{_format_chart_number(values[i], data.get('unit', ''))}"
        ax.annotate(label, xy=(i, y_pos), xytext=(0, 4),
                    textcoords="offset points", ha='center', fontsize=8, fontweight='bold')

    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=8, rotation=15, ha='right')
    ax.set_ylim(bottom=0)


def _format_chart_number(value, unit: str = "") -> str:
    """Format numbers for chart labels."""
    if value is None:
        return "N/A"
    try:
        value = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    elif abs(value) >= 1_000:
        return f"{value / 1_000:.1f}K"
    elif unit == "%":
        return f"{value:.1f}%"
    else:
        return f"{value:,.1f}"


# =============================================================================
# INSIGHT LAYER RENDERING
# =============================================================================

def _add_kpi_highlights(doc: Document, kpis: list[dict]) -> None:
    """Add KPI highlight boxes at top of section."""
    if not kpis:
        return
    num_kpis = min(len(kpis), 4)
    table = doc.add_table(rows=2, cols=num_kpis)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    for i, kpi in enumerate(kpis[:num_kpis]):
        # Value cell
        cell = table.rows[0].cells[i]
        _set_cell_shading(cell, "F2F6FA")
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(dn.compact(kpi.get("value", ""), _LANG))
        run.font.size = Pt(18)
        run.font.bold = True
        run.font.color.rgb = COLORS["primary"]
        if kpi.get("unit"):
            run_unit = p.add_run(f" {kpi['unit']}")
            run_unit.font.size = Pt(9)
            run_unit.font.color.rgb = COLORS["neutral"]
        if kpi.get("trend_value"):
            trend = kpi.get("trend", "")
            color = COLORS["negative"] if trend in ("up", "warning") else COLORS["positive"]
            run_trend = p.add_run(f"\n{dn.text(kpi['trend_value'], _LANG)}")
            run_trend.font.size = Pt(10)
            run_trend.font.bold = True
            run_trend.font.color.rgb = color

        # Label cell
        label_cell = table.rows[1].cells[i]
        _set_cell_shading(label_cell, "F2F6FA")
        lp = label_cell.paragraphs[0]
        lp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run_label = lp.add_run(dn.text(kpi.get("label", ""), _LANG))
        run_label.font.size = Pt(8)
        run_label.font.color.rgb = COLORS["neutral"]

    doc.add_paragraph()


def _add_insight_box(doc: Document, insight: dict | str) -> None:
    """Add styled insight box with severity-based coloring."""
    if isinstance(insight, str):
        insight = {"headline": insight, "severity": "warning"}
    severity = insight.get("severity", "info")

    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = table.rows[0].cells[0]

    bg_map = {"info": "E3F2FD", "warning": "FFF8E1", "critical": "FFEBEE", "positive": "E8F5E9"}
    icon_map = {"info": "💡", "warning": "⚠️", "critical": "🚨", "positive": "✅"}

    _set_cell_shading(cell, bg_map.get(severity, "FFF8E1"))

    p = cell.paragraphs[0]
    run_header = p.add_run(f"{icon_map.get(severity, '⚠️')} {_L('KEY INSIGHT')}")
    run_header.font.size = Pt(9)
    run_header.font.bold = True
    run_header.font.color.rgb = COLORS["highlight"]

    p2 = cell.add_paragraph()
    run_hl = p2.add_run(insight.get("headline", ""))
    run_hl.font.size = Pt(11)
    run_hl.font.bold = True

    if insight.get("body"):
        p3 = cell.add_paragraph()
        run_body = p3.add_run(insight["body"])
        run_body.font.size = Pt(10)

    doc.add_paragraph()


def _add_diagnostic_box(doc: Document, text: str, root_causes: list = None, risk_implications: list = None) -> None:
    """Add diagnostic analysis box with navy left-border styling."""
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = table.rows[0].cells[0]
    _set_cell_shading(cell, "F2F6FA")

    p = cell.paragraphs[0]
    run_header = p.add_run(f"📊 {_L('DIAGNOSTIC ANALYSIS')}")
    run_header.font.size = Pt(9)
    run_header.font.bold = True
    run_header.font.color.rgb = COLORS["primary"]

    p2 = cell.add_paragraph()
    run_body = p2.add_run(text)
    run_body.font.size = Pt(10)

    if root_causes:
        p_rc = cell.add_paragraph()
        run_rc = p_rc.add_run(_L("Root Causes:"))
        run_rc.font.bold = True
        run_rc.font.size = Pt(10)
        for cause in root_causes:
            p_c = cell.add_paragraph(f"• {cause}")
            for run in p_c.runs:
                run.font.size = Pt(9)

    if risk_implications:
        p_ri = cell.add_paragraph()
        run_ri = p_ri.add_run(_L("Risk Implications:"))
        run_ri.font.bold = True
        run_ri.font.size = Pt(10)
        for risk in risk_implications:
            p_r = cell.add_paragraph(f"• {risk}")
            for run in p_r.runs:
                run.font.size = Pt(9)

    doc.add_paragraph()


def _add_priority_actions(doc: Document, actions: list[dict]) -> None:
    """Add priority actions callout."""
    if not actions:
        return
    doc.add_paragraph()
    p_header = doc.add_paragraph()
    run = p_header.add_run(f"⚡ {_L('Priority Actions')}")
    run.font.bold = True
    run.font.size = Pt(STYLE["font_size_h3"])
    run.font.color.rgb = COLORS["positive"]

    for i, action in enumerate(actions, 1):
        priority_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(action.get("priority", "medium"), "⚪")
        p = doc.add_paragraph()
        run_action = p.add_run(f"{priority_icon} {i}. {action.get('action', '')}")
        run_action.font.bold = True
        run_action.font.size = Pt(STYLE["font_size_body"])
        if action.get("timeline"):
            run_tl = p.add_run(f" ({action['timeline']})")
            run_tl.font.size = Pt(STYLE["font_size_body"])
        if action.get("expected_impact"):
            p2 = doc.add_paragraph(f"    → {_L('Expected')}: {action['expected_impact']}")
            _apply_paragraph_format(p2)
        if action.get("peer_reference"):
            p3 = doc.add_paragraph(f"    → Ref: {action['peer_reference']}")
            _style_paragraph_type(p3, "footnote")

    doc.add_paragraph()


# =============================================================================
# TABLE STYLING (REQ-ASSY-03)
# =============================================================================

def _add_esg_table(doc: Document, table_data: dict[str, Any]) -> None:
    """Add ESG-styled table with navy header and alternating rows."""
    global _table_counter
    caption = table_data.get("caption", "")
    headers = table_data.get("headers", [])
    rows = table_data.get("rows", [])
    source_note = table_data.get("source_note", "")

    if not headers:
        return

    if caption:
        _table_counter += 1
        cap_p = doc.add_paragraph()
        run = cap_p.add_run(f"{_L('Table')} {_table_counter}: {caption}")
        run.font.bold = True
        run.font.size = Pt(10)
        run.font.name = STYLE["font_body"]

    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    # Header row
    for i, header in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = str(header)
        _set_cell_shading(cell, "1B3A6B")
        for run in cell.paragraphs[0].runs:
            run.font.bold = True
            run.font.size = Pt(STYLE["font_size_table"])
            run.font.name = STYLE["font_body"]
            run.font.color.rgb = COLORS["white"]

    # Data rows
    for row_idx, row_data in enumerate(rows):
        for col_idx, cell_value in enumerate(row_data):
            if col_idx >= len(headers):
                break
            cell = table.rows[row_idx + 1].cells[col_idx]
            str_val = str(cell_value) if cell_value is not None else ""
            if _LANG == "id" and str_val in _PLACEHOLDER_ID:
                cell_value = _PLACEHOLDER_ID[str_val]
            cell.text = dn.cell(cell_value, _LANG, keep=bool(table_data.get("keep_precision")))
            para = cell.paragraphs[0]
            if _is_numeric(str_val):
                para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            for run in para.runs:
                run.font.size = Pt(STYLE["font_size_table"])
                run.font.name = STYLE["font_body"]
            if row_idx % 2 == 1:
                _set_cell_shading(cell, "F2F6FC")

    if source_note:
        note_p = doc.add_paragraph()
        run = note_p.add_run(f"{_L('Source')}: {dn.text(source_note, _LANG)}")
        run.font.size = Pt(8)
        run.font.italic = True
        run.font.name = STYLE["font_body"]

    doc.add_paragraph()


# =============================================================================
# COVER PAGE, TOC, APPENDICES
# =============================================================================

def _t(en: str, id_text: str) -> str:
    """Fixed document text in the report language. Technical terms (Scope 1/2/3, tCO₂e, PCAF, GHG Protocol) stay English."""
    return id_text if _LANG == "id" else en


def _tx(text: str) -> str:
    """Code-written prose with numbers (factors, GWP values) in the report's number format."""
    return dn.text(text, _LANG, keep=True)


def _add_cover_page(doc: Document, bank_id: str, framework: str, year: int,
                    timestamp: datetime, execution_id: str) -> None:
    """Add formatted cover page."""
    doc.add_paragraph()
    p_logo = doc.add_paragraph(_t("[INSTITUTION LOGO]", "[LOGO INSTITUSI]"))
    p_logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in p_logo.runs:
        run.font.size = Pt(12)
        run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)

    doc.add_paragraph()
    doc.add_paragraph()

    title = doc.add_heading(_t("ESG Sustainability Report", "Laporan Keberlanjutan"), level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _style_heading(title, level=1)

    subtitle = doc.add_heading(_t(f"Reporting Year {year}", f"Tahun Pelaporan {year}"), level=2)
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _style_heading(subtitle, level=2)

    doc.add_paragraph()

    meta_items = [
        (_t("Institution", "Institusi"), bank_id),
        ("Framework", framework),
        (_t("Generated", "Dibuat"), timestamp.strftime("%Y-%m-%d %H:%M UTC")),
        ("Status", _t("DRAFT — Subject to Review", "DRAF — Menunggu Review")),
        (_t("Assurance Level", "Tingkat Asurans"), _t("None", "Tidak ada")),
    ]
    for label, value in meta_items:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(f"{label}: {value}")
        run.font.name = STYLE["font_body"]
        run.font.size = Pt(STYLE["font_size_body"])

    doc.add_paragraph()
    doc.add_paragraph()

    conf = doc.add_paragraph()
    conf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = conf.add_run(_t(
        "CONFIDENTIAL — This document is for internal review purposes only. Do not distribute without authorization.",
        "RAHASIA — Dokumen ini hanya untuk keperluan review internal. Dilarang disebarluaskan tanpa izin."))
    run.font.size = Pt(9)
    run.font.italic = True
    run.font.color.rgb = RGBColor(0x99, 0x33, 0x33)

    _page_break(doc)


_TOC_PARA = None  # paragraph holding the TOC field; filled with the real headings before saving


def _add_toc(doc: Document) -> None:
    """Table of Contents field. Its result is pre-filled with the document's headings (see _fill_toc), so the page is never
    empty; Word is asked to update fields on open, which adds the page numbers."""
    global _TOC_PARA
    toc_heading = doc.add_heading(_t("Table of Contents", "Daftar Isi"), level=1)
    _style_heading(toc_heading, level=1)
    _TOC_PARA = doc.add_paragraph()
    _page_break(doc)


def _fldchar(kind: str):
    el = OxmlElement("w:fldChar")
    el.set(qn("w:fldCharType"), kind)
    return el


def _fill_toc(doc: Document) -> None:
    """Write the TOC field: begin + instruction + separate, one paragraph per heading (level 1-2), then end."""
    if _TOC_PARA is None:
        return
    body = list(doc.paragraphs)
    try:
        start = next(i for i, p in enumerate(body) if p._p is _TOC_PARA._p)
    except StopIteration:
        return
    entries = []
    for p in body[start + 1:]:
        name = p.style.name if p.style is not None else ""
        if name in ("Heading 1", "Heading 2") and p.text.strip():
            entries.append((1 if name == "Heading 1" else 2, p.text.strip()))
    if not entries:
        entries = [(1, _t("Table of Contents", "Daftar Isi"))]
    first = _TOC_PARA
    r = first.add_run()
    r._r.append(_fldchar("begin"))
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = ' TOC \\o "1-2" \\h \\z \\u '
    r._r.append(instr)
    r._r.append(_fldchar("separate"))
    paras = [first]
    anchor = first
    for _ in entries[1:]:
        new_p = OxmlElement("w:p")
        anchor._p.addnext(new_p)
        from docx.text.paragraph import Paragraph
        anchor = Paragraph(new_p, first._parent)
        paras.append(anchor)
    for para, (level, text) in zip(paras, entries):
        para.paragraph_format.left_indent = Cm(0 if level == 1 else 0.8)
        para.paragraph_format.space_after = Pt(2)
        run = para.add_run(text)
        run.font.size = Pt(11 if level == 1 else 10)
        run.font.bold = level == 1
    end_run = paras[-1].add_run()
    end_run._r.append(_fldchar("end"))
    # ask Word to refresh fields (page numbers) when the file is opened
    settings = doc.settings.element
    if settings.find(qn("w:updateFields")) is None:
        upd = OxmlElement("w:updateFields")
        upd.set(qn("w:val"), "true")
        settings.append(upd)


def _page_break(doc: Document) -> None:
    """Page break that is never doubled: two breaks in a row produced an empty page (page 3 after the TOC)."""
    last = doc.element.body[-1] if len(doc.element.body) else None
    if last is not None and last.tag == qn("w:sectPr") and len(doc.element.body) > 1:
        last = doc.element.body[-2]
    if last is not None and last.tag == qn("w:p"):
        brs = last.findall(".//" + qn("w:br"))
        text = "".join(t.text or "" for t in last.iter(qn("w:t")))
        if any(b.get(qn("w:type")) == "page" for b in brs) and not text.strip():
            return
    doc.add_page_break()


def _rec_text(rec) -> str:
    if isinstance(rec, dict):
        return str(rec.get("action") or rec.get("recommendation") or rec.get("title") or "").strip()
    return str(rec or "").strip()


def _add_recommendation(doc: Document, rec) -> None:
    """A recommendation as readable text: the model sometimes returns objects {action, expected_impact, timeline, ...}."""
    if not isinstance(rec, dict):
        p = doc.add_paragraph(f"→ {rec}")
        _apply_paragraph_format(p)
        return
    id_ = _LANG == "id"
    labels = {"expected_impact": "Dampak" if id_ else "Impact", "timeline": "Waktu" if id_ else "Timeline",
              "peer_reference": "Referensi" if id_ else "Reference", "estimated_investment": "Investasi" if id_ else "Investment"}
    p = doc.add_paragraph()
    r = p.add_run(f"→ {_rec_text(rec)}")
    r.bold = True
    _apply_paragraph_format(p)
    for key, label in labels.items():
        if rec.get(key):
            q = doc.add_paragraph()
            q.paragraph_format.left_indent = Cm(0.6)
            q.paragraph_format.space_after = Pt(2)
            lr = q.add_run(f"{label}: ")
            lr.bold = True
            lr.font.size = Pt(9.5)
            vr = q.add_run(str(rec[key]))
            vr.font.size = Pt(9.5)

def _add_appendices(doc: Document, sections: list[dict], framework: str, reporting_year: int = 2024, bank_id: str = "GENERIC_FI_001") -> None:
    """Add comprehensive appendix sections (Phase 3). Text follows the report language; technical terms stay English."""
    t = _t

    # === APPENDIX A: Methodology & Calculation Approach ===
    _page_break(doc)
    h = doc.add_heading(t("Appendix A: Methodology & Calculation Approach", "Lampiran A: Metodologi & Pendekatan Perhitungan"), level=1)
    _style_heading(h, level=1)

    _add_formatted_paragraph(doc, "**" + t("A.1 Reporting Boundary & Consolidation", "A.1 Batas Pelaporan & Konsolidasi") + "**")
    _add_esg_table(doc, {
        "caption": t("Reporting Parameters", "Parameter Pelaporan"),
        "headers": ["Parameter", t("Value", "Nilai")],
        "rows": [
            [t("Consolidation Approach", "Pendekatan Konsolidasi"), t("Operational Control (per GHG Protocol)", "Kendali Operasional (sesuai GHG Protocol)")],
            [t("Organizational Boundary", "Batas Organisasi"), t("All facilities under operational control", "Seluruh fasilitas di bawah kendali operasional")],
            [t("Reporting Period", "Periode Pelaporan"), t("01 January – 31 December (annual)", "01 Januari – 31 Desember (tahunan)")],
            [t("Base Year", "Tahun Dasar"), t("2023 (first year of comprehensive GHG inventory)", "2023 (tahun pertama inventaris GRK yang komprehensif)")],
            [t("Recalculation Policy", "Kebijakan Penghitungan Ulang"),
             t("Triggered if structural changes affect >5% of total", "Dilakukan jika perubahan struktural memengaruhi >5% dari total")],
            [t("Standards Applied", "Standar yang Diterapkan"), t("GHG Protocol Corporate Standard (2015 Revised)", "GHG Protocol Corporate Standard (Revisi 2015)")],
            ["Financed Emissions", t("PCAF Global Standard Part A (2022 Revision)", "PCAF Global Standard Part A (Revisi 2022)")],
        ],
    })

    _add_formatted_paragraph(doc, "**" + t("A.2 Scope 1 — Direct Emissions", "A.2 Scope 1 — Emisi Langsung") + "**")
    p = doc.add_paragraph(_tx(t(
        "Scope 1 covers stationary combustion (diesel generators, natural gas boilers) and "
        "mobile combustion (company fleet vehicles). Calculation method: fuel-based approach "
        "(activity data × emission factor). Emission factors sourced from UK DEFRA 2024/2025 "
        "conversion factors. GWP values from IPCC Sixth Assessment Report (AR6, 100-year): "
        "CO₂ = 1.0, CH₄ = 29.8, N₂O = 273.0.",
        "Scope 1 mencakup pembakaran stasioner (generator diesel, boiler gas alam) dan pembakaran bergerak "
        "(kendaraan operasional perusahaan). Metode perhitungan: pendekatan berbasis bahan bakar (data aktivitas × "
        "faktor emisi). Faktor emisi bersumber dari conversion factors UK DEFRA 2024/2025. Nilai GWP dari IPCC Sixth "
        "Assessment Report (AR6, 100 tahun): CO₂ = 1.0, CH₄ = 29.8, N₂O = 273.0.")))
    _apply_paragraph_format(p)

    _add_esg_table(doc, _scope1_factor_table())

    _add_formatted_paragraph(doc, "**" + t("A.3 Scope 2 — Indirect Emissions", "A.3 Scope 2 — Emisi Tidak Langsung") + "**")
    p = doc.add_paragraph(t(
        "Scope 2 covers purchased electricity. Dual reporting: location-based (grid emission factor "
        "of each facility's grid region) and market-based (contractual instruments). The table lists "
        "the grid emission factors the Scope 2 ETL applied in this reporting year. RECs are deducted "
        "from the market-based calculation only.",
        "Scope 2 mencakup listrik yang dibeli. Pelaporan ganda: location-based (faktor emisi grid di wilayah grid "
        "tiap fasilitas) dan market-based (instrumen kontraktual). Tabel berikut memuat faktor emisi grid yang "
        "diterapkan ETL Scope 2 pada tahun pelaporan ini. REC hanya dikurangkan pada perhitungan market-based."))
    _apply_paragraph_format(p)

    _add_esg_table(doc, _scope2_factor_table())

    _add_formatted_paragraph(doc, "**" + t("A.4 Scope 3 Category 15 — Financed Emissions (PCAF)",
                                           "A.4 Scope 3 Kategori 15 — Financed Emissions (PCAF)") + "**")
    p = doc.add_paragraph(_tx(t(
        "Financed emissions calculated per PCAF Global GHG Accounting Standard Part A (2022). "
        "Asset class: business loans and project finance. Attribution formula: "
        "Financed Emissions = Σ (Attribution Factor × Borrower Scope 1+2 Emissions). "
        "Attribution Factor = Outstanding Amount / (Total Equity + Total Debt). "
        "Capped at 1.0 per REQ-ETL-19.",
        "Financed emissions dihitung sesuai PCAF Global GHG Accounting Standard Part A (2022). Kelas aset: kredit "
        "usaha dan pembiayaan proyek. Rumus atribusi: Financed Emissions = Σ (Attribution Factor × emisi Scope 1+2 "
        "debitur). Attribution Factor = Outstanding Amount / (Total Ekuitas + Total Utang). Dibatasi maksimal 1.0 "
        "sesuai REQ-ETL-19.")))
    _apply_paragraph_format(p)

    _add_esg_table(doc, {
        "caption": t("PCAF Confidence Weighting Factors", "Faktor Bobot Keyakinan PCAF"),
        "headers": [t("PCAF Score", "Skor PCAF"), t("Description", "Deskripsi"), t("Confidence Factor", "Faktor Keyakinan"),
                    t("Uncertainty", "Ketidakpastian")],
        "keep_precision": True,
        "rows": [
            ["1.0", t("Verified (CDP/equivalent)", "Terverifikasi (CDP/setara)"), "1.00", "±5%"],
            ["1.5", t("Audited, unverified", "Diaudit, belum terverifikasi"), "0.95", "±10%"],
            ["2.0", t("Physical activity-based", "Berbasis aktivitas fisik"), "0.90", "±15%"],
            ["3.0", t("EEIO + revenue-based", "EEIO + berbasis pendapatan"), "0.75", "±25%"],
            ["4.0", t("EEIO + asset-based", "EEIO + berbasis aset"), "0.60", "±40%"],
            ["5.0", t("Sector-average proxy", "Proksi rata-rata sektor"), "0.45", "±55%"],
        ],
    })

    _add_formatted_paragraph(doc, "**" + t("A.5 Intensity Metrics", "A.5 Metrik Intensitas") + "**")
    _add_esg_table(doc, {
        "caption": t("Intensity Metric Definitions", "Definisi Metrik Intensitas"),
        "headers": [t("Metric", "Metrik"), t("Formula", "Rumus"), "Scope", t("Denominator Source", "Sumber Penyebut")],
        "rows": [
            [t("Revenue Intensity", "Intensitas Pendapatan"), t("Total Emissions / Revenue", "Total Emisi / Pendapatan"), "Scope 1+2+3",
             t("Audited financial statements", "Laporan keuangan yang telah diaudit")],
            [t("FTE Intensity", "Intensitas FTE"), t("Operational Emissions / FTE", "Emisi Operasional / FTE"),
             t("Scope 1+2 only", "Hanya Scope 1+2"), t("HR system headcount", "Data headcount sistem HR")],
        ],
    })

    # === APPENDIX B: Data Quality & Assurance ===
    _page_break(doc)
    h2 = doc.add_heading(t("Appendix B: Data Quality & Assurance Statement", "Lampiran B: Kualitas Data & Pernyataan Asurans"), level=1)
    _style_heading(h2, level=1)

    p = doc.add_paragraph(t(
        "Data quality is assessed using the PCAF data quality scoring framework (1-5) "
        "for financed emissions and GHG Protocol quality indicators for operational emissions. "
        "This report has NOT been subject to external assurance. Third-party limited assurance "
        "is recommended for future reporting cycles.",
        "Kualitas data dinilai dengan kerangka skor kualitas data PCAF (1-5) untuk financed emissions dan indikator "
        "kualitas GHG Protocol untuk emisi operasional. Laporan ini BELUM melalui asurans eksternal. Limited assurance "
        "oleh pihak ketiga direkomendasikan untuk siklus pelaporan berikutnya."))
    _apply_paragraph_format(p)

    _add_esg_table(doc, {
        "caption": t("Operational Data Quality Assessment", "Penilaian Kualitas Data Operasional"),
        "headers": [t("Quality Tier", "Tingkat Kualitas"), t("Criteria", "Kriteria"), t("Description", "Deskripsi")],
        "rows": [
            [t("1 (High)", "1 (Tinggi)"), t("0 imputed months", "0 bulan diimputasi"),
             t("Complete primary data from smart meters", "Data primer lengkap dari smart meter")],
            [t("2 (Good)", "2 (Baik)"), t("1-2 imputed months", "1-2 bulan diimputasi"),
             t("Minor gaps filled with facility-type avg", "Celah kecil diisi rata-rata tipe fasilitas")],
            [t("3 (Moderate)", "3 (Sedang)"), t("3-5 imputed months", "3-5 bulan diimputasi"),
             t("Significant estimation required", "Memerlukan estimasi yang signifikan")],
            [t("4 (Low)", "4 (Rendah)"), t("6+ imputed months", "6+ bulan diimputasi"),
             t("Majority estimated — improvement needed", "Sebagian besar diestimasi — perlu perbaikan")],
        ],
    })

    p2 = doc.add_paragraph(t(
        "Improvement Plan: Target 100% smart meter coverage across all facilities by Q4 2025. "
        "Monthly automated data ingestion via utility API integration in development.",
        "Rencana Perbaikan: target cakupan smart meter 100% di seluruh fasilitas pada Q4 2025. Ingesti data otomatis "
        "bulanan melalui integrasi API utilitas sedang dikembangkan."))
    _apply_paragraph_format(p2)

    # === APPENDIX C: Sector Classification ===
    _page_break(doc)
    h3 = doc.add_heading(t("Appendix C: Sector Classification & PCAF Mapping", "Lampiran C: Klasifikasi Sektor & Pemetaan PCAF"), level=1)
    _style_heading(h3, level=1)

    p = doc.add_paragraph(t(
        "Sector classification follows NACE Rev. 2 codes mapped to PCAF asset classes. "
        "All productive loans in the portfolio are classified into one of the sectors below.",
        "Klasifikasi sektor mengikuti kode NACE Rev. 2 yang dipetakan ke kelas aset PCAF. Seluruh kredit produktif "
        "dalam portofolio diklasifikasikan ke salah satu sektor di bawah ini."))
    _apply_paragraph_format(p)

    reports, eeio = t("Company Reports", "Laporan Perusahaan"), "EEIO (Exiobase)"
    _add_esg_table(doc, {
        "caption": t("PCAF Sector Classification", "Klasifikasi Sektor PCAF"),
        "headers": [t("NACE Code", "Kode NACE"), t("Sector", "Sektor"), t("PCAF Asset Class", "Kelas Aset PCAF"),
                    t("Emission Factor Source", "Sumber Faktor Emisi")],
        "rows": [  # PCAF asset class names are the standard's own terms
            ["B.06", t("Energy — Oil & Gas", "Energi — Minyak & Gas"), "Business Loans", "CDP / " + reports],
            ["C.23", t("Manufacturing — Cement", "Manufaktur — Semen"), "Business Loans", eeio],
            ["C.24", t("Manufacturing — Steel", "Manufaktur — Baja"), "Business Loans", eeio],
            ["C.10", t("Manufacturing — Food", "Manufaktur — Makanan"), "Business Loans", eeio],
            ["L.68", t("Real Estate — Commercial", "Real Estat — Komersial"), "Commercial Real Estate", "Building EPC"],
            ["L.68.2", t("Real Estate — Residential", "Real Estat — Residensial"), "Mortgages", "Building EPC"],
            ["H.49", t("Transportation — Road", "Transportasi — Darat"), "Business Loans", reports],
            ["A.01", t("Agriculture", "Pertanian"), "Business Loans", eeio],
            ["G.47", t("Retail Trade", "Perdagangan Eceran"), "Business Loans", eeio],
            ["K.64", t("Financial Services", "Jasa Keuangan"), "Business Loans", reports],
        ],
    })

    # === APPENDIX D: GRI Content Index ===
    if framework in ("GRI_305", "MULTI_FRAMEWORK"):
        _page_break(doc)
        h4 = doc.add_heading(t("Appendix D: GRI Content Index", "Lampiran D: Indeks Konten GRI"), level=1)
        _style_heading(h4, level=1)

        p = doc.add_paragraph(t(
            "This report has been prepared with reference to the GRI Standards (2021). "
            "GRI 102: Climate Change 2025 supersedes GRI 305 effective 1 January 2027.",
            "Laporan ini disusun dengan merujuk pada GRI Standards (2021). GRI 102: Climate Change 2025 menggantikan "
            "GRI 305 efektif 1 Januari 2027."))
        _apply_paragraph_format(p)

        done, partial = t("✅ Disclosed", "✅ Diungkapkan"), t("⚠️ Partial", "⚠️ Sebagian")
        social, appx_a, pcaf = t("Social", "Sosial"), t("Appendix A", "Lampiran A"), "PCAF / Scope 3"
        _add_esg_table(doc, {
            "caption": t("GRI Standards Content Index", "Indeks Konten GRI Standards"),
            "headers": [t("GRI Standard", "Standar GRI"), t("Disclosure", "Pengungkapan"), t("Section", "Bagian"), "Status"],
            "rows": [
                ["GRI 2-7", t("Employees", "Karyawan"), social, done],
                ["GRI 305-1", t("Direct (Scope 1) GHG emissions", "Emisi GRK langsung (Scope 1)"), "Scope 1", done],
                ["GRI 305-1a", t("Gross Scope 1 in tCO₂e", "Scope 1 gross dalam tCO₂e"), "Scope 1", done],
                ["GRI 305-1b", t("Gases included (CO₂, CH₄, N₂O)", "Gas yang dicakup (CO₂, CH₄, N₂O)"), "Scope 1", done],
                ["GRI 305-1e", t("Emission factors & GWP source", "Faktor emisi & sumber GWP"), appx_a, done],
                ["GRI 305-1f", t("Consolidation approach", "Pendekatan konsolidasi"), appx_a, done],
                ["GRI 305-1g", t("Standards used", "Standar yang digunakan"), appx_a, done],
                ["GRI 305-2", t("Energy indirect (Scope 2)", "Emisi tidak langsung energi (Scope 2)"), "Scope 2", done],
                ["GRI 305-2a", "Location-based + Market-based", "Scope 2", done],
                ["GRI 305-3", t("Other indirect (Scope 3)", "Emisi tidak langsung lain (Scope 3)"), pcaf, done],
                ["GRI 305-3a", t("Category 15: Investments (PCAF)", "Kategori 15: Investasi (PCAF)"), pcaf, done],
                ["GRI 305-4", t("GHG emissions intensity", "Intensitas emisi GRK"), t("Intensity", "Intensitas"), done],
                ["GRI 305-5", t("Reduction of GHG emissions", "Pengurangan emisi GRK"), t("Reduction", "Pengurangan"), partial],
                ["GRI 401-1", t("New hires and turnover", "Karyawan baru dan turnover"), social, done],
                ["GRI 404-1", t("Training hours per employee", "Jam pelatihan per karyawan"), social, done],
                ["GRI 405-1", t("Diversity of governance bodies", "Keberagaman badan tata kelola"), social, done],
                ["GRI 406-1", t("Discrimination incidents", "Insiden diskriminasi"), social, done],
            ],
            "source_note": t("GRI Standards 2021. Note: GRI 102 (2025) supersedes GRI 305 from 2027.",
                             "GRI Standards 2021. Catatan: GRI 102 (2025) menggantikan GRI 305 mulai 2027.")
        })

    # === APPENDIX E: Framework Disclosure Cross-Reference ===
    if framework == "MULTI_FRAMEWORK":
        _page_break(doc)
        h5 = doc.add_heading(t("Appendix E: Framework Disclosure Cross-Reference", "Lampiran E: Rujukan Silang Pengungkapan Framework"), level=1)
        _style_heading(h5, level=1)

        p = doc.add_paragraph(t(
            "This report simultaneously addresses requirements from four sustainability "
            "reporting frameworks. The table below maps report sections to specific "
            "disclosure requirements per framework.",
            "Laporan ini sekaligus memenuhi persyaratan empat framework pelaporan keberlanjutan. Tabel di bawah memetakan "
            "bagian laporan ke persyaratan pengungkapan tiap framework."))
        _apply_paragraph_format(p)

        na = t("N/A", "Tidak berlaku")
        _add_esg_table(doc, {
            "caption": t("Multi-Framework Disclosure Mapping", "Pemetaan Pengungkapan Multi-Framework"),
            "headers": [t("Report Section", "Bagian Laporan"), "GRI 305", "IFRS S2", "ESRS E1", "OJK PSPK"],
            "rows": [
                [t("Scope 1 Emissions", "Emisi Scope 1"), "305-1 (a-g)", "Para 29(a)(i)", "DR E1-6 §44", "Lampiran II.A.1"],
                [t("Scope 2 Emissions", "Emisi Scope 2"), "305-2 (a-e)", "Para 29(a)(ii)", "DR E1-6 §47-48", "Lampiran II.A.2"],
                ["Scope 3 / Financed", "305-3 (a-f)", "Para 29(a)(iv)", "DR E1-6 §51-54", "Lampiran II.A.3"],
                [t("Intensity", "Intensitas"), "305-4 (a-d)", "Para 29(b)", "DR E1-6 §55-56", "Lampiran II.B"],
                [t("Reduction Targets", "Target Pengurangan"), "305-5 (a-e)", "Para 33-36", "DR E1-4 §34-42", "Lampiran II.C"],
                [t("Governance", "Tata Kelola"), na, "Para 5-9", "ESRS 2 GOV-1", "Lampiran I"],
                [t("Transition Plan", "Rencana Transisi"), na, "Para 14-15", "DR E1-1 §14-19", "Lampiran III"],
                [t("Social Metrics", "Metrik Sosial"), "401/404/405/406", na, "ESRS S1", "Lampiran IV"],
            ],
            "source_note": t("Cross-reference per framework publication (GRI 2021, IFRS S2 2023, ESRS 2023, POJK 51/2017)",
                             "Rujukan silang sesuai publikasi tiap framework (GRI 2021, IFRS S2 2023, ESRS 2023, POJK 51/2017)")
        })

    # === APPENDIX F: Glossary ===
    _page_break(doc)
    h6 = doc.add_heading(t("Appendix F: Glossary of Terms & Abbreviations", "Lampiran F: Glosarium Istilah & Singkatan"), level=1)
    _style_heading(h6, level=1)

    _add_esg_table(doc, {
        "caption": t("Glossary", "Glosarium"),
        "headers": [t("Term / Abbreviation", "Istilah / Singkatan"), t("Definition", "Definisi")],
        "rows": [
            ["tCO₂e", t("Tonnes of carbon dioxide equivalent", "Ton setara karbon dioksida")],
            ["GHG", t("Greenhouse Gas", "Gas rumah kaca (GRK)")],
            ["GWP", t("Global Warming Potential (100-year, IPCC AR6)", "Global Warming Potential (100 tahun, IPCC AR6)")],
            ["PCAF", "Partnership for Carbon Accounting Financials"],
            ["SBTi", "Science Based Targets initiative"],
            ["NZBA", "Net-Zero Banking Alliance"],
            ["NDC", t("Nationally Determined Contribution (Paris Agreement)", "Nationally Determined Contribution (Persetujuan Paris)")],
            ["RECs", t("Renewable Energy Certificates", "Renewable Energy Certificates (sertifikat energi terbarukan)")],
            ["PPA", t("Power Purchase Agreement", "Power Purchase Agreement (perjanjian jual beli listrik)")],
            ["EF", t("Emission Factor", "Faktor emisi")],
            ["FTE", t("Full-Time Equivalent (headcount)", "Full-Time Equivalent (setara karyawan penuh waktu)")],
            ["YoY", t("Year-over-Year", "Year-over-Year (dibanding tahun sebelumnya)")],
            ["EEIO", "Environmentally Extended Input-Output (model)"],
            ["GRI", "Global Reporting Initiative"],
            ["IFRS S2", t("IFRS Sustainability Disclosure Standard S2 (Climate)", "IFRS Sustainability Disclosure Standard S2 (Iklim)")],
            ["ESRS E1", t("European Sustainability Reporting Standard E1 (Climate Change)",
                          "European Sustainability Reporting Standard E1 (Perubahan Iklim)")],
            ["CSRD", t("Corporate Sustainability Reporting Directive (EU)", "Corporate Sustainability Reporting Directive (Uni Eropa)")],
            ["OJK", t("Otoritas Jasa Keuangan (Financial Services Authority, Indonesia)", "Otoritas Jasa Keuangan")],
            ["POJK", t("Peraturan Otoritas Jasa Keuangan (OJK Regulation)", "Peraturan Otoritas Jasa Keuangan")],
            ["PSPK", t("Penerapan Keuangan Berkelanjutan (Sustainable Finance Implementation)", "Penerapan Keuangan Berkelanjutan")],
            ["PLN", t("Perusahaan Listrik Negara (State Electricity Company, Indonesia)", "Perusahaan Listrik Negara")],
            ["DJK-ESDM", t("Directorate General of Electricity, Ministry of Energy", "Direktorat Jenderal Ketenagalistrikan, Kementerian ESDM")],
        ],
        "source_note": t("Compiled from GHG Protocol, PCAF Standard, and regulatory publications",
                         "Dihimpun dari GHG Protocol, PCAF Standard, dan publikasi regulator")
    })

    # === OJK PSPK MANDATORY TABLE (Enhancement 1) ===
    if framework in ("OJK_PSPK", "MULTI_FRAMEWORK"):
        _page_break(doc)
        _render_ojk_pspk_table(doc, framework, reporting_year)

    # === MANAGEMENT SIGN-OFF (Enhancement 7) ===
    _page_break(doc)
    _render_management_signoff(doc, bank_id, reporting_year)


# Internal thresholds of the ESG scorecard (the same in every framework). GRI 305/404/405, IFRS S2, ESRS and POJK 51
# require disclosure of these figures but set no pass marks, so the platform uses its own and says so in the table.
SCORECARD_THRESHOLDS = {"emissions_yoy_pct": 3.0, "female_pct": 40.0, "training_hours": 30.0}


def _is_scorecard(table: dict) -> bool:
    cap = str(table.get("caption") or "").lower()
    return any(k in cap for k in ("scorecard", "kartu skor", "skor esg", "esg score"))


def _scorecard_table() -> dict | None:
    gs = _DATA_INPUT.get("ghg_summary") or {}
    if not gs:
        return None
    d = _derived()
    yoy = (d.get("yoy_pct") or {})
    hr = _DATA_INPUT.get("hr_metrics") or {}
    th = SCORECARD_THRESHOLDS
    id_ = _LANG == "id"
    G, Y, R, N = "🟢", "🟡", "🔴", "⚪"

    t_tot, t_int = yoy.get("total_tco2e"), yoy.get("intensity_tco2e_per_idr_bn")
    if isinstance(t_tot, (int, float)):
        env = G if t_tot < -th["emissions_yoy_pct"] else (R if t_tot > th["emissions_yoy_pct"] else Y)
        env_txt = (f"Total emisi {t_tot:+.2f}% YoY" if id_ else f"Total emissions {t_tot:+.2f}% YoY") + \
                  (f"; intensitas {t_int:+.2f}% YoY" if id_ and isinstance(t_int, (int, float)) else
                   f"; intensity {t_int:+.2f}% YoY" if isinstance(t_int, (int, float)) else "")
    else:
        env, env_txt = N, ("Belum dapat dinilai: perubahan emisi tahunan belum tersedia" if id_ else "Not assessed: year-over-year change not available")

    fem, trn = hr.get("fte_female_pct"), hr.get("training_hours_per_fte")
    if isinstance(fem, (int, float)) and isinstance(trn, (int, float)):
        ok = (fem >= th["female_pct"]) + (trn >= th["training_hours"])
        soc = G if ok == 2 else (Y if ok == 1 else R)
        soc_txt = (f"Perempuan {fem:.2f}% (ambang ≥{th['female_pct']:.0f}%); pelatihan {trn:g} jam/FTE (ambang ≥{th['training_hours']:.0f})" if id_ else
                   f"Women {fem:.2f}% (threshold ≥{th['female_pct']:.0f}%); training {trn:g} h/FTE (threshold ≥{th['training_hours']:.0f})")
    else:
        soc, soc_txt = N, ("Belum dapat dinilai: data SDM belum tersedia" if id_ else "Not assessed: HR data not available")

    gov = N
    gov_txt = ("Belum dapat dinilai: indikator tata kelola (komite ESG, kebijakan iklim, target iklim/SBTi) belum tercatat di data "
               "sumber. Lihat Data Alerts di ESG Data Hub." if id_ else
               "Not assessed: governance indicators (ESG committee, climate policy, climate targets/SBTi) are not recorded in the "
               "source data yet. See Data Alerts in the ESG Data Hub.")
    return {
        "caption": "Kartu Skor ESG" if id_ else "ESG Scorecard",
        "headers": ["Dimensi", "Rating", "Pendorong Utama"] if id_ else ["Dimension", "Rating", "Key Driver"],
        "rows": [["Lingkungan" if id_ else "Environmental", env, env_txt], ["Sosial" if id_ else "Social", soc, soc_txt],
                 ["Tata Kelola" if id_ else "Governance", gov, gov_txt]],
        "source_note": (f"Ambang internal platform, sama untuk semua framework: emisi turun >{th['emissions_yoy_pct']:g}% = 🟢, dalam "
                        f"±{th['emissions_yoy_pct']:g}% = 🟡, naik >{th['emissions_yoy_pct']:g}% = 🔴; sosial 🟢 jika kedua ambang terpenuhi, "
                        "🟡 jika satu. ⚪ = belum dapat dinilai karena data belum tersedia. GRI, IFRS S2, ESRS dan POJK 51 mewajibkan "
                        "pengungkapan, bukan ambang." if id_ else
                        f"Internal platform thresholds, identical in every framework: emissions down >{th['emissions_yoy_pct']:g}% = 🟢, within "
                        f"±{th['emissions_yoy_pct']:g}% = 🟡, up >{th['emissions_yoy_pct']:g}% = 🔴; social 🟢 when both thresholds are met, "
                        "🟡 when one is. ⚪ = not assessed, data not available. GRI, IFRS S2, ESRS and POJK 51 require disclosure, not thresholds."),
    }


def _scope1_factor_table() -> dict:
    """Scope 1 factors exactly as the Scope 1 Glue job applies them (shared constants in esg_domain)."""
    ng, dl = SCOPE1_GAS_FACTORS["natural_gas_per_gj"], SCOPE1_GAS_FACTORS["diesel_per_litre"]

    def f(v):  # plain decimals (0.0000097, not 9.7e-06)
        return f"{v:.8f}".rstrip("0").rstrip(".")
    return {
        "caption": _t("Scope 1 Emission Factors Applied", "Faktor Emisi Scope 1 yang Diterapkan"),
        "headers": [_t("Fuel Type", "Jenis Bahan Bakar"), _t("CO₂ Factor", "Faktor CO₂"), _t("CH₄ Factor", "Faktor CH₄"),
                    _t("N₂O Factor", "Faktor N₂O"), _t("Source", "Sumber")],
        "keep_precision": True,  # emission factors keep every decimal
        "rows": [
            [_t("Diesel", "Solar (diesel)"), f"{f(dl['CO2'])} kgCO₂/L", f"{f(dl['CH4'])} kgCH₄/L", f"{f(dl['N2O'])} kgN₂O/L",
             SCOPE1_FACTOR_SOURCES["diesel_per_litre"]],
            [_t("Natural Gas", "Gas Alam"), f"{f(ng['CO2'])} kgCO₂/GJ", f"{f(ng['CH4'])} kgCH₄/GJ", f"{f(ng['N2O'])} kgN₂O/GJ",
             SCOPE1_FACTOR_SOURCES["natural_gas_per_gj"]],
        ],
        "source_note": _tx(_t(f"Same factors as the Scope 1 ETL. CH₄ and N₂O converted with IPCC AR6 GWP100 (CH₄ = {GWP['CH4']}, N₂O = {GWP['N2O']}).",
                              f"Faktor yang sama dengan ETL Scope 1. CH₄ dan N₂O dikonversi dengan GWP100 IPCC AR6 (CH₄ = {GWP['CH4']}, "
                              f"N₂O = {GWP['N2O']}).")),
    }


def _scope2_factor_table() -> dict:
    """Grid factors the Scope 2 ETL applied (DATA INPUT derived_metrics.energy), not a fixed national factor."""
    energy = _derived().get("energy") or {}
    rows = []
    for g in energy.get("grid_emission_factors_applied") or []:
        region = str(g.get("grid_region") or "unknown").replace("_", " ").title()
        if _LANG == "id":
            region = {"National": "Nasional", "Unknown": "Tidak diketahui"}.get(region, region)
        ef = g.get("grid_ef_kgco2_per_kwh")
        rows.append([region, f"{ef:.4f}" if isinstance(ef, (int, float)) else NOT_CAPTURED, str(g.get("facility_count") or "—"),
                     "Scope 2 ETL (esg_curated.ghg_scope2)"])
    if not rows:
        rows = [["—", NOT_CAPTURED, "—", _t("Scope 2 ETL output not available for this run", "Output ETL Scope 2 tidak tersedia untuk run ini")]]
    return {"caption": _t("Scope 2 Grid Emission Factors Applied", "Faktor Emisi Grid Scope 2 yang Diterapkan"),
            "headers": [_t("Grid Region", "Wilayah Grid"), "EF (kgCO₂/kWh)", _t("Facilities", "Fasilitas"), _t("Source", "Sumber")],
            "keep_precision": True, "rows": rows}


def _ojk_rows(reporting_year: int) -> list[list[str]]:
    """OJK PSPK summary rows from DATA INPUT. Targets are not captured in the platform, so they read 'Not set'."""
    gs = _DATA_INPUT.get("ghg_summary") or {}
    py = _DATA_INPUT.get("prior_year_summary") or {}
    d = _derived()
    dp = d.get("prior_year") or {}
    hr = _DATA_INPUT.get("hr_metrics") or {}
    hrp = hr.get("prior_year") or {}
    en = d.get("energy") or {}

    def pct(v):
        return NOT_CAPTURED if not isinstance(v, (int, float)) or isinstance(v, bool) else f"{v:.2f}%"

    def row(no, label, unit, cur, prior, nd, pp=False, as_pct=False, change=None):
        f = pct if as_pct else (lambda v: _fmt_num(v, nd))
        ch = f"{change:+.2f}%" if isinstance(change, (int, float)) else _fmt_change(cur, prior, pp)
        return [str(no), label, unit, f(cur), f(prior) if prior is not None else "—", ch, NOT_SET, NOT_SET]

    yoy = d.get("yoy_pct") or {}

    return [
        row(1, "Total Emisi GRK (Scope 1 + 2 market + 3 Kat. 15)", "tCO₂e", d.get("total_tco2e"), dp.get("total_tco2e"), 3,
            change=yoy.get("total_tco2e")),  # same YoY as the KPI cards (ETL value)
        row(2, "Emisi GRK Langsung (Scope 1)", "tCO₂e", gs.get("scope1_tco2e"), py.get("scope1_tco2e"), 3),
        row(3, "Emisi Tidak Langsung Energi (Scope 2, market-based)", "tCO₂e", gs.get("scope2_market_tco2e"), py.get("scope2_market_tco2e"), 3),
        row(4, "Emisi Tidak Langsung Lain (Scope 3 Kat. 15, gross)", "tCO₂e", gs.get("scope3_cat15_gross_tco2e"), py.get("scope3_cat15_gross_tco2e"), 2),
        row(5, "Intensitas Emisi", "tCO₂e/IDR Bn", gs.get("intensity_tco2e_per_idr_bn"), py.get("intensity_tco2e_per_idr_bn"), 6),
        ["6", "Konsumsi Listrik", "MWh", _fmt_num(en.get("electricity_mwh"), 3), "—", "—", NOT_SET, NOT_SET],
        ["7", "Cakupan REC atas listrik", "%", pct(en.get("rec_share_of_electricity_pct")), "—", "—", NOT_SET, NOT_SET],
        row(8, "Jumlah Karyawan", "FTE", hr.get("fte_total"), hrp.get("fte_total"), 0),
        row(9, "Proporsi Perempuan", "%", hr.get("fte_female_pct"), hrp.get("fte_female_pct"), 2, pp=True, as_pct=True),
        row(10, "Perempuan di Manajemen", "%", hr.get("fte_management_female_pct"), hrp.get("fte_management_female_pct"), 2, pp=True, as_pct=True),
        row(11, "Rata-rata Jam Pelatihan", "jam/FTE", hr.get("training_hours_per_fte"), hrp.get("training_hours_per_fte"), 1),
        row(12, "Turnover Sukarela", "%", hr.get("voluntary_turnover_pct"), hrp.get("voluntary_turnover_pct"), 2, pp=True, as_pct=True),
        ["13", "Komite ESG", "Ya/Tidak", NOT_CAPTURED, "—", "—", NOT_SET, NOT_SET],
        ["14", "Kebijakan Iklim", "Ya/Tidak", NOT_CAPTURED, "—", "—", NOT_SET, NOT_SET],
        ["15", "Komitmen SBTi", "Status", NOT_CAPTURED, "—", "—", NOT_SET, NOT_SET],
    ]


def _render_ojk_pspk_table(doc: Document, framework: str, reporting_year: int) -> None:
    """Render OJK PSPK mandatory format sustainability performance table."""
    h = doc.add_heading("Lampiran: Ringkasan Kinerja Keberlanjutan", level=1)
    _style_heading(h, level=1)
    sub = doc.add_heading("(Format Pelaporan OJK PSPK — POJK 51/2017)", level=2)
    _style_heading(sub, level=2)

    p = doc.add_paragraph(
        "Disusun sesuai dengan POJK No. 51/POJK.03/2017 tentang Penerapan Keuangan "
        "Berkelanjutan bagi Lembaga Jasa Keuangan, Emiten, dan Perusahaan Publik.")
    _apply_paragraph_format(p)

    _add_esg_table(doc, {
        "caption": "Ringkasan Indikator Keberlanjutan",
        "headers": ["No.", "Indikator", "Satuan", f"FY{reporting_year}", f"FY{reporting_year-1}", "Perubahan", "Target", "Pencapaian"],
        "rows": _ojk_rows(reporting_year),
        "source_note": _t("POJK 51/2017 Lampiran. Figures from this run's DATA INPUT (Athena aggregated tables, derived totals, HR metrics); "
                          "total = Scope 1 + Scope 2 market-based + Scope 3 Cat 15 gross. Targets are not recorded in the platform yet.",
                          "POJK 51/2017 Lampiran. Angka dari DATA INPUT run ini (tabel agregat Athena, total turunan, metrik HR); "
                          "total = Scope 1 + Scope 2 market-based + Scope 3 Kat. 15 gross. Target belum tercatat di platform.")
    })


def _render_management_signoff(doc: Document, bank_id: str, reporting_year: int) -> None:
    """Render management statement and sign-off section."""
    t = _t
    h = doc.add_heading(t("Management Statement & Sign-off", "Pernyataan & Pengesahan Manajemen"), level=1)
    _style_heading(h, level=1)

    h2 = doc.add_heading(t("Statement of Responsibility", "Pernyataan Tanggung Jawab"), level=2)
    _style_heading(h2, level=2)
    p = doc.add_paragraph(t(
        f"The Board of Directors and Management of {bank_id} are responsible for the "
        f"preparation of this Sustainability Report for the financial year ended "
        f"31 December {reporting_year}. This report has been prepared in accordance with "
        f"the reporting frameworks stated herein and presents a balanced and reasonable "
        f"representation of the institution's environmental, social, and governance performance.",
        f"Direksi dan Manajemen {bank_id} bertanggung jawab atas penyusunan Laporan Keberlanjutan ini untuk tahun buku "
        f"yang berakhir pada 31 Desember {reporting_year}. Laporan ini disusun sesuai dengan framework pelaporan yang "
        f"disebutkan di dalamnya dan menyajikan gambaran yang seimbang dan wajar atas kinerja lingkungan, sosial, dan "
        f"tata kelola institusi."))
    _apply_paragraph_format(p)

    h3 = doc.add_heading(t("Internal Review Process", "Proses Review Internal"), level=2)
    _style_heading(h3, level=2)
    date = f"[DD/MM/{reporting_year + 1}]"
    completed = t("☐ Completed", "☐ Selesai")
    _add_esg_table(doc, {
        "caption": t("Review Process", "Proses Review"),
        "headers": [t("Review Stage", "Tahap Review"), t("Responsible Party", "Penanggung Jawab"), t("Date", "Tanggal"), "Status"],
        "rows": [
            [t("Data Collection", "Pengumpulan Data"), t("Sustainability Division", "Divisi Keberlanjutan"), date, completed],
            [t("Methodology Verification", "Verifikasi Metodologi"), t("Risk Management", "Manajemen Risiko"), date, completed],
            [t("Management Review", "Review Manajemen"), "Chief Sustainability Officer", date, completed],
            [t("Board Approval", "Persetujuan Direksi"), t("Board of Directors", "Direksi"), date, completed],
        ],
    })

    h4 = doc.add_heading(t("Assurance Status", "Status Asurans"), level=2)
    _style_heading(h4, level=2)
    p2 = doc.add_paragraph(t(
        "This report has NOT been subject to external assurance. The institution "
        "recommends obtaining limited assurance for Scope 1, 2, and 3 emissions data "
        f"in future reporting cycles (target: FY{reporting_year + 1}).",
        "Laporan ini BELUM melalui asurans eksternal. Institusi merekomendasikan limited assurance atas data emisi "
        f"Scope 1, 2, dan 3 pada siklus pelaporan berikutnya (target: FY{reporting_year + 1})."))
    _apply_paragraph_format(p2)

    h5 = doc.add_heading(t("Sign-off", "Pengesahan"), level=2)
    _style_heading(h5, level=2)
    name, sign = t("[Name]", "[Nama]"), t("[Signature]", "[Tanda tangan]")
    _add_esg_table(doc, {
        "headers": [t("Role", "Jabatan"), t("Name", "Nama"), t("Signature", "Tanda Tangan"), t("Date", "Tanggal")],
        "rows": [
            [t("President Director / CEO", "Direktur Utama / CEO"), name, sign, date],
            ["Chief Sustainability Officer", name, sign, date],
            [t("Head of Risk Management", "Kepala Manajemen Risiko"), name, sign, date],
        ],
    })


# =============================================================================
# STYLING HELPERS
# =============================================================================

def _style_heading(heading, level: int = 1) -> None:
    """Apply heading style."""
    heading.paragraph_format.keep_with_next = True
    if level == 1:
        heading.paragraph_format.space_before = Pt(STYLE["spacing_before_h1_pt"])
        heading.paragraph_format.space_after = Pt(STYLE["spacing_after_h1_pt"])
    elif level == 2:
        heading.paragraph_format.space_before = Pt(STYLE["spacing_before_h2_pt"])
        heading.paragraph_format.space_after = Pt(STYLE["spacing_after_h2_pt"])
    color_map = {1: COLORS["primary"], 2: COLORS["secondary"], 3: COLORS["tertiary"]}
    size_map = {1: STYLE["font_size_h1"], 2: STYLE["font_size_h2"], 3: STYLE["font_size_h3"]}
    for run in heading.runs:
        run.font.name = STYLE["font_heading"]
        run.font.bold = True
        run.font.size = Pt(size_map.get(level, 12))
        run.font.color.rgb = color_map.get(level, COLORS["tertiary"])


def _apply_paragraph_format(para) -> None:
    """Apply standard body paragraph formatting."""
    para.paragraph_format.space_after = Pt(STYLE["spacing_after_body_pt"])
    para.paragraph_format.line_spacing = STYLE["line_spacing"]


def _style_paragraph_type(para, para_type: str = "narrative") -> None:
    """Apply paragraph styling by type."""
    _apply_paragraph_format(para)
    for run in para.runs:
        run.font.name = STYLE["font_body"]
        run.font.size = Pt(STYLE["font_size_body"])
        if para_type == "footnote":
            run.font.size = Pt(STYLE["font_size_footnote"])
            run.font.italic = True
            run.font.color.rgb = RGBColor(0x64, 0x64, 0x64)
        elif para_type == "methodology":
            run.font.italic = True


def _set_cell_shading(cell, color_hex: str) -> None:
    """Apply background color to table cell."""
    tc = cell._tc
    tcPr = tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color_hex)
    shading.set(qn("w:val"), "clear")
    tcPr.append(shading)


def _add_horizontal_rule(doc: Document) -> None:
    """Add horizontal rule."""
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(4)
    pPr = p._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "CCCCCC")
    pBdr.append(bottom)
    pPr.append(pBdr)


def _add_page_number_field(paragraph) -> None:
    """Add Page X of Y field."""
    run = paragraph.add_run(_L("Page "))
    run.font.size = Pt(STYLE["font_size_header_footer"])
    run.font.color.rgb = COLORS["footer"]

    fld1 = OxmlElement("w:fldChar")
    fld1.set(qn("w:fldCharType"), "begin")
    instr1 = OxmlElement("w:instrText")
    instr1.set(qn("xml:space"), "preserve")
    instr1.text = " PAGE "
    fld2 = OxmlElement("w:fldChar")
    fld2.set(qn("w:fldCharType"), "end")
    run2 = paragraph.add_run()
    run2._r.append(fld1)
    run2._r.append(instr1)
    run2._r.append(fld2)
    run2.font.size = Pt(STYLE["font_size_header_footer"])
    run2.font.color.rgb = COLORS["footer"]

    run3 = paragraph.add_run(" of ")
    run3.font.size = Pt(STYLE["font_size_header_footer"])
    run3.font.color.rgb = COLORS["footer"]

    fld3 = OxmlElement("w:fldChar")
    fld3.set(qn("w:fldCharType"), "begin")
    instr2 = OxmlElement("w:instrText")
    instr2.set(qn("xml:space"), "preserve")
    instr2.text = " NUMPAGES "
    fld4 = OxmlElement("w:fldChar")
    fld4.set(qn("w:fldCharType"), "end")
    run4 = paragraph.add_run()
    run4._r.append(fld3)
    run4._r.append(instr2)
    run4._r.append(fld4)
    run4.font.size = Pt(STYLE["font_size_header_footer"])
    run4.font.color.rgb = COLORS["footer"]


# =============================================================================
# UTILITIES
# =============================================================================

def _sort_sections(sections: list[dict], order: list[str]) -> list[dict]:
    """Sort sections by framework-defined order."""
    order_map = {s: i for i, s in enumerate(order)}
    return sorted(sections, key=lambda s: order_map.get(_extract_section_type(s.get("section_id", "")), 999))


def _extract_section_type(section_id: str) -> str:
    """Extract section type from section_id."""
    sid = section_id.lower()
    if "scenario" in sid: return "scenario"
    if "unified" in sid:
        if "scope1" in sid: return "scope1"
        if "scope2" in sid: return "scope2"
        if "pcaf" in sid or "scope3" in sid: return "scope3_pcaf"
        if "intensity" in sid: return "intensity"
        if "reduction" in sid: return "reduction"
        if "social" in sid: return "social"
        if "governance" in sid: return "governance"
        if "targets" in sid: return "targets"
    if "scope1" in sid or "_s1_" in sid: return "scope1"
    if "scope2" in sid or "_s2_" in sid: return "scope2"
    if "pcaf" in sid or "scope3" in sid or "_s3_" in sid: return "scope3_pcaf"
    if "intensity" in sid: return "intensity"
    if "social" in sid: return "social"
    if "reduction" in sid or "305-5" in sid: return "reduction"
    if "summary" in sid: return "summary"
    if "gov" in sid: return "governance"
    if "target" in sid: return "targets"
    if "materiality" in sid: return "double_materiality"
    return "unknown"


def _is_numeric(val: str) -> bool:
    """Check if string value is numeric."""
    try:
        float(val.replace(",", "").replace("%", ""))
        return True
    except (ValueError, AttributeError):
        return False


# =============================================================================
# PPTX EXECUTIVE SUMMARY GENERATION
# =============================================================================



def _generate_executive_pptx(
    sections: list[dict], output_bucket: str, reporting_year: int,
    framework: str, bank_id: str, execution_id: str, timestamp: datetime
) -> str:
    """Generate PPTX executive summary.

    Board briefing (7 slides) for every framework, generated by lambda/_shared/exec_deck.py.
    """
    try:
        from pptx import Presentation as PptxPresentation
        from pptx.util import Inches as PptxInches, Pt as PptxPt
        from pptx.dml.color import RGBColor as PptxColor
        from pptx.enum.text import PP_ALIGN
        from pptx.enum.shapes import MSO_SHAPE
    except ImportError:
        logger.error("python-pptx not available in Lambda layer")
        return ""

    # Load all section content
    all_content = {}
    for section_data in sections:
        content = _load_section_content(section_data)
        if content:
            section_id = section_data.get("section_id", "")
            all_content[section_id] = content

    # Get summary content
    summary_content = None
    for sid, content in all_content.items():
        if "summary" in sid.lower():
            summary_content = content
            break

    ts_short = timestamp.strftime("%Y%m%d_%H%M%S")
    pptx_filename = f"ESG_Performance_Dashboard_{framework}_{reporting_year}_{ts_short}.pptx"
    pptx_s3_key = f"reports/year={reporting_year}/{framework}/{pptx_filename}"
    pptx_tmp_path = f"/tmp/{pptx_filename}"

    # One executive deck for every framework, built from DATA INPUT (no S3 template)
    try:
        import exec_deck
    except ImportError:  # pragma: no cover
        from _shared import exec_deck  # type: ignore
    score = _scorecard_table() or {}
    sc = {}
    for key, row in zip(("env", "soc", "gov"), score.get("rows") or []):
        sc[key] = (row[1], row[2])
    acts = [{"action": t, "timeline": tl, "impact": _action_impact(all_content, t)} for t, tl in _report_actions(all_content, 4)]
    review = []
    for sd in sections:
        c = _load_section_content(sd) or {}
        st = rv.assess(sd)["state"]
        review.append((str(c.get("title") or _label_for(_tid_of(sd))), "review" if st == "review" else "ok"))
    review += [(_label_for(t), "missing") for t in _excluded_ids()]
    prs = exec_deck.build(_DATA_INPUT, all_content, framework=framework, reporting_year=reporting_year, bank_id=bank_id,
                          language=_LANG, scorecard=sc, review=review, actions=acts, derived=_derived)
    pptx_filename = f"ESG_Board_Briefing_{framework}_{reporting_year}_{ts_short}.pptx"
    pptx_s3_key = f"reports/year={reporting_year}/{framework}/{pptx_filename}"
    pptx_tmp_path = f"/tmp/{pptx_filename}"

    prs.save(pptx_tmp_path)
    s3_client.upload_file(
        Filename=pptx_tmp_path, Bucket=output_bucket, Key=pptx_s3_key,
        ExtraArgs={"ContentType": "application/vnd.openxmlformats-officedocument.presentationml.presentation"},
    )
    os.remove(pptx_tmp_path)

    return f"s3://{output_bucket}/{pptx_s3_key}"


def _action_impact(all_content: dict, action: str) -> str:
    for content in all_content.values():
        for key in ("priority_actions", "advisory_recommendations"):
            for a in content.get(key) or []:
                if isinstance(a, dict) and str(a.get("action") or "").strip() == action:
                    return str(a.get("expected_impact") or "")
    return ""


def _report_actions(all_content: dict, limit: int = 9) -> list[tuple[str, str]]:
    """(action, timeline) pairs from the sections' priority_actions / advisory_recommendations, in report order."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for content in all_content.values():
        for key in ("priority_actions", "advisory_recommendations"):
            for a in content.get(key) or []:
                if not isinstance(a, dict):
                    continue
                text = str(a.get("action") or "").strip()
                if text and text.lower() not in seen:
                    seen.add(text.lower())
                    out.append((text, str(a.get("timeline") or "").strip()))
                if len(out) >= limit:
                    return out
    return out



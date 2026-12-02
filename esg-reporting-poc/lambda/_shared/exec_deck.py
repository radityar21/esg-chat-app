"""Executive PPTX deck for the board / C-level, generated from the run's DATA INPUT and the report sections.

The same code builds the deck for every framework (single or multi-framework); no S3 template is needed. Every figure
comes from DATA INPUT (derived_metrics), the narrative headlines come from the sections the model wrote and passed
through validation, and the last slide says which sections still need a human review.

Slides (16:9):
    1 Cover                      reporting year, framework, review status
    2 At a glance                four headline KPIs, the year's message, ESG scorecard
    3 Where emissions come from  scope split two years, share of financed emissions
    4 Financed emissions         top sectors, concentration, PCAF data quality
    5 Operations and people      Scope 1 by fuel, Scope 2 market vs location, people metrics
    6 Decisions for the board    priority actions with timeline and impact
    7 Report status              review status per section, what the reader must know

Heavy libraries are imported inside build() so the module stays importable in every Lambda package.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any, Callable

try:
    import display_numbers as dn
except ImportError:  # pragma: no cover
    from _shared import display_numbers as dn  # type: ignore

_DECK_LANG = "en"

# Brand palette (matches the platform's light theme)
NAVY = (0x0B, 0x1F, 0x33)
NAVY_2 = (0x13, 0x2C, 0x45)
PAPER = (0xF6, 0xF4, 0xEF)
CARD = (0xFF, 0xFE, 0xFB)
RULE = (0xD8, 0xD4, 0xCB)
INK = (0x17, 0x20, 0x33)
MUTED = (0x5D, 0x66, 0x75)
TEAL = (0x0F, 0x62, 0x5D)
TEAL_L = (0x54, 0xB8, 0xAD)
AMBER = (0xA1, 0x5C, 0x00)
AMBER_L = (0xE3, 0xA3, 0x3B)
RED = (0xB4, 0x23, 0x18)
GREEN = (0x21, 0x7A, 0x4B)
BLUE = (0x1F, 0x63, 0xC5)
HEX = lambda c: "#%02x%02x%02x" % c  # noqa: E731

FRAMEWORK_NAMES = {"MULTI_FRAMEWORK": "Multi-framework (GRI · IFRS S2 · ESRS E1 · OJK)", "GRI_305": "GRI 305 Emissions",
                   "IFRS_S2": "IFRS S2 Climate-related Disclosures", "CSRD_ESRS_E1": "CSRD · ESRS E1 Climate Change",
                   "OJK_PSPK": "OJK POJK 51/2017 (PSPK)"}

T = {
    "en": {"cover": "ESG performance", "board": "Board briefing", "glance": "At a glance",
           "kpi_total": "Total GHG emissions", "kpi_int": "Emission intensity", "kpi_pcaf": "PCAF data quality",
           "kpi_fin": "Financed share of total", "yoy": "vs prior year", "scale": "1 = best · 5 = lowest",
           "per_rev": "tCO2e per IDR bn revenue", "of_total": "Scope 3 Cat 15 (financed)",
           "scorecard": "ESG scorecard", "env": "Environmental", "soc": "Social", "gov": "Governance",
           "na": "Not assessed: data not available",
           "where": "Where our emissions come from", "fin": "Financed emissions: where the exposure sits",
           "ops": "Our operations and our people", "decide": "Decisions for the board", "status": "Report status",
           "s1": "Scope 1", "s2": "Scope 2 (market)", "s3": "Scope 3 Cat 15",
           "top": "Top sectors, gross financed emissions", "conc": "of financed emissions sit in the top three sectors",
           "pcaf_note": "Portfolio-weighted PCAF score", "fuel": "Scope 1 by fuel", "diesel": "Diesel", "gas": "Natural gas",
           "s2cmp": "Scope 2 location vs market-based", "loc": "Location-based", "mkt": "Market-based",
           "people": "People", "fte": "Employees (FTE)", "women": "Women", "women_mgmt": "Women in management",
           "training": "Training hours per FTE", "turnover": "Voluntary turnover",
           "no_actions": "No actions were recommended in this report.", "timeline": "Timeline", "impact": "Impact",
           "ok": "Passed validation", "review": "Needs review", "missing": "Not generated",
           "status_note": "Figures come from the curated data of this run. Sections marked 'Needs review' were included as drafts; "
                          "see the Review Notes appendix in the DOCX before publishing. This deck is not assured.",
           "all_ok": "All sections passed automated validation.",
           "n_review": "{n} of {total} sections need review before publishing"},
    "id": {"cover": "Kinerja ESG", "board": "Ringkasan untuk Direksi", "glance": "Sekilas",
           "kpi_total": "Total emisi GRK", "kpi_int": "Intensitas emisi", "kpi_pcaf": "Kualitas data PCAF",
           "kpi_fin": "Porsi emisi pembiayaan", "yoy": "dibanding tahun lalu", "scale": "1 = terbaik · 5 = terendah",
           "per_rev": "tCO2e per IDR miliar pendapatan", "of_total": "Scope 3 Kat. 15 (pembiayaan)",
           "scorecard": "Kartu skor ESG", "env": "Lingkungan", "soc": "Sosial", "gov": "Tata kelola",
           "na": "Belum dapat dinilai: data belum tersedia",
           "where": "Asal emisi kita", "fin": "Emisi pembiayaan: di mana eksposurnya",
           "ops": "Operasional dan karyawan", "decide": "Keputusan yang diperlukan Direksi", "status": "Status laporan",
           "s1": "Scope 1", "s2": "Scope 2 (market)", "s3": "Scope 3 Kat. 15",
           "top": "Sektor teratas, emisi pembiayaan gross", "conc": "emisi pembiayaan berada di tiga sektor teratas",
           "pcaf_note": "Skor PCAF tertimbang portofolio", "fuel": "Scope 1 per bahan bakar", "diesel": "Solar", "gas": "Gas alam",
           "s2cmp": "Scope 2 location vs market-based", "loc": "Location-based", "mkt": "Market-based",
           "people": "Karyawan", "fte": "Karyawan (FTE)", "women": "Perempuan", "women_mgmt": "Perempuan di manajemen",
           "training": "Jam pelatihan per FTE", "turnover": "Turnover sukarela",
           "no_actions": "Laporan ini tidak memuat rekomendasi aksi.", "timeline": "Waktu", "impact": "Dampak",
           "ok": "Lolos validasi", "review": "Perlu review", "missing": "Tidak berhasil dibuat",
           "status_note": "Angka berasal dari data terkurasi run ini. Section berstatus 'Perlu review' dimasukkan sebagai draf; "
                          "lihat Lampiran Catatan Review di DOCX sebelum dipublikasikan. Deck ini belum diassurance.",
           "all_ok": "Semua section lolos validasi otomatis.",
           "n_review": "{n} dari {total} section perlu direview sebelum dipublikasikan"},
}


def _n(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _big(v: float | None, unit: str = "") -> str:
    """Headline figure: 22.02M (English) / 22,02jt (Indonesian) from a million, otherwise 44,613 / 44.613."""
    if v is None:
        return "n/a"
    return dn.compact(v, _DECK_LANG, short=True) + unit


def _display_pass(prs: Any, language: str) -> None:
    """Every number in the slide text in the report's display format (model text arrives unformatted). Runs once per deck."""
    def runs(tf):
        for para in tf.paragraphs:
            for r in para.runs:
                yield r
    for slide in prs.slides:
        for shape in slide.shapes:
            frames = []
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                frames.append(shape.text_frame)
            if getattr(shape, "has_table", False) and shape.has_table:
                frames += [c.text_frame for row in shape.table.rows for c in row.cells]
            for tf in frames:
                for r in runs(tf):
                    if r.text and any(ch.isdigit() for ch in r.text):
                        r.text = dn.text(r.text, language)


def _message(L, d, yoy, lang) -> str:
    """Action title from the data when the summary section has no headline."""
    t, i = _n(yoy.get("total_tco2e")), _n(yoy.get("intensity_tco2e_per_idr_bn"))
    if t is None:
        return L["glance"]
    if lang == "id":
        return f"Emisi total {'turun' if t < 0 else 'naik'} {abs(t):.1f}%" + (f", intensitas {'turun' if i < 0 else 'naik'} {abs(i):.1f}%" if i is not None else "")
    return f"Total emissions {'down' if t < 0 else 'up'} {abs(t):.1f}%" + (f", intensity {'down' if i < 0 else 'up'} {abs(i):.1f}%" if i is not None else "")


def _detail(L, gs, d, yoy, lang) -> str:
    share, pcaf = _n(d.get("scope3_share_of_total_pct")), _n(gs.get("avg_pcaf_data_quality"))
    s12 = _n(yoy.get("scope1_plus_scope2_market_tco2e"))
    parts = []
    if lang == "id":
        if share is not None:
            parts.append(f"{share:.1f}% dari total emisi berasal dari pembiayaan (Scope 3 Kategori 15), sehingga keputusan portofolio adalah pengungkit utama.")
        if s12 is not None:
            parts.append(f"Emisi operasional (Scope 1 + 2) {'turun' if s12 < 0 else 'naik'} {abs(s12):.1f}% dibanding tahun lalu.")
        if pcaf is not None:
            parts.append(f"Skor kualitas data PCAF {pcaf:.2f} (1 = terbaik, 5 = terendah).")
    else:
        if share is not None:
            parts.append(f"{share:.1f}% of total emissions come from financing (Scope 3 Category 15), so portfolio decisions are the main lever.")
        if s12 is not None:
            parts.append(f"Operational emissions (Scope 1 + 2) are {'down' if s12 < 0 else 'up'} {abs(s12):.1f}% year on year.")
        if pcaf is not None:
            parts.append(f"PCAF data quality score {pcaf:.2f} (1 = best, 5 = lowest).")
    return " ".join(parts)


def build(data_input: dict[str, Any], sections: dict[str, dict[str, Any]], *, framework: str, reporting_year: int,
          bank_id: str, language: str = "en", scorecard: dict[str, Any] | None = None,
          review: list[tuple[str, str]] | None = None, actions: list[dict[str, Any]] | None = None,
          derived: Callable[[], dict[str, Any]] | None = None) -> Any:
    """Return a python-pptx Presentation. review = [(section title, ok|review|missing)]; actions = [{action, timeline, impact}]."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Emu, Inches, Pt

    global _DECK_LANG
    _DECK_LANG = "id" if language == "id" else "en"
    L = T[_DECK_LANG]
    gs = data_input.get("ghg_summary") or {}
    py = data_input.get("prior_year_summary") or {}
    d = (derived() if derived else data_input.get("derived_metrics")) or {}
    yoy = d.get("yoy_pct") or {}
    hr = data_input.get("hr_metrics") or {}
    fw_name = FRAMEWORK_NAMES.get(framework, framework)

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    W, H = prs.slide_width, prs.slide_height
    blank = prs.slide_layouts[6]
    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.edgecolor": HEX(RULE), "axes.labelcolor": HEX(MUTED),
                         "xtick.color": HEX(MUTED), "ytick.color": HEX(MUTED)})

    def rgb(c):
        return RGBColor(*c)

    def rect(slide, x, y, w, h, fill, line=None, shape=MSO_SHAPE.RECTANGLE, radius=None):
        s = slide.shapes.add_shape(shape, x, y, w, h)
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
        if line:
            s.line.color.rgb = rgb(line)
            s.line.width = Pt(0.75)
        else:
            s.line.fill.background()
        s.shadow.inherit = False
        if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
            s.adjustments[0] = radius
        return s

    def text(slide, x, y, w, h, value, size=14, color=INK, bold=False, align=PP_ALIGN.LEFT, font="Calibri",
             anchor=MSO_ANCHOR.TOP, italic=False):
        tb = slide.shapes.add_textbox(x, y, w, h)
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Emu(0)
        tf.margin_top = tf.margin_bottom = Emu(0)
        tf.vertical_anchor = anchor
        lines = value if isinstance(value, list) else [value]
        for i, ln in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            r = p.add_run()
            r.text = str(ln)
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.italic = italic
            r.font.name = font
            r.font.color.rgb = rgb(color)
        return tb

    def picture(slide, fig, x, y, w, h):
        buf = BytesIO()
        fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", pad_inches=0.05, transparent=True)
        plt.close(fig)
        buf.seek(0)
        slide.shapes.add_picture(buf, x, y, w, h)

    def frame(title: str, kicker: str, num: int):
        """Content slide: paper background, kicker, action title, footer."""
        s = prs.slides.add_slide(blank)
        rect(s, 0, 0, W, H, PAPER)
        rect(s, 0, 0, Inches(0.18), H, TEAL)
        text(s, Inches(0.7), Inches(0.45), Inches(10), Inches(0.3), kicker.upper(), 11, TEAL, True)
        text(s, Inches(0.7), Inches(0.78), Inches(12), Inches(0.9), title, 28, INK, True, font="Georgia")
        rect(s, Inches(0.7), H - Inches(0.55), W - Inches(1.4), Emu(9525), RULE)
        text(s, Inches(0.7), H - Inches(0.45), Inches(9), Inches(0.3), f"{bank_id} · {fw_name} · FY{reporting_year}", 9, MUTED)
        text(s, W - Inches(1.7), H - Inches(0.45), Inches(1.0), Inches(0.3), f"{num}", 9, MUTED, align=PP_ALIGN.RIGHT)
        return s

    def card(slide, x, y, w, h, fill=CARD):
        return rect(slide, x, y, w, h, fill, RULE, MSO_SHAPE.ROUNDED_RECTANGLE, 0.06)

    def change_txt(v):
        if v is None:
            return "", MUTED
        return f"{'▼' if v < 0 else '▲'} {abs(v):.2f}% {L['yoy']}", (GREEN if v < 0 else RED)

    review = review or []
    n_review = sum(1 for _t, st in review if st != "ok")
    status_line = L["all_ok"] if not n_review else L["n_review"].format(n=n_review, total=len(review))

    # ── 1 Cover ──────────────────────────────────────────────────────────────────────────────
    s = prs.slides.add_slide(blank)
    rect(s, 0, 0, W, H, NAVY)
    rect(s, Inches(8.6), 0, W - Inches(8.6), H, NAVY_2)
    for i, (c, a) in enumerate(((TEAL, 1.0), (TEAL_L, 0.0), (AMBER_L, 0.0))):
        rect(s, Inches(8.6) + Inches(0.9) * i, Inches(5.9), Inches(0.75), Inches(0.08), c)
    text(s, Inches(0.8), Inches(0.8), Inches(7), Inches(0.4), L["board"].upper(), 13, TEAL_L, True)
    text(s, Inches(0.8), Inches(1.6), Inches(7.6), Inches(2.4), [L["cover"], f"FY{reporting_year}"], 54, (0xFF, 0xFF, 0xFF), True, font="Georgia")
    text(s, Inches(0.8), Inches(4.2), Inches(7.4), Inches(0.5), fw_name, 18, (0xD6, 0xDE, 0xE8))
    text(s, Inches(0.8), Inches(4.75), Inches(7.4), Inches(0.4), bank_id, 14, (0x9F, 0xB0, 0xC2))
    tot = _n(d.get("total_tco2e"))
    text(s, Inches(9.1), Inches(1.6), Inches(3.8), Inches(0.4), L["kpi_total"].upper(), 11, TEAL_L, True)
    text(s, Inches(9.1), Inches(2.0), Inches(3.8), Inches(1.0), _big(tot), 44, (0xFF, 0xFF, 0xFF), True, font="Georgia")
    text(s, Inches(9.1), Inches(3.0), Inches(3.8), Inches(0.4), "tCO2e", 14, (0x9F, 0xB0, 0xC2))
    ch, col = change_txt(_n(yoy.get("total_tco2e")))
    text(s, Inches(9.1), Inches(3.5), Inches(3.8), Inches(0.4), ch, 15, TEAL_L if col == GREEN else AMBER_L, True)
    text(s, Inches(9.1), Inches(6.2), Inches(3.8), Inches(0.8), status_line, 11, AMBER_L if n_review else TEAL_L, True)

    # ── 2 At a glance ───────────────────────────────────────────────────────────────────────
    summary = next((c for k, c in sections.items() if "summary" in k.lower()), {}) or {}
    headline = ((summary.get("insight_box") or {}).get("headline") or "").strip() or _message(L, d, yoy, language)
    s = frame(headline[:110] if headline else L["glance"], L["glance"], 2)
    tiles = [
        (L["kpi_total"], _big(tot), "tCO2e", change_txt(_n(yoy.get("total_tco2e")))),
        (L["kpi_int"], f"{_n(gs.get('intensity_tco2e_per_idr_bn')) or 0:,.1f}", L["per_rev"], change_txt(_n(yoy.get("intensity_tco2e_per_idr_bn")))),
        (L["kpi_fin"], f"{_n(d.get('scope3_share_of_total_pct')) or 0:.1f}%", L["of_total"], ("", MUTED)),
        (L["kpi_pcaf"], f"{_n(gs.get('avg_pcaf_data_quality')) or 0:.2f}", L["scale"], ("", MUTED)),
    ]
    tw, tx = Inches(2.85), Inches(0.7)
    for i, (label, value, unit, (chg, ccol)) in enumerate(tiles):
        x = tx + (tw + Inches(0.2)) * i
        card(s, x, Inches(1.95), tw, Inches(2.05))
        rect(s, x, Inches(1.95), Inches(0.08), Inches(2.05), TEAL if i < 2 else AMBER)
        text(s, x + Inches(0.3), Inches(2.15), tw - Inches(0.5), Inches(0.3), label.upper(), 10, MUTED, True)
        text(s, x + Inches(0.3), Inches(2.5), tw - Inches(0.5), Inches(0.8), value, 34, INK, True, font="Georgia")
        text(s, x + Inches(0.3), Inches(3.25), tw - Inches(0.5), Inches(0.3), unit, 10, MUTED)
        if chg:
            text(s, x + Inches(0.3), Inches(3.55), tw - Inches(0.5), Inches(0.3), chg, 11, ccol, True)
    body = ((summary.get("insight_box") or {}).get("body") or "").strip() or _detail(L, gs, d, yoy, language)
    card(s, Inches(0.7), Inches(4.25), Inches(7.0), Inches(2.45))
    text(s, Inches(1.0), Inches(4.45), Inches(6.4), Inches(2.1), body[:520] or headline, 13, INK)
    card(s, Inches(7.95), Inches(4.25), Inches(4.7), Inches(2.45))
    text(s, Inches(8.25), Inches(4.4), Inches(4.2), Inches(0.3), L["scorecard"].upper(), 10, MUTED, True)
    sc = scorecard or {}
    dot = {"🟢": GREEN, "🟡": AMBER_L, "🔴": RED, "⚪": RULE}
    for i, key in enumerate(("env", "soc", "gov")):
        y = Inches(4.8) + Inches(0.6) * i
        rating, why = (sc.get(key) or ("⚪", L["na"]))
        rect(s, Inches(8.25), y + Inches(0.04), Inches(0.28), Inches(0.28), dot.get(rating, RULE), shape=MSO_SHAPE.OVAL)
        text(s, Inches(8.7), y, Inches(1.55), Inches(0.3), L[key], 12, INK, True)
        text(s, Inches(10.35), y + Inches(0.02), Inches(2.2), Inches(0.55), why[:80], 9, MUTED)

    # ── 3 Where emissions come from ─────────────────────────────────────────────────────────
    s = frame(L["where"], L["where"], 3)
    keys = ("scope1_tco2e", "scope2_market_tco2e", "scope3_cat15_gross_tco2e")
    cur = [_n(gs.get(k)) or 0 for k in keys]
    pri = [_n(py.get(k)) for k in keys]
    have_prior = all(p is not None for p in pri)
    years = ([f"FY{reporting_year - 1}"] if have_prior else []) + [f"FY{reporting_year}"]
    import numpy as np
    # financed emissions dwarf operations (~99.8%), so each gets its own panel instead of one stacked bar
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.4, 4.0), gridspec_kw={"wspace": 0.45})
    fin = ([pri[2]] if have_prior else []) + [cur[2]]
    s1v = ([pri[0]] if have_prior else []) + [cur[0]]
    s2v = ([pri[1]] if have_prior else []) + [cur[1]]
    xs = np.arange(len(years))
    a1.bar(xs, fin, 0.55, color=HEX(TEAL))
    for i, v in enumerate(fin):
        a1.annotate(f"{v / 1e6:.2f}M", (i, v), xytext=(0, 5), textcoords="offset points", ha="center", fontsize=12, fontweight="bold", color=HEX(INK))
    a1.set_title(L["s3"], fontsize=12, color=HEX(MUTED), loc="left")
    a1.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, p: f"{v / 1e6:.0f}M"))
    a1.set_ylim(0, max(fin) * 1.18 if max(fin) else 1)
    a2.bar(xs, s1v, 0.55, color=HEX(AMBER_L), label=L["s1"])
    a2.bar(xs, s2v, 0.55, bottom=s1v, color=HEX(BLUE), label=L["s2"])
    ops_t = [x + y for x, y in zip(s1v, s2v)]
    for i, v in enumerate(ops_t):
        a2.annotate(f"{v / 1e3:.1f}k", (i, v), xytext=(0, 5), textcoords="offset points", ha="center", fontsize=12, fontweight="bold", color=HEX(INK))
    a2.set_title(f"{L['s1']} + {L['s2']}", fontsize=12, color=HEX(MUTED), loc="left")
    a2.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, p: f"{v / 1e3:.0f}k"))
    a2.set_ylim(0, max(ops_t) * 1.18 if max(ops_t) else 1)
    a2.legend(frameon=False, fontsize=9, loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=2)
    for ax in (a1, a2):
        ax.set_xticks(xs, years, fontsize=11)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    picture(s, fig, Inches(0.7), Inches(1.9), Inches(7.4), Inches(4.6))
    share = _n(d.get("scope3_share_of_total_pct"))
    card(s, Inches(8.4), Inches(1.95), Inches(4.25), Inches(4.6), NAVY)
    text(s, Inches(8.75), Inches(2.3), Inches(3.6), Inches(1.2), f"{share:.1f}%" if share is not None else "n/a", 54, (0xFF, 0xFF, 0xFF), True, font="Georgia")
    text(s, Inches(8.75), Inches(3.5), Inches(3.6), Inches(0.9), L["of_total"], 15, TEAL_L, True)
    ops = (cur[0] + cur[1])
    text(s, Inches(8.75), Inches(4.5), Inches(3.6), Inches(1.6),
         [f"{L['s1']}: {cur[0]:,.0f} tCO2e", f"{L['s2']}: {cur[1]:,.0f} tCO2e", f"{L['s1']} + {L['s2']}: {ops:,.0f} tCO2e"], 12, (0xD6, 0xDE, 0xE8))

    # ── 4 Financed emissions ────────────────────────────────────────────────────────────────
    s = frame(L["fin"], L["fin"], 4)
    rows = sorted([r for r in (data_input.get("pcaf_sectors") or []) if isinstance(r, dict)],
                  key=lambda r: r.get("financed_emissions_gross_tco2e") or 0, reverse=True)[:6]
    if rows:
        fig, ax = plt.subplots(figsize=(7.2, 4.2))
        names = [str(r.get("sector_display_name") or r.get("sector_nace"))[:28] for r in rows][::-1]
        vals = [(_n(r.get("financed_emissions_gross_tco2e")) or 0) / 1e6 for r in rows][::-1]
        colors = [HEX(TEAL) if i >= len(vals) - 3 else HEX(TEAL_L) for i in range(len(vals))]
        bars = ax.barh(names, vals, color=colors, height=0.6)
        for b, v in zip(bars, vals):
            ax.text(v + max(vals) * 0.01, b.get_y() + b.get_height() / 2, f"{v:.2f}M", va="center", fontsize=11, fontweight="bold", color=HEX(INK))
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.set_xlim(0, max(vals) * 1.2)
        ax.tick_params(labelsize=11)
        ax.set_title(L["top"], fontsize=12, color=HEX(MUTED), loc="left")
        picture(s, fig, Inches(0.7), Inches(1.9), Inches(7.6), Inches(4.7))
    cum = (d.get("sectors") or {}).get("cumulative_top_shares") or []
    top3 = next((c.get("cumulative_share_of_financed_emissions_pct") for c in cum if c.get("top_n") == 3), None)
    card(s, Inches(8.7), Inches(1.95), Inches(3.95), Inches(2.2), NAVY)
    text(s, Inches(9.0), Inches(2.2), Inches(3.4), Inches(0.9), f"{top3:.1f}%" if isinstance(top3, (int, float)) else "n/a", 44, (0xFF, 0xFF, 0xFF), True, font="Georgia")
    text(s, Inches(9.0), Inches(3.15), Inches(3.4), Inches(0.9), L["conc"], 12, TEAL_L, True)
    pcaf = _n(gs.get("avg_pcaf_data_quality"))
    card(s, Inches(8.7), Inches(4.35), Inches(3.95), Inches(2.2))
    text(s, Inches(9.0), Inches(4.55), Inches(3.4), Inches(0.3), L["pcaf_note"].upper(), 10, MUTED, True)
    text(s, Inches(9.0), Inches(4.9), Inches(3.4), Inches(0.8), f"{pcaf:.2f}" if pcaf is not None else "n/a", 36, INK, True, font="Georgia")
    for i in range(5):  # 1..5 scale bar
        c = TEAL if pcaf is not None and i + 1 <= round(pcaf) else RULE
        rect(s, Inches(9.0) + Inches(0.66) * i, Inches(5.85), Inches(0.6), Inches(0.12), c)
    text(s, Inches(9.0), Inches(6.05), Inches(3.4), Inches(0.3), L["scale"], 9, MUTED)

    # ── 5 Operations and people ─────────────────────────────────────────────────────────────
    s = frame(L["ops"], L["ops"], 5)
    dsl, ng = _n(gs.get("scope1_diesel_tco2e")), _n(gs.get("scope1_natgas_tco2e"))
    card(s, Inches(0.7), Inches(1.95), Inches(3.9), Inches(4.6))
    text(s, Inches(1.0), Inches(2.1), Inches(3.4), Inches(0.3), L["fuel"].upper(), 10, MUTED, True)
    if dsl is not None and ng is not None and dsl + ng > 0:
        fig, ax = plt.subplots(figsize=(3.6, 3.6))
        ax.pie([dsl, ng], colors=[HEX(AMBER_L), HEX(TEAL)], startangle=90, wedgeprops={"width": 0.38},
               autopct="%1.0f%%", pctdistance=0.8, textprops={"fontsize": 12, "color": "white", "fontweight": "bold"})
        ax.text(0, 0, f"{(dsl + ng):,.0f}\ntCO2e", ha="center", va="center", fontsize=12, fontweight="bold", color=HEX(INK))
        picture(s, fig, Inches(1.1), Inches(2.5), Inches(3.1), Inches(3.1))
        text(s, Inches(1.0), Inches(5.75), Inches(3.4), Inches(0.6), f"● {L['diesel']}   ● {L['gas']}", 11, MUTED)
    loc, mkt = _n(gs.get("scope2_location_tco2e")), _n(gs.get("scope2_market_tco2e"))
    card(s, Inches(4.8), Inches(1.95), Inches(3.9), Inches(4.6))
    text(s, Inches(5.1), Inches(2.1), Inches(3.4), Inches(0.3), L["s2cmp"].upper(), 10, MUTED, True)
    for i, (lab, v, c) in enumerate(((L["loc"], loc, BLUE), (L["mkt"], mkt, TEAL))):
        y = Inches(2.7) + Inches(1.5) * i
        text(s, Inches(5.1), y, Inches(3.4), Inches(0.3), lab, 12, MUTED)
        text(s, Inches(5.1), y + Inches(0.35), Inches(3.4), Inches(0.7), f"{v:,.0f}" if v is not None else "n/a", 30, c, True, font="Georgia")
        text(s, Inches(5.1), y + Inches(0.95), Inches(3.4), Inches(0.3), "tCO2e", 10, MUTED)
    card(s, Inches(8.9), Inches(1.95), Inches(3.75), Inches(4.6))
    text(s, Inches(9.2), Inches(2.1), Inches(3.2), Inches(0.3), L["people"].upper(), 10, MUTED, True)
    ppl = [(L["fte"], f"{hr['fte_total']:,}" if isinstance(hr.get("fte_total"), (int, float)) else "n/a"),
           (L["women"], f"{hr['fte_female_pct']:.1f}%" if isinstance(hr.get("fte_female_pct"), (int, float)) else "n/a"),
           (L["women_mgmt"], f"{hr['fte_management_female_pct']:.1f}%" if isinstance(hr.get("fte_management_female_pct"), (int, float)) else "n/a"),
           (L["training"], f"{hr['training_hours_per_fte']:g}" if isinstance(hr.get("training_hours_per_fte"), (int, float)) else "n/a"),
           (L["turnover"], f"{hr['voluntary_turnover_pct']:.1f}%" if isinstance(hr.get("voluntary_turnover_pct"), (int, float)) else "n/a")]
    for i, (lab, v) in enumerate(ppl):
        y = Inches(2.55) + Inches(0.78) * i
        text(s, Inches(9.2), y, Inches(2.0), Inches(0.5), lab, 11, MUTED)
        text(s, Inches(11.0), y - Inches(0.05), Inches(1.45), Inches(0.5), v, 18, INK, True, align=PP_ALIGN.RIGHT, font="Georgia")
        if i < len(ppl) - 1:
            rect(s, Inches(9.2), y + Inches(0.55), Inches(3.25), Emu(9525), RULE)

    # ── 6 Decisions for the board ───────────────────────────────────────────────────────────
    s = frame(L["decide"], L["decide"], 6)
    acts = (actions or [])[:4]
    if not acts:
        text(s, Inches(0.7), Inches(2.2), Inches(11), Inches(0.5), L["no_actions"], 16, MUTED)
    for i, a in enumerate(acts):
        col, row = i % 2, i // 2
        x, y = Inches(0.7) + Inches(6.05) * col, Inches(1.95) + Inches(2.35) * row
        card(s, x, y, Inches(5.85), Inches(2.15))
        rect(s, x + Inches(0.3), y + Inches(0.3), Inches(0.55), Inches(0.55), TEAL, shape=MSO_SHAPE.OVAL)
        text(s, x + Inches(0.3), y + Inches(0.36), Inches(0.55), Inches(0.45), str(i + 1), 18, (0xFF, 0xFF, 0xFF), True, align=PP_ALIGN.CENTER)
        text(s, x + Inches(1.05), y + Inches(0.28), Inches(4.55), Inches(1.0), str(a.get("action", ""))[:150], 14, INK, True)
        meta = []
        if a.get("timeline"):
            meta.append(f"{L['timeline']}: {str(a['timeline'])[:40]}")
        if a.get("impact"):
            meta.append(f"{L['impact']}: {str(a['impact'])[:110]}")
        text(s, x + Inches(1.05), y + Inches(1.3), Inches(4.55), Inches(0.8), meta, 10, MUTED)

    # ── 7 Report status ─────────────────────────────────────────────────────────────────────
    s = frame(status_line, L["status"], 7)
    tone = {"ok": (GREEN, L["ok"]), "review": (AMBER, L["review"]), "missing": (RED, L["missing"])}
    for i, (title, st) in enumerate(review[:14]):
        col, row = i % 2, i // 2
        x, y = Inches(0.7) + Inches(6.05) * col, Inches(1.95) + Inches(0.55) * row
        card(s, x, y, Inches(5.85), Inches(0.45))
        c, word = tone.get(st, tone["review"])
        rect(s, x + Inches(0.15), y + Inches(0.15), Inches(0.15), Inches(0.15), c, shape=MSO_SHAPE.OVAL)
        text(s, x + Inches(0.45), y + Inches(0.1), Inches(3.4), Inches(0.3), str(title)[:44], 11, INK)
        text(s, x + Inches(3.75), y + Inches(0.1), Inches(1.95), Inches(0.3), word, 10, c, True, align=PP_ALIGN.RIGHT)
    text(s, Inches(0.7), H - Inches(1.25), Inches(11.9), Inches(0.6), L["status_note"], 10, MUTED, italic=True)
    _display_pass(prs, _DECK_LANG)
    return prs

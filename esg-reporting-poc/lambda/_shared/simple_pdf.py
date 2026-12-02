"""Minimal PDF writer (no dependencies): titled pages with headings, wrapped paragraphs, key/value rows and status pills.

Enough for an audit evidence document. Uses the standard Helvetica fonts (WinAnsi), so text is limited to Latin-1;
other characters are replaced. Pure function: build(blocks) -> bytes.

Blocks:
    ("title", text) ("subtitle", text) ("heading", text) ("para", text) ("small", text)
    ("kv", label, value) ("status", label, value, tone)   tone: green | amber | red | slate
    ("rule",) ("space", points)
"""

from __future__ import annotations

from typing import Any

PAGE_W, PAGE_H, MARGIN = 595.0, 842.0, 50.0  # A4 portrait, points
TONES = {"green": (0.13, 0.48, 0.29), "amber": (0.63, 0.36, 0.0), "red": (0.71, 0.14, 0.09), "slate": (0.36, 0.40, 0.46)}
INK = (0.09, 0.13, 0.2)
MUTED = (0.36, 0.40, 0.46)
PRIMARY = (0.06, 0.38, 0.36)

# Helvetica average glyph widths are close enough for wrapping at 1/1000 em
_W = {c: 556 for c in "abcdeghnopqu0123456789"}
_W.update({c: 500 for c in "kvxyz"}); _W.update({c: 278 for c in "fijlt.,;:!|' "}); _W.update({c: 333 for c in "r()-"})
_W.update({c: 722 for c in "ABCDGHKNORSUVXY"}); _W.update({c: 667 for c in "EFPT"}); _W.update({"m": 833, "w": 722, "M": 833, "W": 944, "I": 278, "J": 500, "L": 556, "Q": 778, "Z": 611, "s": 500})


def _width(text: str, size: float, bold: bool = False) -> float:
    return sum(_W.get(c, 600) for c in text) * size / 1000.0 * (1.05 if bold else 1.0)


def _esc(text: str) -> str:
    t = str(text).encode("latin-1", "replace").decode("latin-1")
    return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
    out: list[str] = []
    for para in str(text).split("\n"):
        line = ""
        for word in para.split(" "):
            cand = f"{line} {word}".strip()
            if _width(cand, size, bold) <= width or not line:
                line = cand
            else:
                out.append(line)
                line = word
        out.append(line)
    return out


class _Doc:
    def __init__(self, footer: str) -> None:
        self.pages: list[list[str]] = []
        self.footer = footer
        self._new()

    def _new(self) -> None:
        self.ops: list[str] = []
        self.pages.append(self.ops)
        self.y = PAGE_H - MARGIN

    def need(self, h: float) -> None:
        if self.y - h < MARGIN + 30:
            self._new()

    def text(self, x: float, y: float, txt: str, size: float, bold: bool = False, rgb=INK) -> None:
        font = "F2" if bold else "F1"
        self.ops.append(f"{rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg BT /{font} {size:.1f} Tf {x:.1f} {y:.1f} Td ({_esc(txt)}) Tj ET")

    def rect(self, x: float, y: float, w: float, h: float, rgb, stroke: bool = False) -> None:
        op = "RG" if stroke else "rg"
        self.ops.append(f"{rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} {op} {x:.1f} {y:.1f} {w:.1f} {h:.1f} re {'S' if stroke else 'f'}")

    def lines(self, txt: str, size: float, bold: bool = False, rgb=INK, gap: float = 1.35, indent: float = 0.0) -> None:
        for ln in _wrap(txt, size, PAGE_W - 2 * MARGIN - indent, bold):
            self.need(size * gap)
            self.y -= size * gap
            self.text(MARGIN + indent, self.y, ln, size, bold, rgb)

    def render(self) -> bytes:
        objs: list[bytes] = []

        def add(b: str | bytes) -> int:
            objs.append(b.encode("latin-1") if isinstance(b, str) else b)
            return len(objs)

        add("<< /Type /Catalog /Pages 2 0 R >>")
        add("")  # pages placeholder
        f1 = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        kids = []
        n = len(self.pages)
        for i, ops in enumerate(self.pages, 1):
            foot = [f"{MUTED[0]:.3f} {MUTED[1]:.3f} {MUTED[2]:.3f} rg BT /F1 8 Tf {MARGIN:.1f} 28 Td ({_esc(self.footer)}) Tj ET",
                    f"BT /F1 8 Tf {PAGE_W - MARGIN - 40:.1f} 28 Td ({_esc(f'Page {i} of {n}')}) Tj ET"]
            stream = "\n".join(ops + foot).encode("latin-1", "replace")
            c = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
            kids.append(add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] "
                            f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {c} 0 R >>"))
        objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, o in enumerate(objs, 1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        out += "".join(f"{off:010d} 00000 n \n" for off in offsets).encode()
        out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


def build(blocks: list[tuple[Any, ...]], footer: str = "") -> bytes:
    d = _Doc(footer)
    for b in blocks:
        kind = b[0]
        if kind == "title":
            d.rect(0, PAGE_H - 8, PAGE_W, 8, PRIMARY)
            d.lines(b[1], 20, True, INK, 1.4)
        elif kind == "subtitle":
            d.lines(b[1], 10.5, False, MUTED)
            d.y -= 6
        elif kind == "heading":
            d.need(40)
            d.y -= 12
            d.lines(b[1], 12.5, True, PRIMARY)
            d.y -= 2
        elif kind == "para":
            d.lines(b[1], 10, False, INK)
            d.y -= 3
        elif kind == "small":
            d.lines(b[1], 8.5, False, MUTED)
        elif kind == "kv":
            label, value = b[1], b[2]
            vals = _wrap(str(value), 10, PAGE_W - 2 * MARGIN - 190)
            d.need(14 * len(vals) + 4)
            d.y -= 14
            d.text(MARGIN, d.y, label, 9.5, False, MUTED)
            for i, v in enumerate(vals):
                if i:
                    d.y -= 13
                d.text(MARGIN + 190, d.y, v, 10, False, INK)
        elif kind == "status":
            label, value, tone = b[1], b[2], b[3] if len(b) > 3 else "slate"
            d.need(24)
            d.y -= 22
            d.rect(MARGIN, d.y - 5, PAGE_W - 2 * MARGIN, 20, (0.97, 0.96, 0.94))
            d.text(MARGIN + 8, d.y + 1, label, 10, False, INK)
            w = _width(value, 9, True) + 14
            rgb = TONES.get(tone, TONES["slate"])
            d.rect(PAGE_W - MARGIN - w - 6, d.y - 2, w, 14, rgb)
            d.text(PAGE_W - MARGIN - w + 1, d.y + 1.5, value, 9, True, (1, 1, 1))
        elif kind == "rule":
            d.need(10)
            d.y -= 8
            d.rect(MARGIN, d.y, PAGE_W - 2 * MARGIN, 0.6, (0.85, 0.83, 0.80))
        elif kind == "space":
            d.y -= float(b[1])
    return d.render()

"""Editable Word (.docx) exporter with real styles, RTL support and page setup."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from ..utils import ensure_dir, slugify
from . import ExportContext, iter_segments

_GENERIC_FONTS = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif"}


def _font_name(stack: Any, fallback: str = "Georgia") -> str:
    raw = str(stack or "")
    parts: list[str] = []
    buf = ""
    quote = ""
    for ch in raw:
        if quote:
            if ch == quote:
                quote = ""
            else:
                buf += ch
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ",":
            parts.append(buf.strip())
            buf = ""
        else:
            buf += ch
    if buf.strip():
        parts.append(buf.strip())
    for part in parts:
        if part and part.lower() not in _GENERIC_FONTS:
            return part
    return fallback


def _hex(color: Any, fallback: str = "1a1a1a") -> str:
    val = str(color or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", val):
        return val.upper()
    if re.fullmatch(r"[0-9a-fA-F]{3}", val):
        return "".join(c * 2 for c in val).upper()
    return fallback


def _rgb(color: Any, fallback: str = "1a1a1a") -> RGBColor:
    return RGBColor.from_string(_hex(color, fallback))


def _num(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# low-level OOXML helpers
# ---------------------------------------------------------------------------


def _rpr_fonts(rPr, font: str) -> None:
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rFonts.set(qn(attr), font)


def _style_font(style, font: str, *, size_pt: float | None = None, color: str | None = None, bold: bool | None = None) -> None:
    rPr = style.element.get_or_add_rPr()
    _rpr_fonts(rPr, font)
    if size_pt is not None:
        half = str(max(2, int(round(size_pt * 2))))
        for tag in ("w:sz", "w:szCs"):
            el = rPr.find(qn(tag))
            if el is None:
                el = OxmlElement(tag)
                rPr.append(el)
            el.set(qn("w:val"), half)
    if color:
        col = rPr.find(qn("w:color"))
        if col is None:
            col = OxmlElement("w:color")
            rPr.append(col)
        col.set(qn("w:val"), _hex(color))
    if bold is not None:
        style.font.bold = bold


def _set_par_bidi(paragraph_or_style_el, rtl: bool) -> None:
    if not rtl:
        return
    pPr = paragraph_or_style_el.get_or_add_pPr() if hasattr(paragraph_or_style_el, "get_or_add_pPr") else None
    if pPr is None:
        return
    if pPr.find(qn("w:bidi")) is None:
        bidi = OxmlElement("w:bidi")
        pPr.append(bidi)


def _par_rtl(paragraph, rtl: bool) -> None:
    if not rtl:
        return
    pPr = paragraph._p.get_or_add_pPr()
    if pPr.find(qn("w:bidi")) is None:
        pPr.append(OxmlElement("w:bidi"))


def _style_rtl(style) -> None:
    pPr = style.element.get_or_add_pPr()
    if pPr.find(qn("w:bidi")) is None:
        pPr.append(OxmlElement("w:bidi"))


def _run_rtl(run, rtl: bool, font: str | None = None) -> None:
    if not rtl:
        return
    rPr = run._r.get_or_add_rPr()
    if rPr.find(qn("w:rtl")) is None:
        rPr.append(OxmlElement("w:rtl"))
    if font:
        _rpr_fonts(rPr, font)


def _shade_paragraph(paragraph, fill: str) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), _hex(fill, "F6F2EA"))
    pPr.append(shd)


def _border_paragraph(paragraph, *, left: str | None = None, top: str | None = None, bottom: str | None = None, size: int = 6, space: int = 4) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = pPr.find(qn("w:pBdr"))
    if pBdr is None:
        pBdr = OxmlElement("w:pBdr")
        pPr.append(pBdr)
    for edge, color in (("left", left), ("top", top), ("bottom", bottom)):
        if not color:
            continue
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(size))
        el.set(qn("w:space"), str(space))
        el.set(qn("w:color"), _hex(color))
        pBdr.append(el)


def _shade_cell(cell, fill: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), _hex(fill, "FFFFFF"))
    tcPr.append(shd)


def _cell_margins(cell, top: int = 240, start: int = 240, bottom: int = 240, end: int = 240) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    mar = OxmlElement("w:tcMar")
    for edge, val in (("top", top), ("start", start), ("bottom", bottom), ("end", end), ("left", start), ("right", end)):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:w"), str(val))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    tcPr.append(mar)


def _table_no_borders(table) -> None:
    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tblPr.append(borders)


def _table_cell_borders(table, color: str, size: int = 4) -> None:
    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(size))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), _hex(color, "D9D2C7"))
        borders.append(el)
    tblPr.append(borders)


def _add_field(paragraph, instr: str, placeholder: str = "") -> None:
    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    run._r.append(fld_begin)
    run2 = paragraph.add_run()
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = f" {instr} "
    run2._r.append(instr_el)
    run3 = paragraph.add_run()
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    run3._r.append(fld_sep)
    if placeholder:
        paragraph.add_run(placeholder)
    run4 = paragraph.add_run()
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run4._r.append(fld_end)


def _add_hyperlink(paragraph, url: str, text: str, rtl: bool, font: str, size_pt: float, color: str) -> None:
    try:
        part = paragraph.part
        r_id = part.relate_to(url, RT.HYPERLINK, is_external=True)
        hyperlink = OxmlElement("w:hyperlink")
        hyperlink.set(qn("r:id"), r_id)
        new_run = OxmlElement("w:r")
        rPr = OxmlElement("w:rPr")
        rFonts = OxmlElement("w:rFonts")
        for attr in ("w:ascii", "w:hAnsi", "w:cs"):
            rFonts.set(qn(attr), font)
        rPr.append(rFonts)
        col = OxmlElement("w:color")
        col.set(qn("w:val"), _hex(color))
        rPr.append(col)
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single")
        rPr.append(u)
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), str(max(2, int(round(size_pt * 2)))))
        rPr.append(sz)
        if rtl:
            rPr.append(OxmlElement("w:rtl"))
        new_run.append(rPr)
        t = OxmlElement("w:t")
        t.set(qn("xml:space"), "preserve")
        t.text = text
        new_run.append(t)
        hyperlink.append(new_run)
        paragraph._p.append(hyperlink)
    except Exception:
        run = paragraph.add_run(text)
        run.font.color.rgb = _rgb(color)
        run.underline = True
        _run_rtl(run, rtl, font)


def _add_text_with_breaks(paragraph, text: str) -> None:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if i:
            paragraph.add_run().add_break()
        if line:
            paragraph.add_run(line)


def _add_run_text_with_breaks(run, text: str) -> None:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if i:
            run.add_break()
        if line:
            run.add_text(line)


def _set_update_fields(doc) -> None:
    settings = doc.settings.element
    if settings.find(qn("w:updateFields")) is None:
        el = OxmlElement("w:updateFields")
        el.set(qn("w:val"), "true")
        settings.append(el)


def _set_mirror_margins(doc) -> None:
    settings = doc.settings.element
    if settings.find(qn("w:mirrorMargins")) is None:
        settings.insert(0, OxmlElement("w:mirrorMargins"))


# ---------------------------------------------------------------------------
# document setup
# ---------------------------------------------------------------------------


class _DocxBuilder:
    def __init__(self, ctx: ExportContext):
        self.ctx = ctx
        self.theme = ctx.theme
        self.typo = ctx.theme.get("typography") or {}
        self.color = ctx.theme.get("color") or {}
        self.page = ctx.theme.get("page") or {}
        self.comp = ctx.theme.get("components") or {}
        self.options = ctx.options
        self.rtl = ctx.direction == "rtl"
        self.body_pt = _num(self.typo.get("body_size_pt"), 10.5)
        self.body_font = _font_name(self.typo.get("body_font"), "Georgia")
        self.heading_font = _font_name(self.typo.get("heading_font"), "Arial")
        self.title_font = _font_name(self.typo.get("title_font") or self.typo.get("heading_font"), self.heading_font)
        self.ui_font = _font_name(self.typo.get("ui_font") or self.typo.get("heading_font"), self.heading_font)
        self.mono_font = _font_name(self.typo.get("mono_font"), "Courier New")
        self.active_font = self.body_font
        self.active_size = self.body_pt
        self.doc = Document()
        self._content_width_mm = 0.0
        self._setup_page()
        self._setup_styles()

    # ---------- page ----------
    def _setup_page(self) -> None:
        sec = self.doc.sections[0]
        width = _num(self.page.get("width_mm"), 152.4)
        height = _num(self.page.get("height_mm"), 228.6)
        top = _num(self.page.get("margin_top_mm"), 20)
        bottom = _num(self.page.get("margin_bottom_mm"), 22)
        inner = _num(self.page.get("margin_inner_mm"), 18)
        outer = _num(self.page.get("margin_outer_mm"), 16)
        sec.page_width = Mm(width)
        sec.page_height = Mm(height)
        sec.top_margin = Mm(top)
        sec.bottom_margin = Mm(bottom)
        # For RTL binding the inner margin sits on the right side.
        sec.left_margin = Mm(outer if self.rtl else inner)
        sec.right_margin = Mm(inner if self.rtl else outer)
        sec.header_distance = Mm(10)
        sec.footer_distance = Mm(10)
        if self.rtl:
            sectPr = sec._sectPr
            if sectPr.find(qn("w:bidi")) is None:
                sectPr.append(OxmlElement("w:bidi"))
        _set_mirror_margins(self.doc)
        self._content_width_mm = width - inner - outer

    def _new_section(self) -> Any:
        sec = self.doc.add_section(WD_SECTION.NEW_PAGE)
        width = _num(self.page.get("width_mm"), 152.4)
        height = _num(self.page.get("height_mm"), 228.6)
        top = _num(self.page.get("margin_top_mm"), 20)
        bottom = _num(self.page.get("margin_bottom_mm"), 22)
        inner = _num(self.page.get("margin_inner_mm"), 18)
        outer = _num(self.page.get("margin_outer_mm"), 16)
        sec.page_width = Mm(width)
        sec.page_height = Mm(height)
        sec.top_margin = Mm(top)
        sec.bottom_margin = Mm(bottom)
        sec.left_margin = Mm(outer if self.rtl else inner)
        sec.right_margin = Mm(inner if self.rtl else outer)
        if self.rtl:
            sectPr = sec._sectPr
            if sectPr.find(qn("w:bidi")) is None:
                sectPr.append(OxmlElement("w:bidi"))
        return sec

    def _setup_styles(self) -> None:
        styles = self.doc.styles
        ink = self.color.get("ink") or "#1a1a1a"
        muted = self.color.get("muted") or "#555555"
        accent = self.color.get("accent") or ink
        rule = self.color.get("rule") or "#d9d2c7"
        # Document defaults
        normal = styles["Normal"]
        _style_font(normal, self.body_font, size_pt=self.body_pt, color=self.typo.get("body_color") or ink)
        normal.paragraph_format.space_after = Pt(self.body_pt * _num(self.typo.get("paragraph_spacing_em"), 0.5))
        normal.paragraph_format.line_spacing = _num(self.typo.get("body_leading"), 1.5)
        align = str(self.typo.get("body_align") or "justify")
        if align == "justify" and self.options.get("justify_body", True):
            normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        elif align in ("center",):
            normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT if not self.rtl else WD_ALIGN_PARAGRAPH.RIGHT
        if self.rtl:
            _style_rtl(normal)
        for i in range(1, 5):
            name = f"Heading {i}"
            try:
                st = styles[name]
            except KeyError:
                continue
            scale_key = f"h{min(i, 4)}"
            scale = _num((self.typo.get("heading_scale") or {}).get(scale_key), [1.9, 1.5, 1.2, 1.02][i - 1])
            _style_font(
                st,
                self.heading_font,
                size_pt=self.body_pt * scale,
                color=self.comp.get("heading_color") or accent if i == 1 else (self.typo.get("heading_color") or ink),
                bold=_int(self.typo.get("heading_weight"), 700) >= 600,
            )
            st.paragraph_format.space_before = Pt(self.body_pt * _num(self.typo.get("heading_space_before_em"), 1.4))
            st.paragraph_format.space_after = Pt(self.body_pt * _num(self.typo.get("heading_space_after_em"), 0.55))
            st.paragraph_format.keep_with_next = True
            st.paragraph_format.line_spacing = 1.2
            if self.rtl:
                _style_rtl(st)
        # Title / Subtitle
        try:
            tst = styles["Title"]
        except KeyError:
            tst = None
        if tst is not None:
            _style_font(tst, self.title_font, size_pt=_num(self.typo.get("title_size_pt"), 30), color=self.typo.get("title_color") or ink, bold=True)
            tst.paragraph_format.space_after = Pt(8)
            if self.rtl:
                _style_rtl(tst)
        try:
            sst = styles["Subtitle"]
            _style_font(sst, self.heading_font, size_pt=_num(self.typo.get("subtitle_size_pt"), 13), color=self.typo.get("subtitle_color") or muted, bold=False)
            sst.paragraph_format.space_after = Pt(8)
            if self.rtl:
                _style_rtl(sst)
        except KeyError:
            pass
        # Quote
        try:
            qst = styles["Quote"]
        except KeyError:
            qst = None
        if qst is not None:
            _style_font(qst, self.body_font, size_pt=self.body_pt * _num(self.typo.get("quote_size_em"), 1.0), color=self.typo.get("quote_color") or muted)
            qst.font.italic = str(self.typo.get("quote_style") or "italic") == "italic"
            qst.paragraph_format.left_indent = Pt(self.body_pt * 1.2)
            qst.paragraph_format.right_indent = Pt(self.body_pt * 1.2)
            if self.rtl:
                _style_rtl(qst)
        # Caption
        try:
            cst = styles["Caption"]
        except KeyError:
            cst = None
        if cst is not None:
            _style_font(cst, self.ui_font, size_pt=self.body_pt * _num(self.typo.get("caption_size_em"), 0.82), color=self.typo.get("caption_color") or muted, bold=False)
            cst.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            cst.paragraph_format.space_after = Pt(10)
            if self.rtl:
                _style_rtl(cst)
        # Footnote Text
        try:
            fst = styles["Footnote Text"]
        except KeyError:
            fst = None
        if fst is not None:
            _style_font(fst, self.body_font, size_pt=self.body_pt * _num(self.typo.get("footnote_size_em"), 0.78), color=self.typo.get("footnote_color") or muted)
            if self.rtl:
                _style_rtl(fst)
        # Custom Code / StudyNote styles
        from docx.enum.style import WD_STYLE_TYPE

        code_style = styles.add_style("ReaBook Code", WD_STYLE_TYPE.PARAGRAPH)
        code_style.base_style = normal
        _style_font(code_style, self.mono_font, size_pt=self.body_pt * 0.88, color=ink)
        code_style.paragraph_format.line_spacing = 1.3
        code_style.paragraph_format.left_indent = Pt(self.body_pt)
        code_style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
        stroke_style = styles.add_style("ReaBook Study Note", WD_STYLE_TYPE.PARAGRAPH)
        stroke_style.base_style = normal
        _style_font(stroke_style, self.body_font, size_pt=self.body_pt * 0.94, color=ink)
        stroke_style.paragraph_format.alignment = (
            WD_ALIGN_PARAGRAPH.RIGHT if self.rtl else WD_ALIGN_PARAGRAPH.LEFT
        )
        self._rule_color = rule

    # ---------- inline runs ----------
    def add_runs(self, paragraph, block: dict[str, Any], *, font: str | None = None, size_pt: float | None = None, color: str | None = None) -> None:
        runs = block.get("runs") or ([{"text": block.get("text", "")}] if block.get("text") else [])
        eff_font = font or self.active_font
        eff_size = size_pt or self.active_size
        link_color = self.color.get("link") or self.color.get("accent") or "#7a4a1f"
        for run in runs:
            text = str(run.get("text") or "")
            if not text:
                continue
            link = run.get("link")
            note_ref = run.get("note_ref")
            if note_ref and not link:
                r = paragraph.add_run(f"[{note_ref}]")
                r.font.superscript = True
                r.font.size = Pt(eff_size)
                _run_rtl(r, self.rtl, eff_font)
                continue
            if link:
                _add_hyperlink(paragraph, str(link), text, self.rtl, eff_font, eff_size, link_color)
                continue
            r = paragraph.add_run()
            _add_run_text_with_breaks(r, text)
            r.font.size = Pt(eff_size)
            if color:
                r.font.color.rgb = _rgb(color)
            if run.get("code"):
                r.font.name = self.mono_font
                _rpr_fonts(r._r.get_or_add_rPr(), self.mono_font)
                r.font.size = Pt(eff_size * 0.92)
            elif font:
                r.font.name = eff_font
                _rpr_fonts(r._r.get_or_add_rPr(), eff_font)
            if run.get("bold"):
                r.font.bold = True
            if run.get("italic"):
                r.font.italic = True
            if run.get("underline"):
                r.font.underline = True
            if run.get("strike"):
                r.font.strike = True
            if run.get("sup"):
                r.font.superscript = True
            if run.get("sub"):
                r.font.subscript = True
            if run.get("color"):
                r.font.color.rgb = _rgb(run["color"])
            rPr = r._r.get_or_add_rPr()
            szCs = OxmlElement("w:szCs")
            szCs.set(qn("w:val"), str(max(2, int(round(eff_size * 2)))))
            rPr.append(szCs)
            if self.rtl:
                _run_rtl(r, True, eff_font)

    def plain_paragraph(self, text: str, *, style: str | None = None, font: str | None = None, size_pt: float | None = None, color: str | None = None, bold: bool = False, align_center: bool = False) -> Any:
        p = self.doc.add_paragraph(style=style) if style else self.doc.add_paragraph()
        r = p.add_run(text)
        eff_font = font or self.active_font
        r.font.name = eff_font
        _rpr_fonts(r._r.get_or_add_rPr(), eff_font)
        r.font.size = Pt(size_pt or self.active_size)
        if color:
            r.font.color.rgb = _rgb(color)
        if bold:
            r.font.bold = True
        rPr = r._r.get_or_add_rPr()
        szCs = OxmlElement("w:szCs")
        szCs.set(qn("w:val"), str(max(2, int(round((size_pt or self.active_size) * 2)))))
        rPr.append(szCs)
        if self.rtl:
            _par_rtl(p, True)
            _run_rtl(r, True, eff_font)
        if align_center:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        return p

    # ---------- blocks ----------
    def heading_level(self, block: dict[str, Any]) -> int:
        base = self.ctx.base_level or 1
        lvl = _int(block.get("level") or base, base)
        has_chapters = bool(self.ctx.structure.get("chapters"))
        if has_chapters:
            return max(1, min(4, 1 + max(0, lvl - base)))
        return max(1, min(4, lvl))

    def render_heading(self, block: dict[str, Any]) -> None:
        level = self.heading_level(block)
        p = self.doc.add_paragraph(style=f"Heading {level}")
        _par_rtl(p, self.rtl)
        if level == 1 and self.comp.get("chapter_break_before", True) and self.options.get("chapter_breaks", True):
            p.paragraph_format.page_break_before = True
        scale = _num((self.typo.get("heading_scale") or {}).get(f"h{level}", [1.9, 1.5, 1.2, 1.02][level - 1]), 1.5)
        size = self.body_pt * scale
        self.add_runs(p, block, font=self.heading_font, size_pt=size, color=(self.typo.get("heading_color") or self.color.get("ink")))

    def render_paragraph(self, block: dict[str, Any]) -> None:
        p = self.doc.add_paragraph(style="Normal")
        _par_rtl(p, self.rtl)
        self.add_runs(p, block)
        indent = _num(self.typo.get("paragraph_indent_em"), 0)
        if indent and p._p.get_or_add_pPr().find(qn("w:ind")) is None:
            p.paragraph_format.first_line_indent = Pt(self.body_pt * indent)

    def render_quote(self, block: dict[str, Any], *, epigraph: bool = False) -> None:
        p = self.doc.add_paragraph(style="Quote")
        _par_rtl(p, self.rtl)
        self.add_runs(p, block, font=self.body_font, size_pt=self.body_pt * _num(self.typo.get("quote_size_em"), 1.0), color=self.typo.get("quote_color") or self.color.get("muted"))
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT if not self.rtl else WD_ALIGN_PARAGRAPH.RIGHT
        border_color = self.color.get("rule") if epigraph else (self.typo.get("quote_border_color") or self.color.get("accent"))
        _border_paragraph(p, left=str(border_color or "#8c5a2b"), size=18, space=10)
        if epigraph:
            for r in p.runs:
                r.font.italic = True

    def render_caption(self, block: dict[str, Any]) -> None:
        p = self.doc.add_paragraph(style="Caption")
        _par_rtl(p, self.rtl)
        self.add_runs(p, block, font=self.ui_font, size_pt=self.body_pt * _num(self.typo.get("caption_size_em"), 0.82), color=self.typo.get("caption_color") or self.color.get("muted"))
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def render_footnote(self, block: dict[str, Any]) -> None:
        p = self.doc.add_paragraph(style="Footnote Text")
        _par_rtl(p, self.rtl)
        meta = block.get("meta") or {}
        prefix = f"[{meta['note_id']}] " if meta.get("note_id") else ""
        if prefix:
            r = p.add_run(prefix)
            r.font.size = Pt(self.body_pt * _num(self.typo.get("footnote_size_em"), 0.78) * 0.92)
            if self.rtl:
                _run_rtl(r, True)
        self.add_runs(p, block, font=self.body_font, size_pt=self.body_pt * _num(self.typo.get("footnote_size_em"), 0.78), color=self.typo.get("footnote_color") or self.color.get("muted"))
        _border_paragraph(p, top=str(self.color.get("rule") or "#d9d2c7"), size=4, space=4)
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.keep_together = True

    def render_list_item(self, block: dict[str, Any]) -> None:
        meta = block.get("meta") or {}
        ordered = bool(meta.get("ordered"))
        depth = max(1, _int(meta.get("depth"), 1))
        style_name = "List Number" if ordered else "List Bullet"
        if depth > 1:
            style_name += f" {min(depth, 3)}"
        try:
            p = self.doc.add_paragraph(style=style_name)
        except KeyError:
            p = self.doc.add_paragraph(style="List Bullet")
        _par_rtl(p, self.rtl)
        self.add_runs(p, block)
        p.paragraph_format.space_after = Pt(self.body_pt * 0.25)
        if self.rtl:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    def render_code(self, block: dict[str, Any]) -> None:
        p = self.doc.add_paragraph(style="ReaBook Code")
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        pPr = p._p.get_or_add_pPr()
        if pPr.find(qn("w:bidi")) is not None:
            pPr.remove(pPr.find(qn("w:bidi")))
        _shade_paragraph(p, str(self.color.get("surface") or "#f6f2ea"))
        _border_paragraph(p, top=str(self.color.get("rule") or "#d9d2c7"), bottom=str(self.color.get("rule") or "#d9d2c7"), left=str(self.color.get("rule") or "#d9d2c7"), size=4, space=4)
        _add_text_with_breaks(p, str(block.get("text") or "").rstrip("\n"))
        for r in p.runs:
            r.font.name = self.mono_font
            _rpr_fonts(r._r.get_or_add_rPr(), self.mono_font)
            r.font.size = Pt(self.body_pt * 0.88)

    def render_divider(self) -> None:
        p = self.doc.add_paragraph()
        _border_paragraph(p, bottom=str(self.color.get("rule") or "#d9d2c7"), size=6, space=1)
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(10)

    def render_table(self, block: dict[str, Any]) -> None:
        meta = block.get("meta") or {}
        rows: list[list[Any]] = meta.get("rows") or []
        if not rows:
            return
        caption = str(meta.get("caption") or "").strip()
        if caption:
            cp = self.doc.add_paragraph(style="Caption")
            _par_rtl(cp, self.rtl)
            cr = cp.add_run(caption)
            cr.font.size = Pt(self.body_pt * _num(self.typo.get("caption_size_em"), 0.82))
            cr.font.color.rgb = _rgb(self.typo.get("caption_color") or self.color.get("muted"))
            cr.font.name = self.ui_font
            if self.rtl:
                _run_rtl(cr, True, self.ui_font)
        cols = max(len(r) for r in rows)
        header_rows = max(1, min(len(rows), _int(meta.get("header_rows"), 1)))
        table = self.doc.add_table(rows=len(rows), cols=cols)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = True
        _table_cell_borders(table, str(self.color.get("rule") or "#d9d2c7"), 4)
        if self.rtl:
            tblPr = table._tbl.tblPr
            if tblPr.find(qn("w:bidiVisual")) is None:
                tblPr.append(OxmlElement("w:bidiVisual"))
        head_bg = str(self.color.get("table_header_bg") or "#efeae1")
        head_fg = str(self.color.get("table_header_text") or self.color.get("ink") or "#1a1a1a")
        for ri, row in enumerate(rows):
            for ci in range(cols):
                cell = table.cell(ri, ci)
                cell.text = ""
                p = cell.paragraphs[0]
                _par_rtl(p, self.rtl)
                val = str(row[ci]) if ci < len(row) and row[ci] is not None else ""
                r = p.add_run(val)
                r.font.size = Pt(self.body_pt * 0.9)
                r.font.name = self.ui_font if ri < header_rows else self.body_font
                _rpr_fonts(r._r.get_or_add_rPr(), self.ui_font if ri < header_rows else self.body_font)
                if ri < header_rows:
                    r.font.bold = True
                    r.font.color.rgb = _rgb(head_fg)
                    _shade_cell(cell, head_bg)
                if self.rtl:
                    _run_rtl(r, True, self.ui_font if ri < header_rows else self.body_font)
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.25
                p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT if self.rtl else WD_ALIGN_PARAGRAPH.LEFT
        spacer = self.doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(6)

    def render_image(self, block: dict[str, Any]) -> None:
        meta = block.get("meta") or {}
        aid = str(meta.get("asset_id") or "")
        asset = self.ctx.assets_by_id.get(aid) or {}
        src = self.ctx.asset_file(aid)
        alt = str(meta.get("alt") or asset.get("alt") or "")
        caption = str(meta.get("caption") or asset.get("caption") or "")
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if src is not None:
            max_w_mm = self._content_width_mm * _num(self.comp.get("figure_width_pct"), 88) / 100.0
            try:
                shape = p.add_run().add_picture(str(src))
                # Scale down if wider than content width.
                native_w_mm = shape.width / 36000.0
                if native_w_mm > max_w_mm and native_w_mm > 0:
                    ratio = max_w_mm / native_w_mm
                    shape.width = Mm(max_w_mm)
                    shape.height = Mm((shape.height / 36000.0) * ratio)
                try:
                    docPr = shape._inline.docPr
                    docPr.set("descr", alt)
                    docPr.set("title", caption or alt or Path(src).name)
                except Exception:
                    pass
            except Exception:
                r = p.add_run(f"[{alt or 'Image'}]")
                r.font.italic = True
        else:
            r = p.add_run(f"[{alt or 'Image unavailable'}]")
            r.font.italic = True
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(8)
        if caption:
            cp = self.doc.add_paragraph(style="Caption")
            _par_rtl(cp, self.rtl)
            cr = cp.add_run(caption)
            cr.font.size = Pt(self.body_pt * _num(self.typo.get("caption_size_em"), 0.82))
            cr.font.color.rgb = _rgb(self.typo.get("caption_color") or self.color.get("muted"))
            if self.rtl:
                _run_rtl(cr, True)
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def render_study_note(self, block: dict[str, Any]) -> None:
        meta = block.get("meta") or {}
        kind = str(meta.get("kind") or "summary")
        kind_label = self.ctx.study_kind_label(kind)
        title = f'{self.ctx.labels.get("study_note", "Study note")} · {kind_label}'
        table = self.doc.add_table(rows=1, cols=1)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        _table_no_borders(table)
        cell = table.cell(0, 0)
        _shade_cell(cell, str(self.color.get("surface") or "#f6f2ea"))
        _cell_margins(cell, 180, 220, 180, 220)
        # accent border on the inline-start edge
        tcPr = cell._tc.get_or_add_tcPr()
        borders = OxmlElement("w:tcBorders")
        edge = "right" if self.rtl else "left"
        b = OxmlElement(f"w:{edge}")
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), "18")
        b.set(qn("w:space"), "0")
        b.set(qn("w:color"), _hex(self.color.get("accent") or "#b4532a"))
        borders.append(b)
        tcPr.append(borders)
        p = cell.paragraphs[0]
        _par_rtl(p, self.rtl)
        tr = p.add_run(title.upper())
        tr.font.size = Pt(max(7.5, self.body_pt * 0.76))
        tr.font.bold = True
        tr.font.name = self.ui_font
        _rpr_fonts(tr._r.get_or_add_rPr(), self.ui_font)
        tr.font.color.rgb = _rgb(self.color.get("accent") or "#b4532a")
        if self.rtl:
            _run_rtl(tr, True, self.ui_font)
        p.paragraph_format.space_after = Pt(3)
        raw = str(block.get("text") or "")
        lines = [ln.strip().lstrip("-•* ").strip() for ln in raw.splitlines() if ln.strip()]
        if kind in ("key_points", "questions", "concepts"):
            marker = lambda i: f"{i}. " if kind == "questions" else "• "
            for i, line in enumerate(lines or ([raw] if raw else []), start=1):
                bp = cell.add_paragraph()
                _par_rtl(bp, self.rtl)
                br = bp.add_run(marker(i) + line)
                br.font.size = Pt(self.body_pt * 0.94)
                br.font.name = self.body_font
                _rpr_fonts(br._r.get_or_add_rPr(), self.body_font)
                if self.rtl:
                    _run_rtl(br, True, self.body_font)
                bp.paragraph_format.space_after = Pt(2)
                bp.paragraph_format.left_indent = Pt(self.body_pt * 0.8) if not self.rtl else Pt(0)
                bp.paragraph_format.right_indent = Pt(0) if not self.rtl else Pt(self.body_pt * 0.8)
        else:
            for para in [x.strip() for x in re.split(r"\n+", raw) if x.strip()]:
                bp = cell.add_paragraph()
                _par_rtl(bp, self.rtl)
                br = bp.add_run(para)
                br.font.size = Pt(self.body_pt * 0.94)
                br.font.name = self.body_font
                _rpr_fonts(br._r.get_or_add_rPr(), self.body_font)
                if self.rtl:
                    _run_rtl(br, True, self.body_font)
                bp.paragraph_format.space_after = Pt(3)
        spacer = self.doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(4)

    def render_blocks(self, blocks: list[dict[str, Any]]) -> None:
        for block in blocks:
            btype = block.get("type")
            if btype == "heading":
                self.render_heading(block)
            elif btype == "title":
                p = self.doc.add_paragraph(style="Title")
                _par_rtl(p, self.rtl)
                self.add_runs(p, block, font=self.title_font, size_pt=_num(self.typo.get("title_size_pt"), 30), color=self.typo.get("title_color") or self.color.get("ink"))
            elif btype == "paragraph":
                self.render_paragraph(block)
            elif btype == "quote":
                self.render_quote(block)
            elif btype == "epigraph":
                self.render_quote(block, epigraph=True)
            elif btype == "caption":
                self.render_caption(block)
            elif btype == "footnote":
                self.render_footnote(block)
            elif btype == "list_item":
                self.render_list_item(block)
            elif btype == "code":
                self.render_code(block)
            elif btype == "divider":
                self.render_divider()
            elif btype == "table":
                self.render_table(block)
            elif btype == "image":
                self.render_image(block)
            elif btype == "study_note":
                self.render_study_note(block)
            else:
                self.render_paragraph(block)

    # ---------- front matter ----------
    def add_cover(self) -> None:
        meta = self.ctx.metadata
        title = self.ctx.book_title
        subtitle = str(meta.get("subtitle") or "").strip()
        author = str(meta.get("author") or "").strip()
        publisher = str(meta.get("publisher") or "").strip()
        year = str(meta.get("year") or "").strip()
        comp = self.comp
        cover_bg = str(comp.get("cover_bg") or self.color.get("ink") or "#1a1814")
        cover_fg = str(comp.get("cover_fg") or self.color.get("paper") or "#ffffff")
        cover_accent = str(comp.get("cover_accent") or self.color.get("accent") or cover_fg)
        table = self.doc.add_table(rows=1, cols=1)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        _table_no_borders(table)
        cell = table.cell(0, 0)
        _shade_cell(cell, cover_bg)
        _cell_margins(cell, 900, 600, 900, 600)
        p = cell.paragraphs[0]
        _par_rtl(p, self.rtl)
        p.paragraph_format.space_before = Pt(80)
        rule_run = p.add_run("━━━")
        rule_run.font.size = Pt(10)
        rule_run.font.color.rgb = _rgb(cover_accent)
        if self.rtl:
            _run_rtl(rule_run, True)
        tp = cell.add_paragraph()
        _par_rtl(tp, self.rtl)
        tr = tp.add_run(title)
        tr.font.name = self.title_font
        _rpr_fonts(tr._r.get_or_add_rPr(), self.title_font)
        tr.font.size = Pt(min(_num(self.typo.get("title_size_pt"), 30), 32))
        tr.font.bold = True
        tr.font.color.rgb = _rgb(cover_fg)
        if self.rtl:
            _run_rtl(tr, True, self.title_font)
        tp.paragraph_format.space_before = Pt(18)
        tp.paragraph_format.space_after = Pt(10)
        tp.paragraph_format.line_spacing = 1.12
        if subtitle:
            sp = cell.add_paragraph()
            _par_rtl(sp, self.rtl)
            sr = sp.add_run(subtitle)
            sr.font.name = self.heading_font
            _rpr_fonts(sr._r.get_or_add_rPr(), self.heading_font)
            sr.font.size = Pt(min(_num(self.typo.get("subtitle_size_pt"), 13), 16))
            sr.font.color.rgb = _rgb(cover_fg)
            if self.rtl:
                _run_rtl(sr, True, self.heading_font)
            sp.paragraph_format.space_after = Pt(18)
        byline = " · ".join(x for x in (author, str(meta.get("edition") or "")) if x)
        if byline:
            ap = cell.add_paragraph()
            _par_rtl(ap, self.rtl)
            ar = ap.add_run(byline)
            ar.font.name = self.ui_font
            _rpr_fonts(ar._r.get_or_add_rPr(), self.ui_font)
            ar.font.size = Pt(_num(self.typo.get("kicker_size_pt"), 9) + 1.5)
            ar.font.color.rgb = _rgb(cover_fg)
            if self.rtl:
                _run_rtl(ar, True, self.ui_font)
            ap.paragraph_format.space_before = Pt(24)
        imprint = " · ".join(x for x in (publisher, year) if x)
        if imprint:
            ip = cell.add_paragraph()
            _par_rtl(ip, self.rtl)
            ir = ip.add_run(imprint)
            ir.font.name = self.ui_font
            _rpr_fonts(ir._r.get_or_add_rPr(), self.ui_font)
            ir.font.size = Pt(_num(self.typo.get("kicker_size_pt"), 9))
            ir.font.color.rgb = _rgb(cover_fg)
            if self.rtl:
                _run_rtl(ir, True, self.ui_font)
            ip.paragraph_format.space_before = Pt(6)
        # push the imprint visually lower by adding a trailing paragraph in the cell
        tail = cell.add_paragraph()
        tail.paragraph_format.space_before = Pt(120)
        tail.add_run("").font.size = Pt(2)

    def add_toc(self) -> None:
        chapters = self.ctx.structure.get("chapters") or []
        if not chapters:
            return
        heading = self.doc.add_paragraph(style="Heading 1")
        _par_rtl(heading, self.rtl)
        heading.paragraph_format.page_break_before = False
        r = heading.add_run(self.ctx.labels.get("contents", "Contents"))
        r.font.name = self.heading_font
        _rpr_fonts(r._r.get_or_add_rPr(), self.heading_font)
        r.font.size = Pt(self.body_pt * 1.5)
        r.font.color.rgb = _rgb(self.color.get("ink") or "#1a1a1a")
        if self.rtl:
            _run_rtl(r, True, self.heading_font)
        p = self.doc.add_paragraph()
        _par_rtl(p, self.rtl)
        _add_field(p, 'TOC \\o "1-3" \\h \\z \\u', "Update this field in Word to build the table of contents.")
        _set_update_fields(self.doc)

    def add_footer(self, section, *, enabled: bool) -> None:
        section.footer.is_linked_to_previous = False
        p = section.footer.paragraphs[0]
        p.text = ""
        if not enabled:
            return
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _par_rtl(p, self.rtl)
        if self.options.get("page_numbers", True):
            _add_field(p, "PAGE", "1")
            for r in p.runs:
                r.font.size = Pt(max(8, self.body_pt * 0.78))
                r.font.name = self.ui_font
                r.font.color.rgb = _rgb(self.color.get("muted") or "#555555")
                if self.rtl:
                    _run_rtl(r, True, self.ui_font)

    def restart_page_numbering(self, section) -> None:
        sectPr = section._sectPr
        pg = sectPr.find(qn("w:pgNumType"))
        if pg is None:
            pg = OxmlElement("w:pgNumType")
            sectPr.append(pg)
        pg.set(qn("w:start"), "1")

    # ---------- assembly ----------
    def build(self) -> None:
        ctx = self.ctx
        show_cover = bool(self.options.get("cover", True))
        show_toc = bool(self.options.get("toc", True))
        first_section = self.doc.sections[0]
        if show_cover:
            self.add_cover()
            # new page after the cover table
            pb = self.doc.add_paragraph()
            pb.add_run().add_break(WD_BREAK.PAGE)
        if show_toc and (ctx.structure.get("chapters") or []):
            self.add_toc()
        # Body starts in a fresh section with page numbering from 1.
        if show_cover or (show_toc and (ctx.structure.get("chapters") or [])):
            self.add_footer(first_section, enabled=False)
            body_section = self._new_section()
            self.add_footer(body_section, enabled=True)
            if self.options.get("page_numbers", True):
                self.restart_page_numbering(body_section)
            header = body_section.header
            header.is_linked_to_previous = False
            hp = header.paragraphs[0]
            hp.text = ""
            hr = hp.add_run(ctx.book_title)
            hr.font.size = Pt(max(7.5, self.body_pt * 0.74))
            hr.font.name = self.ui_font
            hr.font.color.rgb = _rgb(self.color.get("muted") or "#555555")
            _rpr_fonts(hr._r.get_or_add_rPr(), self.ui_font)
            if self.rtl:
                _par_rtl(hp, True)
                _run_rtl(hr, True, self.ui_font)
            if not self.options.get("page_numbers", True):
                body_section.footer.is_linked_to_previous = False
        else:
            self.add_footer(first_section, enabled=True)
        if not show_cover and ctx.metadata.get("subtitle"):
            self.plain_paragraph(str(ctx.metadata.get("subtitle")), style="Subtitle", font=self.heading_font, size_pt=_num(self.typo.get("subtitle_size_pt"), 13), color=self.typo.get("subtitle_color") or self.color.get("muted"))

        first_chapter = True
        for seg in iter_segments(ctx):
            blocks = ctx.blocks[seg["start"] : seg["end"] + 1]
            if not blocks:
                continue
            if seg["kind"] == "chapter":
                self.render_blocks(blocks)
                first_chapter = False
            else:
                self.render_blocks(blocks)
        # Remove trailing empty paragraph
        while self.doc.paragraphs and not self.doc.paragraphs[-1].text.strip() and not self.doc.paragraphs[-1]._p.findall(".//" + qn("w:drawing")):
            last = self.doc.paragraphs[-1]._p
            # keep last section's paragraph? python-docx needs sectPr on body, not paragraph.
            if last.getnext() is None and len(self.doc.paragraphs) > 1:
                last.getparent().remove(last)
                break
            break

    def save(self, path: Path) -> None:
        self.doc.save(str(path))


def export_docx(ctx: ExportContext) -> dict[str, Any]:
    out_dir = ctx.output_dir
    if out_dir.exists():
        shutil.rmtree(out_dir)
    ensure_dir(out_dir)
    slug = slugify(str(ctx.metadata.get("title") or "book"), fallback="book")
    path = out_dir / f"{slug}.docx"
    builder = _DocxBuilder(ctx)
    builder.build()
    builder.save(path)
    return {
        "format": "docx",
        "output": str(path.relative_to(ctx.workspace)),
        "files": [str(path.relative_to(ctx.workspace))],
        "warnings": list(ctx.warnings),
        "bytes": path.stat().st_size,
    }

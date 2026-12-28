"""DOCX book importer built directly on the WordprocessingML XML."""

from __future__ import annotations

import re
import zipfile
from collections import Counter
from typing import Any, Iterator

from docx import Document
from docx.oxml.ns import qn

from . import (
    AssetCollector,
    ExtractContext,
    ExtractResult,
    clean_text,
    make_text_block,
    warning,
)
from .html_common import image_dimensions
from ..utils import ReaBookError, friendly_font_name, normalize_ws

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"

HEADING_STYLE_RE = re.compile(
    r"^(?:heading|عنوان|titre|überschrift|título|заголовок)\s*[-_]?\s*(\d)$", re.I
)
QUOTE_STYLE_MARKERS = ("quote", "block text", "pull quote", "اقتباس", "اقتباس نص")
CAPTION_STYLE_MARKERS = ("caption", "تسمية", "شرح", "تعليق")
FOOTNOTE_STYLE_MARKERS = ("footnote text", "endnote text", "footnote", "endnote", "حاشية", "هامش")
CODE_STYLE_MARKERS = ("code", "source code", "html preformatted", "preformatted", "برمجة", "كود")
TITLE_STYLE_MARKERS = ("title", "book title", "عنوان الكتاب")
SUBTITLE_STYLE_MARKERS = ("subtitle", "sub-title", "عنوان فرعي")


def _qn(local: str) -> str:
    return qn(local)


def _val(el: Any, attr: str = "w:val", default: str = "") -> str:
    if el is None:
        return default
    return str(el.get(qn(attr)) or default)


def _on_off(el: Any) -> bool:
    """WordprocessingML toggle property: present without w:val means on."""
    if el is None:
        return False
    val = el.get(qn("w:val"))
    if val is None:
        return True
    return str(val).lower() not in ("0", "false", "off", "none")


def _text_of(el: Any) -> str:
    if el is None:
        return ""
    parts: list[str] = []
    for node in el.iter():
        if node.tag == qn("w:t") and node.text:
            parts.append(node.text)
        elif node.tag in (qn("w:tab"),):
            parts.append(" ")
        elif node.tag in (qn("w:br"), qn("w:cr")):
            parts.append(" ")
    return clean_text("".join(parts))


class _Numbering:
    """Resolve DOCX list numbering (bullets vs ordered) and running indices."""

    def __init__(self, zf: zipfile.ZipFile):
        self.abstract: dict[str, dict[int, dict[str, Any]]] = {}
        self.num_to_abstract: dict[str, str] = {}
        self.counters: dict[tuple[str, int], int] = {}
        self._style_counter = 0
        self._parse(zf)

    def _parse(self, zf: zipfile.ZipFile) -> None:
        if "word/numbering.xml" not in zf.namelist():
            return
        try:
            import xml.etree.ElementTree as ET

            root = ET.fromstring(zf.read("word/numbering.xml"))
        except Exception:
            return
        for absnum in root.findall(f"{{{W_NS}}}abstractNum"):
            aid = absnum.get(f"{{{W_NS}}}abstractNumId") or ""
            levels: dict[int, dict[str, Any]] = {}
            for lvl in absnum.findall(f"{{{W_NS}}}lvl"):
                try:
                    ilvl = int(lvl.get(f"{{{W_NS}}}ilvl") or 0)
                except ValueError:
                    ilvl = 0
                fmt_el = lvl.find(f"{{{W_NS}}}numFmt")
                start_el = lvl.find(f"{{{W_NS}}}start")
                text_el = lvl.find(f"{{{W_NS}}}lvlText")
                fmt = (fmt_el.get(f"{{{W_NS}}}val") if fmt_el is not None else "decimal") or "decimal"
                try:
                    start = int((start_el.get(f"{{{W_NS}}}val") if start_el is not None else "1") or 1)
                except ValueError:
                    start = 1
                levels[ilvl] = {
                    "numFmt": fmt,
                    "start": start,
                    "lvlText": text_el.get(f"{{{W_NS}}}val") if text_el is not None else "",
                }
            self.abstract[aid] = levels
        for num in root.findall(f"{{{W_NS}}}num"):
            nid = num.get(f"{{{W_NS}}}numId") or ""
            aid_el = num.find(f"{{{W_NS}}}abstractNumId")
            if aid_el is not None:
                self.num_to_abstract[nid] = aid_el.get(f"{{{W_NS}}}val") or ""

    def resolve(self, num_id: str, ilvl: int) -> dict[str, Any]:
        aid = self.num_to_abstract.get(num_id, num_id)
        levels = self.abstract.get(aid, {})
        info = levels.get(ilvl) or levels.get(0) or {"numFmt": "decimal", "start": 1}
        fmt = str(info.get("numFmt", "decimal")).lower()
        ordered = fmt not in ("bullet", "none", "none=")
        key = (num_id, ilvl)
        if key not in self.counters:
            self.counters[key] = int(info.get("start", 1) if ordered else 1)
        else:
            self.counters[key] += 1
        # Starting a deeper level resets nested counters for the same list.
        for (nid, lvl) in list(self.counters):
            if nid == num_id and lvl > ilvl:
                del self.counters[(nid, lvl)]
        index = self.counters[key]
        return {"ordered": ordered, "index": index, "numFmt": fmt}

    def next_style_number(self) -> int:
        self._style_counter += 1
        return self._style_counter


def _parse_notes(zf: zipfile.ZipFile, name: str, prefix: str) -> dict[str, str]:
    if name not in zf.namelist():
        return {}
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(zf.read(name))
    except Exception:
        return {}
    out: dict[str, str] = {}
    tag = f"{{{W_NS}}}footnote" if "footnote" in name else f"{{{W_NS}}}endnote"
    for note in root.findall(tag):
        nid = note.get(f"{{{W_NS}}}id") or ""
        if nid in ("-1", "0", ""):
            continue
        texts: list[str] = []
        for para in note.findall(f"{{{W_NS}}}p"):
            t = _text_of(para)
            if t:
                texts.append(t)
        if texts:
            out[f"{prefix}-{nid}"] = " ".join(texts)
    return out


def _run_props(r_el: Any) -> dict[str, Any]:
    props: dict[str, Any] = {}
    rpr = r_el.find(qn("w:rPr"))
    if rpr is None:
        return props
    if _on_off(rpr.find(qn("w:b"))):
        props["bold"] = True
    if _on_off(rpr.find(qn("w:i"))):
        props["italic"] = True
    u = rpr.find(qn("w:u"))
    if u is not None and str(u.get(qn("w:val")) or "single").lower() != "none":
        props["underline"] = True
    if _on_off(rpr.find(qn("w:strike"))) or _on_off(rpr.find(qn("w:dstrike"))):
        props["strike"] = True
    va = rpr.find(qn("w:vertAlign"))
    if va is not None:
        val = str(va.get(qn("w:val")) or "").lower()
        if val == "superscript":
            props["sup"] = True
        elif val == "subscript":
            props["sub"] = True
    color = rpr.find(qn("w:color"))
    if color is not None:
        val = str(color.get(qn("w:val")) or "").lower()
        if re.fullmatch(r"#?[0-9a-f]{6}", val) and val != "auto":
            props["color"] = "#" + val.lstrip("#")
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is not None:
        font = fonts.get(qn("w:cs")) or fonts.get(qn("w:ascii")) or fonts.get(qn("w:hAnsi"))
        if font and not str(font).startswith("+"):
            props["font"] = friendly_font_name(str(font))
    sz = rpr.find(qn("w:sz"))
    if sz is not None:
        try:
            props["size"] = round(float(sz.get(qn("w:val")) or 0) / 2.0, 1)
        except (TypeError, ValueError):
            pass
    # Footnote reference style adds superscript even without vertAlign.
    rstyle = rpr.find(qn("w:rStyle"))
    style_val = str(rstyle.get(qn("w:val")) or "").lower() if rstyle is not None else ""
    if "footnotereference" in style_val or "endnotereference" in style_val:
        props.setdefault("sup", True)
        props["_noteref_style"] = True
    return props


def extract_docx(ctx: ExtractContext) -> ExtractResult:
    path = ctx.path
    magic = path.read_bytes()[:8] if path.exists() else b""
    if magic.startswith(b"\xd0\xcf\x11\xe0"):
        raise ReaBookError(
            "docx_encrypted_or_legacy",
            "This file is an OLE compound document (encrypted DOCX or legacy .doc), not a readable .docx package.",
            hint="Remove the password / export to an unencrypted .docx (or convert legacy .doc to .docx) first.",
        )
    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ReaBookError(
            "invalid_docx",
            f"Could not open DOCX file: {exc}",
            hint="Make sure the file is a valid, unencrypted .docx package.",
        ) from exc
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise ReaBookError("invalid_docx", f"DOCX is not a valid zip package: {path}") from exc

    warnings: list[dict[str, Any]] = []
    collector = AssetCollector(ctx)
    numbering = _Numbering(zf)
    footnotes = _parse_notes(zf, "word/footnotes.xml", "fn")
    endnotes = _parse_notes(zf, "word/endnotes.xml", "en")

    with zf:
        try:
            styles_root = None
            import xml.etree.ElementTree as ET

            styles_root = ET.fromstring(zf.read("word/styles.xml"))
        except Exception:
            styles_root = None
        doc_defaults = {}
        if styles_root is not None:
            dd = styles_root.find(f"{{{W_NS}}}docDefaults")
            if dd is not None:
                rpr = dd.find(f"{{{W_NS}}}rPrDefault/{{{W_NS}}}rPr")
                if rpr is not None:
                    fonts = rpr.find(f"{{{W_NS}}}rFonts")
                    if fonts is not None:
                        doc_defaults["font"] = fonts.get(f"{{{W_NS}}}ascii") or fonts.get(f"{{{W_NS}}}cs") or ""
                    sz = rpr.find(f"{{{W_NS}}}sz")
                    if sz is not None:
                        try:
                            doc_defaults["size_pt"] = round(float(sz.get(f"{{{W_NS}}}val") or 0) / 2.0, 1)
                        except ValueError:
                            pass
                ppr = dd.find(f"{{{W_NS}}}pPrDefault/{{{W_NS}}}pPr")
                if ppr is not None:
                    spac = ppr.find(f"{{{W_NS}}}spacing")
                    if spac is not None and spac.get(f"{{{W_NS}}}line"):
                        try:
                            doc_defaults["line"] = int(spac.get(f"{{{W_NS}}}line") or 240)
                        except ValueError:
                            pass
        theme_fonts = _parse_theme_fonts(zf)

        body = doc.element.body
        blocks: list[dict[str, Any]] = []
        stats_counter: Counter[tuple[float, str]] = Counter()
        rtl_signals = 0
        para_signals = 0
        style_cache: dict[str, tuple[str, dict[str, Any]]] = {}

        # Resolve paragraph style information once per style id.
        styles_by_id: dict[str, tuple[str, Any]] = {}
        for style in doc.styles:
            try:
                sid = style.element.get(qn("w:styleId")) or ""
                styles_by_id[sid] = (style.name or "", style.element)
            except Exception:
                continue
        style_names = {name.lower(): sid for sid, (name, _) in styles_by_id.items()}

        def style_info(p_el: Any) -> tuple[str, int | None, str | None]:
            """Return (style_name, outline_level, style_element_id)."""
            ppr = p_el.find(qn("w:pPr"))
            outline: int | None = None
            if ppr is not None:
                ol = ppr.find(qn("w:outlineLvl"))
                if ol is not None:
                    try:
                        outline = int(ol.get(qn("w:val")) or 9) + 1
                    except ValueError:
                        outline = None
                ps = ppr.find(qn("w:pStyle"))
                if ps is not None:
                    sid = ps.get(qn("w:val")) or ""
                    name, el = styles_by_id.get(sid, ("", None))
                    if name:
                        return name, outline, sid
                    return sid, outline, sid
            return "", outline, None

        def style_name_lower(style_name: str) -> str:
            return style_name.replace("_", " ").strip().lower()

        def classify_from_style(style_name: str, outline: int | None, text_val: str) -> tuple[str, int | None]:
            low = style_name_lower(style_name)
            m = HEADING_STYLE_RE.match(low) or HEADING_STYLE_RE.match(style_name.strip())
            if m:
                return "heading", int(m.group(1))
            if low in TITLE_STYLE_MARKERS:
                return "title", None
            if any(marker == low or marker in low for marker in SUBTITLE_STYLE_MARKERS):
                return "paragraph", None
            if any(marker in low for marker in QUOTE_STYLE_MARKERS):
                return "quote", None
            if any(marker in low for marker in CAPTION_STYLE_MARKERS):
                return "caption", None
            if any(marker in low for marker in FOOTNOTE_STYLE_MARKERS):
                return "footnote", None
            if any(marker in low for marker in CODE_STYLE_MARKERS):
                return "code", None
            if outline and 1 <= outline <= 6:
                return "heading", outline
            return "", None

        def add_image_from_run(r_el: Any) -> None:
            for drawing in r_el.iter(qn("w:drawing")):
                doc_pr = drawing.find(f".//{qn('wp:docPr')}")
                descr = str(doc_pr.get("descr") or doc_pr.get("title") or "") if doc_pr is not None else ""
                name = str(doc_pr.get("name") or "") if doc_pr is not None else ""
                for blip in drawing.iter(qn("a:blip")):
                    rid = blip.get(qn("r:embed")) or blip.get(qn("r:link"))
                    if not rid:
                        continue
                    _emit_image_part(rid, descr, name)
            for pict in r_el.iter(qn("w:pict")):
                for imagedata in pict.iter("{urn:schemas-microsoft-com:vml}imagedata"):
                    rid = imagedata.get(qn("r:id"))
                    if not rid:
                        continue
                    _emit_image_part(
                        rid,
                        str(imagedata.get("{urn:schemas-microsoft-com:office:office}title") or ""),
                        "",
                    )

        def _emit_image_part(rid: str, alt: str, name: str) -> None:
            try:
                part = doc.part.related_parts.get(rid)
            except Exception:
                part = None
            if part is None:
                return
            blob = getattr(part, "blob", b"") or b""
            if not blob:
                return
            ext = str(getattr(part, "partname", "")).rsplit(".", 1)[-1].lower()
            if ext not in ("png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "webp", "svg", "emf", "wmf"):
                ext = "png"
            if ext in ("emf", "wmf"):
                return
            width, height = image_dimensions(blob)
            asset = collector.add_bytes(
                blob,
                ext,
                kind="illustration",
                width=width,
                height=height,
                alt=clean_text(alt),
                caption=clean_text(name if name and name.lower() not in ("picture", "image") else ""),
                confidence=0.82,
            )
            if asset is None:
                return
            meta: dict[str, Any] = {"asset_id": asset["id"]}
            if alt:
                meta["alt"] = clean_text(alt)
            blocks.append(
                {
                    "type": "image",
                    "text": "",
                    "page": None,
                    "confidence": 0.85,
                    "source": "extracted",
                    "meta": meta,
                }
            )

        def inline_runs(p_el: Any, link: str | None = None, in_hyperlink: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
            runs: list[dict[str, Any]] = []
            notes: list[str] = []

            def visit(el: Any, current_link: str | None) -> None:
                tag = el.tag
                if tag == qn("w:r"):
                    props = _run_props(el)
                    is_note_style = props.pop("_noteref_style", False)
                    note_ref = None
                    for child in el:
                        if child.tag == qn("w:footnoteReference"):
                            nid = child.get(qn("w:id")) or ""
                            key = f"fn-{nid}"
                            if key in footnotes:
                                note_ref = key
                            break
                        if child.tag == qn("w:endnoteReference"):
                            nid = child.get(qn("w:id")) or ""
                            key = f"en-{nid}"
                            if key in endnotes:
                                note_ref = key
                            break
                    if note_ref:
                        run = {"text": f"[{note_ref.split('-')[-1]}]", "sup": True, "note_ref": note_ref}
                        if current_link:
                            run["link"] = current_link
                        runs.append(run)
                        notes.append(note_ref)
                        return
                    if is_note_style and el.find(qn("w:t")) is None:
                        return
                    parts: list[str] = []
                    has_image = False
                    for child in el:
                        if child.tag == qn("w:t") and child.text:
                            parts.append(child.text)
                        elif child.tag == qn("w:tab"):
                            parts.append(" ")
                        elif child.tag in (qn("w:br"), qn("w:cr")):
                            parts.append(" ")
                        elif child.tag == qn("w:drawing") or child.tag == qn("w:pict"):
                            has_image = True
                        elif child.tag == qn("w:noBreakHyphen"):
                            parts.append("-")
                    if has_image:
                        add_image_from_run(el)
                    text_val = "".join(parts)
                    if text_val:
                        run = {"text": text_val}
                        run.update(props)
                        if current_link:
                            run["link"] = current_link
                        runs.append(run)
                    return
                if tag == qn("w:hyperlink"):
                    rid = el.get(qn("r:id"))
                    anchor = el.get(qn("w:anchor"))
                    target = None
                    if rid:
                        try:
                            rel = doc.part.rels.get(rid)
                            if rel is not None:
                                target = rel.target_ref
                        except Exception:
                            target = None
                    if not target and anchor:
                        target = f"#{anchor}"
                    for child in el:
                        visit(child, target)
                    return
                if tag == qn("w:del"):
                    return
                if tag == f"{{{MC_NS}}}AlternateContent":
                    choice = el.find(f"{{{MC_NS}}}Choice")
                    if choice is not None:
                        for child in choice:
                            visit(child, current_link)
                    else:
                        for child in el:
                            visit(child, current_link)
                    return
                if tag in (
                    qn("w:ins"),
                    qn("w:smartTag"),
                    qn("w:sdt"),
                    qn("w:sdtContent"),
                    qn("w:fldSimple"),
                    qn("w:moveTo"),
                    qn("w:customXml"),
                ):
                    for child in el:
                        visit(child, current_link)

            for child in p_el:
                visit(child, link)
            return runs, notes

        def paragraph_to_blocks(p_el: Any) -> list[dict[str, Any]]:
            nonlocal rtl_signals, para_signals
            style_name, outline, _sid = style_info(p_el)
            ppr = p_el.find(qn("w:pPr"))
            para_signals += 1
            if ppr is not None and _on_off(ppr.find(qn("w:bidi"))):
                rtl_signals += 1
            runs, note_refs = inline_runs(p_el)
            text_val = clean_text("".join(r.get("text", "") for r in runs))
            if not text_val and not runs:
                return []
            btype, level = classify_from_style(style_name, outline, text_val)
            low_style = style_name_lower(style_name)

            ppr_num = ppr.find(qn("w:numPr")) if ppr is not None else None
            num_id = None
            ilvl = 0
            if ppr_num is not None:
                nid_el = ppr_num.find(qn("w:numId"))
                if nid_el is not None:
                    num_id = nid_el.get(qn("w:val"))
                ilvl_el = ppr_num.find(qn("w:ilvl"))
                if ilvl_el is not None:
                    try:
                        ilvl = int(ilvl_el.get(qn("w:val")) or 0)
                    except ValueError:
                        ilvl = 0
            meta: dict[str, Any] = {}
            if num_id and num_id != "0":
                info = numbering.resolve(num_id, ilvl)
                btype = "list_item" if btype in ("", "paragraph") else btype
                meta = {
                    "ordered": info["ordered"],
                    "index": info["index"],
                    "depth": ilvl + 1,
                    "marker": f"{info['index']}." if info["ordered"] else "•",
                    "num_format": info["numFmt"],
                }
            elif "list number" in low_style:
                btype = "list_item"
                idx = numbering.next_style_number()
                meta = {"ordered": True, "index": idx, "depth": 1, "marker": f"{idx}."}
            elif "list bullet" in low_style:
                btype = "list_item"
                meta = {"ordered": False, "index": 1, "depth": 1, "marker": "•"}

            if btype == "":
                btype = "paragraph"
                # Heuristic: a short, bold-only paragraph is often a heading or lead-in.
                if looks_like_heading(runs, text_val, ppr, blocks):
                    btype = "heading"
                    level = 2
            if btype == "paragraph" and "subtitle" in low_style:
                meta["role"] = "subtitle"
            if btype == "paragraph" and any(m in low_style for m in ("subtitle",)):
                meta["role"] = "subtitle"

            out: list[dict[str, Any]] = []
            block_kwargs: dict[str, Any] = {}
            if btype == "heading":
                block_kwargs["level"] = max(1, min(6, int(level or 2)))
                block_kwargs["confidence"] = 0.96 if HEADING_STYLE_RE.match(low_style) or level else 0.72
            elif btype == "title":
                block_kwargs["confidence"] = 0.95
            if meta:
                block_kwargs["meta"] = meta
            block = make_text_block(btype, runs=runs, **block_kwargs)
            # Track body font statistics for design inference.
            if btype in ("paragraph", "quote", "list_item", "footnote", "caption") and text_val:
                for r in runs:
                    stats_counter[(float(r.get("size") or 0), str(r.get("font") or ""))] += max(1, len(r.get("text", "")))
            out.append(block)
            for note_key in note_refs:
                note_text = footnotes.get(note_key) or endnotes.get(note_key)
                if note_text:
                    out.append(
                        make_text_block(
                            "footnote",
                            text=note_text,
                            confidence=0.9,
                            meta={"note_id": note_key},
                        )
                    )
            return out

        def looks_like_heading(runs: list[dict[str, Any]], text_val: str, ppr: Any, existing: list[dict[str, Any]]) -> bool:
            if not text_val or len(text_val) > 90:
                return False
            if any(ch in text_val for ch in ".!?؟:؛،") and len(text_val.split()) > 6:
                return False
            if not runs:
                return False
            all_bold = all(r.get("bold") for r in runs if r.get("text", "").strip())
            if not all_bold:
                return False
            if text_val.rstrip().endswith((".", "!", "?", "،", "؛", ":", "؟")):
                return False
            if len(text_val) > 80 or len(text_val.split()) > 12:
                return False
            # Bold lead-in sentences are common in body text. For Normal-styled
            # paragraphs, require explicit paragraph spacing or a non-paragraph
            # predecessor before treating bold text as a heading.
            has_spacing = False
            if ppr is not None:
                spac = ppr.find(qn("w:spacing"))
                if spac is not None and (spac.get(qn("w:before")) or spac.get(qn("w:after"))):
                    has_spacing = True
            if existing and existing[-1].get("type") == "paragraph":
                if not has_spacing:
                    return False
                if not existing[-1].get("text", "").endswith((".", "!", "?", ":", "؟")):
                    return False
            return True

        def handle_table(tbl_el: Any) -> None:
            rows: list[list[str]] = []
            header_rows = 0
            for tr in tbl_el.findall(qn("w:tr")):
                trpr = tr.find(qn("w:trPr"))
                if trpr is not None and _on_off(trpr.find(qn("w:tblHeader"))):
                    header_rows += 1
                row: list[str] = []
                for tc in tr.findall(qn("w:tc")):
                    tcpr = tc.find(qn("w:tcPr"))
                    span = 1
                    skip_cell = False
                    if tcpr is not None:
                        gs = tcpr.find(qn("w:gridSpan"))
                        if gs is not None:
                            try:
                                span = max(1, int(gs.get(qn("w:val")) or 1))
                            except ValueError:
                                span = 1
                        vm = tcpr.find(qn("w:vMerge"))
                        if vm is not None and (vm.get(qn("w:val")) in (None, "", "continue")):
                            skip_cell = True
                    if skip_cell:
                        row.extend([""] * span)
                        continue
                    cell_parts = []
                    for p in tc.findall(qn("w:p")):
                        t = _text_of(p)
                        if t:
                            cell_parts.append(t)
                    # Nested tables inside cells: flatten their text as a fallback.
                    for nested in tc.findall(qn("w:tbl")):
                        t = _text_of(nested)
                        if t:
                            cell_parts.append(t)
                    row.append(clean_text(" ".join(cell_parts)))
                    row.extend([""] * (span - 1))
                if row:
                    rows.append(row)
            if not rows:
                return
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            if header_rows == 0 and len(rows) > 1:
                header_rows = 1
            blocks.append(
                {
                    "type": "table",
                    "text": "",
                    "page": None,
                    "confidence": 0.92,
                    "source": "extracted",
                    "meta": {"rows": rows, "header_rows": min(header_rows, len(rows))},
                }
            )

        def walk_body(container: Any) -> None:
            for child in container.iterchildren():
                if child.tag == qn("w:p"):
                    blocks.extend(paragraph_to_blocks(child))
                    # Text boxes inside drawings: capture their paragraphs after the host paragraph.
                    for txbx in child.iter(qn("w:txbxContent")):
                        for tp in txbx.findall(qn("w:p")):
                            for b in paragraph_to_blocks(tp):
                                if b.get("type") == "paragraph":
                                    b["source"] = "extracted"
                                    blocks.append(b)
                elif child.tag == qn("w:tbl"):
                    handle_table(child)
                elif child.tag in (qn("w:sdt"), qn("w:sdtContent"), qn("w:customXml")):
                    walk_body(child)

        walk_body(body)

    # ---- metadata & design ----
    cp = doc.core_properties
    title = clean_text(cp.title or "")
    if not title or re.search(r"\.(docx?|pdf)$", title, re.I) or "microsoft word" in title.lower():
        title = ""
    if not title:
        for b in blocks:
            if b.get("type") in ("title", "heading"):
                title = b.get("text", "")
                break
    if not title:
        title = ctx.path.stem.replace("_", " ").replace("-", " ")

    page_info: dict[str, Any] = {}
    try:
        section = doc.sections[0]
        page_info = {
            "width_mm": round(section.page_width.mm, 1),
            "height_mm": round(section.page_height.mm, 1),
            "margin_top_mm": round(section.top_margin.mm, 1),
            "margin_bottom_mm": round(section.bottom_margin.mm, 1),
            "margin_inner_mm": round(section.left_margin.mm, 1),
            "margin_outer_mm": round(section.right_margin.mm, 1),
            "sections": len(doc.sections),
        }
    except Exception:
        page_info = {}

    body_font = ""
    body_size = 0.0
    if stats_counter:
        (size, font), _count = stats_counter.most_common(1)[0]
        body_font = font
        body_size = size
    if not body_font:
        body_font = friendly_font_name(doc_defaults.get("font") or "")
    if not body_font:
        try:
            body_font = friendly_font_name(doc.styles["Normal"].font.name or "")
        except Exception:
            body_font = ""
    if not body_size:
        try:
            body_size = float(doc.styles["Normal"].font.size.pt) if doc.styles["Normal"].font.size else 0.0
        except Exception:
            body_size = float(doc_defaults.get("size_pt") or 0)

    heading_font = ""
    for b in blocks:
        if b.get("type") in ("heading", "title"):
            for r in b.get("runs") or []:
                if r.get("font"):
                    heading_font = r["font"]
                    break
        if heading_font:
            break
    if not heading_font:
        try:
            heading_font = friendly_font_name(doc.styles["Heading 1"].font.name or "")
        except Exception:
            heading_font = ""

    line_height = None
    try:
        ls = doc.styles["Normal"].paragraph_format.line_spacing
        if isinstance(ls, float) and ls > 0:
            line_height = round(ls, 2)
        elif ls is not None and body_size:
            line_height = round(float(ls.pt) / body_size, 2)
    except Exception:
        line_height = None
    if line_height is None and doc_defaults.get("line"):
        line_height = round(doc_defaults["line"] / 240.0, 2)

    design: dict[str, Any] = {}
    if body_font:
        design["body_font"] = body_font
    if body_size:
        design["body_size_pt"] = body_size
    if heading_font:
        design["heading_font"] = heading_font
    if line_height:
        design["line_height"] = line_height
    design.update(page_info)
    if para_signals and rtl_signals / max(1, para_signals) > 0.3:
        design["direction"] = "rtl"
    # Theme font references (asciiTheme=minorHAnsi etc.)
    if theme_fonts and not design.get("body_font"):
        design["body_font"] = theme_fonts.get("minor", "")
    if theme_fonts and not design.get("heading_font"):
        design["heading_font"] = theme_fonts.get("major", "")
    has_arabic = any(re.search(r"[\u0600-\u06FF]", b.get("text", "")) for b in blocks[:200])
    if has_arabic and "direction" not in design:
        design["direction"] = "rtl"
    design["confidence"] = 0.78

    if not blocks:
        warnings.append(warning("empty_document", "No readable content was found in the DOCX file."))
    if len(doc.sections) > 1:
        warnings.append(
            warning(
                "multiple_sections",
                f"DOCX has {len(doc.sections)} sections; page geometry from the first section was used as the source design.",
                severity="info",
            )
        )

    metadata = {
        "title": title,
        "subtitle": clean_text(cp.subject or "") if False else "",
        "author": clean_text(cp.author or ""),
        "language": clean_text((cp.language or "").split("-")[0] if cp.language else ""),
        "publisher": "",
        "year": str(cp.created.year) if getattr(cp, "created", None) else "",
        "isbn": "",
        "edition": "",
    }

    return ExtractResult(
        format="docx",
        metadata=metadata,
        blocks=blocks,
        assets=collector.assets,
        design_source=design,
        warnings=warnings,
        pages=None,
        extra={"pages": len(blocks), "sections": len(doc.sections)},
    )


def _parse_theme_fonts(zf: zipfile.ZipFile) -> dict[str, str]:
    candidates = [n for n in zf.namelist() if re.match(r"word/theme/theme\d+\.xml$", n)]
    if not candidates:
        return {}
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(zf.read(candidates[0]))
    except Exception:
        return {}
    out: dict[str, str] = {}
    for scheme in ("majorFont", "minorFont"):
        key = "major" if scheme.startswith("major") else "minor"
        for el in root.iter():
            if el.tag.endswith("}" + scheme):
                for child in el:
                    if child.tag.endswith("}latin"):
                        tf = child.get("typeface")
                        if tf:
                            out[key] = friendly_font_name(tf)
                break
    return out

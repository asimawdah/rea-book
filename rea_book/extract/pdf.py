"""PDF book importer built on PyMuPDF.

The extractor is deliberately layout-aware but conservative:
* repeated running headers/footers and page numbers are removed,
* headings are detected from font-size statistics, chapter wording and PDF outlines,
* list items, quotes, captions, code, footnotes, tables (markdown-ish lines) and images are recognised,
* page geometry, margins, fonts and leading feed the source-design summary.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from statistics import median


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo = int(math.floor(pos))
    hi = min(len(ordered) - 1, lo + 1)
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac
from typing import Any

import pymupdf

from . import (
    AssetCollector,
    ExtractContext,
    ExtractResult,
    clean_text,
    make_text_block,
    suspicious_reversal,
    warning,
)
from ..utils import (
    ReaBookError,
    fix_arabic_presentation,
    friendly_font_name,
    normalize_match_text,
    normalize_ws,
    sha1_bytes,
    slugify,
    text_similarity,
)

PAGE_NUMBER_RE = re.compile(
    r"^[\s\-–—–]*((?:page|صفحة|ص)\s*)?(?:\d{1,4}|[٠-٩]{1,4}|[ivxlcdmIVXLCDM]{1,7})[\s\-–—–]*$"
)
BULLET_RE = re.compile(r"^\s*([•●▪◦‣·*\-–—])\s+(.*)$")
ORDERED_RE = re.compile(r"^\s*(\(?(?:\d{1,3}|[٠-٩]{1,3}|[a-zA-Z]|[ivxlcdmIVXLCDM]{1,5})[.)\]])\s+(.*)$")
CHAPTER_RE = re.compile(
    r"^(?:chapter|part|book|section|prologue|epilogue|introduction|preface|foreword|afterword|"
    r"appendix|conclusion|contents|table of contents|الفصل|الباب|الجزء|القسم|المقدمة|المقدّمَة|الخاتمة|"
    r"تمهيد|المبحث|المطلب|الكتاب|المحتويات|الفهرس|第.{1,8}[章节部回卷篇])\b",
    re.I,
)
CAPTION_RE = re.compile(
    r"^(?:figure|fig\.?|table|tab\.?|chart|diagram|map|plate|image|photo|exhibit|"
    r"شكل|الشكل|جدول|الجدول|صورة|الصورة|رسم|مخطط|خريطة)\s*[\d٠-٩ivxlcdmIVXLCDM]*\s*[:.\-–—]?",
    re.I,
)
BOLD_FONT_MARKERS = ("bold", "black", "heavy", "demibold", "semibold", "semi-bold", "extrabold", "demi")
ITALIC_FONT_MARKERS = ("italic", "oblique", "slanted")
MONO_FONT_MARKERS = ("mono", "courier", "consolas", "inconsolata", "menlo", "sourcecode", "code")
BODY_ANGLE_RE = re.compile(r"^[A-Za-z]{1,3}$")


def _is_bold(span: dict[str, Any]) -> bool:
    font = str(span.get("font") or "").lower()
    return bool(span.get("flags", 0) & 16) or any(m in font for m in BOLD_FONT_MARKERS)


def _is_italic(span: dict[str, Any]) -> bool:
    font = str(span.get("font") or "").lower()
    return bool(span.get("flags", 0) & 2) or any(m in font for m in ITALIC_FONT_MARKERS)


def _is_mono(span: dict[str, Any]) -> bool:
    font = str(span.get("font") or "").lower()
    return bool(span.get("flags", 0) & 8) or any(m in font for m in MONO_FONT_MARKERS)


def _span_style(span: dict[str, Any], block_size: float, body_size: float) -> dict[str, Any]:
    style: dict[str, Any] = {}
    if _is_bold(span):
        style["bold"] = True
    if _is_italic(span):
        style["italic"] = True
    size = float(span.get("size") or 0)
    if size and size < block_size * 0.72 and block_size >= body_size * 0.9:
        style["sup"] = True
    elif span.get("flags", 0) & 1:
        style["sup"] = True
    if _is_mono(span):
        style["code"] = True
    color = span.get("color")
    if isinstance(color, int) and color >= 0 and block_size >= body_size * 0.9:
        # Only record non-black colours as run colour, to keep the JSON compact.
        if color not in (0, 0x000000):
            style["color"] = f"#{color & 0xFFFFFF:06x}"
    return style


def _join_lines(lines: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Join PDF lines into normalized text and runs; return (text, runs, stats)."""
    text_parts: list[str] = []
    runs: list[dict[str, Any]] = []
    sizes: Counter[float] = Counter()
    fonts: Counter[str] = Counter()
    colors: Counter[str] = Counter()
    bold_chars = 0
    total_chars = 0
    line_count = 0
    max_size = 0.0
    mono_chars = 0

    def push_runs(new_runs: list[dict[str, Any]]) -> None:
        for run in new_runs:
            if runs and {k: v for k, v in runs[-1].items() if k != "text"} == {
                k: v for k, v in run.items() if k != "text"
            }:
                runs[-1]["text"] += run["text"]
            else:
                runs.append(dict(run))

    def last_text() -> str:
        return text_parts[-1] if text_parts else ""

    for line in lines:
        spans = [s for s in line.get("spans", []) if str(s.get("text", "")).strip()]
        if not spans:
            continue
        line_text = "".join(str(s.get("text", "")) for s in spans)
        line_text = fix_arabic_presentation(line_text)
        # Strip soft hyphens and normalize line-internal whitespace.
        line_text = line_text.replace("\u00ad", "").replace("\u200b", "")
        if not line_text.strip():
            continue
        line_count += 1
        # Dominant size of the line for relative superscript detection.
        line_sizes: Counter[float] = Counter()
        for s in spans:
            t = str(s.get("text", ""))
            line_sizes[round(float(s.get("size") or 0), 1)] += len(t.strip())
            sizes[round(float(s.get("size") or 0), 1)] += len(t.strip())
            fam = friendly_font_name(str(s.get("font") or ""))
            if fam:
                fonts[fam] += len(t.strip())
            col = s.get("color")
            if isinstance(col, int) and col >= 0:
                colors[f"#{col & 0xFFFFFF:06x}"] += len(t.strip())
        line_max = max(line_sizes) if line_sizes else 0.0
        max_size = max(max_size, line_max)
        prev = last_text()
        # De-hyphenate wrapped Latin words; otherwise add a single space between lines.
        if prev and runs and prev.endswith("-") and len(prev) > 1 and line_text[:1].islower() and line_text[:1].isascii():
            if runs[-1]["text"].endswith("-"):
                runs[-1]["text"] = runs[-1]["text"][:-1]
            if text_parts:
                text_parts[-1] = text_parts[-1][:-1]
        elif prev and not prev.endswith((" ", "\n", "-")):
            push_runs([{"text": " "}])
            text_parts.append(" ")
        for span in spans:
            raw = fix_arabic_presentation(str(span.get("text", "")))
            piece = normalize_ws(raw)
            if not piece:
                continue
            # Preserve explicit spaces around spans when present.
            if raw[:1].isspace() and text_parts and not last_text().endswith(" "):
                push_runs([{"text": " "}])
                text_parts.append(" ")
            style = _span_style(span, line_max or 1.0, 1.0)
            run = {**style, "text": piece}
            push_runs([run])
            text_parts.append(piece)
            n = len(piece)
            total_chars += n
            if style.get("bold"):
                bold_chars += n
            if style.get("code"):
                mono_chars += n
            if raw[-1:].isspace() and not line_text.endswith(" "):
                pass
        # Preserve real spaces between spans that had trailing whitespace.
        if line_text != line_text.rstrip() and not text_parts[-1].endswith(" "):
            push_runs([{"text": " "}])
            text_parts.append(" ")
        # Note: entering next line should not double-space.
        if text_parts and text_parts[-1].endswith(" "):
            pass

    text = clean_text("".join(text_parts))
    stats = {
        "sizes": sizes,
        "fonts": fonts,
        "colors": colors,
        "bold_ratio": bold_chars / max(1, total_chars),
        "mono_ratio": mono_chars / max(1, total_chars),
        "max_size": max_size,
        "lines": line_count,
        "chars": total_chars,
    }
    return text, runs, stats


def _parse_list_lines(lines: list[str]) -> list[dict[str, Any]] | None:
    """If a block is a list, return list items with marker metadata."""
    if not lines:
        return None
    first = lines[0].strip()
    bm = BULLET_RE.match(first)
    om = ORDERED_RE.match(first)
    if not (bm or om):
        return None
    ordered = bool(om and not bm)
    items: list[dict[str, Any]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        m = ORDERED_RE.match(stripped) if ordered else BULLET_RE.match(stripped)
        if m:
            marker = m.group(1)
            body = m.group(2)
            if ordered:
                digits = re.sub(r"\D", "", marker)
                digits = digits.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
                try:
                    index = int(digits) if digits else len(items) + 1
                except ValueError:
                    index = len(items) + 1
            else:
                index = 1
            items.append(
                {
                    "text": body,
                    "meta": {
                        "ordered": ordered,
                        "index": index,
                        "depth": 1,
                        "marker": marker if ordered else "•",
                    },
                }
            )
        elif items:
            items[-1]["text"] = clean_text(items[-1]["text"] + " " + stripped)
    if not items:
        return None
    return items


def _looks_like_table(lines: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Detect simple tables drawn as aligned text columns (two or more columns, multi-row)."""
    texts = [" ".join(s.get("text", "") for s in ln.get("spans", [])).strip() for ln in lines]
    texts = [t for t in texts if t]
    if len(texts) < 2:
        return None
    # Look for consistent wide gaps (2+ spaces or tabs) producing the same column count.
    split_rows = [re.split(r"\s{3,}|\t+", re.sub(r"\s{3,}", "  |  ", t)).strip(" |") for t in texts]
    # Simpler: require explicit multiple columns by x positions in spans.
    col_positions: list[tuple[float, ...]] = []
    for ln in lines:
        spans = ln.get("spans", [])
        if len(spans) >= 2:
            starts = tuple(sorted({round(float(s["bbox"][0]) / 12) * 12 for s in spans if str(s.get("text", "")).strip()}))
            if len(starts) >= 2:
                col_positions.append(starts)
    if len(col_positions) >= 2:
        common = Counter(col_positions).most_common(1)[0][0]
        if len(common) >= 2:
            col_count = len(common)
            rows = []
            for ln in lines:
                cells = [""] * col_count
                for s in ln.get("spans", []):
                    txt = clean_text(str(s.get("text", "")))
                    if not txt:
                        continue
                    x = float(s["bbox"][0]) + 2
                    idx = 0
                    for i, c in enumerate(common):
                        if x >= c - 4:
                            idx = i
                    cells[idx] = (cells[idx] + " " + txt).strip()
                rows.append(cells)
            if len(rows) >= 2 and col_count >= 2 and any(any(c for c in r) for r in rows):
                return {"rows": rows, "header_rows": 1 if len(rows) > 1 else 0}
    rows = []
    for t in texts:
        if "  |  " in t:
            rows.append([c.strip() for c in t.split("  |  ")])
    if len(rows) >= 2 and len({len(r) for r in rows}) == 1 and len(rows[0]) >= 2:
        return {"rows": rows, "header_rows": 1}
    return None


def extract_pdf(ctx: ExtractContext) -> ExtractResult:
    path = ctx.path
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:
        raise ReaBookError(
            "invalid_pdf",
            f"Could not open PDF: {exc}",
            hint="Make sure the file is a complete, unencrypted PDF.",
        ) from exc
    try:
        if doc.needs_pass:
            if not doc.authenticate(""):
                raise ReaBookError(
                    "pdf_encrypted",
                    "This PDF is password-protected. REA Book does not bypass encryption.",
                    hint="Export or save an authorized, unencrypted copy of the PDF first.",
                )
        if doc.page_count == 0:
            raise ReaBookError("empty_pdf", "The PDF has no pages.")
        raw_meta = doc.metadata or {}
        toc = []
        try:
            for entry in doc.get_toc(simple=True) or []:
                level, title, page = (list(entry) + [None, None, None])[:3]
                try:
                    level_i = int(level)
                    page_i = int(page)
                except (TypeError, ValueError):
                    continue
                if title and 1 <= page_i <= doc.page_count and level_i >= 1:
                    toc.append({"level": level_i, "title": clean_text(str(title)), "page": page_i})
        except Exception:
            toc = []

        warnings: list[dict[str, Any]] = []
        page_count = doc.page_count
        page_dims: Counter[tuple[float, float]] = Counter()
        page_rects: list[tuple[float, float]] = []

        # ---------------- pass 1: statistics, furniture, image repeats ----------------
        zone_counter: Counter[str] = Counter()
        zone_pages: dict[str, set[int]] = defaultdict(set)
        zone_entries: list[tuple[int, str, float]] = []
        image_hash_pages: dict[str, set[int]] = defaultdict(set)
        size_weight: Counter[float] = Counter()
        font_weight: Counter[str] = Counter()
        color_weight: Counter[str] = Counter()
        text_chars_per_page: list[int] = []
        total_text_chars = 0

        for pno in range(page_count):
            page = doc[pno]
            rect = page.rect
            page_rects.append((float(rect.width), float(rect.height)))
            page_dims[(round(float(rect.width), 1), round(float(rect.height), 1))] += 1
            try:
                pdict = page.get_text("dict", sort=False)
            except Exception:
                pdict = {"blocks": []}
            page_chars = 0
            for block in pdict.get("blocks", []):
                if block.get("type") == 1:
                    blob = block.get("image")
                    if isinstance(blob, (bytes, bytearray)) and len(blob) >= 200:
                        image_hash_pages[sha1_bytes(bytes(blob))].add(pno)
                    continue
                for line in block.get("lines", []):
                    line_text = "".join(str(s.get("text", "")) for s in line.get("spans", []))
                    page_chars += len(line_text.strip())
                    for span in line.get("spans", []):
                        t = str(span.get("text", "")).strip()
                        if not t:
                            continue
                        size = round(float(span.get("size") or 0), 1)
                        size_weight[size] += len(t)
                        fam = friendly_font_name(str(span.get("font") or ""))
                        if fam:
                            font_weight[fam] += len(t)
                        col = span.get("color")
                        if isinstance(col, int) and col >= 0:
                            color_weight[f"#{col & 0xFFFFFF:06x}"] += len(t)
                # Header/footer zone furniture detection.
                bbox = block.get("bbox") or (0, 0, 0, 0)
                if block.get("type") == 0 and rect.height > 0:
                    top_zone = bbox[3] <= rect.height * 0.15
                    bottom_zone = bbox[1] >= rect.height * 0.85
                    if top_zone or bottom_zone:
                        btext = clean_text(" ".join(
                            "".join(str(s.get("text", "")) for s in ln.get("spans", []))
                            for ln in block.get("lines", [])
                        ))
                        if not btext:
                            continue
                        if PAGE_NUMBER_RE.match(btext):
                            key = f"__pagenum__{re.sub(r'[^\\w٠-٩]', '', btext)}"
                            zone_counter[key] += 1
                            zone_pages[key].add(pno)
                            continue
                        key = normalize_match_text(re.sub(r"[0-9٠-٩]+", "", btext))
                        if 3 <= len(key) <= 90:
                            zone_counter[key] += 1
                            zone_pages[key].add(pno)
                            block_size = max(
                                (float(s.get("size") or 0) for ln in block.get("lines", []) for s in ln.get("spans", [])),
                                default=0.0,
                            )
                            zone_entries.append((pno, key, block_size))
            text_chars_per_page.append(page_chars)
            total_text_chars += page_chars

        body_size = size_weight.most_common(1)[0][0] if size_weight else 11.0
        body_font = font_weight.most_common(1)[0][0] if font_weight else ""
        body_color = color_weight.most_common(1)[0][0] if color_weight else "#000000"
        # The heaviest font is often the dominant body face; strip numeric fragments.
        if body_font and BODY_ANGLE_RE.match(body_font):
            body_font = ""

        furniture_keys: set[str] = set()
        if page_count >= 2 and zone_entries:
            key_pages: dict[str, set[int]] = defaultdict(set)
            key_bodylike: dict[str, bool] = defaultdict(bool)
            for pno_z, key_z, size_z in zone_entries:
                key_pages[key_z].add(pno_z)
                if 0 < size_z <= body_size * 1.2:
                    key_bodylike[key_z] = True
            threshold = 2 if page_count <= 4 else max(2, math.ceil(page_count * 0.35))
            for key_z, pages_hit in key_pages.items():
                if len(key_z) > 90 or not key_bodylike.get(key_z):
                    continue
                if len(pages_hit) >= threshold:
                    furniture_keys.add(key_z)
        repeated_image_hashes = {
            h
            for h, pages_hit in image_hash_pages.items()
            if len(pages_hit) >= max(3, math.ceil(page_count * 0.35))
        }

        scanned_pages = [i + 1 for i, c in enumerate(text_chars_per_page) if c < 8]
        if page_count > 0 and len(scanned_pages) == page_count:
            raise ReaBookError(
                "pdf_no_text",
                "This PDF has no extractable text layer (likely scanned images).",
                hint="Run OCR on the PDF first (or use an EPUB/DOCX/text source) and analyze the text-based file.",
            )
        if scanned_pages:
            warnings.append(
                warning(
                    "scanned_pages",
                    f"{len(scanned_pages)} of {page_count} page(s) appear to have no text layer and were skipped.",
                    hint="OCR those pages first if they contain content you need.",
                    severity="warning",
                    pages=scanned_pages[:20],
                )
            )

        modal_w, modal_h = page_dims.most_common(1)[0][0]
        page_width_pt, page_height_pt = modal_w, modal_h

        # ---------------- helpers for pass 2 ----------------
        collector = AssetCollector(ctx)
        headings_candidates: list[dict[str, Any]] = []  # block dicts referenced in items
        items: list[dict[str, Any]] = []  # ordered content: {"page":, "bbox":, "blocks": [...], "size": float}
        page_body_bounds: list[tuple[float, float, float, float]] = []  # x0, x1, y0, y1 per page (unused fallback)
        body_line_boxes: list[tuple[float, float, float, float]] = []  # x0, y0, x1, y1 in page coords
        body_page_sizes: dict[int, tuple[float, float]] = {}
        line_gaps: list[float] = []
        body_text_samples: list[str] = []
        title_emitted = False
        first_page_largest: dict[str, Any] | None = None
        suspected_table_count = 0

        clean_title = clean_text(str(raw_meta.get("title") or ""))
        if re.search(r"\.(pdf|docx?)$", clean_title, re.I) or clean_title.lower() in (
            "untitled",
            "microsoft word",
            "",
        ):
            clean_title = ""

        for pno in range(page_count):
            page = doc[pno]
            rect = page.rect
            width, height = float(rect.width), float(rect.height)
            if width <= 0 or height <= 0:
                continue
            page_no = pno + 1
            try:
                pdict = page.get_text("dict", sort=False)
            except Exception:
                pdict = {"blocks": []}

            page_items: list[dict[str, Any]] = []
            page_body_boxes: list[tuple[float, float, float, float]] = []
            block_index = 0
            image_counter = 0

            for block in pdict.get("blocks", []):
                bbox = tuple(round(float(v), 2) for v in (block.get("bbox") or (0, 0, 0, 0)))
                block_max_size = max(
                    (
                        float(sp.get("size") or 0)
                        for ln in block.get("lines", [])
                        for sp in ln.get("spans", [])
                        if str(sp.get("text", "")).strip()
                    ),
                    default=0.0,
                )
                zone_like = block_max_size <= body_size * 1.25

                # ---- images ----
                if block.get("type") == 1:
                    blob = block.get("image")
                    if not isinstance(blob, (bytes, bytearray)) or len(blob) < 150:
                        continue
                    sha = sha1_bytes(bytes(blob))
                    if sha in repeated_image_hashes and page_no > 1:
                        continue
                    w = int(block.get("width") or 0)
                    h = int(block.get("height") or 0)
                    if w < 48 or h < 48:
                        continue
                    ext = str(block.get("ext") or "png").lower()
                    if ext == "jpeg":
                        ext = "jpg"
                    area_ratio = max(0.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])) / max(1.0, width * height)
                    kind = "cover" if (page_no == 1 and (area_ratio >= 0.45 or image_counter == 0)) else "illustration"
                    asset = collector.add_bytes(
                        bytes(blob),
                        ext,
                        kind=kind,
                        width=w,
                        height=h,
                        page=page_no,
                        confidence=0.85,
                        min_bytes=128,
                    )
                    image_counter += 1
                    if asset is None:
                        continue
                    page_items.append(
                        {
                            "page": page_no,
                            "bbox": bbox,
                            "size": 0.0,
                            "blocks": [
                                {
                                    "type": "image",
                                    "text": "",
                                    "page": page_no,
                                    "bbox": list(bbox),
                                    "confidence": 0.85,
                                    "source": "extracted",
                                    "meta": {"asset_id": asset["id"]},
                                }
                            ],
                        }
                    )
                    continue

                # ---- text blocks ----
                raw_lines = []
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    line_text = "".join(str(s.get("text", "")) for s in spans)
                    if not line_text.strip():
                        continue
                    nkey = normalize_match_text(re.sub(r"[0-9٠-٩]+", "", line_text))
                    in_zone = bbox[3] <= height * 0.15 or bbox[1] >= height * 0.85
                    if in_zone and zone_like and (
                        PAGE_NUMBER_RE.match(line_text.strip()) or (len(nkey) >= 3 and nkey in furniture_keys)
                    ):
                        continue
                    # Drop page-number-only lines in either zone even if the block straddles it.
                    if PAGE_NUMBER_RE.match(line_text.strip()) and (bbox[3] <= height * 0.11 or bbox[1] >= height * 0.89):
                        continue
                    raw_lines.append(line)
                if not raw_lines:
                    continue

                text, runs, stats = _join_lines(raw_lines)
                if not text or not runs:
                    continue
                # Collect line extents for margin inference (body-sized text only).
                for ln in raw_lines:
                    spans_ln = [sp for sp in ln.get("spans", []) if str(sp.get("text", "")).strip()]
                    sizes_ln = [float(sp.get("size") or 0) for sp in spans_ln]
                    if not sizes_ln:
                        continue
                    mid_size = median(sizes_ln)
                    if body_size and 0.82 * body_size <= mid_size <= 1.18 * body_size:
                        lb = ln.get("bbox") or bbox
                        body_line_boxes.append((float(lb[0]), float(lb[1]), float(lb[2]), float(lb[3])))
                        body_page_sizes[page_no] = (width, height)
                # If all lines of the block were furniture, drop it.
                nkey_block = normalize_match_text(re.sub(r"[0-9٠-٩]+", "", text))
                if nkey_block and nkey_block in furniture_keys and len(text) <= 100 and zone_like:
                    continue

                # Dominant size/font for the block.
                dom_size = stats["sizes"].most_common(1)[0][0] if stats["sizes"] else body_size
                dom_font = stats["fonts"].most_common(1)[0][0] if stats["fonts"] else ""
                size_ratio = dom_size / body_size if body_size else 1.0
                n_chars = len(text)
                n_words = len(text.split())

                # Re-evaluate superscript relative to body size for spans.
                for run in runs:
                    if run.get("sup") and dom_size < body_size * 0.95:
                        # Inline superscripts only make sense in normal-size paragraphs.
                        run.pop("sup", None)

                line_texts = [
                    clean_text(" ".join(str(s.get("text", "")) for s in ln.get("spans", [])))
                    for ln in raw_lines
                ]
                line_texts = [t for t in line_texts if t]

                # table detection (aligned spans)
                table_meta = None
                if len(raw_lines) >= 2 and stats.get("lines", 0) >= 2:
                    table_meta = _looks_like_table(raw_lines)
                if table_meta:
                    suspected_table_count += 1
                    page_items.append(
                        {
                            "page": page_no,
                            "bbox": bbox,
                            "size": dom_size,
                            "blocks": [
                                {
                                    "type": "table",
                                    "text": "",
                                    "page": page_no,
                                    "bbox": list(bbox),
                                    "confidence": 0.7,
                                    "source": "extracted",
                                    "meta": table_meta,
                                }
                            ],
                        }
                    )
                    continue

                # footnote: small type in the lower half of the page
                is_footnote = (
                    dom_size <= body_size * 0.86
                    and bbox[1] >= height * 0.55
                    and n_chars <= 900
                    and stats["lines"] >= 1
                )
                if is_footnote:
                    block_dict = make_text_block(
                        "footnote",
                        runs=runs,
                        page=page_no,
                        bbox=list(bbox),
                        confidence=0.68 if dom_size < body_size * 0.8 else 0.55,
                    )
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                    )
                    continue

                # list blocks
                list_items = None
                if stats["lines"] >= 1:
                    candidate_lines = line_texts if line_texts else [text]
                    list_items = _parse_list_lines(candidate_lines)
                if list_items and all(len(it["text"]) <= 600 for it in list_items):
                    blocks_out = []
                    for it in list_items:
                        blocks_out.append(
                            make_text_block(
                                "list_item",
                                text=it["text"],
                                page=page_no,
                                bbox=list(bbox),
                                confidence=0.82,
                                meta=it["meta"],
                            )
                        )
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": blocks_out}
                    )
                    continue

                # caption
                is_caption = (
                    bool(CAPTION_RE.match(text))
                    and n_words <= 40
                    and n_chars <= 240
                    and (dom_size <= body_size * 1.05 or stats["bold_ratio"] > 0.4)
                )
                if is_caption:
                    block_dict = make_text_block(
                        "caption",
                        runs=runs,
                        page=page_no,
                        bbox=list(bbox),
                        confidence=0.7,
                    )
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                    )
                    continue

                # code
                if stats["mono_ratio"] >= 0.6 and stats["lines"] >= 1:
                    block_dict = make_text_block(
                        "code",
                        runs=runs,
                        page=page_no,
                        bbox=list(bbox),
                        confidence=0.8,
                    )
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                    )
                    continue

                # title (metadata match on an early page)
                if (
                    clean_title
                    and not title_emitted
                    and page_no <= 3
                    and n_chars <= 180
                    and dom_size >= body_size * 0.95
                    and text_similarity(text, clean_title) >= 0.82
                ):
                    block_dict = make_text_block(
                        "title",
                        runs=runs,
                        page=page_no,
                        bbox=list(bbox),
                        confidence=0.92,
                    )
                    title_emitted = True
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                    )
                    continue

                # heading candidate
                heading_eligible = (
                    2 <= n_chars <= 160
                    and stats["lines"] <= 5
                    and n_words <= 26
                    and size_ratio >= 1.12
                    and (stats["bold_ratio"] >= 0.35 or size_ratio >= 1.25)
                )
                if not heading_eligible and 2 <= n_chars <= 100 and stats["lines"] <= 2:
                    if stats["bold_ratio"] >= 0.85 and size_ratio >= 0.98 and CHAPTER_RE.match(text):
                        heading_eligible = True
                if not heading_eligible and 2 <= n_chars <= 110 and stats["lines"] <= 2:
                    if stats["bold_ratio"] >= 0.85 and 0.97 <= size_ratio <= 1.15 and n_words <= 12:
                        # Bold standalone subheads at body size.
                        if not text.endswith((".", "!", "?", "،", "؛", ":")):
                            heading_eligible = True
                if heading_eligible and page_no == 1 and not CHAPTER_RE.match(text):
                    # Large cover text (author / publisher) is not a heading unless it is very short and styled as a chapter.
                    if size_ratio >= 1.15 and not stats["bold_ratio"] >= 0.9 and not clean_title:
                        heading_eligible = False
                if heading_eligible:
                    block_dict = make_text_block(
                        "heading",
                        runs=runs,
                        page=page_no,
                        bbox=list(bbox),
                        confidence=0.62,
                        level=2,
                    )
                    block_dict["_size"] = dom_size
                    block_dict["_size_ratio"] = size_ratio
                    block_dict["_bold_ratio"] = stats["bold_ratio"]
                    headings_candidates.append(block_dict)
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                    )
                    continue

                # quote: indented relative to the page body margins and/or italic
                left_margin = width * 0.08
                right_margin = width * 0.08
                indented = bbox[0] >= left_margin + dom_size * 1.8 or bbox[2] <= width - right_margin - dom_size * 1.8
                italic_ratio = 1.0 if all(r.get("italic") for r in runs if r.get("text", "").strip()) else 0.0
                if indented and n_chars <= 1200 and (italic_ratio >= 1.0 or bbox[0] >= width * 0.16):
                    block_dict = make_text_block(
                        "quote",
                        runs=runs,
                        page=page_no,
                        bbox=list(bbox),
                        confidence=0.58,
                    )
                    page_items.append(
                        {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                    )
                    continue

                # regular paragraph
                block_dict = make_text_block(
                    "paragraph",
                    runs=runs,
                    page=page_no,
                    bbox=list(bbox),
                    confidence=0.85,
                )
                page_items.append(
                    {"page": page_no, "bbox": bbox, "size": dom_size, "blocks": [block_dict]}
                )

                # body design statistics
                if abs(size_ratio - 1.0) <= 0.08 and n_chars >= 25:
                    page_body_boxes.append(bbox)
                    body_text_samples.append(text)
                    # line gap estimate (baseline distance / body size)
                    prev_origin = None
                    for ln in raw_lines:
                        spans = ln.get("spans") or []
                        if not spans or not spans[0].get("origin"):
                            continue
                        origin = float(spans[0]["origin"][1])
                        if prev_origin is not None:
                            gap = (origin - prev_origin) / body_size
                            if 0.9 <= gap <= 2.6:
                                line_gaps.append(gap)
                        prev_origin = origin
                block_index += 1

            # ---- page ordering (two-column aware) ----
            if len(page_items) >= 3:
                text_boxes = [it for it in page_items if it["blocks"][0].get("type") != "image"]
                if len(text_boxes) >= 4:
                    mid = width / 2.0
                    narrow = [it for it in page_items if (it["bbox"][2] - it["bbox"][0]) < width * 0.52]
                    left = [it for it in narrow if (it["bbox"][0] + it["bbox"][2]) / 2 < mid]
                    right = [it for it in narrow if (it["bbox"][0] + it["bbox"][2]) / 2 >= mid]
                    if len(left) >= 2 and len(right) >= 2 and len(narrow) >= 0.65 * len(page_items):
                        wide = [it for it in page_items if (it["bbox"][2] - it["bbox"][0]) >= width * 0.52]
                        col_top = min(min(it["bbox"][1] for it in left), min(it["bbox"][1] for it in right)) if left and right else 0
                        col_bottom = max(max(it["bbox"][3] for it in left), max(it["bbox"][3] for it in right)) if left and right else height
                        ordered: list[tuple[int, float, float, dict[str, Any]]] = []
                        for it in left:
                            ordered.append((1, it["bbox"][1], it["bbox"][0], it))
                        for it in right:
                            ordered.append((2, it["bbox"][1], it["bbox"][0], it))
                        for it in wide:
                            col = 0 if it["bbox"][1] <= col_top + height * 0.08 else 3
                            if col == 0 and it["bbox"][3] > col_bottom + height * 0.2:
                                col = 3
                            ordered.append((col, it["bbox"][1], it["bbox"][0], it))
                        ordered.sort(key=lambda t: (t[0], t[1], t[2]))
                        page_items = [t[3] for t in ordered]
                    else:
                        page_items.sort(key=lambda it: (round(it["bbox"][1], 0), it["bbox"][0]))
                else:
                    page_items.sort(key=lambda it: (it["bbox"][1], it["bbox"][0]))
            else:
                page_items.sort(key=lambda it: (round(it["bbox"][1], 0), it["bbox"][0]))

            items.extend(page_items)

        # ---------------- TOC matching & heading levels ----------------
        toc_used = set()
        toc_matched = 0
        matched_ids: dict[int, dict[str, Any]] = {}
        for entry in toc:
            best = None
            best_score = 0.0
            best_idx = -1
            for idx, cand in enumerate(headings_candidates):
                if idx in matched_ids:
                    continue
                cpage = cand.get("page") or 0
                if not (entry["page"] - 1 <= cpage <= entry["page"] + 1):
                    continue
                sim = text_similarity(cand.get("text", ""), entry["title"])
                if cpage == entry["page"]:
                    sim += 0.05
                if sim > best_score:
                    best_score = sim
                    best = cand
                    best_idx = idx
            if best is not None and best_score >= 0.72:
                best["level"] = max(1, min(6, int(entry["level"])))
                best["confidence"] = 0.95
                best["meta"] = {**(best.get("meta") or {}), "toc": True, "toc_level": entry["level"]}
                matched_ids[best_idx] = best
                toc_matched += 1
                toc_used.add(id(entry))

        # Cluster unmatched headings by font size.
        unmatched = [c for i, c in enumerate(headings_candidates) if i not in matched_ids]
        size_clusters: list[float] = sorted({round(float(c.get("_size", body_size)), 1) for c in unmatched}, reverse=True)
        # Merge near-identical sizes (within 0.8pt).
        merged_sizes: list[float] = []
        for s in size_clusters:
            if merged_sizes and abs(merged_sizes[-1] - s) < 0.8:
                continue
            merged_sizes.append(s)
        size_to_level = {s: min(4, i + 1) for i, s in enumerate(merged_sizes)}
        for cand in unmatched:
            size = round(float(cand.get("_size", body_size)), 1)
            level = 1
            for ms, lvl in size_to_level.items():
                if abs(ms - size) < 0.8:
                    level = lvl
                    break
            ratio = float(cand.get("_size_ratio", 1.0))
            bold = float(cand.get("_bold_ratio", 0.0))
            text_val = cand.get("text", "")
            if ratio < 1.05:
                # Bold body-size subhead: push to a lower heading level.
                level = 3
            elif ratio < 1.25 and level == 1 and len(merged_sizes) > 1:
                # Second-tier heading sizes should not become chapters.
                level = 2
            if CHAPTER_RE.match(text_val) and ratio >= 1.05:
                level = 1
            cand["level"] = max(1, min(6, int(level)))
            if ratio >= 1.35 and bold >= 0.6:
                cand["confidence"] = 0.84
            elif ratio >= 1.15:
                cand["confidence"] = 0.78
            else:
                cand["confidence"] = 0.6
            cand.pop("_size", None)
            cand.pop("_size_ratio", None)
            cand.pop("_bold_ratio", None)
        for cand in matched_ids.values():
            cand.pop("_size", None)
            cand.pop("_size_ratio", None)
            cand.pop("_bold_ratio", None)

        # ---------------- assemble blocks & link captions ----------------
        blocks: list[dict[str, Any]] = []
        for item in items:
            blocks.extend(item["blocks"])
        for i, block in enumerate(blocks):
            if block.get("type") == "caption" and i > 0 and blocks[i - 1].get("type") == "image":
                img_meta = blocks[i - 1].setdefault("meta", {})
                img_meta["caption"] = block.get("text", "")
                asset_id = img_meta.get("asset_id")
                if asset_id:
                    for a in collector.assets:
                        if a["id"] == asset_id and not a.get("caption"):
                            a["caption"] = block.get("text", "")

        # ---------------- warnings ----------------
        if not blocks:
            warnings.append(warning("empty_document", "No readable blocks were extracted from the PDF."))
        if any(b.get("type") == "image" for b in blocks) and not any(b.get("type") == "paragraph" for b in blocks):
            warnings.append(
                warning(
                    "image_only_content",
                    "Only images were found; the PDF may be a scanned book without OCR.",
                    severity="warning",
                )
            )
        arabic_sample = "\n".join(body_text_samples[:40])
        if suspicious_reversal(arabic_sample, "rtl"):
            warnings.append(
                warning(
                    "possible_reversed_rtl",
                    "Extracted Arabic text looks reversed (visual order).",
                    hint="Verify a sample in BOOK.md; if reversed, re-export the PDF with logical text order.",
                    severity="warning",
                )
            )
        if suspected_table_count:
            warnings.append(
                warning(
                    "tables_inferred_from_layout",
                    f"{suspected_table_count} table(s) were inferred from aligned PDF text; verify rows and header cells.",
                    severity="info",
                )
            )
        if page_count >= 20 and not toc and not headings_candidates:
            warnings.append(
                warning(
                    "no_outline",
                    "No PDF outline or heading styles were detected; structure inference will be weak.",
                    hint="Review headings carefully or add a PDF outline before analysis.",
                )
            )

        # ---------------- design source ----------------
        outline_count = len(toc)
        if toc and toc_matched < max(1, int(len(toc) * 0.6)):
            warnings.append(
                warning(
                    "toc_partial_match",
                    f"Only {toc_matched} of {outline_count} outline entries matched extracted text.",
                    hint="Heading levels may need review.",
                    severity="info",
                )
            )
        design: dict[str, Any] = {
            "body_size_pt": round(body_size, 1),
            "body_color": body_color,
            "width_mm": round(modal_w * 25.4 / 72.0, 1),
            "height_mm": round(modal_h * 25.4 / 72.0, 1),
        }
        if body_font:
            design["body_font"] = body_font
        heading_font = ""
        for b in headings_candidates:
            for r in b.get("runs") or []:
                if _is_bold({"font": r.get("font", ""), "flags": 0}) or r.get("font"):
                    fam = r.get("font")
                    if fam:
                        heading_font = fam
                        break
            if heading_font:
                break
        if heading_font:
            design["heading_font"] = heading_font
        elif body_font:
            design["heading_font"] = body_font
        if line_gaps:
            design["line_height"] = round(median(line_gaps), 2)
        is_rtl = any(re.search(r"[\u0600-\u06FF]", t) for t in body_text_samples[:10])
        if body_line_boxes and len(set(body_page_sizes)) >= 1:
            x0s = [b[0] for b in body_line_boxes]
            x1s = [b[2] for b in body_line_boxes]
            y0s = [b[1] for b in body_line_boxes]
            y1s = [b[3] for b in body_line_boxes]
            x0 = _percentile(x0s, 0.10)
            x1 = _percentile(x1s, 0.90)
            y0 = _percentile(y0s, 0.05)
            y1 = _percentile(y1s, 0.95)
            horizontal_ok = (x1 - x0) >= modal_w * 0.32
            vertical_ok = (y1 - y0) >= modal_h * 0.35 and page_count >= 2
            if horizontal_ok:
                left_mm = min(max(0.0, x0 * 25.4 / 72.0), modal_w * 25.4 / 72.0 * 0.35)
                right_mm = min(max(0.0, (modal_w - x1) * 25.4 / 72.0), modal_w * 25.4 / 72.0 * 0.35)
                design["margin_left_mm"] = round(left_mm, 1)
                design["margin_right_mm"] = round(right_mm, 1)
                if is_rtl:
                    design["margin_inner_mm"] = round(right_mm, 1)
                    design["margin_outer_mm"] = round(left_mm, 1)
                else:
                    design["margin_inner_mm"] = round(left_mm, 1)
                    design["margin_outer_mm"] = round(right_mm, 1)
            if vertical_ok:
                top_mm = min(max(0.0, y0 * 25.4 / 72.0), modal_h * 25.4 / 72.0 * 0.35)
                bottom_mm = min(max(0.0, (modal_h - y1) * 25.4 / 72.0), modal_h * 25.4 / 72.0 * 0.35)
                design["margin_top_mm"] = round(top_mm, 1)
                design["margin_bottom_mm"] = round(bottom_mm, 1)
            design["margin_confidence"] = "ok" if (horizontal_ok and vertical_ok) else "low"
        if is_rtl:
            design["direction"] = "rtl"
        design["pages"] = page_count
        design["confidence"] = 0.72 if toc_matched else (0.6 if headings_candidates else 0.5)

        # ---------------- metadata ----------------
        title = clean_title
        if not title and headings_candidates:
            # largest heading or title-styled block on early pages
            best = max(
                (b for b in headings_candidates if (b.get("page") or 99) <= 3),
                key=lambda b: (float(b.get("level") or 1) == 1, -int(b.get("page") or 0)),
                default=None,
            )
            if best is not None:
                title = best.get("text", "")
        if not title:
            for b in blocks:
                if b.get("type") == "heading":
                    title = b.get("text", "")
                    break
        if not title:
            stem = re.sub(r"[_-]+", " ", ctx.path.stem).strip()
            title = stem.title() if stem.isascii() else (stem or "Untitled")
        author = clean_text(str(raw_meta.get("author") or ""))
        subject = clean_text(str(raw_meta.get("subject") or ""))
        year_match = re.search(r"(19|20)\d{2}", str(raw_meta.get("creationDate") or ""))
        year = year_match.group(0) if year_match else ""

        metadata = {
            "title": title,
            "subtitle": "",
            "author": author,
            "language": "",
            "publisher": "",
            "year": year,
            "isbn": "",
            "edition": "",
        }
        if subject and len(subject) <= 160:
            metadata["subject"] = subject
        if raw_meta.get("keywords"):
            metadata["keywords"] = clean_text(str(raw_meta.get("keywords")))[:300]
        if raw_meta.get("creator"):
            metadata["creator"] = clean_text(str(raw_meta.get("creator")))
        if raw_meta.get("producer"):
            metadata["producer"] = clean_text(str(raw_meta.get("producer")))

        return ExtractResult(
            format="pdf",
            metadata=metadata,
            blocks=blocks,
            assets=collector.assets,
            design_source=design,
            warnings=warnings,
            pages=page_count,
            extra={
                "outline": toc[:200],
                "page_size_pt": [round(modal_w, 1), round(modal_h, 1)],
                "scanned_pages": len(scanned_pages),
            },
        )
    finally:
        doc.close()

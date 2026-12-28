"""Plain-text book importer with conservative structure heuristics."""

from __future__ import annotations

import re
from typing import Any

from . import ExtractContext, ExtractResult, clean_text, make_text_block, warning
from ..utils import is_rtl_language, normalize_language, guess_language_from_text

ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"

EN_CHAPTER_RE = re.compile(
    r"^(?:chapter|part|book|section|prologue|epilogue|introduction|preface|foreword|"
    r"afterword|appendix|conclusion|contents|table of contents)\b[^\n]{0,70}$",
    re.I,
)
AR_CHAPTER_RE = re.compile(
    r"^(?:الفصل|الباب|الجزء|القسم|المقدمة|المقدّمة|الخاتمة|تمهيد|المبحث|المطلب|الكتاب|المحتويات|الفهرس)\b[^\n]{0,70}$"
)
ZH_CHAPTER_RE = re.compile(r"^第[一二三四五六七八九十百千\d]+[章节部回卷篇][^\n]{0,40}$")
NUM_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)+|\d+)[.)]?\s+(\S.{0,70})$")
ROMAN_HEADING_RE = re.compile(r"^([IVXLCDM]+)[.)]\s+(\S.{0,70})$")
LIST_BULLET_RE = re.compile(r"^\s*([-*•●▪◦‣–—])\s+(.*)$")
LIST_NUMBER_RE = re.compile(r"^\s*(\(?(\d+|[a-zA-Z]|[ivxlcdm]+|[٠-٩]+)[.)])\s+(.*)$")
QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")

ENCODINGS = (
    "utf-8-sig",
    "utf-8",
    "utf-16",
    "cp1256",
    "windows-1252",
    "cp1250",
    "latin-1",
)


def decode_text(data: bytes) -> tuple[str, str, bool]:
    """Return (text, encoding, lossy)."""
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16"), "utf-16", False
        except UnicodeDecodeError:
            pass
    for enc in ENCODINGS:
        try:
            text = data.decode(enc)
            return text, enc, False
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace"), "utf-8-replace", True


def _heading_level_and_confidence(line: str) -> tuple[int, float] | None:
    stripped = line.strip()
    if not stripped or len(stripped) > 100:
        return None
    # Do not treat sentences as headings.
    if stripped.endswith((".", "!", "?", "؟", "،", "؛", ":")) and not re.search(r"[.:]\s*\S+$", stripped):
        return None
    if AR_CHAPTER_RE.match(stripped):
        if stripped.startswith(("الجزء", "الكتاب", "القسم")):
            return 1, 0.9
        if stripped.startswith(("المبحث", "المطلب")):
            return 2, 0.82
        return 1, 0.88
    if EN_CHAPTER_RE.match(stripped):
        if re.match(r"^(?:part|book)\b", stripped, re.I):
            return 1, 0.88
        if re.match(r"^(?:section|contents|table of contents)\b", stripped, re.I):
            return 1, 0.75
        return 1, 0.9
    if ZH_CHAPTER_RE.match(stripped):
        return 1, 0.88
    m = NUM_HEADING_RE.match(stripped)
    if m:
        number = m.group(1)
        body = m.group(2).strip()
        if body and not body.endswith((".", "!", "?", "؟", ":", "،", "؛")):
            level = min(4, number.count(".") + 1)
            conf = 0.78 if "." in number else 0.62
            return level, conf
    m = ROMAN_HEADING_RE.match(stripped)
    if m and m.group(2).strip() and not m.group(2).strip().endswith((".", "!", "?", ":")):
        return 1, 0.7
    letters = [c for c in stripped if c.isalpha()]
    if (
        len(letters) >= 3
        and stripped == stripped.upper()
        and any("A" <= c <= "Z" for c in letters)
        and len(stripped) <= 64
        and not stripped.endswith((".", ",", ";", ":", "!", "?"))
        and not LIST_NUMBER_RE.match(stripped)
    ):
        return 1, 0.55
    return None


def _is_standalone_heading(lines: list[str], idx: int) -> bool:
    """Headings usually sit between blank lines or at document boundaries."""
    if idx == 0 or not lines[idx - 1].strip():
        return True
    # Chapter labels can follow a page-number line.
    prev = lines[idx - 1].strip()
    return bool(re.fullmatch(r"[-–—]?\s*[\d٠-٩ivxlcdmIVXLCDM]{1,6}\s*[-–—]?", prev))


def _dehyphenate_join(parts: list[str]) -> str:
    out = ""
    for raw in parts:
        part = raw.strip()
        if not part:
            continue
        if not out:
            out = part
        elif out.endswith("-") and len(out) > 1 and part[:1].islower():
            out = out[:-1] + part
        else:
            out = out + " " + part
    return out


def extract_text_file(ctx: ExtractContext) -> ExtractResult:
    data = ctx.path.read_bytes()
    text, encoding, lossy = decode_text(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    warnings: list[dict[str, Any]] = []
    if lossy:
        warnings.append(warning("encoding_fallback", "Text encoding was uncertain; decoded as UTF-8 with replacement characters."))
    if encoding not in ("utf-8", "utf-8-sig", "utf-16") and re.search(r"[\u0600-\u06FF]", text):
        warnings.append(
            warning(
                "legacy_encoding_detected",
                f"Decoded a non-UTF-8 file with {encoding}.",
                hint="Save the source as UTF-8 for best fidelity.",
                severity="info",
            )
        )

    blocks: list[dict[str, Any]] = []

    def flush_pending(kind: str | None, buf: list[str]) -> None:
        if not buf:
            return
        if kind == "paragraph":
            joined = _dehyphenate_join(buf)
            if joined:
                blocks.append(make_text_block("paragraph", text=joined))
        elif kind == "list_item":
            joined = _dehyphenate_join(buf)
            if joined:
                blocks.append(make_text_block("paragraph", text=joined))
        elif kind == "quote":
            joined = _dehyphenate_join(buf)
            if joined:
                blocks.append(make_text_block("quote", text=joined))
        elif kind == "code":
            code = "\n".join(line[4:] if line.startswith("    ") else line.lstrip("\t") for line in buf).rstrip()
            if code.strip():
                blocks.append(make_text_block("code", text=code))
        buf.clear()

    pending_kind: str | None = None
    pending_buf: list[str] = []
    blank_lines = sum(1 for line in lines if not line.strip())
    non_empty_lines = len([line for line in lines if line.strip()])
    multi_level_headings: list[tuple[int, float, str]] = []

    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()

        if not stripped:
            flush_pending(pending_kind, pending_buf)
            pending_kind = None
            continue

        # Indented code blocks only when preceded by a blank line and not continuing a paragraph.
        if (raw_line.startswith("    ") or raw_line.startswith("\t")) and pending_kind in (None, "code") and (idx == 0 or not lines[idx - 1].strip() or pending_kind == "code"):
            if pending_kind != "code":
                pending_kind = "code"
            pending_buf.append(raw_line)
            continue

        if pending_kind == "code":
            flush_pending("code", pending_buf)
            pending_kind = None

        # Setext-style headings: Title\n===== or -----
        if idx + 1 < len(lines) and stripped and re.fullmatch(r"[=\-]{3,}\s*", lines[idx + 1]) and len(stripped) <= 90:
            flush_pending(pending_kind, pending_buf)
            pending_kind = None
            level = 1 if lines[idx + 1].strip().startswith("=") else 2
            blocks.append(make_text_block("heading", text=stripped, level=level, confidence=0.8))
            continue
        if re.fullmatch(r"[=\-]{3,}\s*", stripped) and idx > 0 and lines[idx - 1].strip():
            continue

        # Lists (before headings so "1. item" inside a list stays a list).
        m_bullet = LIST_BULLET_RE.match(raw_line)
        m_num = LIST_NUMBER_RE.match(raw_line)
        heading_probe = _heading_level_and_confidence(stripped)
        treat_as_list = False
        list_ordered = False
        list_index = 1
        list_body = ""
        if m_bullet:
            treat_as_list = True
            list_body = m_bullet.group(2)
        elif m_num:
            # A single-number line followed by a blank line and prose is likely a chapter heading.
            is_multi_level = bool(re.match(r"^\s*\d+\.\d+", raw_line))
            if is_multi_level:
                treat_as_list = False
            else:
                nxt = idx + 1
                while nxt < len(lines) and not lines[nxt].strip():
                    nxt += 1
                follows_blank = idx + 1 >= len(lines) or not lines[idx + 1].strip()
                next_is_prose = nxt < len(lines) and len(lines[nxt].strip()) > 60
                looks_numbered_chapter = bool(re.match(r"^\s*\d+[.)]\s+\S", raw_line)) and heading_probe and heading_probe[0] == 1 and follows_blank and next_is_prose and (idx == 0 or not lines[idx - 1].strip())
                if looks_numbered_chapter:
                    treat_as_list = False
                else:
                    treat_as_list = True
                    list_ordered = True
                    num_txt = m_num.group(2)
                    if num_txt.isdigit():
                        list_index = int(num_txt)
                    else:
                        list_index = 1
                    list_body = m_num.group(3)

        if treat_as_list:
            flush_pending(pending_kind, pending_buf)
            pending_kind = "list_item"
            meta = {"ordered": list_ordered, "index": list_index, "depth": 1, "marker": (str(list_index) + ".") if list_ordered else "•"}
            block = make_text_block("list_item", text=list_body, meta=meta)
            blocks.append(block)
            pending_kind = None
            continue

        # Headings
        if heading_probe and _is_standalone_heading(lines, idx):
            level, conf = heading_probe
            # Single-number headings need an explicit blank line after them.
            if re.match(r"^\d+[.)]?\s+", stripped) and not (idx + 1 >= len(lines) or not lines[idx + 1].strip()):
                pass
            else:
                flush_pending(pending_kind, pending_buf)
                pending_kind = None
                blocks.append(make_text_block("heading", text=stripped, level=level, confidence=conf))
                multi_level_headings.append((level, conf, stripped))
                continue

        # Blockquote
        m_quote = QUOTE_RE.match(raw_line)
        if m_quote:
            if pending_kind not in (None, "quote"):
                flush_pending(pending_kind, pending_buf)
            pending_kind = "quote"
            pending_buf.append(m_quote.group(1))
            continue
        if pending_kind == "quote":
            flush_pending("quote", pending_buf)
            pending_kind = None

        # Continuation of a list item (wrapped line right after a list item with no blank line).
        if blocks and blocks[-1].get("type") == "list_item" and pending_kind is None and not m_bullet and not m_num:
            if idx > 0 and lines[idx - 1].strip() and not _is_standalone_heading(lines, idx):
                prev_marker = LIST_BULLET_RE.match(lines[idx - 1]) or LIST_NUMBER_RE.match(lines[idx - 1])
                if prev_marker:
                    prev_text = blocks[-1].get("text", "")
                    blocks[-1]["text"] = prev_text + " " + stripped
                    blocks[-1]["runs"] = [{"text": blocks[-1]["text"]}]
                    continue

        if pending_kind != "paragraph":
            pending_kind = "paragraph"
        pending_buf.append(raw_line)

    flush_pending(pending_kind, pending_buf)

    if blank_lines == 0 and non_empty_lines > 25:
        warnings.append(
            warning(
                "single_block_text",
                "The text file has no blank lines between paragraphs; paragraphs may be merged.",
                hint="Review the extracted blocks or reflow the source with blank lines before rebuilding.",
            )
        )
    if not blocks:
        warnings.append(warning("empty_document", "No text was found in the file."))

    stem_title = re.sub(r"[_-]+", " ", ctx.path.stem).strip() or ctx.path.stem
    metadata = {
        "title": stem_title.title() if stem_title.isascii() else stem_title,
        "author": "",
        "language": normalize_language(ctx.language_hint) or "",
    }
    return ExtractResult(
        format="text",
        metadata=metadata,
        blocks=blocks,
        warnings=warnings,
        extra={"encoding": encoding},
    )


def _unused_language_probe(text: str) -> str | None:
    return guess_language_from_text(text)

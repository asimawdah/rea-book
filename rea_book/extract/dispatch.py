"""Format detection and the unified ``extract_book`` entry point."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

from . import (
    ExtractContext,
    ExtractResult,
    finalize_blocks,
    infer_title_from_filename,
    resolve_language_direction,
    warning,
)
from ..models import block_plain_text
from ..utils import ReaBookError, normalize_language, normalize_ws

SUPPORTED_FORMATS = ("pdf", "epub", "docx", "markdown", "html", "text")

EXTENSION_MAP = {
    ".pdf": "pdf",
    ".epub": "epub",
    ".docx": "docx",
    ".md": "markdown",
    ".markdown": "markdown",
    ".mdown": "markdown",
    ".mkd": "markdown",
    ".html": "html",
    ".htm": "html",
    ".xhtml": "html",
    ".txt": "text",
    ".text": "text",
    ".rst": "text",
}

# Aliases accepted by the CLI/MCP for ``--format`` hints.
FORMAT_ALIASES = {
    "md": "markdown",
    "markdown": "markdown",
    "htm": "html",
    "html": "html",
    "xhtml": "html",
    "txt": "text",
    "text": "text",
    "docx": "docx",
    "word": "docx",
    "pdf": "pdf",
    "epub": "epub",
}


def sniff_format(path: Path) -> str | None:
    """Detect a format from file magic for files with missing/odd extensions."""
    try:
        with path.open("rb") as fh:
            head = fh.read(64)
    except OSError:
        return None
    if not head:
        return None
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        # OLE compound file: encrypted DOCX or legacy .doc — route to the DOCX
        # reader so the user gets a specific, actionable error.
        return "docx"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                if "mimetype" in names:
                    try:
                        mt = zf.read("mimetype").decode("ascii", "ignore").strip()
                    except Exception:
                        mt = ""
                    if mt == "application/epub+zip":
                        return "epub"
                if "META-INF/container.xml" in names and any(n.endswith(".opf") for n in names):
                    return "epub"
                if "word/document.xml" in names:
                    return "docx"
        except Exception:
            return None
        return None
    text_head = head.lstrip().lower()
    if text_head.startswith(b"<!doctype html") or text_head.startswith(b"<html"):
        return "html"
    return None


def detect_format(path: Path, format_hint: str | None = None) -> str:
    if format_hint:
        key = format_hint.strip().lower().lstrip(".")
        resolved = FORMAT_ALIASES.get(key)
        if not resolved:
            raise ReaBookError(
                "unsupported_format",
                f"Unsupported input format: {format_hint!r}",
                hint="Supported formats: pdf, epub, docx, md, html, txt.",
            )
        return resolved
    suffix = path.suffix.lower()
    if suffix in EXTENSION_MAP:
        return EXTENSION_MAP[suffix]
    sniffed = sniff_format(path)
    if sniffed:
        return sniffed
    raise ReaBookError(
        "unsupported_format",
        f"Cannot determine the format of {path.name!r}.",
        hint="Use a .pdf, .epub, .docx, .md, .html or .txt file, or pass --format.",
    )


def _direction_hint(result: ExtractResult) -> str | None:
    hint = result.metadata.get("_direction_hint")
    if hint in ("ltr", "rtl"):
        return str(hint)
    hint = result.design_source.get("direction")
    if hint in ("ltr", "rtl"):
        return str(hint)
    return None


def _sample_text(blocks: list[dict[str, Any]], limit: int = 30000) -> str:
    parts: list[str] = []
    size = 0
    for block in blocks:
        text = block_plain_text(block)
        if not text:
            continue
        parts.append(text)
        size += len(text)
        if size >= limit:
            break
    return "\n".join(parts)[:limit]


def extract_book(
    path: str | Path,
    assets_dir: str | Path,
    *,
    format_hint: str | None = None,
    collect_assets: bool = True,
    language_hint: str | None = None,
) -> ExtractResult:
    """Extract any supported book file into a normalized ``ExtractResult``.

    This is the single entry point used by the pipeline. Importers are loaded
    lazily so that optional heavy dependencies (PyMuPDF, python-docx) are only
    imported for the formats that need them.
    """
    path = Path(path).expanduser()
    if not path.exists():
        raise ReaBookError("file_not_found", f"Input file does not exist: {path}")
    if not path.is_file():
        raise ReaBookError("not_a_file", f"Input path is not a file: {path}")

    fmt = detect_format(path, format_hint)
    ctx = ExtractContext(
        path=path,
        assets_dir=Path(assets_dir),
        collect_assets=collect_assets,
        language_hint=normalize_language(language_hint) if language_hint else None,
    )

    if fmt == "pdf":
        from .pdf import extract_pdf

        result = extract_pdf(ctx)
    elif fmt == "docx":
        from .docx import extract_docx

        result = extract_docx(ctx)
    elif fmt == "epub":
        from .epub import extract_epub

        result = extract_epub(ctx)
    elif fmt == "markdown":
        from .markdown import extract_markdown

        result = extract_markdown(ctx)
    elif fmt == "html":
        from .html import extract_html

        result = extract_html(ctx)
    else:
        from .text import extract_text_file

        result = extract_text_file(ctx)

    # ---- normalization ----
    dir_hint = _direction_hint(result)
    metadata = dict(result.metadata or {})
    metadata.pop("_direction_hint", None)
    metadata = {k: v for k, v in metadata.items() if not str(k).startswith("_")}

    blocks = finalize_blocks(result.blocks)
    for block in blocks:
        for key in list(block):
            if str(key).startswith("_"):
                block.pop(key, None)
        meta = block.get("meta")
        if isinstance(meta, dict):
            block["meta"] = {k: v for k, v in meta.items() if not str(k).startswith("_")}

    sample = _sample_text(blocks)
    meta_lang = normalize_language(str(metadata.get("language") or ""))
    lang, direction, source = resolve_language_direction(
        meta_lang,
        sample,
        hint=ctx.language_hint,
    )
    if dir_hint and source != "hint":
        if dir_hint == "rtl" and direction == "ltr":
            direction = "rtl"
            source = "design_hint"
        elif dir_hint == "ltr" and direction == "ltr" and lang == "und":
            source = "design_hint"
    if lang == "und" and dir_hint == "rtl":
        # Unknown RTL language: keep language unset so presets choose fallbacks.
        lang = "und"

    if not metadata.get("title"):
        metadata["title"] = infer_title_from_filename(path)
    for key in ("subtitle", "author", "publisher", "year", "isbn", "edition"):
        if metadata.get(key) is None:
            metadata[key] = ""
        elif not isinstance(metadata[key], str):
            metadata[key] = str(metadata[key])
        else:
            metadata[key] = normalize_ws(metadata[key])
    metadata["title"] = normalize_ws(str(metadata.get("title") or ""))
    metadata["language"] = lang if lang and lang != "und" else ""

    # ---- design source normalization ----
    design = dict(result.design_source or {})
    design["direction"] = direction
    design["language"] = lang
    design.setdefault("confidence", 0.5)

    pages = result.pages
    if pages is None:
        page_numbers = [b.get("page") for b in blocks if isinstance(b.get("page"), int)]
        if page_numbers:
            pages = max(page_numbers)

    if not blocks:
        if not any(w.get("code") == "empty_document" for w in result.warnings):
            result.warnings.append(warning("empty_document", "No readable content blocks were extracted."))

    return ExtractResult(
        format=result.format,
        metadata=metadata,
        blocks=blocks,
        assets=result.assets or [],
        design_source=design,
        warnings=list(result.warnings or []),
        pages=pages,
        extra={
            **{k: v for k, v in (result.extra or {}).items() if not str(k).startswith("_")},
            "direction_source": source,
            "detected_language": lang,
            "original_path": str(path),
        },
    )

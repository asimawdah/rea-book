"""EPUB 3 exporter built directly on zipfile + XHTML (no ebooklib dependency)."""

from __future__ import annotations

import hashlib
import html
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Any

from ..utils import ensure_dir, now_iso, slugify
from . import ExportContext, iter_segments
from .html import build_css, render_blocks_html, safe_url

_VOID_RE = re.compile(r"<(img|hr|br)(\b[^>]*?)\s*/?>", re.IGNORECASE)
_XML_INVALID_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _esc(value: Any) -> str:
    text = _XML_INVALID_RE.sub("", str(value if value is not None else ""))
    return html.escape(text, quote=True)


def _xhtml_fragment(fragment: str) -> str:
    return _VOID_RE.sub(r"<\1\2/>", fragment)


def _xhtml_page(title: str, body: str, *, lang: str, direction: str, css_href: str = "style.css", extra_body_class: str = "") -> str:
    dir_attr = "rtl" if direction == "rtl" else "ltr"
    body_class = ("page " + extra_body_class).strip()
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'lang="{_esc(lang)}" xml:lang="{_esc(lang)}" dir="{dir_attr}">\n'
        "<head>\n"
        '<meta charset="utf-8"/>\n'
        f"<title>{_esc(title)}</title>\n"
        f'<link rel="stylesheet" type="text/css" href="{_esc(css_href)}"/>\n'
        "</head>\n"
        f'<body class="{_esc(body_class)}" dir="{dir_attr}">\n'
        f"{body}\n"
        "</body>\n</html>\n"
    )


def _cover_xhtml(ctx: ExportContext) -> str:
    meta = ctx.metadata
    lang = ctx.language or "en"
    direction = ctx.direction
    comp = ctx.theme.get("components") or {}
    cover_style = str(comp.get("cover_style") or "typographic")
    title = ctx.book_title
    subtitle = str(meta.get("subtitle") or "")
    author = str(meta.get("author") or "")
    edition = str(meta.get("edition") or "")
    publisher = str(meta.get("publisher") or "")
    year = str(meta.get("year") or "")
    cls = "cover cover-style-frame" if cover_style == "framed" else "cover"
    parts = ['<div class="book">', f'<header class="{cls}">', '<div class="cover-rule" aria-hidden="true"></div>']
    parts.append(f'<h1 class="book-title">{_esc(title)}</h1>')
    if subtitle:
        parts.append(f'<p class="book-subtitle">{_esc(subtitle)}</p>')
    byline = " · ".join(x for x in (author, edition) if x)
    if byline:
        parts.append(f'<p class="book-byline">{_esc(byline)}</p>')
    imprint = " · ".join(x for x in (publisher, year) if x)
    if imprint:
        parts.append(f'<p class="cover-imprint">{_esc(imprint)}</p>')
    parts.append("</header></div>")
    body = "\n".join(parts)
    # Inline the cover page CSS in addition to style.css so it fills the screen.
    extra = (
        "<style>html,body{background:var(--paper);margin:0;padding:0;}"
        ".book{box-shadow:none;max-width:none;padding:0;margin:0;}"
        ".cover{margin:0;min-height:100vh;}</style>"
    )
    page = _xhtml_page(title, body, lang=lang, direction=direction, extra_body_class="cover-page")
    return page.replace("</head>", extra + "\n</head>")


def _nav_xhtml(ctx: ExportContext, entries: list[dict[str, Any]]) -> str:
    lang = ctx.language or "en"
    direction = ctx.direction
    labels = ctx.labels
    items: list[str] = []
    for entry in entries:
        title = entry.get("title") or ctx.book_title
        sub = ""
        chapter = entry.get("chapter") or {}
        if chapter.get("sections"):
            subs = []
            for sec in chapter["sections"]:
                anchor = sec.get("block_id") or ""
                href = f"{entry['filename']}#{anchor}" if anchor else entry["filename"]
                subs.append(f'<li><a href="{_esc(href)}">{_esc(sec.get("title", ""))}</a></li>')
            sub = '<ol class="toc-sections">' + "".join(subs) + "</ol>"
        items.append(f'<li><a href="{_esc(entry["filename"])}">{_esc(title)}</a>{sub}</li>')
    if not items:
        items.append(f'<li><a href="book.xhtml">{_esc(ctx.book_title)}</a></li>')
    body = (
        '<div class="book"><main>'
        '<nav class="toc" epub:type="toc" id="toc" role="doc-toc" '
        f'aria-label="{_esc(labels.get("contents", "Contents"))}">'
        f'<h2>{_esc(labels.get("contents", "Contents"))}</h2>'
        f'<ol>{"".join(items)}</ol>'
        "</nav>"
        '<nav epub:type="landmarks" id="landmarks" hidden="hidden"><ol>'
        '<li><a epub:type="bodymatter" href="' + _esc(entries[0]["filename"] if entries else "book.xhtml") + '">Start</a></li>'
        "</ol></nav>"
        "</main></div>"
    )
    return _xhtml_page(labels.get("contents", "Contents"), body, lang=lang, direction=direction)


def _ncx(ctx: ExportContext, entries: list[dict[str, Any]], identifier: str) -> str:
    lang = ctx.language or "en"
    author = str(ctx.metadata.get("author") or "Unknown")
    points: list[str] = []
    order = 0
    for entry in entries:
        order += 1
        chapter = entry.get("chapter") or {}
        children = ""
        if chapter.get("sections"):
            sub_points = []
            for sec in chapter["sections"]:
                order += 1
                anchor = sec.get("block_id") or ""
                src = f"{entry['filename']}#{anchor}" if anchor else entry["filename"]
                sub_points.append(
                    f'<navPoint id="np-{order}" playOrder="{order}"><navLabel><text>{_esc(sec.get("title", ""))}</text></navLabel>'
                    f'<content src="{_esc(src)}"/></navPoint>'
                )
            children = "".join(sub_points)
        points.append(
            f'<navPoint id="np-{order}" playOrder="{order}"><navLabel><text>{_esc(entry.get("title") or ctx.book_title)}</text></navLabel>'
            f'<content src="{_esc(entry["filename"])}"/>{children}</navPoint>'
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="' + _esc(lang) + '">\n'
        f'<head><meta name="dtb:uid" content="{_esc(identifier)}"/><meta name="dtb:depth" content="2"/>'
        '<meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head>\n'
        f'<docTitle><text>{_esc(ctx.book_title)}</text></docTitle>\n'
        f'<docAuthor><text>{_esc(author)}</text></docAuthor>\n'
        f'<navMap>{"".join(points)}</navMap>\n</ncx>\n'
    )


def render_epub_pages(ctx: ExportContext, entries: list[dict[str, Any]]) -> tuple[list[tuple[str, str]], list[str], dict[str, str]]:
    """Render chapter XHTML files. Returns (pages, referenced asset names, asset name map)."""
    used: dict[str, str] = {}
    for aid in ctx.used_asset_ids():
        src = ctx.asset_file(aid)
        if src is None:
            ctx.warnings.append(f"Asset file for {aid} is missing in the workspace.")
            continue
        used[aid] = src.name
    # html._image_html points at assets/<basename>, which matches OEBPS/assets/<basename>.
    pages: list[tuple[str, str]] = []
    for entry in entries:
        blocks = entry["blocks"]
        if not blocks:
            continue
        frag = _xhtml_fragment(render_blocks_html(blocks, ctx))
        chapter = entry.get("chapter")
        if chapter:
            classes = ["chapter"]
            comp = ctx.theme.get("components") or {}
            if comp.get("chapter_rule") and comp.get("chapter_rule_style", "line") == "line":
                classes.append("has-rule")
            body = (
                f'<div class="book"><main><section class="{" ".join(classes)}" '
                f'id="{_esc(chapter.get("id") or entry["filename"])}">\n{frag}\n</section></main></div>'
            )
        else:
            body = f'<div class="book"><main><section class="front-matter">\n{frag}\n</section></main></div>'
        pages.append(
            (
                entry["filename"],
                _xhtml_page(entry.get("title") or ctx.book_title, body, lang=ctx.language or "en", direction=ctx.direction),
            )
        )
    return pages, sorted(set(used.values())), used


def export_epub(ctx: ExportContext) -> dict[str, Any]:
    out_dir = ctx.output_dir
    if out_dir.exists():
        shutil.rmtree(out_dir)
    ensure_dir(out_dir)
    slug = slugify(str(ctx.metadata.get("title") or "book"), fallback="book")
    path = out_dir / f"{slug}.epub"

    meta = ctx.metadata
    lang = ctx.language or "en"
    direction = ctx.direction
    if meta.get("isbn"):
        identifier = "urn:isbn:" + re.sub(r"[^0-9Xx]", "", str(meta["isbn"]))
    else:
        digest = hashlib.sha1(f"{ctx.book_title}|{meta.get('author', '')}|{ctx.workspace.name}".encode("utf-8")).hexdigest()
        identifier = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'rea-book:' + digest)}"

    # Build entries for the spine.
    entries: list[dict[str, Any]] = []
    chapter_no = 0
    for seg in iter_segments(ctx):
        blocks = ctx.blocks[seg["start"] : seg["end"] + 1]
        if not blocks:
            continue
        if seg["kind"] == "chapter":
            chapter_no += 1
            ch = seg["chapter"] or {}
            entries.append(
                {
                    "filename": f"chapter-{chapter_no:03d}.xhtml",
                    "title": str(ch.get("title") or seg.get("title") or f"Chapter {chapter_no}"),
                    "chapter": ch,
                    "blocks": blocks,
                    "kind": "chapter",
                }
            )
        elif seg["kind"] == "front":
            entries.append(
                {
                    "filename": "front.xhtml",
                    "title": ctx.labels.get("contents", "Front matter"),
                    "chapter": None,
                    "blocks": blocks,
                    "kind": "front",
                }
            )
        else:
            entries.append(
                {
                    "filename": "book.xhtml",
                    "title": ctx.book_title,
                    "chapter": None,
                    "blocks": blocks,
                    "kind": "book",
                }
            )
    if not entries:
        # Guarantee a valid spine even for an empty filtered document.
        entries.append(
            {
                "filename": "book.xhtml",
                "title": ctx.book_title,
                "chapter": None,
                "blocks": [],
                "kind": "book",
            }
        )
        ctx.warnings.append("EPUB has no content blocks; a blank title page was written.")

    pages, asset_names, _ = render_epub_pages(ctx, entries)

    include_cover = bool(ctx.options.get("cover", True))
    include_toc = bool(ctx.options.get("toc", True))
    cover_xhtml = _cover_xhtml(ctx) if include_cover else ""
    nav_xhtml = _nav_xhtml(ctx, entries) if include_toc else _xhtml_page(
        ctx.book_title, f'<div class="book"><main><p>{_esc(ctx.book_title)}</p></main></div>', lang=lang, direction=direction
    )
    ncx = _ncx(ctx, entries, identifier)
    css = build_css(ctx.theme)

    # ---- OPF package ----
    manifest: list[str] = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
    ]
    spine: list[str] = []
    reading_order_entries = list(entries)
    if include_toc:
        reading_order_entries = [entries[0]] + entries[1:] if entries else entries
    if include_cover:
        manifest.append('<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>')
        spine.append('<itemref idref="cover"/>')
    spine.append('<itemref idref="nav" linear="yes"/>')
    id_by_filename: dict[str, str] = {}
    for idx, entry in enumerate(entries, start=1):
        item_id = f"text{idx:03d}"
        id_by_filename[entry["filename"]] = item_id
        manifest.append(f'<item id="{item_id}" href="{_esc(entry["filename"])}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="{item_id}"/>')
    for idx, name in enumerate(asset_names, start=1):
        ext = Path(name).suffix.lower().lstrip(".")
        media = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "svg": "image/svg+xml",
            "webp": "image/webp",
        }.get(ext, "application/octet-stream")
        manifest.append(f'<item id="img{idx:03d}" href="assets/{_esc(name)}" media-type="{media}"/>')
    meta_lines = [
        f'<dc:identifier id="pub-id">{_esc(identifier)}</dc:identifier>',
        f'<dc:title id="title">{_esc(ctx.book_title)}</dc:title>',
        f'<dc:language>{_esc(lang)}</dc:language>',
    ]
    if meta.get("author"):
        meta_lines.append(f'<dc:creator id="creator">{_esc(meta["author"])}</dc:creator>')
    if meta.get("publisher"):
        meta_lines.append(f'<dc:publisher>{_esc(meta["publisher"])}</dc:publisher>')
    if meta.get("description"):
        meta_lines.append(f"<dc:description>{_esc(meta['description'])}</dc:description>")
    if meta.get("isbn"):
        meta_lines.append(f'<dc:identifier>urn:isbn:{_esc(re.sub(r"[^0-9Xx]", "", str(meta["isbn"])))}</dc:identifier>')
    meta_lines.append(f'<meta property="dcterms:modified">{now_iso().replace("+00:00", "Z")}</meta>')
    meta_lines.append(f'<meta name="cover" content="{"cover" if include_cover else id_by_filename.get(entries[0]["filename"], "text001")}"/>')
    pkg = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" '
        f'xml:lang="{_esc(lang)}" dir="{_esc(direction)}">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        + "\n".join(meta_lines)
        + "\n</metadata>\n<manifest>\n"
        + "\n".join(manifest)
        + "\n</manifest>\n<spine toc=\"ncx\""
        + (' page-progression-direction="rtl"' if direction == "rtl" else "")
        + ">\n"
        + "\n".join(spine)
        + "\n</spine>\n</package>\n"
    )
    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "<rootfiles>\n"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        "</rootfiles>\n</container>\n"
    )

    with zipfile.ZipFile(path, "w") as zf:
        # The mimetype entry must be first and stored uncompressed.
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        info.date_time = (2020, 1, 1, 0, 0, 0)
        zf.writestr(info, "application/epub+zip")
        zf.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", pkg, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", css, compress_type=zipfile.ZIP_DEFLATED)
        if include_cover:
            zf.writestr("OEBPS/cover.xhtml", cover_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        for filename, content in pages:
            zf.writestr(f"OEBPS/{filename}", content, compress_type=zipfile.ZIP_DEFLATED)
        for aid, name in _used_asset_items(ctx, asset_names):
            src = ctx.asset_file(aid)
            if src is not None:
                zf.write(src, f"OEBPS/assets/{src.name}", compress_type=zipfile.ZIP_DEFLATED)

    files = [str(path.relative_to(ctx.workspace))]
    return {
        "format": "epub",
        "output": str(path.relative_to(ctx.workspace)),
        "files": files,
        "warnings": list(ctx.warnings),
        "bytes": path.stat().st_size,
    }


def _used_asset_items(ctx: ExportContext, asset_names: list[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for aid in ctx.used_asset_ids():
        src = ctx.asset_file(aid)
        if src is None or src.name in seen:
            continue
        if src.name in asset_names:
            seen.add(src.name)
            out.append((aid, src.name))
    return out

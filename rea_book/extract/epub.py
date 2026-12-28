"""EPUB importer (EPUB 2/3 read directly from the zip container)."""

from __future__ import annotations

import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import unquote

from . import AssetCollector, ExtractContext, ExtractResult, clean_text, warning
from .html_common import (
    _resolve_data_uri,
    design_hints_from_css,
    html_to_blocks,
    image_dimensions,
)
from ..utils import ReaBookError


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _find_all(root: ET.Element, name: str) -> list[ET.Element]:
    return [el for el in root.iter() if _local(el.tag) == name]


def _find_first(root: ET.Element, name: str) -> ET.Element | None:
    for el in root.iter():
        if _local(el.tag) == name:
            return el
    return None


def _text_of(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return clean_text("".join(el.itertext()))


def extract_epub(ctx: ExtractContext) -> ExtractResult:
    warnings: list[dict[str, Any]] = []
    try:
        zf = zipfile.ZipFile(ctx.path)
    except zipfile.BadZipFile as exc:
        raise ReaBookError("invalid_epub", f"Not a valid EPUB zip container: {ctx.path}") from exc

    with zf:
        names = set(zf.namelist())
        if "META-INF/encryption.xml" in names:
            raise ReaBookError(
                "epub_encrypted",
                "This EPUB contains encryption.xml (DRM or obfuscated resources) and cannot be imported.",
                hint="Use a DRM-free EPUB or a PDF/DOCX copy of the book you are authorized to process.",
            )
        container_name = "META-INF/container.xml"
        if container_name not in names:
            raise ReaBookError("invalid_epub", "EPUB is missing META-INF/container.xml.")
        try:
            container = ET.fromstring(zf.read(container_name))
        except ET.ParseError as exc:
            raise ReaBookError("invalid_epub", f"Could not parse container.xml: {exc}") from exc
        rootfile = _find_first(container, "rootfile")
        if rootfile is None or not rootfile.get("full-path"):
            raise ReaBookError("invalid_epub", "EPUB container.xml has no rootfile.")
        opf_path = unquote(rootfile.get("full-path"))
        if opf_path not in names:
            raise ReaBookError("invalid_epub", f"EPUB package document not found: {opf_path}")
        opf_dir = posixpath.dirname(opf_path)
        try:
            opf = ET.fromstring(zf.read(opf_path))
        except ET.ParseError as exc:
            raise ReaBookError("invalid_epub", f"Could not parse EPUB package document: {exc}") from exc

        # ---- metadata ----
        meta_el = _find_first(opf, "metadata")
        titles = [_text_of(el) for el in _find_all(meta_el, "title")] if meta_el is not None else []
        creators = [_text_of(el) for el in _find_all(meta_el, "creator")] if meta_el is not None else []
        langs = [_text_of(el) for el in _find_all(meta_el, "language")] if meta_el is not None else []
        publishers = [_text_of(el) for el in _find_all(meta_el, "publisher")] if meta_el is not None else []
        dates = [_text_of(el) for el in _find_all(meta_el, "date")] if meta_el is not None else []
        identifiers = [_text_of(el) for el in _find_all(meta_el, "identifier")] if meta_el is not None else []
        isbn = ""
        for ident in identifiers:
            match = re.search(r"(?:isbn[:\s-]*)?((?:97[89][\s-]?)?\d[\d\s-]{8,15}[\dXx])", ident or "")
            if match and len(re.sub(r"\D", "", match.group(1))) in (10, 13):
                isbn = match.group(1).strip()
                break
        title = next((t for t in titles if t), "")
        subtitle = titles[1] if len(titles) > 1 and titles[1] != title else ""
        author = ", ".join(c for c in creators if c)
        language = next((l for l in langs if l), "")
        year_match = re.search(r"(1[5-9]\d{2}|20\d{2})", " ".join(dates))
        year = year_match.group(1) if year_match else ""

        # ---- manifest ----
        manifest_el = _find_first(opf, "manifest")
        manifest: dict[str, dict[str, str]] = {}
        if manifest_el is not None:
            for item in manifest_el:
                if _local(item.tag) != "item":
                    continue
                item_id = item.get("id") or ""
                href = unquote(item.get("href") or "")
                full = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
                manifest[item_id] = {
                    "id": item_id,
                    "href": href,
                    "path": full,
                    "media_type": item.get("media-type") or "",
                    "properties": item.get("properties") or "",
                }

        spine_el = _find_first(opf, "spine")
        spine_info = {"direction": "", "items": []}
        if spine_el is not None:
            spine_info["direction"] = spine_el.get("page-progression-direction") or ""
            spine_items = []
            for itemref in spine_el:
                if _local(itemref.tag) != "itemref":
                    continue
                idref = itemref.get("idref") or ""
                links = manifest.get(idref)
                if not links:
                    continue
                if itemref.get("linear") == "no":
                    continue
                if "nav" in links["properties"].split():
                    continue
                if "html" not in links["media_type"] and not links["path"].lower().endswith((".xhtml", ".html", ".htm")):
                    continue
                spine_items.append(links)
            spine_info["items"] = [dict(x) for x in spine_items]
        if not spine_info["items"]:
            raise ReaBookError("invalid_epub", "EPUB spine contains no readable XHTML documents.")

        collector = AssetCollector(ctx)
        blocks: list[dict[str, Any]] = []
        hints: dict[str, Any] = {}
        css_hints: dict[str, Any] = {}
        heading_levels: dict[str, int] = {}

        # Parse CSS files for design hints.
        for item in manifest.values():
            if "css" in item["media_type"] or item["path"].lower().endswith(".css"):
                if item["path"] in names:
                    try:
                        css = zf.read(item["path"]).decode("utf-8", errors="replace")
                        for k, v in design_hints_from_css(css).items():
                            css_hints.setdefault(k, v)
                    except Exception:
                        continue

        for chapter_index, item in enumerate(spine_info["items"], start=1):
            path = item["path"]
            if path not in names:
                warnings.append(warning("epub_missing_spine_item", f"Spine document missing from archive: {path}"))
                continue
            raw = zf.read(path)
            chapter_dir = posixpath.dirname(path)

            def resolver(src: str, alt: str, title: str, _chapter_dir: str = chapter_dir) -> dict[str, Any] | None:
                if not src:
                    return None
                if src.startswith("data:"):
                    return _resolve_data_uri(src, alt, title, collector)
                if re.match(r"^(?:https?:)?//", src):
                    return None
                clean = unquote(src.split("#", 1)[0].split("?", 1)[0])
                target = posixpath.normpath(posixpath.join(_chapter_dir, clean)) if _chapter_dir else posixpath.normpath(clean)
                if target not in names:
                    return None
                try:
                    data = zf.read(target)
                except Exception:
                    return None
                ext = target.rsplit(".", 1)[-1].lower() if "." in target else "png"
                if ext == "jpeg":
                    ext = "jpg"
                width, height = image_dimensions(data)
                return collector.add_bytes(
                    data,
                    ext,
                    kind="illustration",
                    width=width,
                    height=height,
                    alt=alt,
                    caption=title,
                    source_ref=target,
                    confidence=0.82,
                )

            chapter_blocks, chapter_hints = html_to_blocks(raw, resolve_image=resolver, page=None, source_ref=path)
            for key, value in chapter_hints.items():
                if key == "direction":
                    if not hints.get("direction"):
                        hints["direction"] = value
                elif key == "language":
                    if not hints.get("language"):
                        hints["language"] = value
            for block in chapter_blocks:
                block.setdefault("meta", {})["source_document"] = path
                if block.get("type") == "heading":
                    key = block.get("text", "")
                    heading_levels[key] = heading_levels.get(key, 0) + 1
            blocks.extend(chapter_blocks)

        if not blocks:
            warnings.append(warning("empty_document", "No readable content blocks were found in the EPUB spine."))

        if not title:
            for block in blocks:
                if block.get("type") == "heading":
                    title = block.get("text", "")
                    break
        if not author:
            author = ""
        design: dict[str, Any] = {}
        if css_hints.get("body_font_family"):
            design["body_font"] = css_hints["body_font_family"]
        for key in ("body_size_pt", "line_height", "body_color", "paper_color"):
            if key in css_hints:
                design[key] = css_hints[key]
        direction_hint = spine_info["direction"] or hints.get("direction") or css_hints.get("direction")
        if direction_hint:
            design["direction"] = direction_hint
        design["confidence"] = 0.5

        metadata = {
            "title": title or ctx.path.stem.replace("_", " "),
            "subtitle": subtitle,
            "author": author,
            "language": language or hints.get("language", ""),
            "publisher": publishers[0] if publishers else "",
            "year": year,
            "isbn": isbn,
            "edition": "",
            "_direction_hint": direction_hint,
        }
        return ExtractResult(
            format="epub",
            metadata=metadata,
            blocks=blocks,
            assets=collector.assets,
            design_source=design,
            warnings=warnings,
            pages=None,
            extra={"spine": spine_info["items"], "opf_path": opf_path},
        )

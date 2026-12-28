"""Standalone HTML book importer."""

from __future__ import annotations

from typing import Any

from bs4 import BeautifulSoup

from . import AssetCollector, ExtractContext, ExtractResult, clean_text, warning
from .html_common import html_to_blocks, make_local_image_resolver, design_hints_from_css
from .text import decode_text


def extract_html(ctx: ExtractContext) -> ExtractResult:
    text, encoding, lossy = decode_text(ctx.path.read_bytes())
    soup = BeautifulSoup(text, "html.parser")
    collector = AssetCollector(ctx)
    resolver = make_local_image_resolver(ctx.path.parent, collector)
    blocks, hints = html_to_blocks(text, resolve_image=resolver)
    warnings: list[dict[str, Any]] = []
    if lossy:
        warnings.append(warning("encoding_fallback", "HTML encoding was uncertain; decoded with replacement characters."))
    title_tag = soup.find("title")
    title = clean_text(title_tag.get_text()) if title_tag else ""
    if not title:
        for block in blocks:
            if block.get("type") == "heading":
                title = block.get("text", "")
                break
    author = ""
    meta_author = soup.find("meta", attrs={"name": "author"})
    if meta_author and meta_author.get("content"):
        author = clean_text(meta_author.get("content"))
    lang = hints.get("language") or (soup.find("html", attrs={"lang": True}).get("lang") if soup.find("html") else "")
    design: dict[str, Any] = {}
    if hints.get("body_font_family"):
        design["body_font"] = hints["body_font_family"]
    for key in ("body_size_pt", "line_height", "body_color", "paper_color", "direction"):
        if key in hints:
            design[key] = hints[key]
    design["confidence"] = 0.55
    return ExtractResult(
        format="html",
        metadata={
            "title": title or ctx.path.stem.replace("_", " "),
            "author": author,
            "language": (lang or "").strip(),
            "_direction_hint": hints.get("direction"),
        },
        blocks=blocks,
        assets=collector.assets,
        design_source=design,
        warnings=warnings,
        extra={"encoding": encoding},
    )

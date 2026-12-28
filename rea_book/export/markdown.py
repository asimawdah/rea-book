"""Markdown (GFM + front matter) exporter."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from ..models import block_plain_text
from ..textfmt import (
    block_markdown,
    escape_md_text,
    render_inline_md,
    render_study_note_md,
    render_table_md,
)
from ..utils import ensure_dir, now_iso, slugify
from . import ExportContext, iter_segments


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return '""'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _inline(block: dict[str, Any]) -> str:
    runs = block.get("runs")
    if runs:
        return render_inline_md(runs)
    return escape_md_text(str(block.get("text") or ""))


def _heading_shift(block: dict[str, Any], ctx: ExportContext, has_chapters: bool) -> int:
    lvl = int(block.get("level") or 1)
    if has_chapters:
        shifted = 2 + max(0, lvl - ctx.base_level)
    else:
        shifted = lvl + 1
    return max(1, min(6, shifted))


def _render_block_md(block: dict[str, Any], ctx: ExportContext, *, has_chapters: bool, asset_ref) -> list[str]:
    btype = block.get("type", "paragraph")
    meta = block.get("meta") or {}
    inline = _inline(block)
    if btype == "heading":
        level = _heading_shift(block, ctx, has_chapters)
        return ["#" * level + " " + inline]
    if btype == "title":
        return ["**" + inline + "**"]
    if btype == "paragraph":
        return [inline]
    if btype == "quote":
        return ["> " + inline]
    if btype == "epigraph":
        return ["> *" + inline + "*"]
    if btype == "caption":
        return ["*" + inline + "*"]
    if btype == "footnote":
        note_id = meta.get("note_id")
        if note_id:
            target = re.sub(r"\s+", "-", str(note_id))
            return [f"[^{target}]: {inline}"]
        return [f"> **{escape_md_text(ctx.labels.get('footnote', 'Footnote'))}:** {inline}"]
    if btype == "code":
        lang = str(meta.get("language") or "")
        return [f"```{lang}", str(block.get("text") or "").rstrip("\n"), "```"]
    if btype == "divider":
        return ["---"]
    if btype == "table":
        rows = meta.get("rows") or []
        return [render_table_md(rows, int(meta.get("header_rows") or 1), str(meta.get("caption") or ""))]
    if btype == "image":
        aid = str(meta.get("asset_id") or "")
        asset = ctx.assets_by_id.get(aid) or {}
        alt = str(meta.get("alt") or asset.get("alt") or "")
        caption = str(meta.get("caption") or asset.get("caption") or "")
        ref = asset_ref(aid)
        if not ref:
            return []
        line = f"![{escape_md_text(alt)}]({ref})"
        out = [line]
        if caption and caption != alt:
            out.extend(["", "*" + escape_md_text(caption) + "*"])
        return out
    if btype == "study_note":
        kind = str(meta.get("kind") or "summary")
        kind_label = ctx.study_kind_label(kind)
        return [render_study_note_md(block, kind_label, ctx.labels.get("study_note", "Study note"))]
    return [inline]


def _render_blocks_md(blocks: list[dict[str, Any]], ctx: ExportContext, *, has_chapters: bool, asset_ref) -> str:
    lines: list[str] = []
    list_buf: list[dict[str, Any]] = []
    ordered: bool | None = None
    footnote_lines: list[str] = []

    def flush_list() -> None:
        nonlocal list_buf, ordered
        if not list_buf:
            return
        for i, item in enumerate(list_buf, start=1):
            meta = item.get("meta") or {}
            depth = max(1, int(meta.get("depth") or 1))
            indent = "  " * (depth - 1)
            prefix = f"{int(meta.get('index') or i)}. " if ordered else "- "
            lines.append(indent + prefix + _inline(item))
        lines.append("")
        list_buf = []
        ordered = None

    for block in blocks:
        if block.get("type") == "list_item":
            is_ordered = bool((block.get("meta") or {}).get("ordered"))
            if list_buf and ordered != is_ordered:
                flush_list()
            ordered = is_ordered
            list_buf.append(block)
            continue
        flush_list()
        rendered = _render_block_md(block, ctx, has_chapters=has_chapters, asset_ref=asset_ref)
        # Collect real Markdown footnote definitions at the end of the section.
        if block.get("type") == "footnote" and (block.get("meta") or {}).get("note_id"):
            footnote_lines.extend(rendered)
            continue
        if rendered and any(x.strip() for x in rendered):
            lines.extend(rendered)
            lines.append("")
    flush_list()
    if footnote_lines:
        lines.append("")
        lines.extend(footnote_lines)
    return "\n".join(lines).strip()


def render_markdown_document(ctx: ExportContext, asset_ref) -> str:
    meta = ctx.metadata
    comp = ctx.theme.get("components") or {}
    rights = ctx.doc.get("rights") or {}
    front = {
        "title": ctx.book_title,
        "subtitle": str(meta.get("subtitle") or ""),
        "author": str(meta.get("author") or ""),
        "publisher": str(meta.get("publisher") or ""),
        "year": str(meta.get("year") or ""),
        "language": ctx.language or "en",
        "direction": ctx.direction,
        "mode": ctx.mode,
        "preset": ctx.theme.get("preset") or "",
        "authorized": bool(rights.get("authorized")),
        "generator": "REA Book",
        "generated_at": now_iso(),
    }
    if meta.get("isbn"):
        front["isbn"] = str(meta["isbn"])
    lines = ["---"]
    for key, value in front.items():
        lines.append(f"{key}: {_yaml_scalar(value)}")
    lines.append("---")
    lines.append("")

    title = ctx.book_title
    lines.append(f"# {escape_md_text(title)}")
    lines.append("")
    if meta.get("subtitle"):
        lines.append(f"*{escape_md_text(str(meta['subtitle']))}*")
        lines.append("")
    byline = " · ".join(x for x in (meta.get("author"), meta.get("publisher"), meta.get("year")) if x)
    if byline:
        lines.append(escape_md_text(str(byline)))
        lines.append("")
    if ctx.mode != "layout_restoration":
        notice = "Study edition — original study notes and heading scaffold only." if ctx.mode == "study_edition" else "Structure-only outline — expressive content omitted."
        lines.append(f"> {notice}")
        lines.append("")

    chapters = ctx.structure.get("chapters") or []
    if ctx.options.get("toc", True) and chapters:
        lines.append(f"## {escape_md_text(ctx.labels.get('contents', 'Contents'))}")
        lines.append("")
        for ch in chapters:
            lines.append(f"{ch['index']}. {escape_md_text(str(ch['title']))}")
            for sec in ch.get("sections") or []:
                lines.append(f"   - {escape_md_text(str(sec['title']))}")
        lines.append("")

    has_chapters = bool(chapters)
    for seg in iter_segments(ctx):
        blocks = ctx.blocks[seg["start"] : seg["end"] + 1]
        if not blocks:
            continue
        if seg["kind"] == "chapter":
            ch = seg["chapter"] or {}
            chapter_title = str(ch.get("title") or "")
            # Avoid duplicating the chapter heading: the first block is the
            # heading itself, rendered with the shifted level below.
            rendered = _render_blocks_md(blocks, ctx, has_chapters=True, asset_ref=asset_ref)
            if rendered:
                lines.append(rendered)
                lines.append("")
            elif chapter_title:
                lines.append(f"## {escape_md_text(chapter_title)}")
                lines.append("")
        else:
            rendered = _render_blocks_md(blocks, ctx, has_chapters=has_chapters, asset_ref=asset_ref)
            if rendered:
                lines.append(rendered)
                lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def export_markdown(ctx: ExportContext) -> dict[str, Any]:
    out_dir = ctx.output_dir
    if out_dir.exists():
        shutil.rmtree(out_dir)
    ensure_dir(out_dir)
    assets_dir = ensure_dir(out_dir / "assets")

    used: dict[str, str] = {}
    for aid in ctx.used_asset_ids():
        src = ctx.asset_file(aid)
        if src is None:
            ctx.warnings.append(f"Asset file for {aid} is missing in the workspace.")
            continue
        shutil.copyfile(src, assets_dir / src.name)
        used[aid] = f"assets/{src.name}"
    if not used and assets_dir.exists():
        try:
            assets_dir.rmdir()
        except OSError:
            pass

    def asset_ref(asset_id: str) -> str | None:
        return used.get(asset_id)

    markdown_doc = render_markdown_document(ctx, asset_ref)
    slug = slugify(str(ctx.metadata.get("title") or "book"), fallback="book")
    md_path = out_dir / f"{slug}.md"
    md_path.write_text(markdown_doc, encoding="utf-8")
    files = [str(md_path.relative_to(ctx.workspace))]
    for ref in used.values():
        files.append(str((out_dir / ref).relative_to(ctx.workspace)))
    return {
        "format": "md",
        "output": str(md_path.relative_to(ctx.workspace)),
        "files": files,
        "warnings": list(ctx.warnings),
        "bytes": len(markdown_doc.encode("utf-8")),
    }

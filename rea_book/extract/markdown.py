"""Markdown book importer (markdown-it-py based)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

import yaml
from markdown_it import MarkdownIt

from . import AssetCollector, ExtractContext, ExtractResult, clean_text, make_text_block, warning
from .html_common import make_local_image_resolver


def _attr(token: Any, name: str, default: Any = None) -> Any:
    attrs = getattr(token, "attrs", None)
    if isinstance(attrs, dict):
        return attrs.get(name, default)
    if isinstance(attrs, (list, tuple)):
        for item in attrs:
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] == name:
                return item[1]
    return default


def _inline_children_to_runs(
    children: list[Any] | None,
    *,
    images_out: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    style: dict[str, Any] = {}
    link: str | None = None

    def push(text: str) -> None:
        if not text:
            return
        run: dict[str, Any] = {"text": text}
        for key, value in style.items():
            if value:
                run[key] = value
        if link:
            run["link"] = link
        runs.append(run)

    for tok in children or []:
        t = tok.type
        if t == "text":
            push(tok.content)
        elif t == "code_inline":
            run = {"text": tok.content, "code": True}
            if link:
                run["link"] = link
            runs.append(run)
        elif t == "strong_open":
            style["bold"] = True
        elif t == "strong_close":
            style.pop("bold", None)
        elif t == "em_open":
            style["italic"] = True
        elif t == "em_close":
            style.pop("italic", None)
        elif t == "s_open":
            style["strike"] = True
        elif t == "s_close":
            style.pop("strike", None)
        elif t == "link_open":
            href = _attr(tok, "href")
            if href:
                link = str(href)
        elif t == "link_close":
            link = None
        elif t in ("softbreak", "hardbreak"):
            push(" ")
        elif t == "image":
            src = str(_attr(tok, "src") or "")
            title = str(_attr(tok, "title") or "")
            alt = "".join(c.content for c in (tok.children or []) if c.type in ("text", "code_inline"))
            if images_out is not None:
                images_out.append({"src": src, "alt": alt, "title": title})
        elif t == "html_inline":
            # Strip tags but keep any literal text between them.
            text = re.sub(r"<[^>]+>", "", tok.content)
            if text:
                push(text)
    return runs


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for idx in range(1, min(len(lines), 400)):
        if lines[idx].strip() in ("---", "..."):
            end = idx
            break
    if end is None:
        return {}, text
    raw = "\n".join(lines[1:end])
    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError:
        return {}, text
    if not isinstance(data, dict):
        return {}, text
    return data, "\n".join(lines[end + 1 :])


def _first_value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(v).strip() for v in value if str(v).strip())
    if value is None:
        return ""
    return clean_text(str(value))


def extract_markdown(ctx: ExtractContext) -> ExtractResult:
    raw_bytes = ctx.path.read_bytes()
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    fm, body = _split_front_matter(text)
    md = MarkdownIt("commonmark", {"html": True, "linkify": False}).enable(["table", "strikethrough"])
    tokens = md.parse(body)

    collector = AssetCollector(ctx)
    resolver = make_local_image_resolver(ctx.path.parent, collector)
    blocks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    first_h1: str | None = None

    list_stack: list[dict[str, Any]] = []
    li_stack: list[dict[str, Any]] = []
    quote_depth = 0
    pending_heading: dict[str, Any] | None = None
    pending_para_role: str | None = None
    in_paragraph = False
    table: dict[str, Any] | None = None
    in_thead = False
    current_row: list[str] | None = None
    current_cell_inline: Any = None
    cell_is_header = False
    header_rows = 0
    seen_blocks = 0

    def add_image(block_img: dict[str, Any]) -> None:
        src = block_img["src"]
        alt = clean_text(block_img.get("alt", ""))
        title = clean_text(block_img.get("title", ""))
        asset = resolver(src, alt, title)
        meta: dict[str, Any] = {"src": src, "alt": alt}
        if title:
            meta["title"] = title
        if asset:
            meta["asset_id"] = asset["id"]
        elif re.match(r"^(?:https?:)?//", src) or src.startswith("data:"):
            if not src.startswith("data:"):
                meta["external"] = True
        else:
            meta["unresolved"] = True
        blocks.append(
            {
                "type": "image",
                "text": "",
                "page": None,
                "confidence": 0.85 if asset else 0.55,
                "source": "extracted",
                "meta": meta,
            }
        )

    def flush_images(images: list[dict[str, Any]]) -> None:
        for img in images:
            add_image(img)
        images.clear()

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        t = tok.type

        if t == "heading_open":
            inline_tok = tokens[i + 1] if i + 1 < len(tokens) else None
            level = int(tok.tag[1])
            imgs: list[dict[str, Any]] = []
            runs = _inline_children_to_runs(inline_tok.children if inline_tok else [], images_out=imgs)
            text_val = clean_text("".join(r["text"] for r in runs))
            if level == 1 and first_h1 is None and text_val:
                first_h1 = text_val
            if runs:
                blocks.append(make_text_block("heading", runs=runs, level=level, confidence=0.97))
                seen_blocks += 1
            flush_images(imgs)
            i += 3
            continue

        if t == "paragraph_open":
            in_paragraph = True
            i += 1
            continue
        if t == "paragraph_close":
            in_paragraph = False
            i += 1
            continue

        if t == "inline":
            imgs = []
            runs = _inline_children_to_runs(tok.children, images_out=imgs)
            text_val = clean_text("".join(r["text"] for r in runs))
            if li_stack and list_stack:
                # A paragraph inside a list item becomes a list_item block.
                ctx_item = li_stack[-1]
                if text_val:
                    meta = {
                        "ordered": ctx_item["ordered"],
                        "index": ctx_item["index"],
                        "depth": len(list_stack),
                        "marker": f"{ctx_item['index']}." if ctx_item["ordered"] else "•",
                    }
                    if ctx_item.get("emitted_text"):
                        meta["continuation"] = True
                    blocks.append(make_text_block("list_item", runs=runs, meta=meta))
                    ctx_item["emitted_text"] = True
                    seen_blocks += 1
            elif quote_depth > 0:
                if runs:
                    blocks.append(make_text_block("quote", runs=runs))
                    seen_blocks += 1
            elif current_row is not None and current_cell_inline is not None:
                current_row.append(text_val)
                current_cell_inline = None
            elif runs:
                blocks.append(make_text_block("paragraph", runs=runs))
                seen_blocks += 1
            flush_images(imgs)
            i += 1
            continue

        if t == "bullet_list_open":
            list_stack.append({"ordered": False, "index": 0})
            i += 1
            continue
        if t == "ordered_list_open":
            try:
                start = int(_attr(tok, "start", 1) or 1)
            except (TypeError, ValueError):
                start = 1
            list_stack.append({"ordered": True, "index": start - 1})
            i += 1
            continue
        if t in ("bullet_list_close", "ordered_list_close"):
            if list_stack:
                list_stack.pop()
            i += 1
            continue
        if t == "list_item_open":
            if list_stack:
                list_stack[-1]["index"] += 1
                li_stack.append(
                    {
                        "ordered": list_stack[-1]["ordered"],
                        "index": list_stack[-1]["index"],
                        "emitted_text": False,
                        "depth": len(list_stack),
                    }
                )
            else:
                li_stack.append({"ordered": False, "index": 1, "emitted_text": False, "depth": 1})
            i += 1
            continue
        if t == "list_item_close":
            if li_stack:
                li_stack.pop()
            i += 1
            continue

        if t == "blockquote_open":
            quote_depth += 1
            i += 1
            continue
        if t == "blockquote_close":
            quote_depth = max(0, quote_depth - 1)
            i += 1
            continue

        if t in ("fence", "code_block"):
            code = tok.content.rstrip("\n")
            if code.strip():
                lang = (tok.info or "").strip().split()[0] if getattr(tok, "info", None) else ""
                blocks.append(make_text_block("code", text=code, meta={"language": lang}))
                seen_blocks += 1
            i += 1
            continue

        if t == "hr":
            blocks.append({"type": "divider", "text": "", "page": None, "confidence": 1.0, "source": "extracted"})
            i += 1
            continue

        if t == "table_open":
            table = {"rows": [], "header_rows": 0, "current_row": None}
            current_row = None
            i += 1
            continue
        if t == "table_close":
            if table and table["rows"]:
                meta = {"rows": table["rows"], "header_rows": header_rows}
                blocks.append(
                    {
                        "type": "table",
                        "text": "",
                        "page": None,
                        "confidence": 0.95,
                        "source": "extracted",
                        "meta": meta,
                    }
                )
                seen_blocks += 1
            table = None
            current_row = None
            i += 1
            continue
        if t == "thead_open":
            in_thead = True
            i += 1
            continue
        if t == "thead_close":
            in_thead = False
            i += 1
            continue
        if t == "tr_open" and table is not None:
            current_row = []
            table["_row_is_header"] = in_thead
            i += 1
            continue
        if t == "tr_close" and table is not None:
            if current_row is not None:
                table["rows"].append(current_row)
                if table.get("_row_is_header"):
                    header_rows += 1
            current_row = None
            i += 1
            continue
        if t in ("th_open", "td_open") and table is not None:
            current_cell_inline = tok
            i += 1
            continue
        if t in ("th_close", "td_close") and table is not None:
            if current_cell_inline is not None and current_row is not None:
                current_row.append("")
            current_cell_inline = None
            i += 1
            continue
        if t == "html_block":
            content = tok.content.strip()
            # Keep simple <img> tags and horizontal rules from raw HTML blocks.
            for match in re.finditer(r"<img\b[^>]*src=[\"']([^\"']+)[\"'][^>]*>", content, re.I):
                add_image({"src": match.group(1), "alt": "", "title": ""})
            if re.fullmatch(r"(?:<hr\s*/?>\s*)+", content):
                blocks.append({"type": "divider", "text": "", "page": None, "confidence": 1.0, "source": "extracted"})
            i += 1
            continue

        i += 1

    if table and table["rows"]:
        meta = {"rows": table["rows"], "header_rows": header_rows}
        blocks.append({"type": "table", "text": "", "page": None, "confidence": 0.95, "source": "extracted", "meta": meta})

    if not blocks:
        warnings.append(warning("empty_document", "No content blocks were found in the Markdown file."))

    metadata = {
        "title": clean_text(_first_value(fm.get("title"))) or first_h1 or ctx.path.stem.replace("_", " ").replace("-", " "),
        "subtitle": clean_text(_first_value(fm.get("subtitle"))),
        "author": _first_value(fm.get("author")),
        "language": _first_value(fm.get("language") or fm.get("lang")),
        "publisher": clean_text(_first_value(fm.get("publisher"))),
        "year": clean_text(_first_value(fm.get("year") or fm.get("date")))[:4],
        "isbn": clean_text(_first_value(fm.get("isbn"))),
        "edition": clean_text(_first_value(fm.get("edition"))),
    }
    if fm.get("direction") in ("ltr", "rtl"):
        metadata["_direction_hint"] = fm["direction"]
    if len(body.strip()) > 0 and seen_blocks == 0:
        warnings.append(warning("no_markdown_blocks", "Markdown body could not be parsed into blocks."))
    return ExtractResult(format="markdown", metadata=metadata, blocks=blocks, assets=collector.assets, warnings=warnings)

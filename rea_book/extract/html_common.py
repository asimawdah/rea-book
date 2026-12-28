"""Shared HTML → block extraction used by HTML and EPUB importers."""

from __future__ import annotations

import base64
import io
import mimetypes
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, Tag

from . import AssetCollector, clean_text, make_text_block

ImageResolver = Callable[[str, str, str], dict[str, Any] | None]

BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "header", "footer", "aside",
    "ul", "ol", "li", "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
    "blockquote", "pre", "figure", "figcaption", "hr", "h1", "h2", "h3", "h4", "h5", "h6",
    "nav", "form",
}
SKIP_TAGS = {"script", "style", "head", "template", "noscript", "svg", "canvas", "iframe"}

INLINE_STYLE_MAP = {
    "strong": {"bold": True},
    "b": {"bold": True},
    "em": {"italic": True},
    "i": {"italic": True},
    "cite": {"italic": True},
    "u": {"underline": True},
    "ins": {"underline": True},
    "s": {"strike": True},
    "del": {"strike": True},
    "strike": {"strike": True},
    "code": {"code": True},
    "kbd": {"code": True},
    "samp": {"code": True},
    "tt": {"code": True},
    "sup": {"sup": True},
    "sub": {"sub": True},
}

EPUB_TYPE_ATTR = "epub:type"


def _epub_type(tag: Tag) -> str:
    return str(tag.get("epub:type") or tag.get(EPUB_TYPE_ATTR) or "").lower()


def _parse_inline_style(style: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for decl in style.split(";"):
        if ":" not in decl:
            continue
        key, value = decl.split(":", 1)
        key = key.strip().lower()
        value = value.strip().lower()
        if key == "font-weight" and (value == "bold" or (value.isdigit() and int(value) >= 600)):
            out["bold"] = True
        elif key == "font-style" and value in ("italic", "oblique"):
            out["italic"] = True
        elif key == "text-decoration" and ("underline" in value or "line-through" in value):
            if "underline" in value:
                out["underline"] = True
            if "line-through" in value:
                out["strike"] = True
        elif key == "direction":
            out["_direction"] = value
        elif key == "font-family":
            out["_font"] = value
    return out


def inline_runs(node: Any, style: dict[str, Any] | None = None, images: list[Tag] | None = None) -> list[dict[str, Any]]:
    """Convert inline HTML content into REA Book runs."""
    style = dict(style or {})
    runs: list[dict[str, Any]] = []

    def add(text: str, current: dict[str, Any]) -> None:
        if not text:
            return
        run = {k: v for k, v in current.items() if not k.startswith("_") and v not in (None, False, "")}
        run["text"] = text
        runs.append(run)

    def visit(item: Any, current: dict[str, Any]) -> None:
        if isinstance(item, (Comment, Doctype)):
            return
        if isinstance(item, NavigableString):
            if item.__class__.__name__ in ("Comment", "Doctype", "ProcessingInstruction"):
                return
            text = str(item)
            if text:
                add(text, current)
            return
        if not isinstance(item, Tag):
            return
        name = (item.name or "").lower()
        if name in SKIP_TAGS:
            return
        if name == "br":
            add(" ", current)
            return
        if name == "img":
            if images is not None:
                images.append(item)
            return
        if name == "a":
            href = item.get("href")
            nxt = dict(current)
            if href:
                nxt["link"] = str(href)
            if "noteref" in _epub_type(item) or "doc-noteref" in str(item.get("role", "")):
                target = str(href or "").lstrip("#")
                if target:
                    nxt["note_ref"] = target
                    nxt["sup"] = True
            for child in item.children:
                visit(child, nxt)
            return
        nxt = dict(current)
        if name in INLINE_STYLE_MAP:
            for key, value in INLINE_STYLE_MAP[name].items():
                if value:
                    nxt[key] = True
        if item.get("style"):
            merged = _parse_inline_style(str(item.get("style")))
            for key, value in merged.items():
                if key.startswith("_"):
                    continue
                if value:
                    nxt[key] = True
        if name == "span" and str(item.get("dir", "")).lower() in ("rtl", "ltr"):
            pass
        for child in item.children:
            visit(child, nxt)

    visit(node, style)
    return runs


def text_from_tag(tag: Tag) -> str:
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, Tag):
            if child.name in SKIP_TAGS:
                continue
            text = text_from_tag(child)
            if text:
                parts.append(text)
        elif isinstance(child, NavigableString) and child.__class__.__name__ not in ("Comment", "Doctype"):
            parts.append(str(child))
    return " ".join(p.strip() for p in parts if p and p.strip())


def image_dimensions(data: bytes) -> tuple[int | None, int | None]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            return img.width, img.height
    except Exception:
        return None, None


def make_local_image_resolver(base_dir: Path, collector: AssetCollector) -> ImageResolver:
    """Resolve `<img src>` values against a local directory."""

    def resolve(src: str, alt: str, title: str) -> dict[str, Any] | None:
        if not src:
            return None
        if src.startswith("data:"):
            return _resolve_data_uri(src, alt, title, collector)
        if re.match(r"^(?:https?:)?//", src):
            return None
        clean_src = unquote(src.split("#", 1)[0].split("?", 1)[0])
        path = (base_dir / clean_src).resolve()
        try:
            path.relative_to(base_dir.resolve())
        except ValueError:
            return None
        if not path.is_file():
            return None
        data = path.read_bytes()
        ext = path.suffix.lstrip(".").lower() or (mimetypes.guess_extension(mimetypes.guess_type(path.name)[0] or "") or "png").lstrip(".")
        width, height = image_dimensions(data)
        return collector.add_bytes(
            data,
            ext,
            kind="illustration",
            width=width,
            height=height,
            alt=alt,
            caption=title,
            source_ref=str(clean_src),
            confidence=0.8,
        )

    return resolve


def _resolve_data_uri(src: str, alt: str, title: str, collector: AssetCollector) -> dict[str, Any] | None:
    match = re.match(r"^data:([^;,]+)?(;base64)?,(.*)$", src, re.S)
    if not match:
        return None
    mime, b64, payload = match.group(1) or "image/png", match.group(2), match.group(3)
    try:
        data = base64.b64decode(payload) if b64 else unquote(payload).encode("latin-1")
    except Exception:
        return None
    ext = (mimetypes.guess_extension(mime) or ".png").lstrip(".")
    width, height = image_dimensions(data)
    return collector.add_bytes(data, ext, width=width, height=height, alt=alt, caption=title, source_ref="data-uri", confidence=0.8)


def _image_block(img: Tag, resolve: ImageResolver, page: int | None = None) -> dict[str, Any] | None:
    src = str(img.get("src") or img.get("data-src") or "").strip()
    if not src:
        return None
    alt = clean_text(str(img.get("alt") or ""))
    title = clean_text(str(img.get("title") or ""))
    asset = resolve(src, alt, title)
    meta: dict[str, Any] = {"src": src, "alt": alt}
    if title:
        meta["title"] = title
    if asset:
        meta["asset_id"] = asset["id"]
        if asset.get("caption") and not meta.get("caption"):
            meta["caption"] = asset["caption"]
    else:
        meta["unresolved"] = True
    return {
        "type": "image",
        "text": "",
        "page": page,
        "confidence": 0.85 if asset else 0.55,
        "source": "extracted",
        "meta": meta,
    }


def html_to_blocks(
    html: str | bytes,
    *,
    resolve_image: ImageResolver | None = None,
    page: int | None = None,
    source_ref: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Parse an HTML document/fragment into blocks plus lightweight hints."""
    soup = BeautifulSoup(html, "html.parser")
    hints: dict[str, Any] = {}
    html_tag = soup.find("html")
    body = soup.find("body") or soup
    if html_tag is not None:
        if html_tag.get("lang"):
            hints["language"] = str(html_tag.get("lang"))
        if str(html_tag.get("dir", "")).lower() in ("rtl", "ltr"):
            hints["direction"] = str(html_tag.get("dir")).lower()
    if str(body.get("dir", "")).lower() in ("rtl", "ltr"):
        hints["direction"] = str(body.get("dir")).lower()

    resolve = resolve_image or (lambda src, alt, title: None)
    blocks: list[dict[str, Any]] = []

    def emit(block: dict[str, Any] | None) -> None:
        if block is not None:
            block.setdefault("page", page)
            if source_ref and "source_ref" not in block:
                block["source_ref"] = source_ref
            blocks.append(block)

    def emit_text(block_type: str, runs: list[dict[str, Any]], *, text: str | None = None, **kwargs: Any) -> None:
        if runs:
            emit(make_text_block(block_type, runs=runs, **kwargs))
        elif text:
            emit(make_text_block(block_type, text=text, **kwargs))

    def emit_images(images: list[Tag]) -> None:
        for img in images:
            block = _image_block(img, resolve, page)
            if block:
                if source_ref:
                    block["source_ref"] = source_ref
                blocks.append(block)

    def handle_paragraph(tag: Tag, block_type: str = "paragraph", **kwargs: Any) -> None:
        imgs: list[Tag] = []
        runs = inline_runs(tag, images=imgs)
        text = "".join(r.get("text", "") for r in runs)
        if text.strip():
            emit_text(block_type, runs, **kwargs)
        emit_images(imgs)

    def handle_list(list_tag: Tag, depth: int = 1) -> None:
        ordered = (list_tag.name or "").lower() == "ol"
        try:
            index = int(list_tag.get("start", 1))
        except (TypeError, ValueError):
            index = 1
        for child in list_tag.children:
            if not isinstance(child, Tag) or (child.name or "").lower() != "li":
                continue
            imgs: list[Tag] = []
            inline_nodes: list[Any] = []
            nested: list[Tag] = []
            for sub in child.children:
                if isinstance(sub, Tag) and (sub.name or "").lower() in ("ul", "ol"):
                    nested.append(sub)
                elif isinstance(sub, Tag) and (sub.name or "").lower() in ("p", "div"):
                    inline_nodes.append(sub)
                else:
                    inline_nodes.append(sub)
            runs: list[dict[str, Any]] = []
            for node in inline_nodes:
                if isinstance(node, Tag):
                    runs.extend(inline_runs(node, images=imgs))
                else:
                    runs.extend(inline_runs(node, images=imgs))
            text = "".join(r.get("text", "") for r in runs).strip()
            if text:
                emit_text(
                    "list_item",
                    runs,
                    meta={"ordered": ordered, "index": index, "depth": depth, "marker": f"{index}." if ordered else "•"},
                )
                emit_images(imgs)
            for sub in nested:
                handle_list(sub, depth + 1)
            index += 1

    def handle_table(table_tag: Tag) -> None:
        rows: list[list[str]] = []
        header_rows = 0
        for tr in table_tag.find_all("tr"):
            row: list[str] = []
            all_th = True
            for cell in tr.find_all(["th", "td"], recursive=False):
                row.append(clean_text(text_from_tag(cell)))
                if (cell.name or "").lower() != "th":
                    all_th = False
            if not row:
                continue
            if all_th and header_rows == len(rows):
                header_rows += 1
            rows.append(row)
        if len(rows) >= 1 and any(any(c for c in r) for r in rows):
            if header_rows == 0 and rows:
                header_rows = 1 if len(rows) > 1 else 0
            caption_tag = table_tag.find("caption")
            meta: dict[str, Any] = {"rows": rows, "header_rows": header_rows}
            if caption_tag:
                meta["caption"] = clean_text(text_from_tag(caption_tag))
            emit(
                {
                    "type": "table",
                    "text": "",
                    "page": page,
                    "confidence": 0.9,
                    "source": "extracted",
                    "meta": meta,
                }
            )

    def handle_figure(fig: Tag) -> None:
        imgs = fig.find_all("img")
        emit_images(imgs)
        caption = fig.find("figcaption")
        if caption:
            handle_paragraph(caption, "caption")
        if not imgs and not caption:
            walk(fig)

    def handle_block(tag: Tag) -> None:
        name = (tag.name or "").lower()
        if name in SKIP_TAGS:
            return
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            imgs = []
            runs = inline_runs(tag, images=imgs)
            if runs:
                emit_text("heading", runs, level=level, confidence=0.95)
            emit_images(imgs)
        elif name == "p":
            handle_paragraph(tag)
        elif name in ("ul", "ol"):
            handle_list(tag, 1)
        elif name == "blockquote":
            quote_imgs: list[Tag] = []
            emitted = False
            for child in tag.children:
                if isinstance(child, Tag):
                    cname = (child.name or "").lower()
                    if cname in ("p", "div"):
                        runs = inline_runs(child, images=quote_imgs)
                        if runs:
                            emit_text("quote", runs)
                            emitted = True
                        continue
                    if cname in ("ul", "ol", "table", "pre", "figure"):
                        handle_block(child)
                        emitted = True
                        continue
                runs = inline_runs(child, images=quote_imgs)
                if runs:
                    emit_text("quote", runs)
                    emitted = True
            emit_images(quote_imgs)
            if not emitted:
                handle_paragraph(tag, "quote")
        elif name == "pre":
            code = tag.get_text()
            if code.strip():
                emit(make_text_block("code", text=code.rstrip("\n"), meta={"language": _pre_language(tag)}))
        elif name == "table":
            handle_table(tag)
        elif name == "figure":
            handle_figure(tag)
        elif name == "figcaption":
            handle_paragraph(tag, "caption")
        elif name == "hr":
            emit({"type": "divider", "text": "", "page": page, "confidence": 1.0, "source": "extracted"})
        elif name == "img":
            emit_images([tag])
        elif name == "aside":
            etype = _epub_type(tag)
            if any(x in etype for x in ("footnote", "endnote", "rearnote", "note")):
                # Remove backlink anchors before reading the note text.
                for anchor in tag.find_all("a"):
                    if "backlink" in str(anchor.get("role", "")) or anchor.get("href", "").startswith("#"):
                        if not text_from_tag(anchor).strip() or text_from_tag(anchor).strip() in ("↩", "↑", "▲"):
                            anchor.decompose()
                runs = inline_runs(tag)
                if runs:
                    emit_text("footnote", runs, meta={"note_id": tag.get("id") or ""})
            else:
                walk(tag)
        elif name == "nav":
            if "toc" in _epub_type(tag) or str(tag.get("role", "")).lower() == "doc-toc":
                return
            # Navigation is not book content.
            return
        elif name in ("dl",):
            for child in tag.children:
                if isinstance(child, Tag) and (child.name or "").lower() == "dt":
                    runs = inline_runs(child)
                    if runs:
                        runs = [{**r, "bold": True} for r in runs]
                        emit_text("paragraph", runs)
                elif isinstance(child, Tag) and (child.name or "").lower() == "dd":
                    handle_paragraph(child)
        elif name in ("div", "section", "article", "main", "header", "footer", "body", "form", "center", "details"):
            if name == "details":
                summary = tag.find("summary")
                if summary:
                    runs = inline_runs(summary)
                    if runs:
                        emit_text("paragraph", runs)
            walk(tag)
        else:
            handle_paragraph(tag)

    def flush_loose(nodes: list[Any]) -> None:
        if not nodes:
            return
        imgs: list[Tag] = []
        runs: list[dict[str, Any]] = []
        for node in nodes:
            runs.extend(inline_runs(node, images=imgs))
        text = "".join(r.get("text", "") for r in runs)
        if text.strip():
            emit_text("paragraph", runs)
        emit_images(imgs)
        nodes.clear()

    def walk(container: Tag) -> None:
        pending: list[Any] = []
        for child in container.children:
            if isinstance(child, Tag):
                cname = (child.name or "").lower()
                if cname in SKIP_TAGS:
                    continue
                if cname in BLOCK_TAGS or cname in ("figure", "img", "h1", "h2", "h3", "h4", "h5", "h6"):
                    flush_loose(pending)
                    handle_block(child)
                else:
                    pending.append(child)
            elif isinstance(child, NavigableString) and child.__class__.__name__ not in ("Comment", "Doctype"):
                if str(child).strip():
                    pending.append(child)
                elif pending:
                    pending.append(child)
        flush_loose(pending)

    walk(body)

    style_tags = soup.find_all("style")
    css_text = "\n".join(tag.get_text() for tag in style_tags)
    if css_text:
        hints.update(design_hints_from_css(css_text))
    return blocks, hints


def _pre_language(tag: Tag) -> str:
    for child in tag.find_all(["code"]):
        classes = " ".join(child.get("class") or [])
        match = re.search(r"(?:language|lang)-([\w+-]+)", classes)
        if match:
            return match.group(1)
    classes = " ".join(tag.get("class") or [])
    match = re.search(r"(?:language|lang)-([\w+-]+)", classes)
    return match.group(1) if match else ""


def design_hints_from_css(css_text: str) -> dict[str, Any]:
    """Very small CSS reader for direction/font/colour hints."""
    hints: dict[str, Any] = {}
    css = re.sub(r"/\*.*?\*/", " ", css_text, flags=re.S)
    if re.search(r"direction\s*:\s*rtl", css):
        hints["direction"] = "rtl"
    elif re.search(r"direction\s*:\s*ltr", css):
        hints["direction"] = "ltr"
    match = re.search(r"(?:^|[}\s])(?:body|html|p)\s*\{([^}]*)\}", css)
    body = match.group(1) if match else css
    fm = re.search(r"font-family\s*:\s*([^;}]+)", body)
    if fm:
        hints["body_font_family"] = fm.group(1).strip().strip("'\"")
    sm = re.search(r"font-size\s*:\s*([\d.]+)\s*(pt|px|em|rem)", body)
    if sm:
        try:
            value = float(sm.group(1))
            unit = sm.group(2)
            if unit == "px":
                value = value * 0.75
            hints["body_size_pt"] = round(value, 2)
        except ValueError:
            pass
    lm = re.search(r"line-height\s*:\s*([\d.]+)", body)
    if lm:
        try:
            hints["line_height"] = round(float(lm.group(1)), 2)
        except ValueError:
            pass
    cm = re.search(r"(?<!background-)color\s*:\s*(#[0-9a-fA-F]{3,6})", body)
    if cm:
        hints["body_color"] = cm.group(1).lower()
    bg = re.search(r"background(?:-color)?\s*:\s*(#[0-9a-fA-F]{3,6})", body)
    if bg:
        hints["paper_color"] = bg.group(1).lower()
    return hints

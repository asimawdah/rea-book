"""Markdown text helpers shared by the Markdown exporter and BOOK.md writer."""

from __future__ import annotations

import re
from typing import Any, Iterable

from .models import block_plain_text


def escape_md_text(text: str) -> str:
    """Escape characters that could be interpreted as Markdown/HTML markup."""
    if not text:
        return ""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_\[\]|#])", r"\\\1", text)


def _wrap_code(text: str) -> str:
    if "`" in text:
        return "`` " + text + " ``"
    return "`" + text + "`"


def render_inline_md(runs: Iterable[dict[str, Any]] | None) -> str:
    parts: list[str] = []
    for run in runs or []:
        if not run.get("text"):
            continue
        if run.get("code"):
            inner = run["text"]
        else:
            inner = escape_md_text(run["text"])
        if run.get("code"):
            inner = _wrap_code(inner)
        if run.get("bold"):
            inner = f"**{inner}**"
        if run.get("italic"):
            inner = f"*{inner}*"
        if run.get("strike"):
            inner = f"~~{inner}~~"
        if run.get("underline"):
            inner = f"<u>{inner}</u>"
        if run.get("sup"):
            inner = f"<sup>{inner}</sup>"
        if run.get("sub"):
            inner = f"<sub>{inner}</sub>"
        link = run.get("link")
        if link:
            inner = f"[{inner}]({link})"
        note_ref = run.get("note_ref")
        if note_ref:
            target = re.sub(r"\s+", "-", str(note_ref))
            inner = f"{inner}[^{target}]"
        parts.append(inner)
    return "".join(parts)


def render_table_md(rows: list[list[Any]], header_rows: int = 1, caption: str = "") -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)

    def cell(c: Any) -> str:
        txt = str(c or "").replace("\r", " ").replace("\n", "<br>").strip()
        return escape_md_text(txt).replace("|", "\\|")

    def fmt(row: list[Any]) -> str:
        padded = list(row) + [""] * (width - len(row))
        return "| " + " | ".join(cell(c) for c in padded) + " |"

    lines: list[str] = []
    if caption:
        lines.append(f"*{escape_md_text(caption)}*")
        lines.append("")
    header = rows[0] if rows else [""] * width
    lines.append(fmt(header))
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in rows[1:]:
        lines.append(fmt(row))
    return "\n".join(lines)


def render_study_note_md(block: dict[str, Any], kind_label: str, note_label: str = "Study note") -> str:
    meta = block.get("meta") or {}
    kind = str(meta.get("kind") or "summary")
    title = f"**{escape_md_text(note_label)} — {escape_md_text(kind_label)}**"
    lines = [title, ""]
    text = block.get("text", "").strip()
    if kind in ("key_points", "questions", "concepts"):
        items = [ln.strip().lstrip("-•* ").strip() for ln in text.splitlines() if ln.strip()]
        if not items:
            items = [text] if text else []
        for i, item in enumerate(items, start=1):
            prefix = f"{i}." if kind == "questions" else "-"
            lines.append(f"{prefix} {escape_md_text(item)}")
    else:
        for para in [p.strip() for p in re.split(r"\n{1,}", text) if p.strip()]:
            lines.append(escape_md_text(para))
            lines.append("")
    return "\n".join(lines).rstrip()


def block_markdown(block: dict[str, Any], *, asset_path_fn=None, labels: dict[str, str] | None = None) -> str:
    """Render one block as Markdown (used by BOOK.md and useful in tests)."""
    labels = labels or {}
    btype = block.get("type", "paragraph")
    runs = block.get("runs")
    text = block.get("text", "")
    inline = render_inline_md(runs) if runs else escape_md_text(text)
    meta = block.get("meta") or {}
    if btype == "heading":
        level = max(1, min(6, int(block.get("level") or 2)))
        return "#" * level + " " + inline
    if btype == "title":
        return "# " + inline
    if btype == "paragraph":
        return inline
    if btype == "list_item":
        depth = max(1, int(meta.get("depth") or 1))
        indent = "  " * (depth - 1)
        if meta.get("ordered"):
            num = meta.get("index", meta.get("start", 1))
            prefix = f"{int(num or 1)}. "
        else:
            prefix = "- "
        return indent + prefix + inline
    if btype == "quote":
        return "> " + inline
    if btype == "epigraph":
        attr = meta.get("attribution")
        out = "> *" + inline + "*"
        if attr:
            out += "\n> — " + escape_md_text(str(attr))
        return out
    if btype == "caption":
        return "*" + inline + "*"
    if btype == "footnote":
        note_id = meta.get("note_id")
        if note_id:
            return f"[^{note_id}]: {inline}"
        return f"> **{escape_md_text(labels.get('footnote', 'Footnote'))}:** {inline}"
    if btype == "code":
        lang = str(meta.get("language") or "")
        return f"```{lang}\n{text.rstrip()}\n```"
    if btype == "divider":
        return "---"
    if btype == "table":
        rows = meta.get("rows") or []
        return render_table_md(rows, int(meta.get("header_rows") or 1), str(meta.get("caption") or ""))
    if btype == "image":
        asset_id = meta.get("asset_id") or ""
        path = asset_path_fn(asset_id) if asset_path_fn else f"assets/{asset_id}"
        alt = meta.get("alt") or ""
        caption = meta.get("caption") or ""
        title_part = f' "{caption}"' if caption else ""
        return f"![{escape_md_text(alt)}]({path}{title_part})"
    if btype == "study_note":
        kind = str(meta.get("kind") or "summary")
        kind_label = labels.get(kind, kind.replace("_", " ").title())
        return render_study_note_md(block, kind_label, labels.get("study_note", "Study note"))
    return inline


def block_plain(block: dict[str, Any]) -> str:
    return block_plain_text(block)

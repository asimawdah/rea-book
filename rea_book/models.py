"""Shared data helpers for REA Book.

The canonical interchange format is plain JSON-friendly dicts (see docs/bookmd.md
and docs/architecture.md). These helpers keep block/run/asset shapes consistent.
"""

from __future__ import annotations

from typing import Any, Iterable

BLOCK_TYPES = {
    "title",
    "heading",
    "paragraph",
    "list_item",
    "quote",
    "caption",
    "footnote",
    "table",
    "image",
    "code",
    "divider",
    "epigraph",
    "study_note",
}

TEXT_BLOCK_TYPES = {
    "title",
    "heading",
    "paragraph",
    "list_item",
    "quote",
    "caption",
    "footnote",
    "code",
    "epigraph",
    "study_note",
}

HEADING_TYPES = {"heading", "title"}

MODES = ("layout_restoration", "study_edition", "structure_only")

MODE_LABELS = {
    "layout_restoration": "Layout restoration — preserve the user's supplied text, change the presentation",
    "study_edition": "Study edition — original summaries, explanations, study notes and concept maps",
    "structure_only": "Structure-only analysis — metadata and high-level structure, no expressive text",
}

PRESET_FORMATS = ("html", "docx", "epub", "md")


def make_run(text: str, **kwargs: Any) -> dict[str, Any]:
    """Create a formatting run. Only truthy/meaningful keys are stored."""
    run: dict[str, Any] = {"text": text}
    aliases = {
        "sup": "sup",
        "sub": "sub",
        "link": "link",
        "code": "code",
        "bold": "bold",
        "italic": "italic",
        "underline": "underline",
        "strike": "strike",
        "color": "color",
        "font": "font",
        "size": "size",
        "superscript": "sup",
    }
    for key, out_key in aliases.items():
        val = kwargs.get(key)
        if val:
            run[out_key] = val
    return run


def runs_from_text(text: str) -> list[dict[str, Any]]:
    return [{"text": text}] if text else []


def merge_adjacent_runs(runs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for run in runs:
        if not run.get("text"):
            continue
        clean = {k: v for k, v in run.items() if v not in (None, False, "")}
        if not clean.get("text"):
            continue
        if merged and {k: v for k, v in merged[-1].items() if k != "text"} == {
            k: v for k, v in clean.items() if k != "text"
        }:
            merged[-1]["text"] += clean["text"]
        else:
            merged.append(clean)
    return merged


def runs_to_text(runs: Iterable[dict[str, Any]] | None, fallback: str = "") -> str:
    if runs:
        text = "".join(r.get("text", "") for r in runs)
        if text:
            return text
    return fallback


def make_block(
    block_type: str,
    text: str = "",
    *,
    runs: list[dict[str, Any]] | None = None,
    level: int | None = None,
    page: int | None = None,
    bbox: list[float] | None = None,
    style: dict[str, Any] | None = None,
    confidence: float = 1.0,
    source: str = "extracted",
    meta: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "id": "",
        "type": block_type,
        "text": text,
        "page": page,
        "confidence": round(float(confidence), 3),
        "source": source,
    }
    if runs is not None:
        block["runs"] = merge_adjacent_runs(runs)
    if level is not None:
        block["level"] = int(level)
    if bbox is not None:
        block["bbox"] = [round(float(v), 2) for v in bbox]
    if style:
        block["style"] = {k: v for k, v in style.items() if v is not None}
    if meta:
        block["meta"] = meta
    block.update({k: v for k, v in extra.items() if v is not None})
    return block


def assign_block_ids(blocks: list[dict[str, Any]], start: int = 1) -> list[dict[str, Any]]:
    for i, block in enumerate(blocks, start=start):
        if not block.get("id"):
            block["id"] = f"b{i:04d}"
    return blocks


def make_asset(
    asset_id: str,
    *,
    path: str | None = None,
    kind: str = "illustration",
    media_type: str | None = None,
    width: int | None = None,
    height: int | None = None,
    page: int | None = None,
    sha1: str | None = None,
    bytes_: int | None = None,
    alt: str = "",
    caption: str = "",
    confidence: float = 0.7,
    source_ref: str | None = None,
) -> dict[str, Any]:
    asset: dict[str, Any] = {
        "id": asset_id,
        "path": path,
        "kind": kind,
        "media_type": media_type,
        "width": width,
        "height": height,
        "page": page,
        "sha1": sha1,
        "bytes": bytes_,
        "alt": alt,
        "caption": caption,
        "confidence": round(float(confidence), 3),
    }
    if source_ref:
        asset["source_ref"] = source_ref
    return asset


def iter_text_blocks(blocks: Iterable[dict[str, Any]]) -> Iterable[dict[str, Any]]:
    for block in blocks:
        if block.get("type") in TEXT_BLOCK_TYPES:
            yield block


def block_plain_text(block: dict[str, Any]) -> str:
    btype = block.get("type")
    if btype == "table":
        rows = (block.get("meta") or {}).get("rows") or []
        return "\n".join("\t".join(str(c or "") for c in row) for row in rows)
    if btype == "image":
        meta = block.get("meta") or {}
        alt = str(meta.get("alt") or "").strip()
        if alt:
            return alt
    return runs_to_text(block.get("runs"), block.get("text", ""))

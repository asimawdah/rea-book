"""Document workspace helpers: loading, structure, statistics, review ops and BOOK.md."""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from . import SCHEMA_ANALYSIS, SCHEMA_BOOKMD, SCHEMA_DOCUMENT
from .i18n import labels_for
from .models import (
    BLOCK_TYPES,
    HEADING_TYPES,
    TEXT_BLOCK_TYPES,
    block_plain_text,
    make_block,
    runs_to_text,
)
from .rights import filter_blocks_for_mode, rights_summary
from .textfmt import block_markdown
from .utils import (
    ReaBookError,
    normalize_match_text,
    normalize_ws,
    now_iso,
    read_json,
    text_similarity,
    truncate,
    word_count,
    write_json,
    write_text,
)

DOCUMENT_FILE = "document.json"
ANALYSIS_FILE = "analysis.json"
BOOKMD_FILE = "BOOK.md"
THEME_FILE = "theme.json"
AUDIT_FILE = "audit.json"

REVIEW_TRIGGER_TYPES = {"heading", "title", "table", "caption", "footnote"}
STUDY_MERGE_BLOCKED = {"table", "image", "divider"}

# ---------------------------------------------------------------------------
# workspace I/O
# ---------------------------------------------------------------------------


def document_path(workspace: str | Path) -> Path:
    return Path(workspace) / DOCUMENT_FILE


def load_document(workspace: str | Path) -> dict[str, Any]:
    path = document_path(workspace)
    if not path.exists():
        raise ReaBookError(
            "workspace_not_found",
            f"No document.json found in workspace: {workspace}",
            hint="Run `rea-book analyze <book> --workspace <dir>` first, or check the workspace path.",
        )
    try:
        doc = read_json(path)
    except Exception as exc:
        raise ReaBookError("invalid_document", f"Could not read {path}: {exc}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("blocks"), list):
        raise ReaBookError("invalid_document", f"{path} is not a REA Book document (missing blocks list).")
    if not doc.get("schema"):
        doc["schema"] = SCHEMA_DOCUMENT
    return doc


def save_document(workspace: str | Path, doc: dict[str, Any]) -> None:
    doc["updated_at"] = now_iso()
    write_json(document_path(workspace), doc)


# ---------------------------------------------------------------------------
# statistics & structure
# ---------------------------------------------------------------------------


def compute_stats(doc: dict[str, Any]) -> dict[str, Any]:
    blocks = doc.get("blocks", [])
    by_type = Counter(str(b.get("type") or "paragraph") for b in blocks)
    words = sum(word_count(block_plain_text(b)) for b in blocks)
    assets = doc.get("assets", []) or []
    source = doc.get("source") or {}
    stats: dict[str, Any] = {
        "blocks": len(blocks),
        "by_type": dict(sorted(by_type.items())),
        "words": words,
        "assets": len(assets),
        "pages": source.get("pages"),
        "reviewed": sum(1 for b in blocks if b.get("reviewed")),
        "unreviewed": sum(1 for b in blocks if not b.get("reviewed")),
    }
    if "structure_only_omitted_blocks" in (doc.get("stats") or {}):
        stats["structure_only_omitted_blocks"] = doc["stats"]["structure_only_omitted_blocks"]
    return stats


def _heading_level(block: dict[str, Any], default: int = 1) -> int:
    try:
        level = int(block.get("level") or default)
    except (TypeError, ValueError):
        level = default
    return max(1, min(6, level))


def build_structure(doc: dict[str, Any]) -> dict[str, Any]:
    """Derive chapters and sections from heading blocks.

    Chapter IDs are derived from the heading block's ID (``c-`` + block id) so
    they stay stable when blocks are edited, moved, inserted or deleted.
    """
    blocks = doc.get("blocks", [])
    headings: list[tuple[int, dict[str, Any]]] = [
        (idx, b)
        for idx, b in enumerate(blocks)
        if b.get("type") == "heading" and str(b.get("text") or "").strip()
    ]
    if not headings:
        return {
            "base_level": None,
            "chapters": [],
            "front_matter_blocks": len(blocks),
            "front_matter_end": len(blocks) - 1,
            "headings_total": 0,
            "warnings": (
                [] if not blocks else ["No heading blocks detected; chapters could not be derived."]
            ),
        }

    base_level = min(_heading_level(b) for _, b in headings)
    chapter_positions = [i for i, (_, b) in enumerate(headings) if _heading_level(b) == base_level]

    chapters: list[dict[str, Any]] = []
    for pos_idx, hpos in enumerate(chapter_positions):
        start_idx, heading = headings[hpos]
        heading_id = str(heading.get("id") or f"b{start_idx + 1:04d}")
        next_start = (
            headings[chapter_positions[pos_idx + 1]][0]
            if pos_idx + 1 < len(chapter_positions)
            else len(blocks)
        )
        end_idx = max(start_idx, next_start - 1)
        sections: list[dict[str, Any]] = []
        for k in range(hpos + 1, len(headings)):
            sec_idx, sec_block = headings[k]
            if sec_idx >= next_start:
                break
            level = _heading_level(sec_block)
            if level > base_level:
                sections.append(
                    {
                        "block_id": sec_block.get("id", ""),
                        "title": sec_block.get("text", ""),
                        "level": level,
                        "start": sec_idx,
                    }
                )
        chapter = {
            "id": f"c-{heading_id}",
            "index": len(chapters) + 1,
            "block_id": heading_id,
            "title": heading.get("text", ""),
            "level": _heading_level(heading),
            "start": start_idx,
            "end": end_idx,
            "block_count": end_idx - start_idx + 1,
            "word_count": sum(
                word_count(block_plain_text(blocks[i])) for i in range(start_idx, end_idx + 1)
            ),
            "sections": sections,
        }
        chapters.append(chapter)

    first_chapter_start = chapters[0]["start"] if chapters else len(blocks)
    structure: dict[str, Any] = {
        "base_level": base_level,
        "chapters": chapters,
        "front_matter_blocks": first_chapter_start,
        "front_matter_end": first_chapter_start - 1,
        "headings_total": len(headings),
        "warnings": [],
    }
    seen_ids: set[str] = set()
    for ch in chapters:
        block_ids_seen = ch["block_id"]
        if block_ids_seen in seen_ids:
            structure["warnings"].append(f"Duplicate chapter heading id: {block_ids_seen}")
        seen_ids.add(block_ids_seen)
        if not ch["title"]:
            structure["warnings"].append(f"Chapter {ch['id']} has an empty title.")
    unmatched = sum(1 for ch in chapters if not ch["title"].strip())
    if unmatched:
        structure["warnings"].append(f"{unmatched} chapter(s) have empty titles.")
    return structure


def _toc_alignment(doc: dict[str, Any], structure: dict[str, Any]) -> dict[str, Any] | None:
    toc = (doc.get("source") or {}).get("toc") or []
    if not isinstance(toc, list) or not toc:
        return None
    chapters = structure.get("chapters") or []
    matched_entries: list[dict[str, Any]] = []
    unmatched_entries: list[dict[str, Any]] = []
    used: set[int] = set()
    for entry in toc:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "")
        best_idx, best_score = -1, 0.0
        for idx, ch in enumerate(chapters):
            if idx in used:
                continue
            score = text_similarity(title, str(ch.get("title") or ""))
            if score > best_score:
                best_idx, best_score = idx, score
        if best_idx >= 0 and best_score >= 0.72:
            used.add(best_idx)
            matched_entries.append(
                {
                    "toc_title": title,
                    "chapter_id": chapters[best_idx]["id"],
                    "score": round(best_score, 3),
                }
            )
        else:
            unmatched_entries.append({"toc_title": title, "page": entry.get("page"), "level": entry.get("level")})
    coverage = len(matched_entries) / max(1, len(toc))
    return {
        "toc_entries": len(toc),
        "matched": len(matched_entries),
        "coverage": round(coverage, 3),
        "unmatched": unmatched_entries[:50],
    }


# ---------------------------------------------------------------------------
# review queue & analysis
# ---------------------------------------------------------------------------


def review_queue(doc: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for idx, block in enumerate(doc.get("blocks", [])):
        if block.get("reviewed"):
            continue
        reasons: list[str] = []
        try:
            conf = float(block.get("confidence", 1.0))
        except (TypeError, ValueError):
            conf = 1.0
        if conf < 0.8:
            reasons.append("low_confidence")
        if block.get("type") in REVIEW_TRIGGER_TYPES:
            reasons.append("structure_review")
        if not reasons:
            continue
        text = block_plain_text(block)
        items.append(
            {
                "id": block.get("id", ""),
                "index": idx,
                "type": block.get("type", ""),
                "level": block.get("level"),
                "page": block.get("page"),
                "confidence": conf,
                "reasons": reasons,
                "preview": truncate(text, 110),
            }
        )
    items.sort(key=lambda it: (it["confidence"], it["index"]))
    return items


def build_analysis(doc: dict[str, Any]) -> dict[str, Any]:
    from .design import recommend_for_doc, resolve_workspace_theme
    from .presets import theme_warnings

    structure = build_structure(doc)
    toc_align = _toc_alignment(doc, structure)
    if toc_align and toc_align["coverage"] < 0.6 and toc_align["toc_entries"] >= 2:
        structure["warnings"].append(
            f"Only {toc_align['matched']} of {toc_align['toc_entries']} source table-of-contents entries "
            "match detected chapter headings; review heading levels."
        )
    queue = review_queue(doc)
    design = doc.get("design") or {}
    theme_info: dict[str, Any] = {
        "preset": design.get("preset", ""),
        "label": "",
        "direction": (doc.get("metadata") or {}).get("language") and doc.get("direction"),
        "warnings": [],
    }
    try:
        theme = resolve_workspace_theme(doc)
        theme_info = {
            "preset": theme.get("preset", ""),
            "label": theme.get("label", ""),
            "direction": theme.get("direction"),
            "language": theme.get("language"),
            "warnings": theme_warnings(theme) + list(theme.get("warnings") or []),
        }
    except ReaBookError as exc:
        theme_info["warnings"] = [exc.message]

    metadata = doc.get("metadata") or {}
    source = doc.get("source") or {}
    rights_info = rights_summary(doc)
    stats = compute_stats(doc)
    stats["chapters"] = len(structure.get("chapters") or [])
    stats["review_queue"] = len(queue)

    warnings: list[dict[str, Any]] = []
    for w in source.get("warnings") or []:
        warnings.append(dict(w) if isinstance(w, dict) else {"message": str(w)})
    if not structure.get("chapters"):
        warnings.append(
            {
                "code": "no_chapters",
                "message": "No chapter headings were detected; exports will render the document as a single flow.",
                "severity": "warning",
            }
        )
    if not metadata.get("title"):
        warnings.append({"code": "missing_title", "message": "Book title is missing.", "severity": "warning"})
    if not metadata.get("author"):
        warnings.append(
            {
                "code": "missing_author",
                "message": "Book author was not detected.",
                "severity": "info",
            }
        )
    if queue:
        warnings.append(
            {
                "code": "review_pending",
                "message": f"{len(queue)} block(s) are waiting in the review queue.",
                "severity": "info",
            }
        )

    return {
        "schema": SCHEMA_ANALYSIS,
        "generated_at": now_iso(),
        "book": {
            "title": metadata.get("title", ""),
            "subtitle": metadata.get("subtitle", ""),
            "author": metadata.get("author", ""),
            "language": metadata.get("language", ""),
            "direction": source.get("design", {}).get("direction")
            or theme_info.get("direction")
            or "ltr",
            "mode": rights_info["mode"],
            "preset": design.get("preset", ""),
            "source_format": source.get("format", ""),
        },
        "rights": rights_info,
        "stats": stats,
        "structure": {**structure, "toc_alignment": toc_align},
        "review_queue": queue,
        "recommended_presets": recommend_for_doc(doc, limit=3),
        "source_analysis": {
            "format": source.get("format"),
            "pages": source.get("pages"),
            "warnings": source.get("warnings") or [],
            "design": source.get("design") or {},
            "toc_entries": len(source.get("toc") or []),
        },
        "design": {
            **theme_info,
            "options": design.get("options") or {},
            "overrides": design.get("overrides") or {},
        },
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# review mutation helpers
# ---------------------------------------------------------------------------


def log_review(doc: dict[str, Any], action: str, note: str = "", **details: Any) -> None:
    entry: dict[str, Any] = {"at": now_iso(), "action": action}
    if note:
        entry["note"] = note
    entry.update({k: v for k, v in details.items() if v is not None})
    doc.setdefault("review_log", []).append(entry)


def find_block(doc: dict[str, Any], block_id: str) -> tuple[int, dict[str, Any]]:
    for idx, block in enumerate(doc.get("blocks", [])):
        if block.get("id") == block_id:
            return idx, block
    raise ReaBookError(
        "block_not_found",
        f"Block {block_id!r} was not found in this workspace.",
        hint="Use `rea-book outline <workspace>` or inspect BOOK.md for valid block IDs.",
    )


def _next_block_id(doc: dict[str, Any]) -> str:
    max_num = 0
    for block in doc.get("blocks", []):
        m = re.match(r"^b(\d+)$", str(block.get("id") or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"b{max_num + 1:04d}"


def _require_text_for_type(block_type: str, text: str) -> None:
    if block_type in TEXT_BLOCK_TYPES and not str(text or "").strip():
        raise ReaBookError(
            "empty_block_text",
            f"Block type {block_type!r} requires non-empty text.",
        )


def update_block(
    doc: dict[str, Any],
    block_id: str,
    *,
    block_type: str | None = None,
    level: int | None = None,
    text: str | None = None,
    meta: dict[str, Any] | None = None,
    note: str = "",
) -> dict[str, Any]:
    _, block = find_block(doc, block_id)
    changes: dict[str, Any] = {}
    if block_type is not None:
        if block_type not in BLOCK_TYPES:
            raise ReaBookError(
                "invalid_block_type",
                f"Unknown block type: {block_type!r}",
                hint="Valid types: " + ", ".join(sorted(BLOCK_TYPES)),
            )
        if block_type != block.get("type"):
            block["type"] = block_type
            changes["type"] = block_type
    if level is not None:
        try:
            lvl = int(level)
        except (TypeError, ValueError) as exc:
            raise ReaBookError("invalid_level", f"Heading level must be an integer, got {level!r}.") from exc
        if not 1 <= lvl <= 6:
            raise ReaBookError("invalid_level", "Heading level must be between 1 and 6.")
        block["level"] = lvl
        changes["level"] = lvl
    if text is not None:
        new_text = str(text)
        if block.get("type") in ("heading", "title") and not new_text.strip():
            raise ReaBookError("empty_block_text", "Heading blocks cannot be empty.")
        block["text"] = new_text
        block["runs"] = [{"text": new_text}] if new_text else []
        changes["text"] = new_text
    if block.get("type") == "heading" and "level" not in block:
        block["level"] = 2
    if block.get("type") in TEXT_BLOCK_TYPES:
        _require_text_for_type(block["type"], runs_to_text(block.get("runs"), block.get("text", "")))
    if meta:
        merged = dict(block.get("meta") or {})
        merged.update(meta)
        block["meta"] = merged
        changes["meta_keys"] = sorted(meta)
    block["reviewed"] = True
    block["reviewed_at"] = now_iso()
    if changes:
        block["source"] = "edited" if "text" in changes or "type" in changes else block.get("source", "extracted")
        log_review(doc, "update", note=note, block_id=block_id, **changes)
    else:
        log_review(doc, "approve", note=note, block_id=block_id)
    return block


def approve_block(doc: dict[str, Any], block_id: str, *, note: str = "") -> dict[str, Any]:
    _, block = find_block(doc, block_id)
    block["reviewed"] = True
    block["reviewed_at"] = now_iso()
    log_review(doc, "approve", note=note, block_id=block_id)
    return block


def move_block(
    doc: dict[str, Any],
    block_id: str,
    *,
    before: str | None = None,
    after: str | None = None,
    index: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    blocks = doc.get("blocks", [])
    idx, block = find_block(doc, block_id)
    targets = [bool(before), bool(after), index is not None]
    if sum(targets) != 1:
        raise ReaBookError(
            "invalid_move",
            "Specify exactly one of --before, --after, or --index.",
        )
    if before == block_id or after == block_id:
        raise ReaBookError("invalid_move", "Cannot move a block relative to itself.")
    ordered_ids = [str(b.get("id")) for b in blocks]
    ordered_ids.pop(idx)
    if before:
        if before not in ordered_ids:
            raise ReaBookError("block_not_found", f"Target block {before!r} was not found.")
        new_pos = ordered_ids.index(before)
    elif after:
        if after not in ordered_ids:
            raise ReaBookError("block_not_found", f"Target block {after!r} was not found.")
        new_pos = ordered_ids.index(after) + 1
    else:
        new_pos = max(0, min(int(index), len(ordered_ids)))
    ordered_ids.insert(new_pos, block_id)
    by_id = {str(b.get("id")): b for b in blocks}
    doc["blocks"] = [by_id[bid] for bid in ordered_ids]
    block["reviewed"] = True
    block["reviewed_at"] = now_iso()
    log_review(doc, "move", note=note, block_id=block_id, to_index=new_pos)
    return block


def merge_blocks(doc: dict[str, Any], block_ids: list[str], *, separator: str = " ", note: str = "") -> dict[str, Any]:
    if len(block_ids) < 2:
        raise ReaBookError("invalid_merge", "Provide at least two block IDs to merge.")
    lookup: dict[str, tuple[int, dict[str, Any]]] = {}
    for block_id in block_ids:
        lookup[block_id] = find_block(doc, block_id)
    ordered = sorted(lookup.values(), key=lambda pair: pair[0])
    first_idx, target = ordered[0]
    for _, blk in ordered:
        if blk.get("type") in STUDY_MERGE_BLOCKED:
            raise ReaBookError(
                "invalid_merge",
                f"Block {blk.get('id')!r} of type {blk.get('type')!r} cannot be merged as text.",
                hint="Merge text blocks only (paragraph, heading, quote, list_item, caption, footnote, code).",
            )
    merged_runs: list[dict[str, Any]] = []
    for i, (_, blk) in enumerate(ordered):
        if i > 0 and separator:
            merged_runs.append({"text": separator})
        runs = blk.get("runs") or ([{"text": blk.get("text", "")}] if blk.get("text") else [])
        for run in runs:
            merged_runs.append(copy.deepcopy(run))
    merged_text = runs_to_text(merged_runs)
    target["runs"] = merged_runs
    target["text"] = merged_text
    target["reviewed"] = True
    target["reviewed_at"] = now_iso()
    target["source"] = "edited"
    remove_ids = {blk.get("id") for _, blk in ordered[1:]}
    doc["blocks"] = [b for b in doc.get("blocks", []) if b.get("id") not in remove_ids]
    log_review(doc, "merge", note=note, block_id=target.get("id"), merged=block_ids)
    return target


def delete_block(doc: dict[str, Any], block_id: str, *, note: str = "") -> dict[str, Any]:
    idx, block = find_block(doc, block_id)
    doc["blocks"].pop(idx)
    log_review(doc, "delete", note=note, block_id=block_id, type=block.get("type"))
    return block


def insert_block(
    doc: dict[str, Any],
    *,
    block_type: str = "paragraph",
    text: str = "",
    level: int | None = None,
    meta: dict[str, Any] | None = None,
    before: str | None = None,
    after: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    if block_type not in BLOCK_TYPES:
        raise ReaBookError(
            "invalid_block_type",
            f"Unknown block type: {block_type!r}",
            hint="Valid types: " + ", ".join(sorted(BLOCK_TYPES)),
        )
    if before and after:
        raise ReaBookError("invalid_insert", "Specify at most one of --before or --after.")
    if block_type == "heading" and level is None:
        level = 2
    _require_text_for_type(block_type, text)
    blocks = doc.get("blocks", [])
    if before:
        idx, _ = find_block(doc, before)
        insert_at = idx
    elif after:
        idx, _ = find_block(doc, after)
        insert_at = idx + 1
    else:
        insert_at = len(blocks)
    block = make_block(
        block_type,
        text,
        level=level,
        confidence=1.0,
        source="manual",
        meta=meta,
    )
    block["id"] = _next_block_id(doc)
    block["runs"] = [{"text": text}] if text else []
    block["reviewed"] = True
    block["reviewed_at"] = now_iso()
    blocks.insert(insert_at, block)
    log_review(doc, "insert", note=note, block_id=block["id"], type=block_type)
    return block


# ---------------------------------------------------------------------------
# BOOK.md
# ---------------------------------------------------------------------------


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return '""'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _asset_path_map(doc: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for asset in doc.get("assets") or []:
        aid = str(asset.get("id") or "")
        path = str(asset.get("path") or "")
        if aid and path:
            out[aid] = path
    return out


def render_bookmd(doc: dict[str, Any], analysis: dict[str, Any] | None = None) -> str:
    analysis = analysis or build_analysis(doc)
    meta = doc.get("metadata") or {}
    source = doc.get("source") or {}
    rights = rights_summary(doc)
    structure = analysis["structure"]
    design = analysis.get("design") or {}
    theme = None
    try:
        from .design import resolve_workspace_theme

        theme = resolve_workspace_theme(doc)
    except Exception:
        theme = None
    direction = (theme or {}).get("direction") or "ltr"
    language = meta.get("language") or (theme or {}).get("language") or "en"
    labels = labels_for(language, direction, (theme or {}).get("components"))

    lines: list[str] = ["---"]
    front = {
        "schema": SCHEMA_BOOKMD,
        "title": meta.get("title", ""),
        "author": meta.get("author", ""),
        "language": language,
        "direction": direction,
        "mode": rights["mode"],
        "preset": design.get("preset", ""),
        "source_format": source.get("format", ""),
        "updated_at": doc.get("updated_at", ""),
    }
    for key, value in front.items():
        lines.append(f"{key}: {_yaml_scalar(value)}")
    lines.append("---")
    lines.append("")
    title = meta.get("title") or "Untitled book"
    lines.append(f"# {title}")
    lines.append("")
    if meta.get("subtitle"):
        lines.append(f"*{meta['subtitle']}*")
        lines.append("")
    byline = " — ".join(x for x in (meta.get("author"), meta.get("publisher"), meta.get("year")) if x)
    if byline:
        lines.append(byline)
        lines.append("")
    lines.append(
        f"> **Mode:** `{rights['mode']}` — {rights['mode_label']}"
        + (f" · **Rights status:** authorized" if rights["authorized"] else "")
    )
    lines.append(">")
    lines.append(f"> {rights['notice']}")
    lines.append("")

    # Outline
    lines.append(f"## {labels['contents']}")
    lines.append("")
    lines.append(
        f"- Front matter: {structure['front_matter_blocks']} block(s)"
        if structure["front_matter_blocks"]
        else "- Front matter: none"
    )
    for ch in structure.get("chapters") or []:
        lines.append(
            f"- **{ch['title']}** · `{ch['id']}` · heading `{ch['block_id']}` · "
            f"blocks {ch['start'] + 1}–{ch['end'] + 1} · {ch['word_count']} words"
        )
        for sec in ch.get("sections") or []:
            indent = "  " * max(1, sec["level"] - ch["level"])
            lines.append(f"{indent}- {sec['title']} · `{sec['block_id']}` (H{sec['level']})")
    if not structure.get("chapters"):
        lines.append("- No chapters detected.")
    if structure.get("warnings"):
        lines.append("")
        for w in structure["warnings"]:
            lines.append(f"> ⚠ {w}")
    align = structure.get("toc_alignment")
    if align and align.get("toc_entries"):
        lines.append("")
        lines.append(
            f"Source TOC alignment: {align['matched']}/{align['toc_entries']} entries matched "
            f"({round(align['coverage'] * 100)}%)."
        )
    lines.append("")

    # Review queue
    queue = analysis.get("review_queue") or []
    lines.append(f"## Review queue ({len(queue)})")
    lines.append("")
    if queue:
        for item in queue[:100]:
            lines.append(
                f"- `{item['id']}` · {item['type']}"
                + (f" H{item['level']}" if item.get("level") else "")
                + f" · conf {item['confidence']} · {', '.join(item['reasons'])} — {item['preview']}"
            )
        if len(queue) > 100:
            lines.append(f"- … and {len(queue) - 100} more")
    else:
        lines.append("Nothing pending. All extracted blocks have been reviewed or edited.")
    lines.append("")

    # Stats / design
    stats = analysis.get("stats") or {}
    lines.append("## Snapshot")
    lines.append("")
    lines.append(
        f"- Blocks: {stats.get('blocks', 0)} · Words: {stats.get('words', 0)} · "
        f"Assets: {stats.get('assets', 0)} · Chapters: {stats.get('chapters', 0)}"
    )
    lines.append(
        f"- Blocks by type: "
        + (", ".join(f"{k}={v}" for k, v in (stats.get("by_type") or {}).items()) or "none")
    )
    if design:
        lines.append(f"- Design preset: {design.get('label') or design.get('preset')} (`{design.get('preset')}`)")
        for warning in design.get("warnings") or []:
            lines.append(f"- ⚠ {warning}")
    if analysis.get("recommended_presets"):
        rec = ", ".join(p["id"] for p in analysis["recommended_presets"])
        lines.append(f"- Recommended presets: {rec}")
    if source.get("warnings"):
        lines.append("")
        lines.append("### Source warnings")
        lines.append("")
        for w in source["warnings"]:
            msg = w.get("message", "") if isinstance(w, dict) else str(w)
            code = w.get("code", "warning") if isinstance(w, dict) else "warning"
            lines.append(f"- `{code}`: {msg}")
    lines.append("")

    # Blocks
    lines.append("## Blocks")
    lines.append("")
    lines.append(
        "Block markers (`<!-- b0001 · type · status -->`) are illustrative; `document.json` is the "
        "canonical source. Apply changes with the review CLI or MCP review tools, not by editing this file."
    )
    lines.append("")
    assets_map = _asset_path_map(doc)
    chapter_starts = {ch["start"]: ch for ch in (structure.get("chapters") or [])}

    def asset_path_fn(asset_id: str) -> str:
        return assets_map.get(asset_id, f"assets/{asset_id}")

    for idx, block in enumerate(doc.get("blocks", [])):
        if idx in chapter_starts:
            ch = chapter_starts[idx]
            lines.append(f"### Chapter {ch['index']} · {ch['title']} (`{ch['id']}`)")
        elif idx == 0 and structure.get("chapters"):
            lines.append("### Front matter")
        marker_bits = [
            block.get("id", ""),
            str(block.get("type", "")),
        ]
        if block.get("level"):
            marker_bits.append(f"L{block['level']}")
        marker_bits.append("reviewed" if block.get("reviewed") else "unreviewed")
        if block.get("page"):
            marker_bits.append(f"p.{block['page']}")
        lines.append("")
        lines.append(f"<!-- {' · '.join(marker_bits)} · conf {block.get('confidence', 1.0)} -->")
        rendered = block_markdown(block, asset_path_fn=asset_path_fn, labels=labels)
        if rendered.strip():
            lines.append(rendered)
        elif block.get("type") == "image":
            aid = (block.get("meta") or {}).get("asset_id") or ""
            lines.append(f"![{asset_path_fn(aid)}]({asset_path_fn(aid)})")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_analysis_files(workspace: str | Path, doc: dict[str, Any], analysis: dict[str, Any] | None = None) -> dict[str, Any]:
    analysis = analysis or build_analysis(doc)
    ws = Path(workspace)
    write_json(ws / ANALYSIS_FILE, analysis)
    write_text(ws / BOOKMD_FILE, render_bookmd(doc, analysis))
    return analysis

"""Rights-aware processing modes and export gates.

Three modes (see README):

* ``layout_restoration`` — preserve the text the user supplied and change only its
  presentation. Requires an explicit authorization attestation before export.
* ``study_edition`` — original summaries, explanations, notes and study scaffolds.
  Expressive source blocks are never emitted; only headings/titles plus generated
  study notes are exported.
* ``structure_only`` — metadata and high-level structure only. Body text, tables,
  footnotes, captions and images are dropped at analysis time.
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

from .models import MODE_LABELS, MODES
from .utils import ReaBookError, now_iso

MODE_ALIASES = {
    "layout_restoration": "layout_restoration",
    "layout-restoration": "layout_restoration",
    "layout_restore": "layout_restoration",
    "restore": "layout_restoration",
    "layout": "layout_restoration",
    "study_edition": "study_edition",
    "study-edition": "study_edition",
    "study": "study_edition",
    "structure_only": "structure_only",
    "structure-only": "structure_only",
    "structure": "structure_only",
    "outline": "structure_only",
}

STRUCTURE_BLOCK_TYPES = {"title", "heading"}
STUDY_BLOCK_TYPES = {"title", "heading", "study_note"}

RIGHTS_NOTICE = (
    "REA Book never creates a substitute copy of a copyrighted work without the user's "
    "authorization. Layout restoration requires the user to own the source or have "
    "permission to transform it. Study editions contain original notes, not reproduced "
    "passages. Structure-only workspaces omit expressive text entirely."
)


def normalize_mode(mode: str | None) -> str:
    if not mode:
        return "layout_restoration"
    key = str(mode).strip().lower()
    resolved = MODE_ALIASES.get(key)
    if not resolved:
        raise ReaBookError(
            "unknown_rights_mode",
            f"Unknown rights mode: {mode!r}",
            hint="Use one of: layout_restoration, study_edition, structure_only.",
        )
    return resolved


def default_rights(mode: str = "layout_restoration") -> dict[str, Any]:
    mode = normalize_mode(mode)
    return {
        "mode": mode,
        "mode_label": MODE_LABELS[mode],
        "authorized": False,
        "authorized_at": None,
        "authorization_note": "",
        "notice": RIGHTS_NOTICE,
    }


def sanitize_for_structure_only(doc: dict[str, Any]) -> dict[str, Any]:
    """Drop expressive content at analysis time for structure-only workspaces."""
    doc = copy.deepcopy(doc)
    all_blocks = doc.get("blocks", [])
    total_blocks = len(all_blocks)
    kept: list[dict[str, Any]] = []
    for block in all_blocks:
        if block.get("type") not in STRUCTURE_BLOCK_TYPES:
            continue
        clean = {
            "id": block.get("id", ""),
            "type": block.get("type"),
            "text": block.get("text", ""),
            "level": block.get("level"),
            "page": block.get("page"),
            "confidence": block.get("confidence", 1.0),
            "source": block.get("source", "extracted"),
        }
        if block.get("reviewed"):
            clean["reviewed"] = True
        if block.get("bbox"):
            clean["bbox"] = block["bbox"]
        kept.append({k: v for k, v in clean.items() if v is not None})
    doc["blocks"] = kept
    doc["assets"] = []
    doc.setdefault("stats", {})["structure_only_omitted_blocks"] = max(0, total_blocks - len(kept))
    # Clear potentially expressive metadata fields that came from the document itself.
    meta = doc.setdefault("metadata", {})
    for key in ("subject", "description", "keywords"):
        meta.pop(key, None)
    return doc


def _check_structure_only(doc: dict[str, Any]) -> None:
    blocks = doc.get("blocks", [])
    offending = [b.get("id") for b in blocks if b.get("type") not in STRUCTURE_BLOCK_TYPES]
    if offending:
        raise ReaBookError(
            "structure_only_violation",
            f"Structure-only workspace still contains {len(offending)} expressive block(s): {offending[:5]}",
            hint="Re-run analysis with the structure_only mode so expressive text is omitted at extraction time.",
        )
    if doc.get("assets"):
        raise ReaBookError(
            "structure_only_violation",
            "Structure-only workspace contains extracted assets.",
            hint="Re-run analysis with the structure_only mode.",
        )


def filter_blocks_for_mode(blocks: Iterable[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
    mode = normalize_mode(mode)
    if mode == "layout_restoration":
        return list(blocks)
    allowed = STUDY_BLOCK_TYPES if mode == "study_edition" else STRUCTURE_BLOCK_TYPES
    return [b for b in blocks if b.get("type") in allowed]


def assert_export_allowed(doc: dict[str, Any], fmt: str = "") -> None:
    rights = doc.get("rights") or {}
    mode = normalize_mode(rights.get("mode"))
    if mode == "layout_restoration":
        if not rights.get("authorized"):
            raise ReaBookError(
                "rights_not_authorized",
                "Layout restoration export includes the book's full text, but authorization has not been confirmed.",
                hint=(
                    "If you own this book or have permission to transform it, confirm with: "
                    "`rea-book rights <workspace> --authorized --note \"I own this copy\"` "
                    "(or call the MCP tool rea_book_rights only after the user explicitly confirms)."
                ),
            )
    elif mode == "structure_only":
        _check_structure_only(doc)
    if fmt and fmt not in ("html", "md", "docx", "epub"):
        raise ReaBookError("unknown_format", f"Unknown export format: {fmt!r}", hint="Use html, md, docx, epub or all.")


def authorize(
    doc: dict[str, Any],
    *,
    authorized: bool = True,
    note: str = "",
    mode: str | None = None,
) -> dict[str, Any]:
    """Update the rights block in place and return it."""
    rights = doc.setdefault("rights", default_rights())
    if mode:
        new_mode = normalize_mode(mode)
        old_mode = normalize_mode(rights.get("mode"))
        if old_mode == "structure_only" and new_mode != "structure_only":
            raise ReaBookError(
                "reextract_required",
                "This workspace was extracted in structure-only mode and its expressive text was discarded.",
                hint=f"Re-analyze the source book with --mode {new_mode} into a new workspace.",
            )
        rights["mode"] = new_mode
        rights["mode_label"] = MODE_LABELS[new_mode]
    if authorized:
        rights["authorized"] = True
        rights["authorized_at"] = now_iso()
        rights["authorization_note"] = note.strip()
    elif authorized is False and "authorized" in rights and not note:
        rights["authorized"] = False
        rights["authorized_at"] = None
        rights["authorization_note"] = ""
    elif note:
        rights["authorization_note"] = note.strip()
    return rights


def rights_summary(doc: dict[str, Any]) -> dict[str, Any]:
    rights = doc.get("rights") or default_rights()
    mode = normalize_mode(rights.get("mode"))
    return {
        "mode": mode,
        "mode_label": MODE_LABELS[mode],
        "authorized": bool(rights.get("authorized")),
        "authorized_at": rights.get("authorized_at"),
        "authorization_note": rights.get("authorization_note", ""),
        "exports_full_text": mode == "layout_restoration",
        "export_allowed": mode != "layout_restoration" or bool(rights.get("authorized")),
        "notice": RIGHTS_NOTICE,
    }

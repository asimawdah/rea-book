"""Editable export formats: semantic HTML, Markdown, DOCX and EPUB 3."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..analysis import build_structure
from ..design import DEFAULT_OPTIONS, document_direction, document_language
from ..i18n import labels_for, study_kind_label
from ..rights import filter_blocks_for_mode, normalize_mode
from ..utils import ReaBookError, ensure_dir

EXPORT_FORMATS = ("html", "md", "docx", "epub")
FORMAT_DIRS = {"html": "html", "md": "markdown", "docx": "docx", "epub": "epub"}
FORMAT_ALIASES = {
    "html": "html",
    "htm": "html",
    "web": "html",
    "md": "md",
    "markdown": "md",
    "docx": "docx",
    "word": "docx",
    "epub": "epub",
}


@dataclass
class ExportContext:
    workspace: Path
    doc: dict[str, Any]
    theme: dict[str, Any]
    fmt: str
    mode: str
    blocks: list[dict[str, Any]]
    structure: dict[str, Any]
    language: str
    direction: str
    labels: dict[str, str]
    options: dict[str, Any]
    assets_by_id: dict[str, dict[str, Any]]
    metadata: dict[str, Any]
    source: dict[str, Any]
    warnings: list[str] = field(default_factory=list)

    @property
    def export_root(self) -> Path:
        return self.workspace / "export"

    @property
    def output_dir(self) -> Path:
        return self.export_root / FORMAT_DIRS[self.fmt]

    @property
    def base_level(self) -> int:
        return int(self.structure.get("base_level") or 1)

    @property
    def book_title(self) -> str:
        return str(self.metadata.get("title") or "Untitled")

    def asset_file(self, asset_id: str | None) -> Path | None:
        if not asset_id:
            return None
        asset = self.assets_by_id.get(asset_id)
        if not asset:
            return None
        rel = asset.get("path")
        if not rel:
            return None
        path = self.workspace / rel
        return path if path.exists() else None

    def asset_rel(self, asset_id: str | None) -> str | None:
        asset = self.assets_by_id.get(str(asset_id or ""))
        if not asset:
            return None
        rel = str(asset.get("path") or "")
        if not rel:
            return None
        return rel

    def used_asset_ids(self) -> list[str]:
        ids: list[str] = []
        seen: set[str] = set()
        for block in self.blocks:
            if block.get("type") != "image":
                continue
            aid = str((block.get("meta") or {}).get("asset_id") or "")
            if aid and aid not in seen:
                seen.add(aid)
                ids.append(aid)
        return ids

    def copy_assets(self, dest_dir: Path) -> list[str]:
        copied: list[str] = []
        ensure_dir(dest_dir)
        for aid in self.used_asset_ids():
            src = self.asset_file(aid)
            if src is None:
                self.warnings.append(f"Asset file for {aid} is missing in the workspace.")
                continue
            target = dest_dir / src.name
            shutil.copyfile(src, target)
            copied.append(src.name)
        return copied

    def study_kind_label(self, kind: str) -> str:
        return study_kind_label(kind, self.language, self.direction)


def normalize_export_format(fmt: str) -> str:
    key = str(fmt or "").strip().lower()
    if key not in FORMAT_ALIASES:
        raise ReaBookError(
            "unknown_format",
            f"Unknown export format: {fmt!r}",
            hint="Use html, md, docx, epub or all.",
        )
    return FORMAT_ALIASES[key]


def normalize_formats(fmt: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if fmt is None or fmt == "all":
        return list(EXPORT_FORMATS)
    items = [fmt] if isinstance(fmt, str) else list(fmt)
    out: list[str] = []
    for item in items:
        if str(item).strip().lower() == "all":
            for f in EXPORT_FORMATS:
                if f not in out:
                    out.append(f)
            continue
        f = normalize_export_format(str(item))
        if f not in out:
            out.append(f)
    return out


def make_export_context(workspace: str | Path, doc: dict[str, Any], theme: dict[str, Any], fmt: str) -> ExportContext:
    ws = Path(workspace)
    mode = normalize_mode((doc.get("rights") or {}).get("mode"))
    blocks = filter_blocks_for_mode(doc.get("blocks") or [], mode)
    structure = build_structure({**doc, "blocks": blocks})
    language = document_language(doc) or theme.get("language") or "en"
    direction = theme.get("direction") or document_direction(doc)
    labels = labels_for(language, direction, theme.get("components"))
    options = {**DEFAULT_OPTIONS, **(theme.get("options") or {})}
    assets_by_id = {str(a.get("id")): a for a in (doc.get("assets") or []) if a.get("id")}
    return ExportContext(
        workspace=ws,
        doc=doc,
        theme=theme,
        fmt=fmt,
        mode=mode,
        blocks=blocks,
        structure=structure,
        language=language,
        direction=direction,
        labels=labels,
        options=options,
        assets_by_id=assets_by_id,
        metadata=doc.get("metadata") or {},
        source=doc.get("source") or {},
    )


def iter_segments(ctx: ExportContext) -> list[dict[str, Any]]:
    """Split filtered blocks into front matter + chapter segments."""
    blocks = ctx.blocks
    chapters = ctx.structure.get("chapters") or []
    segments: list[dict[str, Any]] = []
    if not chapters:
        return [{"kind": "book", "id": None, "title": ctx.book_title, "start": 0, "end": max(-1, len(blocks) - 1), "chapter": None}]
    front_end = chapters[0]["start"] - 1
    if front_end >= 0:
        segments.append(
            {"kind": "front", "id": None, "title": "", "start": 0, "end": front_end, "chapter": None}
        )
    for ch in chapters:
        segments.append(
            {
                "kind": "chapter",
                "id": ch["id"],
                "title": ch["title"],
                "start": ch["start"],
                "end": ch["end"],
                "chapter": ch,
            }
        )
    return segments


def export_book(
    workspace: str | Path,
    doc: dict[str, Any],
    theme: dict[str, Any],
    fmt: str | list[str] | None = "all",
) -> dict[str, Any]:
    """Export a workspace into one or more editable formats.

    Callers are responsible for enforcing rights (``rights.assert_export_allowed``)
    before invoking this function; the pipeline does this before every export.
    """
    from .docx import export_docx
    from .epub import export_epub
    from .html import export_html
    from .markdown import export_markdown

    exporters = {"html": export_html, "md": export_markdown, "docx": export_docx, "epub": export_epub}
    formats = normalize_formats(fmt)
    exports: list[dict[str, Any]] = []
    warnings: list[str] = []
    for f in formats:
        ctx = make_export_context(workspace, doc, theme, f)
        result = exporters[f](ctx)
        exports.append(result)
        for w in result.get("warnings") or []:
            if w not in warnings:
                warnings.append(w)
    return {
        "formats": formats,
        "exports": exports,
        "warnings": warnings,
        "total_bytes": sum(int(e.get("bytes") or 0) for e in exports),
    }

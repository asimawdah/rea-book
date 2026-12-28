"""Shared extraction types and helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models import make_block, make_run, merge_adjacent_runs, runs_to_text
from ..utils import (
    LANGUAGE_NAMES,
    detect_direction,
    guess_language_from_text,
    is_rtl_language,
    normalize_language,
    normalize_ws,
    sha1_bytes,
    slugify,
)


@dataclass
class ExtractContext:
    path: Path
    assets_dir: Path
    collect_assets: bool = True
    language_hint: str | None = None


@dataclass
class ExtractResult:
    format: str
    metadata: dict[str, Any] = field(default_factory=dict)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    assets: list[dict[str, Any]] = field(default_factory=list)
    design_source: dict[str, Any] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    pages: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def warning(code: str, message: str, hint: str | None = None, severity: str = "warning", **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "message": message, "severity": severity}
    if hint:
        out["hint"] = hint
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def clean_text(text: str | None, *, collapse: bool = True, arabic_normalize: bool = True) -> str:
    if not text:
        return ""
    text = str(text)
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    text = text.replace("\u200e", "").replace("\u200f", "")
    text = text.replace("\x00", "")
    if arabic_normalize and any("\uFB50" <= ch <= "\uFDFF" or "\uFE70" <= ch <= "\uFEFF" for ch in text):
        import unicodedata

        text = unicodedata.normalize("NFKC", text)
    if collapse:
        text = normalize_ws(text)
    return text


def normalize_runs(runs: list[dict[str, Any]] | None, *, collapse: bool = True) -> list[dict[str, Any]]:
    """Clean run text while preserving meaningful whitespace at run boundaries.

    Formatting runs are split by markup (e.g. ``this <b>bold</b> text``); collapsing
    whitespace per run with ``strip()`` would glue words together, so internal
    runs keep their boundary spaces and doubles are removed across boundaries.
    """
    out: list[dict[str, Any]] = []
    for run in runs or []:
        raw = str(run.get("text") or "")
        if not raw:
            continue
        text = clean_text(raw, collapse=False)
        if not text:
            continue
        if collapse:
            text = normalize_ws_preserve(text)
        else:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        clean = {k: v for k, v in run.items() if k != "text" and v not in (None, False, "", 0)}
        clean["text"] = text
        out.append(clean)
    if not out:
        return []
    if collapse:
        out[0]["text"] = out[0]["text"].lstrip()
        out[-1]["text"] = out[-1]["text"].rstrip()
        merged: list[dict[str, Any]] = []
        for run in out:
            if not run["text"]:
                continue
            if not merged:
                merged.append(run)
                continue
            prev = merged[-1]
            if prev["text"].endswith(" ") and run["text"].startswith(" "):
                run["text"] = run["text"].lstrip(" ")
                if not run["text"]:
                    continue
            if {k: v for k, v in prev.items() if k != "text"} == {
                k: v for k, v in run.items() if k != "text"
            }:
                prev["text"] += run["text"]
            else:
                merged.append(run)
        out = merged
    return merge_adjacent_runs(out)


def normalize_ws_preserve(text: str) -> str:
    """Collapse internal whitespace runs to one space but keep outer spaces."""
    import re

    return re.sub(r"\s+", " ", text)


def make_text_block(
    block_type: str,
    text: str | None = None,
    *,
    runs: list[dict[str, Any]] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    collapse = block_type != "code"
    if runs is not None:
        norm_runs = normalize_runs(runs, collapse=collapse)
        joined = runs_to_text(norm_runs)
    else:
        joined = clean_text(text or "", collapse=collapse)
        norm_runs = [make_run(joined)] if joined else []
    block = make_block(block_type, joined, runs=norm_runs if norm_runs else None, **kwargs)
    return block


def finalize_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize text, drop empty text blocks, and assign stable sequential ids."""
    out: list[dict[str, Any]] = []
    for block in blocks:
        btype = block.get("type", "paragraph")
        if btype in ("image", "divider"):
            out.append(block)
            continue
        if btype == "table":
            rows = (block.get("meta") or {}).get("rows") or []
            if not rows or not any(any(str(c or "").strip() for c in row) for row in rows):
                continue
            out.append(block)
            continue
        runs = block.get("runs")
        collapse = btype != "code"
        if runs:
            norm = normalize_runs(runs, collapse=collapse)
            if not norm:
                continue
            block["runs"] = norm
            block["text"] = runs_to_text(norm)
        else:
            text = clean_text(block.get("text", ""), collapse=collapse)
            if not text:
                continue
            block["text"] = text
            block["runs"] = [{"text": text}]
        out.append(block)
    for i, block in enumerate(out, start=1):
        block["id"] = f"b{i:04d}"
    return out


def resolve_language_direction(
    metadata_language: str | None,
    text_sample: str,
    hint: str | None = None,
) -> tuple[str, str, str]:
    """Return (language, direction, source) where source is metadata|detected|hint."""
    hint_lang = normalize_language(hint)
    meta_lang = normalize_language(metadata_language)
    if hint_lang:
        direction = "rtl" if is_rtl_language(hint_lang) else "ltr"
        return hint_lang, direction, "hint"
    probed = guess_language_from_text(text_sample)
    if meta_lang and meta_lang not in ("und", "unknown", "zxx"):
        # Trust metadata, unless it says LTR while the text is convincingly RTL (bad metadata is common).
        if not is_rtl_language(meta_lang) and probed in ("ar", "he", "fa", "ur"):
            from ..utils import script_profile

            prof = script_profile(text_sample[:20000])
            if prof["ratio"] > 0.45 and prof["rtl"] > 80:
                return probed, "rtl", "detected"
        return meta_lang, "rtl" if is_rtl_language(meta_lang) else "ltr", "metadata"
    if probed:
        return probed, "rtl" if is_rtl_language(probed) else "ltr", "detected"
    return "und", "ltr", "default"


def metadata_text(metadata: dict[str, Any], key: str, default: str = "") -> str:
    val = metadata.get(key)
    if val is None:
        return default
    return normalize_ws(str(val))


def build_metadata(
    *,
    title: str | None = None,
    author: str | None = None,
    subtitle: str | None = None,
    language: str | None = None,
    publisher: str | None = None,
    year: str | None = None,
    isbn: str | None = None,
    edition: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "title": normalize_ws(title or ""),
        "subtitle": normalize_ws(subtitle or ""),
        "author": normalize_ws(author or ""),
        "language": normalize_language(language) or "und",
        "publisher": normalize_ws(publisher or ""),
        "year": normalize_ws(year or ""),
        "isbn": normalize_ws(isbn or ""),
        "edition": normalize_ws(edition or ""),
    }
    for key, value in extra.items():
        if value not in (None, ""):
            meta[key] = value
    return meta


MEDIA_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "svg": "image/svg+xml",
    "avif": "image/avif",
}


class AssetCollector:
    """Deduplicating asset sink. Writes files only when collect_assets is true."""

    def __init__(self, ctx: ExtractContext):
        self.ctx = ctx
        self.assets: list[dict[str, Any]] = []
        self._by_sha1: dict[str, dict[str, Any]] = {}
        if ctx.collect_assets:
            ctx.assets_dir.mkdir(parents=True, exist_ok=True)

    def add_bytes(
        self,
        data: bytes,
        ext: str,
        *,
        kind: str = "illustration",
        width: int | None = None,
        height: int | None = None,
        page: int | None = None,
        alt: str = "",
        caption: str = "",
        confidence: float = 0.75,
        source_ref: str | None = None,
        min_bytes: int = 256,
        min_dim: int = 24,
    ) -> dict[str, Any] | None:
        if not self.ctx.collect_assets:
            return None
        if not data or len(data) < min_bytes:
            return None
        if width is not None and height is not None and (width < min_dim or height < min_dim):
            return None
        sha = sha1_bytes(data)
        existing = self._by_sha1.get(sha)
        if existing:
            return existing
        ext = (ext or "bin").lower().lstrip(".")
        if ext == "jpeg":
            ext = "jpg"
        media_type = MEDIA_TYPES.get(ext, "application/octet-stream")
        asset_id = f"a{len(self.assets) + 1:04d}"
        path = None
        if self.ctx.collect_assets:
            filename = f"{asset_id}.{ext}"
            rel = f"assets/{filename}"
            (self.ctx.assets_dir / filename).write_bytes(data)
            path = rel
        asset: dict[str, Any] = {
            "id": asset_id,
            "path": path,
            "kind": kind,
            "media_type": media_type,
            "width": width,
            "height": height,
            "page": page,
            "sha1": sha,
            "bytes": len(data),
            "alt": normalize_ws(alt),
            "caption": normalize_ws(caption),
            "confidence": round(float(confidence), 3),
        }
        if source_ref:
            asset["source_ref"] = source_ref
        self.assets.append(asset)
        self._by_sha1[sha] = asset
        return asset


def infer_title_from_filename(path: Path) -> str:
    stem = path.stem
    stem = stem.replace("_", " ").replace("-", " ").strip()
    return normalize_ws(stem) or slugify(stem)


def language_name(code: str | None) -> str:
    return LANGUAGE_NAMES.get(normalize_language(code or "") or "", code or "")


def suspicious_reversal(text: str, direction: str) -> bool:
    """Heuristic for visually-ordered (reversed) RTL text from a bad PDF extractor."""
    if direction != "rtl" or len(text) < 20:
        return False
    words = text.split()
    if len(words) < 3:
        return False
    # In logical Arabic text, definite article "ال" starts words very often.
    starts_al = sum(1 for w in words if w.startswith("ال"))
    ends_al = sum(1 for w in words if w.endswith("ال"))
    return ends_al >= 4 and ends_al > starts_al * 3

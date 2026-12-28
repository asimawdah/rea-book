"""Source-design analysis, preset selection and workspace theme resolution."""

from __future__ import annotations

from typing import Any

from .i18n import labels_for
from .presets import (
    get_preset,
    load_preset_file,
    recommend_presets,
    resolve_theme,
    theme_warnings,
)
from .utils import ReaBookError, is_rtl_language, normalize_language, normalize_ws

DEFAULT_OPTIONS: dict[str, Any] = {
    "cover": True,
    "toc": True,
    "page_numbers": True,
    "chapter_breaks": True,
    "justify_body": True,
}


def document_language(doc: dict[str, Any]) -> str | None:
    meta = doc.get("metadata") or {}
    source = doc.get("source") or {}
    lang = normalize_language(meta.get("language"))
    if lang:
        return lang
    lang = normalize_language((source.get("design") or {}).get("language"))
    return lang or None


def document_direction(doc: dict[str, Any]) -> str:
    meta = doc.get("metadata") or {}
    source = doc.get("source") or {}
    design_src = source.get("design") or {}
    direction = design_src.get("direction")
    if direction in ("ltr", "rtl"):
        return str(direction)
    lang = document_language(doc)
    if lang and is_rtl_language(lang):
        return "rtl"
    if (doc.get("design") or {}).get("overrides", {}).get("typography", {}).get("direction") in ("ltr", "rtl"):
        return str(doc["design"]["overrides"]["typography"]["direction"])
    return "ltr"


def custom_preset_paths(doc: dict[str, Any]) -> list[str] | None:
    """Workspaces remember their source preset file so fetches stay reproducible."""
    design = doc.get("design") or {}
    path = design.get("preset_file")
    if path and not design.get("custom_preset"):
        return [str(path)]
    return None


def recommend_for_doc(
    doc: dict[str, Any],
    *,
    limit: int = 3,
    query: str | None = None,
) -> list[dict[str, Any]]:
    lang = document_language(doc)
    direction = document_direction(doc)
    return recommend_presets(
        lang,
        direction,
        query,
        custom_paths=custom_preset_paths(doc),
        limit=limit,
    )


def load_preset_for_design(doc: dict[str, Any], preset_id: str | None = None) -> dict[str, Any]:
    design = doc.get("design") or {}
    custom = design.get("custom_preset")
    if isinstance(custom, dict) and (not preset_id or preset_id == design.get("preset")):
        preset = dict(custom)
        preset.setdefault("id", design.get("preset") or "custom")
        return preset
    chosen = preset_id or design.get("preset")
    if not chosen:
        recs = recommend_for_doc(doc, limit=1)
        if not recs:
            raise ReaBookError("no_preset", "No design preset could be selected for this book.")
        chosen = recs[0]["id"]
    return get_preset(str(chosen), custom_path=design.get("preset_file") if design.get("preset_file") else None)


def resolve_workspace_theme(doc: dict[str, Any], *, preset_id: str | None = None) -> dict[str, Any]:
    """Resolve the active preset + overrides into a complete theme."""
    design = doc.get("design") or {}
    preset = load_preset_for_design(doc, preset_id)
    lang = document_language(doc)
    direction = document_direction(doc)
    overrides = design.get("overrides") or {}
    theme = resolve_theme(
        preset,
        overrides,
        language=lang,
        direction=direction,
    )
    options = {**DEFAULT_OPTIONS, **(design.get("options") or {})}
    theme["options"] = options
    # Guarantee label defaults reflect the final document language/direction.
    labels = labels_for(lang or theme.get("language"), direction, theme.get("components"))
    components = theme.setdefault("components", {})
    components.setdefault("toc_title", labels["contents"])
    components.setdefault("notes_title", labels["notes"])
    components.setdefault("chapter_kicker_label", labels["chapter"])
    # For RTL documents the default kicker/toc labels already come from the
    # preset (Arabic) or the Arabic defaults above; for LTR presets applied to a
    # non-English language keep English defaults unless overridden by the user.
    theme["struct_warnings"] = theme_warnings(theme)
    return theme


def default_design(
    doc: dict[str, Any],
    *,
    preset: str | None = None,
    preset_file: str | None = None,
    overrides: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged_options = {**DEFAULT_OPTIONS, **(options or {})}
    design: dict[str, Any] = {
        "preset": "",
        "preset_label": "",
        "overrides": overrides or {},
        "options": merged_options,
    }
    if preset_file:
        preset_data = load_preset_file(preset_file)
        design["preset"] = str(preset_data["id"])
        design["preset_label"] = str(preset_data.get("label") or preset_data["id"])
        design["preset_file"] = str(preset_file)
        design["custom_preset"] = preset_data
    else:
        if preset:
            preset_data = get_preset(preset)
        else:
            recs = recommend_for_doc(doc, limit=1)
            if not recs:
                raise ReaBookError("no_preset", "No design preset could be selected for this book.")
            preset_data = get_preset(recs[0]["id"])
        design["preset"] = str(preset_data["id"])
        design["preset_label"] = str(preset_data.get("label") or preset_data["id"])
    return design


def _source_notes(src: dict[str, Any], direction: str, language: str) -> list[str]:
    notes: list[str] = []
    dir_label = direction.upper()
    lang_label = language or "unknown"
    source_key = src.get("direction_source") or ""
    origin = f" ({source_key.replace('_', ' ')})" if source_key else ""
    notes.append(f"Reading direction: {dir_label}; language: {lang_label}{origin}.")

    width, height = src.get("width_mm"), src.get("height_mm")
    if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 and height > 0:
        notes.append(
            f"Source page size: {width:g} × {height:g} mm "
            f"({width / 25.4:.2f} × {height / 25.4:.2f} in)."
        )
    body_font = src.get("body_font")
    body_size = src.get("body_size_pt")
    if body_font or body_size:
        bits = []
        if body_size:
            bits.append(f"{body_size:g} pt")
        if body_font:
            bits.append(str(body_font))
        notes.append("Source body type: " + " ".join(reversed(bits)) + ".")
    heading_font = src.get("heading_font")
    if heading_font and heading_font != body_font:
        notes.append(f"Source heading face: {heading_font}.")
    line_height = src.get("line_height")
    if isinstance(line_height, (int, float)) and line_height > 0:
        notes.append(f"Source line height: {line_height:g}× body size.")
    margin_conf = src.get("margin_confidence")
    mt = src.get("margin_top_mm")
    if isinstance(mt, (int, float)):
        outer = src.get("margin_outer_mm")
        inner = src.get("margin_inner_mm")
        mb = src.get("margin_bottom_mm")
        bits = []
        if mb is not None:
            bits.append(f"top {mt:g} mm / bottom {mb:g} mm")
        if inner is not None and outer is not None:
            bits.append(f"inner {inner:g} mm / outer {outer:g} mm")
        suffix = " — approximate, low confidence" if margin_conf == "low" else ""
        notes.append("Detected margins: " + ", ".join(bits) + suffix + ".")
    if not any(k in src for k in ("width_mm", "body_size_pt", "body_font")):
        notes.append("No page geometry or typography was detected in the source; preset defaults apply.")
    notes.append(
        "The source layout informs the redesign but the exported edition uses the selected preset "
        "and token overrides."
    )
    return notes


def source_design_summary(doc: dict[str, Any]) -> dict[str, Any]:
    source = doc.get("source") or {}
    meta = doc.get("metadata") or {}
    src = dict(source.get("design") or {})
    direction = document_direction(doc)
    language = document_language(doc) or ""
    filtered = {
        k: v
        for k, v in src.items()
        if k
        in {
            "direction",
            "language",
            "confidence",
            "body_font",
            "heading_font",
            "body_size_pt",
            "body_color",
            "line_height",
            "width_mm",
            "height_mm",
            "margin_top_mm",
            "margin_bottom_mm",
            "margin_inner_mm",
            "margin_outer_mm",
            "margin_left_mm",
            "margin_right_mm",
            "margin_confidence",
            "columns",
            "pages",
            "page_background",
            "accent_color",
            "notes",
        }
    }
    return {
        "direction": direction,
        "language": language,
        "direction_source": source.get("direction_source") or "",
        "title": meta.get("title", ""),
        "format": source.get("format", ""),
        "pages": source.get("pages"),
        "measurements": filtered,
        "confidence": src.get("confidence"),
        "notes": _source_notes({**filtered, "direction_source": source.get("direction_source")}, direction, language),
    }


def update_theme_for_doc(doc: dict[str, Any], *, preset_id: str | None = None) -> dict[str, Any]:
    theme = resolve_workspace_theme(doc, preset_id=preset_id)
    design = doc.setdefault("design", {})
    design["preset"] = theme.get("preset", design.get("preset", ""))
    design["preset_label"] = theme.get("label", design.get("preset_label", ""))
    return theme


def describe_theme(theme: dict[str, Any]) -> dict[str, Any]:
    typo = theme.get("typography") or {}
    page = theme.get("page") or {}
    colors = theme.get("color") or {}
    return {
        "id": theme.get("preset"),
        "label": theme.get("label"),
        "direction": theme.get("direction"),
        "language": theme.get("language"),
        "language_name": theme.get("language_name"),
        "preset_description": theme.get("description", ""),
        "page": {
            "width_mm": page.get("width_mm"),
            "height_mm": page.get("height_mm"),
            "margin_top_mm": page.get("margin_top_mm"),
            "margin_bottom_mm": page.get("margin_bottom_mm"),
            "margin_inner_mm": page.get("margin_inner_mm"),
            "margin_outer_mm": page.get("margin_outer_mm"),
        },
        "typography": {
            "body_font": typo.get("body_font"),
            "heading_font": typo.get("heading_font"),
            "body_size_pt": typo.get("body_size_pt"),
            "body_leading": typo.get("body_leading"),
            "body_align": typo.get("body_align"),
            "title_size_pt": typo.get("title_size_pt"),
        },
        "colors": colors,
        "components": theme.get("components") or {},
        "options": theme.get("options") or {},
        "warnings": list(theme.get("warnings") or []) + list(theme.get("struct_warnings") or []),
    }


def font_stack_primary(stack: str | None) -> str:
    """First family in a CSS font stack, unquoted."""
    if not stack:
        return ""
    first = str(stack).split(",")[0].strip().strip("\"'")
    return first


def pt_to_pt(theme: dict[str, Any]) -> float:
    try:
        return float((theme.get("typography") or {}).get("body_size_pt") or 11)
    except (TypeError, ValueError):
        return 11.0


def css_color_map(theme: dict[str, Any]) -> dict[str, str]:
    raw = theme.get("color") or {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        out[key] = normalize_ws(str(value))
    return out

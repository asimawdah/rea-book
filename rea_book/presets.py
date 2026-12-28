"""Design presets, token resolution and recommendations."""

from __future__ import annotations

import copy
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .utils import (
    LANGUAGE_NAMES,
    ReaBookError,
    is_rtl_language,
    is_valid_hex_color,
    normalize_language,
)

PRESET_DIR = Path(__file__).resolve().with_name("presets")

REQUIRED_SECTIONS = ("page", "typography", "color", "components")

KNOWN_WEBFONT_FAMILIES = {
    "Inter",
    "Source Serif 4",
    "Source Serif Pro",
    "EB Garamond",
    "IBM Plex Sans",
    "IBM Plex Mono",
    "JetBrains Mono",
    "Amiri",
    "Noto Naskh Arabic",
    "Noto Kufi Arabic",
    "Cairo",
    "Scheherazade New",
    "Atkinson Hyperlegible",
    "Tajawal",
}

RTL_LABEL_DEFAULTS = {
    "chapter_kicker_label": "الفصل",
    "toc_title": "المحتويات",
    "notes_title": "ملاحظات",
}

ARABIC_FALLBACK = "'Noto Naskh Arabic', 'Amiri'"
ARABIC_HEADING_FALLBACK = "'Noto Kufi Arabic', 'Noto Naskh Arabic'"


@lru_cache(maxsize=1)
def _load_builtin_presets() -> dict[str, dict[str, Any]]:
    presets: dict[str, dict[str, Any]] = {}
    for path in sorted(PRESET_DIR.glob("*.yaml")):
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict) or not data.get("id"):
            continue
        data["_source"] = str(path.name)
        presets[str(data["id"])] = data
    return presets


def load_preset_file(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise ReaBookError("preset_file_missing", f"Preset file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ReaBookError("invalid_preset", f"Could not parse preset {path}: {exc}") from exc
    if not isinstance(data, dict) or not data.get("id"):
        raise ReaBookError("invalid_preset", f"Preset file {path} must be a mapping with an 'id'.")
    data.setdefault("label", str(data["id"]).replace("-", " ").title())
    data.setdefault("description", "")
    data.setdefault("direction", "ltr")
    data.setdefault("languages", [])
    data.setdefault("tags", [])
    data["_source"] = str(path)
    return data


def list_presets(custom_paths: list[str] | None = None) -> list[dict[str, Any]]:
    presets = dict(_load_builtin_presets())
    for p in custom_paths or []:
        data = load_preset_file(p)
        presets[str(data["id"])] = data
    out: list[dict[str, Any]] = []
    for p in presets.values():
        out.append(
            {
                "id": p["id"],
                "label": p.get("label", p["id"]),
                "description": p.get("description", ""),
                "direction": p.get("direction", "ltr"),
                "languages": list(p.get("languages", [])),
                "tags": list(p.get("tags", [])),
                "best_for": p.get("best_for", ""),
                "source": p.get("_source", ""),
            }
        )
    return out


def get_preset(preset_id: str, custom_path: str | None = None) -> dict[str, Any]:
    presets = dict(_load_builtin_presets())
    if custom_path:
        data = load_preset_file(custom_path)
        presets[str(data["id"])] = data
    if preset_id not in presets:
        available = ", ".join(sorted(presets))
        raise ReaBookError(
            "unknown_preset",
            f"Unknown preset: {preset_id!r}",
            hint=f"Available presets: {available}. Use a preset file with --preset-file for custom designs.",
        )
    return copy.deepcopy(presets[preset_id])


def deep_merge(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _parse_scalar(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if not text:
        return ""
    if is_valid_hex_color(text):
        return text
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError:
        return raw
    if value is None and text.lower() not in ("null", "~"):
        return raw
    return value


def parse_token_overrides(tokens: list[str] | dict[str, Any] | None) -> dict[str, Any]:
    """Convert ``key.path=value`` pairs (or a mapping) into a nested override dict."""
    out: dict[str, Any] = {}
    if not tokens:
        return out
    if isinstance(tokens, dict):
        return tokens
    for item in tokens:
        if "=" not in item:
            raise ReaBookError(
                "invalid_token_override",
                f"Token override must look like key=value, got: {item!r}",
                hint="Example: color.accent=#8c6d3f or typography.body_size_pt=11.5",
            )
        key, raw_value = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ReaBookError("invalid_token_override", f"Empty key in token override: {item!r}")
        node = out
        parts = key.split(".")
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = _parse_scalar(raw_value)
    return out


def load_overrides_file(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise ReaBookError("overrides_file_missing", f"Overrides file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ReaBookError("invalid_overrides", f"Overrides file {path} must contain a mapping.")
    return data


def _resolve_color_refs(colors: dict[str, Any]) -> dict[str, Any]:
    resolved = dict(colors)
    for _ in range(20):
        changed = False
        for key, value in list(resolved.items()):
            if isinstance(value, str) and value.startswith("@"):
                target = value[1:]
                if target in resolved and resolved[target] != value:
                    resolved[key] = resolved[target]
                    changed = True
        if not changed:
            break
    return resolved


def _resolve_value(value: Any, colors: dict[str, Any], unresolved: set[str]) -> Any:
    if isinstance(value, str):
        if value.startswith("@") and len(value) > 1 and " " not in value:
            key = value[1:]
            if key in colors:
                return colors[key]
            unresolved.add(key)
        return value
    if isinstance(value, dict):
        return {k: _resolve_value(v, colors, unresolved) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_value(v, colors, unresolved) for v in value]
    return value


def ensure_script_fallbacks(theme: dict[str, Any]) -> None:
    """Append Arabic fallback families when an RTL document uses a preset without them."""
    typography = theme.setdefault("typography", {})
    if typography.get("direction") != "rtl":
        return
    arabic_markers = ("Amiri", "Noto Naskh Arabic", "Noto Kufi Arabic", "Traditional Arabic", "Scheherazade", "Cairo", "Tahoma")
    for key in ("body_font", "ui_font", "title_font", "heading_font"):
        value = str(typography.get(key, ""))
        if not value:
            continue
        if any(marker in value for marker in arabic_markers):
            continue
        fallback = ARABIC_HEADING_FALLBACK if key in ("heading_font", "title_font", "ui_font") else ARABIC_FALLBACK
        typography[key] = f"{value.rstrip()}, {fallback}"
    for key in ("body_font", "heading_font", "ui_font", "title_font"):
        value = typography.get(key)
        if value and not any(f.replace("'", "") in str(value) for f in ("Noto Naskh Arabic", "Amiri")):
            typography[key] = f"{value.rstrip()}, {ARABIC_FALLBACK}"


def resolve_theme(
    preset: dict[str, Any] | str,
    overrides: dict[str, Any] | None = None,
    *,
    language: str | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    """Merge a preset with overrides and resolve ``@color`` references."""
    base = get_preset(preset) if isinstance(preset, str) else copy.deepcopy(preset)
    merged = deep_merge(base, overrides or {})
    colors = merged.get("color")
    if not isinstance(colors, dict):
        raise ReaBookError("invalid_preset", "Preset is missing a 'color' mapping.")
    colors = _resolve_color_refs(colors)
    unresolved: set[str] = set()
    for color_value in colors.values():
        if isinstance(color_value, str) and color_value.startswith("@") and len(color_value) > 1 and " " not in color_value:
            unresolved.add(color_value[1:])
    theme: dict[str, Any] = {}
    for key, value in merged.items():
        if key == "color":
            theme[key] = colors
        elif key == "_source":
            continue
        else:
            theme[key] = _resolve_value(value, colors, unresolved)

    lang = normalize_language(language) or normalize_language((theme.get("typography") or {}).get("language")) or "en"
    doc_direction = direction or ("rtl" if is_rtl_language(lang) else None) or theme.get("direction") or "ltr"
    if doc_direction not in ("ltr", "rtl"):
        doc_direction = "ltr"
    theme["direction"] = doc_direction
    typography = theme.setdefault("typography", {})
    typography["direction"] = doc_direction
    typography["language"] = lang
    theme["language"] = lang
    theme["language_name"] = LANGUAGE_NAMES.get(lang, lang)
    theme["preset"] = base.get("id", "custom")
    theme["label"] = base.get("label", theme["preset"])
    theme["warnings"] = []

    if unresolved:
        theme["warnings"].append(
            "Unresolved color reference(s): " + ", ".join("@" + key for key in sorted(unresolved))
        )
    if base.get("direction") and base["direction"] != doc_direction:
        theme["warnings"].append(
            f"Preset {base.get('id')!r} is designed for {base['direction'].upper()} text but the book is "
            f"{doc_direction.upper()}; the layout direction follows the book."
        )
    ensure_script_fallbacks(theme)

    components = theme.setdefault("components", {})
    if doc_direction == "rtl":
        for key, value in RTL_LABEL_DEFAULTS.items():
            current = components.get(key)
            if current in ("Chapter", "Contents", "Notes", ""):
                components[key] = value
    return theme


def theme_warnings(theme: dict[str, Any]) -> list[str]:
    """Structural validation of a resolved theme."""
    warnings: list[str] = []
    for section in REQUIRED_SECTIONS:
        if not isinstance(theme.get(section), dict):
            warnings.append(f"Theme is missing the '{section}' section.")
    colors = theme.get("color") or {}
    for key, value in colors.items():
        if not isinstance(value, str) or not is_valid_hex_color(value):
            warnings.append(f"color.{key} is not a valid hex color: {value!r}")
    page = theme.get("page") or {}
    for key in ("width_mm", "height_mm"):
        try:
            if float(page.get(key, 0)) <= 0:
                warnings.append(f"page.{key} must be a positive number.")
        except (TypeError, ValueError):
            warnings.append(f"page.{key} must be numeric.")
    try:
        inner = float(page.get("margin_inner_mm", 0))
        outer = float(page.get("margin_outer_mm", 0))
        width = float(page.get("width_mm", 0))
        if inner + outer > width * 0.6:
            warnings.append("Page margins consume more than 60% of the page width.")
    except (TypeError, ValueError):
        warnings.append("Page margins must be numeric.")
    typo = theme.get("typography") or {}
    for key in ("body_size_pt", "body_leading"):
        try:
            if float(typo.get(key, 0)) <= 0:
                warnings.append(f"typography.{key} must be positive.")
        except (TypeError, ValueError):
            warnings.append(f"typography.{key} must be numeric.")
    if not typo.get("body_font"):
        warnings.append("typography.body_font is empty.")
    return warnings


def recommend_presets(
    language: str | None = None,
    direction: str | None = None,
    query: str | None = None,
    *,
    custom_paths: list[str] | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    lang = normalize_language(language)
    doc_dir = direction or ("rtl" if is_rtl_language(lang) else "ltr" if lang else None)
    words = [w for w in re.split(r"[^a-z0-9]+", (query or "").lower()) if len(w) > 2]
    scored: list[tuple[float, dict[str, Any]]] = []
    for idx, preset in enumerate(list_presets(custom_paths)):
        score = 0.0
        reasons: list[str] = []
        pdir = preset.get("direction", "ltr")
        if doc_dir:
            if pdir == doc_dir:
                score += 30
                reasons.append(f"{doc_dir.upper()} layout")
            else:
                score -= 45
        langs = {normalize_language(x) for x in preset.get("languages", [])}
        if lang:
            if lang in langs:
                score += 25
                reasons.append(f"designed for {LANGUAGE_NAMES.get(lang, lang)}")
            elif preset.get("id") == "study-notes" and "study" in words:
                score += 5
            else:
                score -= 8
        haystack = " ".join(
            [preset.get("id", ""), preset.get("label", ""), preset.get("description", ""), preset.get("best_for", "")]
            + list(preset.get("tags", []))
        ).lower()
        matched = [w for w in words if w in haystack]
        if matched:
            score += 10 * len(set(matched))
            reasons.append("matches: " + ", ".join(sorted(set(matched))))
        if not words and idx < 2 and (doc_dir is None or pdir == doc_dir):
            score += 2
        scored.append(
            (
                score,
                {
                    "id": preset["id"],
                    "label": preset["label"],
                    "description": preset["description"],
                    "direction": pdir,
                    "languages": preset["languages"],
                    "tags": preset["tags"],
                    "score": round(score, 1),
                    "reasons": reasons,
                },
            )
        )
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [item for _, item in scored[: max(1, limit)]]

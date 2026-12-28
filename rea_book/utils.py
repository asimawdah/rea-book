"""Small shared utilities: text, hashing, scripts/RTL, JSON I/O."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


class ReaBookError(Exception):
    """User-facing error with a stable code and actionable hint."""

    def __init__(
        self,
        code: str,
        message: str,
        hint: str | None = None,
        details: Any = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.details is not None:
            out["details"] = self.details
        return out


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha1_bytes(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def slugify(text: str, max_len: int = 48, fallback: str = "book") -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", "-", text)
    # Keep unicode letters/digits (Arabic works), digits, dash and underscore.
    text = "".join(ch for ch in text if ch.isalnum() or ch in "-_")
    text = re.sub(r"-{2,}", "-", text).strip("-_")
    return (text[:max_len].strip("-_") or fallback)


def normalize_ws(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.replace("\u00ad", "")).strip()


def word_count(text: str | None) -> int:
    if not text:
        return 0
    # \w is unicode-aware and includes Arabic letters.
    return len(re.findall(r"[\w\u0600-\u06FF]+", text))


_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_HEBREW_RE = re.compile(r"[\u0590-\u05FF]")
_LATIN_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u0400-\u04FF]")


def script_profile(text: str) -> dict[str, float]:
    if not text:
        return {"rtl": 0.0, "latin": 0.0, "ratio": 0.0}
    rtl = len(_ARABIC_RE.findall(text)) + len(_HEBREW_RE.findall(text))
    latin = len(_LATIN_RE.findall(text))
    total = rtl + latin
    return {
        "rtl": float(rtl),
        "latin": float(latin),
        "ratio": (rtl / total) if total else 0.0,
    }


def detect_direction(text: str, metadata_language: str | None = None) -> tuple[str, str | None]:
    """Return (direction, language_guess). Metadata language wins when explicit."""
    lang = normalize_language(metadata_language)
    if lang and is_rtl_language(lang):
        return "rtl", lang
    if lang and lang not in ("und", "unknown") and re.match(r"^[a-z]{2,3}$", lang):
        # Explicit LTR language metadata: still let the text override if it is clearly RTL.
        profile = script_profile(text)
        if profile["ratio"] > 0.3 and profile["rtl"] > 50:
            return "rtl", guess_language_from_text(text)
        return "ltr", lang
    guess = guess_language_from_text(text)
    direction = "rtl" if guess in RTL_LANGUAGES else "ltr"
    return direction, guess


RTL_LANGUAGES = {
    "ar", "he", "fa", "ur", "ps", "sd", "ug", "yi", "dv", "ku", "ckb", "prs", "arc", "syr", "nqo",
}

LANGUAGE_NAMES = {
    "ar": "Arabic",
    "en": "English",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "tr": "Turkish",
    "he": "Hebrew",
    "fa": "Persian",
    "ur": "Urdu",
    "id": "Indonesian",
    "ms": "Malay",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "hi": "Hindi",
    "bn": "Bengali",
}


def normalize_language(lang: str | None) -> str | None:
    if not lang:
        return None
    code = str(lang).strip().lower().replace("_", "-").split("-")[0]
    return code or None


def is_rtl_language(lang: str | None) -> bool:
    return normalize_language(lang) in RTL_LANGUAGES


def guess_language_from_text(text: str) -> str | None:
    profile = script_profile(text[:20000])
    if profile["rtl"] > 20 and profile["ratio"] >= 0.3:
        sample = text[:20000]
        # Persian/Urdu distinguishing characters (rough).
        if re.search(r"[پچژگ]", sample):
            return "fa"
        if re.search(r"[ٹڈڑںھہۃ]", sample):
            return "ur"
        return "ar"
    if profile["latin"] > 20:
        return "en"
    return None


def is_valid_hex_color(value: str) -> bool:
    return bool(re.match(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$", str(value).strip()))


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02x}{max(0, min(255, int(g))):02x}{max(0, min(255, int(b))):02x}"


def color_distance(a: str, b: str) -> float:
    try:
        ar, ag, ab = hex_to_rgb(a)
        br, bg, bb = hex_to_rgb(b)
    except Exception:
        return 999.0
    return ((ar - br) ** 2 + (ag - bg) ** 2 + (ab - bb) ** 2) ** 0.5


def contrast_ratio(fg: str, bg: str) -> float:
    def lum(hexv: str) -> float:
        vals = []
        for c in hex_to_rgb(hexv):
            c = c / 255.0
            vals.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

    l1, l2 = lum(fg), lum(bg)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def normalize_match_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold()
    # Remove Arabic diacritics/tatweel for TOC matching.
    text = re.sub(r"[\u064B-\u0652\u0670\u0640]", "", text)
    # Keep letters and numbers only (Arabic comma U+060C is punctuation, not a word char).
    parts: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N"):
            parts.append(ch)
        else:
            parts.append(" ")
    text = "".join(parts)
    return re.sub(r"\s+", " ", text).strip()


def text_similarity(a: str, b: str) -> float:
    na, nb = normalize_match_text(a), normalize_match_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        ratio = min(len(na), len(nb)) / max(len(na), len(nb))
        if ratio >= 0.5:
            return max(0.82, ratio)
    return SequenceMatcher(None, na, nb).ratio()


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: str | Path, data: Any) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def write_text(path: str | Path, text: str) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read_text(path: str | Path) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def truncate(text: str, limit: int = 120) -> str:
    text = normalize_ws(text)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def relative_posix(path: str | Path, root: str | Path) -> str:
    return os.path.relpath(str(path), str(root)).replace(os.sep, "/")


def friendly_font_name(raw: str) -> str:
    """Turn a PDF/PostScript font name into a human family name."""
    if not raw:
        return ""
    name = raw.split("+", 1)[-1]
    name = re.sub(r"^[A-Z]{6}\+", "", name)
    name = name.replace("_", " ")
    # Strip trailing style suffixes (longest first; only at end so "Times New Roman" stays intact).
    suffixes = (
        " Bold Italic", " Bold Oblique", " Bold", " Italic", " Oblique", " Regular",
        "-BoldItalic", "-BoldOblique", "-Bold", "-Italic", "-Oblique", "-Regular", "-Roman",
        ",BoldItalic", ",Bold", ",Italic", ",Regular", "-Medium", " Medium", " Light", " SemiBold",
        " Semi Bold", " Black", " Condensed", "-Condensed",
    )
    changed = True
    while changed:
        changed = False
        for suffix in sorted(suffixes, key=len, reverse=True):
            if name.endswith(suffix):
                name = name[: -len(suffix)]
                changed = True
                break
    name = re.sub(r"\s+", " ", name).strip(" -,")
    return name or raw


def fix_arabic_presentation(text: str) -> str:
    """Normalize Arabic presentation forms back to base letters (PDF extractors often emit them)."""
    if not text:
        return text
    out = unicodedata.normalize("NFKC", text)
    return out


def safe_filename(name: str, default: str = "file") -> str:
    name = Path(name).name
    name = re.sub(r"[^\w.\-]+", "-", name, flags=re.UNICODE).strip("-.")
    return name or default


def env_path(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None

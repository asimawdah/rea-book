"""Post-build audit: rights, fidelity, contrast, accessibility and package checks."""

from __future__ import annotations

import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from . import SCHEMA_AUDIT
from .analysis import AUDIT_FILE, build_structure, load_document
from .design import document_direction, document_language
from .models import block_plain_text
from .rights import rights_summary
from .utils import (
    ReaBookError,
    contrast_ratio,
    normalize_match_text,
    now_iso,
    read_json,
    write_json,
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]+")
_FRONT_MATTER_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

EXPORT_DIRS = {"html": "html", "md": "markdown", "docx": "docx", "epub": "epub"}
EXPRESSIVE_TYPES = {"paragraph", "list_item", "quote", "epigraph", "caption", "footnote", "table", "code", "image"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _tokens(text: str) -> list[str]:
    return [t for t in normalize_match_text(text or "").split() if t]


def _ngrams(tokens: list[str], n: int) -> list[tuple[str, ...]]:
    if len(tokens) < n:
        return []
    return [tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)]


def word_recall(source: str, exported: str) -> float:
    src = Counter(_tokens(source))
    exp = Counter(_tokens(exported))
    total = sum(src.values())
    if total == 0:
        return 1.0
    matched = sum(min(count, exp.get(tok, 0)) for tok, count in src.items())
    return matched / total


def ngram_recall(source: str, exported: str, n: int = 5) -> float:
    src = Counter(_ngrams(_tokens(source), n))
    total = sum(src.values())
    if total == 0:
        return 1.0
    exp = Counter(_ngrams(_tokens(exported), n))
    matched = sum(min(count, exp.get(gram, 0)) for gram, count in src.items())
    return matched / total


def _check(check_id: str, title: str, status: str, message: str = "", *, severity: str | None = None, details: Any = None) -> dict[str, Any]:
    if severity is None:
        severity = {"pass": "info", "warn": "warning", "fail": "error", "skip": "info"}.get(status, "info")
    return {
        "id": check_id,
        "title": title,
        "status": status,
        "severity": severity,
        "message": message,
        "details": details if details is not None else {},
    }


def _strip_markdown(text: str) -> str:
    out = _FRONT_MATTER_RE.sub("", text)
    out = _HTML_COMMENT_RE.sub(" ", out)
    out = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r" \1 ", out)  # images keep alt text
    out = re.sub(r"\[([^\]]+)\]\([^)]*\)", r" \1 ", out)  # links keep label
    out = re.sub(r"^\s{0,3}#{1,6}\s*", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s{0,3}>\s?", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*[-*+]\s+", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", " ", out, flags=re.MULTILINE)
    out = re.sub(r"[|*_`~#>]", " ", out)
    return out


def _html_text(path: Path) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return soup.get_text("\n")


def _docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts: list[str] = []
    for p in doc.paragraphs:
        parts.append(p.text)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    for section in doc.sections:
        for p in section.header.paragraphs:
            parts.append(p.text)
        for p in section.footer.paragraphs:
            parts.append(p.text)
    return "\n".join(parts)


def _epub_text(path: Path) -> str:
    import html as html_mod

    from bs4 import BeautifulSoup

    parts: list[str] = []
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            if name.lower().endswith((".xhtml", ".html", ".htm")):
                data = zf.read(name).decode("utf-8", errors="replace")
                soup = BeautifulSoup(data, "html.parser")
                for tag in soup(["script", "style"]):
                    tag.decompose()
                parts.append(soup.get_text("\n"))
    return html_mod.unescape("\n".join(parts))


def discover_exports(workspace: str | Path) -> dict[str, dict[str, Path | str]]:
    ws = Path(workspace)
    found: dict[str, dict[str, Path | str]] = {}
    html_index = ws / "export" / "html" / "index.html"
    if html_index.exists():
        found["html"] = {"path": html_index, "media": "text"}
    md_dir = ws / "export" / "markdown"
    if md_dir.exists():
        mds = sorted(md_dir.glob("*.md"))
        if mds:
            found["md"] = {"path": mds[0], "media": "text"}
    docx_dir = ws / "export" / "docx"
    if docx_dir.exists():
        files = sorted(docx_dir.glob("*.docx"))
        if files:
            found["docx"] = {"path": files[0], "media": "binary"}
    epub_dir = ws / "export" / "epub"
    if epub_dir.exists():
        files = sorted(epub_dir.glob("*.epub"))
        if files:
            found["epub"] = {"path": files[0], "media": "binary"}
    return found


def export_text(path: str | Path, fmt: str) -> str:
    p = Path(path)
    if fmt == "html":
        return _html_text(p)
    if fmt == "md":
        return _strip_markdown(p.read_text(encoding="utf-8", errors="replace"))
    if fmt == "docx":
        return _docx_text(p)
    if fmt == "epub":
        return _epub_text(p)
    raise ReaBookError("unknown_format", f"Unknown export format for audit: {fmt!r}")


# ---------------------------------------------------------------------------
# individual checks
# ---------------------------------------------------------------------------


def _check_rights(doc: dict[str, Any], artifacts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    summary = rights_summary(doc)
    mode = summary["mode"]
    if mode == "layout_restoration" and not summary["authorized"]:
        checks.append(
            _check(
                "rights.mode",
                "Rights mode and export authorization",
                "fail",
                "Layout restoration reproduces the supplied book's text and requires an explicit authorization attestation before export.",
                details=summary,
            )
        )
    else:
        checks.append(
            _check(
                "rights.mode",
                "Rights mode and export authorization",
                "pass",
                f"Mode: {summary['mode_label']}.",
                details=summary,
            )
        )

    blocks = doc.get("blocks") or []
    if mode == "structure_only":
        offending = [b.get("id") for b in blocks if b.get("type") not in ("title", "heading")]
        assets = doc.get("assets") or []
        if offending or assets:
            checks.append(
                _check(
                    "rights.structure_only",
                    "Structure-only workspace contains no expressive content",
                    "fail",
                    f"Found {len(offending)} expressive block(s) and {len(assets)} asset(s) in a structure-only workspace.",
                    details={"offending_blocks": offending[:20], "assets": len(assets)},
                )
            )
        else:
            checks.append(
                _check(
                    "rights.structure_only",
                    "Structure-only workspace contains no expressive content",
                    "pass",
                    "Only title/heading blocks remain; assets were not extracted.",
                )
            )
        # Exported HTML/Markdown must not ship images or copied assets.
        leaked_assets: list[str] = []
        for fmt in ("html", "md"):
            if fmt in artifacts:
                root = Path(artifacts[fmt]["path"]).parent
                assets_dir = root / "assets"
                if assets_dir.exists() and any(p.is_file() for p in assets_dir.rglob("*")):
                    leaked_assets.append(fmt)
        if leaked_assets:
            checks.append(
                _check(
                    "rights.structure_only_assets",
                    "Structure-only exports contain no copied assets",
                    "fail",
                    "Copied assets found in: " + ", ".join(leaked_assets),
                    details={"formats": leaked_assets},
                )
            )
        else:
            checks.append(
                _check(
                    "rights.structure_only_assets",
                    "Structure-only exports contain no copied assets",
                    "pass",
                    "No image assets were exported.",
                )
            )
        return checks

    if mode == "study_edition":
        # Leakage check: source body n-grams must not appear in exported files.
        source_text = "\n".join(
            block_plain_text(b) for b in blocks if b.get("type") in EXPRESSIVE_TYPES and b.get("type") != "study_note"
        )
        src_tokens = _tokens(source_text)
        grams = _ngrams(src_tokens, 8)
        if len(grams) > 4000:
            step = max(1, len(grams) // 4000)
            grams = grams[::step][:4000]
        gram_set = set(grams)
        leaked_total = 0
        per_format: dict[str, Any] = {}
        for fmt, art in artifacts.items():
            try:
                text = export_text(art["path"], fmt)
            except Exception as exc:  # pragma: no cover - defensive
                per_format[fmt] = {"error": str(exc)}
                continue
            exp_grams = set(_ngrams(_tokens(text), 8))
            overlap = gram_set & exp_grams
            if overlap:
                leaked_total += len(overlap)
            per_format[fmt] = {"overlapping_8grams": len(overlap)}
        ratio = (leaked_total / len(gram_set)) if gram_set and artifacts else 0.0
        if leaked_total > 8 and ratio > 0.015:
            checks.append(
                _check(
                    "rights.body_text_leakage",
                    "Study edition does not reproduce source passages",
                    "fail",
                    f"{leaked_total} source 8-word sequence(s) appear in study-edition exports ({ratio:.1%} of sampled source n-grams).",
                    details={"overlap": leaked_total, "ratio": round(ratio, 4), "formats": per_format},
                )
            )
        elif leaked_total:
            checks.append(
                _check(
                    "rights.body_text_leakage",
                    "Study edition does not reproduce source passages",
                    "warn",
                    f"{leaked_total} short source 8-word sequence(s) also appear in exports; review whether quotations are intentional.",
                    details={"overlap": leaked_total, "ratio": round(ratio, 4), "formats": per_format},
                )
            )
        else:
            checks.append(
                _check(
                    "rights.body_text_leakage",
                    "Study edition does not reproduce source passages",
                    "pass",
                    "No source body 8-word sequences were found in the exports.",
                    details={"sampled_source_ngrams": len(gram_set), "formats": per_format},
                )
            )
        return checks

    checks.append(
        _check(
            "rights.body_text_leakage",
            "Body-text leakage",
            "skip",
            "Layout restoration intentionally reproduces the supplied text.",
        )
    )
    return checks


def _check_fidelity(doc: dict[str, Any], artifacts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    summary = rights_summary(doc)
    if summary["mode"] != "layout_restoration":
        return [
            _check(
                "fidelity.text",
                "Text fidelity against source blocks",
                "skip",
                "Fidelity is only measured for layout restoration; other modes intentionally omit source body text.",
            )
        ]
    if not artifacts:
        return [
            _check(
                "fidelity.text",
                "Text fidelity against source blocks",
                "skip",
                "No export artifacts found yet; run `rea-book export` first.",
            )
        ]
    blocks = doc.get("blocks") or []
    source_text = "\n".join(block_plain_text(b) for b in blocks if b.get("type") != "image")
    if not _tokens(source_text):
        return [
            _check(
                "fidelity.text",
                "Text fidelity against source blocks",
                "skip",
                "Document has no textual blocks to compare.",
            )
        ]
    details: dict[str, Any] = {}
    worst = 1.0
    any_text = False
    for fmt, art in artifacts.items():
        try:
            text = export_text(art["path"], fmt)
        except Exception as exc:
            details[fmt] = {"error": str(exc)}
            worst = 0.0
            continue
        if not _tokens(text):
            details[fmt] = {"word_recall": 0.0, "ngram_recall": 0.0}
            worst = 0.0
            continue
        any_text = True
        wr = word_recall(source_text, text)
        nr = ngram_recall(source_text, text, 5)
        details[fmt] = {
            "file": str(art["path"]),
            "word_recall": round(wr, 4),
            "ngram_recall": round(nr, 4),
        }
        worst = min(worst, wr)
    if not any_text:
        status = "fail"
        message = "No readable text could be extracted from the exported artifacts."
    elif worst >= 0.98:
        status = "pass"
        message = f"Minimum word recall across formats is {worst:.1%}."
    elif worst >= 0.92:
        status = "warn"
        message = f"Minimum word recall is {worst:.1%}; some source text may be missing or altered."
    else:
        status = "fail"
        message = f"Minimum word recall is only {worst:.1%}; exported text does not faithfully cover the source blocks."
    return [_check("fidelity.text", "Text fidelity against source blocks", status, message, details=details)]


def _check_contrast(theme: dict[str, Any]) -> list[dict[str, Any]]:
    typo = theme.get("typography") or {}
    colors = theme.get("color") or {}
    comp = theme.get("components") or {}
    paper = colors.get("paper") or "#ffffff"
    pairs: list[tuple[str, str | None, str | None, float, float]] = [
        ("body_text", typo.get("body_color") or colors.get("ink"), paper, 4.5, 3.0),
        ("muted_text", colors.get("muted"), paper, 4.5, 3.0),
        ("link", colors.get("link") or colors.get("accent"), paper, 4.5, 3.0),
        ("accent", colors.get("accent"), paper, 3.0, 3.0),
        ("table_header", colors.get("table_header_text") or colors.get("ink"), colors.get("table_header_bg"), 4.5, 3.0),
        ("cover_text", comp.get("cover_fg"), comp.get("cover_bg"), 4.5, 3.0),
        ("cover_accent", comp.get("cover_accent"), comp.get("cover_bg"), 3.0, 3.0),
    ]
    results: list[dict[str, Any]] = []
    failures = 0
    warnings = 0
    for name, fg, bg, body_min, large_min in pairs:
        fg_s = str(fg or "")
        bg_s = str(bg or "")
        if not fg_s.startswith("#") or not bg_s.startswith("#"):
            continue
        try:
            ratio = contrast_ratio(fg_s, bg_s)
        except Exception:
            continue
        entry: dict[str, Any] = {"pair": name, "fg": fg_s, "bg": bg_s, "ratio": round(ratio, 2)}
        if ratio >= body_min:
            entry["status"] = "pass"
        elif ratio >= large_min:
            entry["status"] = "warn"
            entry["note"] = f"Below {body_min}:1 for normal text; acceptable for large text or non-text accents only."
        else:
            entry["status"] = "fail"
        if name == "accent" or name == "cover_accent":
            # Decorative/large accent text: warn below 4.5, fail below 3.0.
            if ratio >= body_min:
                entry["status"] = "pass"
            elif ratio >= large_min:
                entry.pop("note", None)
                entry["note"] = "Accent colour is acceptable for large text and graphics; not for small text."
                entry["status"] = "pass"
            else:
                entry["status"] = "fail"
        if name == "muted_text" and entry["status"] == "warn":
            pass
        results.append(entry)
    if not results:
        return [_check("contrast", "Colour contrast of theme palette", "skip", "No resolvable hex colour pairs were found.")]
    failures = sum(1 for r in results if r["status"] == "fail")
    warnings = sum(1 for r in results if r["status"] == "warn")
    if failures:
        status = "fail"
        msg = f"{failures} colour pair(s) fall below the minimum contrast ratio."
    elif warnings:
        status = "warn"
        msg = f"{warnings} colour pair(s) are below 4.5:1 for normal text."
    else:
        status = "pass"
        msg = "All checked text/background pairs meet WCAG AA contrast."
    return [_check("contrast", "Colour contrast of theme palette", status, msg, details={"pairs": results})]


def _check_conflicts(theme: dict[str, Any]) -> list[dict[str, Any]]:
    # Placeholder aggregator for theme/structural warnings produced by resolvers.
    warnings = list(theme.get("warnings") or []) + list(theme.get("struct_warnings") or [])
    if warnings:
        return [_check("theme.warnings", "Theme resolution warnings", "warn", "; ".join(str(w) for w in warnings), details={"warnings": warnings})]
    return [_check("theme.warnings", "Theme resolution warnings", "pass", "No theme warnings.")]


def _check_structure(doc: dict[str, Any], theme: dict[str, Any]) -> list[dict[str, Any]]:
    structure = build_structure(doc)
    warnings: list[dict[str, Any]] = []
    for w in structure.get("warnings") or []:
        warnings.append({"code": "structure", "message": str(w)})
    analysis_warnings: list[dict[str, Any]] = []
    ws = None
    # Imported lazily to avoid a circular import at module load.
    from .analysis import build_analysis

    try:
        analysis = build_analysis(doc)
        analysis_warnings = [
            {"code": w.get("code", "analysis"), "message": w.get("message", ""), "severity": w.get("severity", "warning")}
            for w in (analysis.get("warnings") or [])
        ]
    except Exception:
        analysis = {}
    codes = {w["code"] for w in analysis_warnings}
    if not structure.get("chapters"):
        pass
    # Missing title / queue etc. arrive through analysis warnings.
    hard = [w for w in analysis_warnings if w.get("severity") == "error"]
    if hard:
        status = "fail"
    elif warnings or analysis_warnings:
        status = "warn"
    else:
        status = "pass"
    msg = "Structure is clean." if status == "pass" else f"{len(warnings) + len(analysis_warnings)} structure/analysis warning(s)."
    return [
        _check(
            "structure",
            "Book structure and analysis warnings",
            status,
            msg,
            details={
                "structure_warnings": warnings,
                "analysis_warnings": analysis_warnings,
                "chapters": len(structure.get("chapters") or []),
                "review_queue": len(analysis.get("review_queue") or []),
            },
        )
    ]


def _check_html_a11y(index_path: Path, direction: str, language: str) -> dict[str, Any]:
    from bs4 import BeautifulSoup

    html_text = index_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[dict[str, Any]] = []
    html_tag = soup.find("html")
    lang = (html_tag.get("lang") or "").strip() if html_tag else ""
    if not lang:
        issues.append({"code": "missing_lang", "severity": "error", "message": "<html> is missing a lang attribute."})
    dir_attr = (html_tag.get("dir") or "").strip().lower() if html_tag else ""
    if dir_attr not in ("ltr", "rtl"):
        issues.append({"code": "missing_dir", "severity": "error", "message": "<html> is missing dir=ltr/rtl."})
    elif direction and dir_attr != direction:
        issues.append(
            {"code": "dir_mismatch", "severity": "warning", "message": f"<html dir={dir_attr}> does not match book direction {direction}."}
        )
    imgs = soup.find_all("img")
    missing_alt = [img.get("src") or "?" for img in imgs if not (img.get("alt") or "").strip()]
    if missing_alt:
        issues.append(
            {
                "code": "img_missing_alt",
                "severity": "warning",
                "message": f"{len(missing_alt)} image(s) have empty alt text.",
                "items": missing_alt[:20],
            }
        )
    headings = soup.find_all(re.compile(r"^h[1-6]$"))
    levels = [int(h.name[1]) for h in headings]
    if not levels:
        issues.append({"code": "no_headings", "severity": "error", "message": "Document has no headings."})
    else:
        prev = 0
        skipped: list[str] = []
        for h in headings:
            lvl = int(h.name[1])
            if prev and lvl > prev + 1:
                skipped.append(f"h{prev} -> h{lvl}: {h.get_text(' ', strip=True)[:60]}")
            prev = lvl
        if skipped:
            issues.append(
                {
                    "code": "heading_skip",
                    "severity": "warning",
                    "message": f"{len(skipped)} heading level jump(s) skip a level.",
                    "items": skipped[:10],
                }
            )
    # Landmarks: at least one nav/main, buttons/labels not relevant here.
    if not soup.find("main"):
        issues.append({"code": "no_main", "severity": "warning", "message": "No <main> landmark found."})
    if not soup.find("title") or not soup.find("title").get_text(strip=True):
        issues.append({"code": "missing_title", "severity": "warning", "message": "Document is missing a <title>."})
    errors = [i for i in issues if i["severity"] == "error"]
    warns = [i for i in issues if i["severity"] == "warning"]
    if errors:
        status = "fail"
    elif warns:
        status = "warn"
    else:
        status = "pass"
    return _check(
        "html.accessibility",
        "HTML accessibility basics (lang, dir, alt text, heading order)",
        status,
        "HTML passes the semantic baseline checks." if status == "pass" else f"{len(errors)} error(s), {len(warns)} warning(s) in HTML semantics.",
        details={
            "lang": lang,
            "dir": dir_attr,
            "images": len(imgs),
            "headings": len(headings),
            "issues": issues,
        },
    )


def _check_html_links(index_path: Path) -> dict[str, Any]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(index_path.read_text(encoding="utf-8", errors="replace"), "html.parser")
    ids = {el.get("id") for el in soup.find_all(id=True) if el.get("id")}
    missing_anchors: list[str] = []
    missing_files: list[str] = []
    unsafe: list[str] = []
    root = index_path.parent
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        low = href.lower().replace(" ", "")
        if low.startswith(("javascript:", "vbscript:")) or low.startswith("data:text/html"):
            unsafe.append(href[:120])
        elif href.startswith("#") and len(href) > 1:
            if href[1:] not in ids:
                missing_anchors.append(href)
        elif href and not re.match(r"^(https?:|mailto:|tel:|#|//)", href, re.I):
            target = (root / href.split("#")[0].split("?")[0]).resolve()
            if not target.exists():
                missing_files.append(href)
    missing_images: list[str] = []
    for img in soup.find_all("img", src=True):
        src = str(img["src"]).strip()
        if re.match(r"^(https?:|data:|//)", src, re.I):
            continue
        target = (root / src).resolve()
        if not target.exists():
            missing_images.append(src)
    issues: list[dict[str, Any]] = []
    if unsafe:
        issues.append({"code": "unsafe_link", "severity": "error", "message": f"{len(unsafe)} unsafe href(s).", "items": sorted(set(unsafe))[:20]})
    if missing_anchors:
        issues.append({"code": "missing_anchor", "severity": "warning", "message": f"{len(set(missing_anchors))} internal link(s) point at missing ids.", "items": sorted(set(missing_anchors))[:20]})
    if missing_files or missing_images:
        issues.append(
            {
                "code": "missing_file",
                "severity": "error",
                "message": f"{len(set(missing_files)) + len(set(missing_images))} linked file/image(s) are missing.",
                "links": sorted(set(missing_files))[:20],
                "images": sorted(set(missing_images))[:20],
            }
        )
    errors = [i for i in issues if i["severity"] == "error"]
    if errors:
        status = "fail"
    elif issues:
        status = "warn"
    else:
        status = "pass"
    return _check(
        "links.html",
        "HTML links, anchors and local assets",
        status,
        "All internal links and local assets resolve." if status == "pass" else "Broken or unsafe links were found in the HTML export.",
        details={"internal_anchors": sum(1 for a in soup.find_all("a", href=True) if str(a["href"]).startswith("#")), "issues": issues},
    )


def _check_markdown_assets(md_path: Path) -> dict[str, Any]:
    text = md_path.read_text(encoding="utf-8", errors="replace")
    issues: list[dict[str, Any]] = []
    if not _FRONT_MATTER_RE.match(text):
        issues.append({"code": "missing_front_matter", "severity": "warning", "message": "Markdown does not start with YAML front matter."})
    root = md_path.parent
    missing: list[str] = []
    count = 0
    for m in re.finditer(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", text):
        ref = m.group(2)
        if re.match(r"^(https?:|data:)", ref, re.I):
            continue
        count += 1
        target = (root / ref.split("#")[0]).resolve()
        if not target.exists():
            missing.append(ref)
    if missing:
        issues.append({"code": "missing_image", "severity": "error", "message": f"{len(set(missing))} Markdown image reference(s) are missing.", "items": sorted(set(missing))[:20]})
    # Remaining markdown links to local files (e.g. assets)
    for m in re.finditer(r"(?<!!)\[[^\]]+\]\(([^)\s]+)", text):
        ref = m.group(1)
        if re.match(r"^(https?:|mailto:|#|data:)", ref, re.I):
            continue
        target = (root / ref.split("#")[0]).resolve()
        if not target.exists():
            missing.append(ref)
    errors = [i for i in issues if i["severity"] == "error"]
    if errors:
        status = "fail"
    elif issues:
        status = "warn"
    else:
        status = "pass"
    return _check(
        "links.markdown",
        "Markdown images and local links",
        status,
        "All Markdown image/link references resolve." if status == "pass" else "Markdown references need attention.",
        details={"images": count, "issues": issues},
    )


def _check_epub_package(epub_path: Path, *, direction: str, language: str) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    details: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(epub_path) as zf:
            names = zf.namelist()
            infos = zf.infolist()
            if not infos or infos[0].filename != "mimetype":
                issues.append({"code": "mimetype_not_first", "severity": "error", "message": "mimetype must be the first zip entry."})
            elif infos[0].compress_type != zipfile.ZIP_STORED:
                issues.append({"code": "mimetype_compressed", "severity": "error", "message": "mimetype must be stored uncompressed."})
            elif zf.read("mimetype") != b"application/epub+zip":
                issues.append({"code": "mimetype_wrong", "severity": "error", "message": "mimetype content is not application/epub+zip."})
            if "META-INF/container.xml" not in names:
                issues.append({"code": "missing_container", "severity": "error", "message": "META-INF/container.xml is missing."})
            else:
                import xml.etree.ElementTree as ET

                try:
                    container = ET.fromstring(zf.read("META-INF/container.xml"))
                    rootfile = container.find(".//{*}rootfile")
                    opf_path = rootfile.get("full-path") if rootfile is not None else None
                except ET.ParseError as exc:
                    opf_path = None
                    issues.append({"code": "container_xml", "severity": "error", "message": f"container.xml is malformed: {exc}"})
                if not opf_path or opf_path not in names:
                    issues.append({"code": "missing_opf", "severity": "error", "message": "Package document (OPF) is missing."})
                else:
                    details["opf"] = opf_path
                    opf_dir = str(Path(opf_path).parent).replace("\\", "/")
                    opf_dir = "" if opf_dir == "." else opf_dir + "/"
                    try:
                        opf = ET.fromstring(zf.read(opf_path))
                    except ET.ParseError as exc:
                        opf = None
                        issues.append({"code": "opf_malformed", "severity": "error", "message": f"OPF is malformed: {exc}"})
                    if opf is not None:
                        manifest: dict[str, str] = {}
                        for item in opf.findall(".//{*}manifest/{*}item"):
                            item_id = item.get("id") or ""
                            href = item.get("href") or ""
                            manifest[item_id] = href
                            full = opf_dir + href.split("#")[0]
                            if href and not href.startswith(("http:", "https:")) and full not in names:
                                issues.append({"code": "manifest_missing", "severity": "error", "message": f"Manifest item {href} is missing from the archive."})
                        spine = opf.find(".//{*}spine")
                        spine_refs = [r.get("idref") for r in (spine.findall("{*}itemref") if spine is not None else [])]
                        for idref in spine_refs:
                            if idref not in manifest:
                                issues.append({"code": "spine_missing", "severity": "error", "message": f"Spine idref {idref} is not in the manifest."})
                        details["spine_items"] = len(spine_refs)
                        details["manifest_items"] = len(manifest)
                        if direction == "rtl" and spine is not None:
                            ppd = spine.get("page-progression-direction")
                            if ppd != "rtl":
                                issues.append({"code": "rtl_page_progression", "severity": "warning", "message": "RTL book is missing page-progression-direction=rtl."})
                        nav = next((i for i in opf.findall(".//{*}manifest/{*}item") if "nav" in (i.get("properties") or "").split()), None)
                        if nav is None:
                            issues.append({"code": "missing_nav", "severity": "warning", "message": "EPUB 3 nav document is missing from the manifest."})
                        dc_lang = opf.find(".//{*}metadata/{*}language")
                        if dc_lang is None or not (dc_lang.text or "").strip():
                            issues.append({"code": "missing_language", "severity": "warning", "message": "dc:language is missing."})
            # XML well-formedness for all xml-ish entries
            import xml.etree.ElementTree as ET

            bad: list[str] = []
            for name in names:
                if name.lower().endswith((".xhtml", ".opf", ".ncx", ".xml")):
                    try:
                        ET.fromstring(zf.read(name))
                    except ET.ParseError:
                        bad.append(name)
            if bad:
                issues.append({"code": "malformed_xml", "severity": "error", "message": "Malformed XML/XHTML entries: " + ", ".join(bad[:10]), "items": bad})
    except zipfile.BadZipFile:
        issues.append({"code": "bad_zip", "severity": "error", "message": "EPUB is not a valid zip archive."})
    errors = [i for i in issues if i["severity"] == "error"]
    warns = [i for i in issues if i["severity"] == "warning"]
    if errors:
        status = "fail"
    elif warns:
        status = "warn"
    else:
        status = "pass"
    return _check(
        "epub.package",
        "EPUB package structure (mimetype, OPF, manifest, spine, XML)",
        status,
        "EPUB container, package and XHTML are valid." if status == "pass" else f"{len(errors)} error(s), {len(warns)} warning(s) in the EPUB package.",
        details={"issues": issues, **details},
    )


def _check_docx_package(docx_path: Path, *, direction: str, title: str, has_chapters: bool, options: dict[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    details: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(docx_path) as zf:
            names = set(zf.namelist())
            for required in ("[Content_Types].xml", "word/document.xml", "word/styles.xml"):
                if required not in names:
                    issues.append({"code": "missing_part", "severity": "error", "message": f"DOCX is missing {required}."})
            if "word/document.xml" in names:
                xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
                styles_xml = zf.read("word/styles.xml").decode("utf-8", errors="replace") if "word/styles.xml" in names else ""
                if direction == "rtl":
                    if "w:bidi" not in xml and "w:bidi" not in styles_xml:
                        issues.append({"code": "rtl_missing", "severity": "error", "message": "RTL document has no w:bidi paragraph direction markers."})
                    if 'w:rtl' not in xml and 'w:rtl' not in styles_xml:
                        issues.append({"code": "rtl_run_missing", "severity": "warning", "message": "RTL document has no w:rtl run markers."})
                if has_chapters and options.get("toc", True) and "TOC" not in xml:
                    issues.append({"code": "missing_toc_field", "severity": "warning", "message": "TOC field was not found in the DOCX body."})
                if title and title.split()[0] not in xml:
                    issues.append({"code": "title_missing", "severity": "warning", "message": "Book title text was not found in document.xml."})
                if options.get("page_numbers", True) and "PAGE" not in xml:
                    # PAGE field usually lives in footer parts, check all footers.
                    footers = [n for n in names if n.startswith("word/footer")]
                    if not any("PAGE" in zf.read(n).decode("utf-8", errors="replace") for n in footers):
                        issues.append({"code": "missing_page_field", "severity": "warning", "message": "Footer PAGE field not found."})
                details["paragraphs"] = xml.count("<w:p>") + xml.count("<w:p ")
                details["tables"] = xml.count("<w:tbl>")
                details["drawings"] = xml.count("<w:drawing>")
            if direction == "rtl" and "word/settings.xml" in names:
                settings_xml = zf.read("word/settings.xml").decode("utf-8", errors="replace")
                if "mirrorMargins" not in settings_xml:
                    issues.append({"code": "mirror_margins_missing", "severity": "warning", "message": "RTL DOCX does not mirror inner/outer margins."})
    except zipfile.BadZipFile:
        issues.append({"code": "bad_zip", "severity": "error", "message": "DOCX is not a valid zip archive."})
    # Validate with python-docx
    try:
        from docx import Document

        Document(str(docx_path))
    except Exception as exc:
        issues.append({"code": "unreadable", "severity": "error", "message": f"python-docx could not open the file: {exc}"})
    errors = [i for i in issues if i["severity"] == "error"]
    warns = [i for i in issues if i["severity"] == "warning"]
    if errors:
        status = "fail"
    elif warns:
        status = "warn"
    else:
        status = "pass"
    return _check(
        "docx.package",
        "DOCX package structure and RTL markers",
        status,
        "DOCX package opens cleanly and is RTL-aware." if status == "pass" else f"{len(errors)} error(s), {len(warns)} warning(s) in the DOCX package.",
        details={"issues": issues, **details},
    )


def _check_assets_workspace(workspace: Path, doc: dict[str, Any]) -> dict[str, Any]:
    assets = doc.get("assets") or []
    missing = []
    for a in assets:
        rel = a.get("path")
        if not rel:
            continue
        if not (workspace / rel).exists():
            missing.append(rel)
    issues: list[dict[str, Any]] = []
    if missing:
        issues.append({"code": "missing_asset_file", "severity": "error", "message": f"{len(missing)} asset file(s) referenced by document.json are missing.", "items": missing[:20]})
    used = {
        str((b.get("meta") or {}).get("asset_id"))
        for b in (doc.get("blocks") or [])
        if b.get("type") == "image" and (b.get("meta") or {}).get("asset_id")
    }
    known = {str(a.get("id")) for a in assets}
    dangling = sorted(used - known)
    if dangling:
        issues.append({"code": "dangling_asset_ref", "severity": "warning", "message": f"{len(dangling)} image block(s) reference unknown asset ids.", "items": dangling[:20]})
    errors = [i for i in issues if i["severity"] == "error"]
    if errors:
        status = "fail"
    elif issues:
        status = "warn"
    else:
        status = "pass"
    return _check(
        "assets.workspace",
        "Workspace asset files and references",
        status,
        "All workspace assets exist and image references are valid." if status == "pass" else "Workspace asset problems were found.",
        details={"assets": len(assets), "used": len(used), "issues": issues},
    )


# ---------------------------------------------------------------------------
# main entry points
# ---------------------------------------------------------------------------


def run_audit(
    workspace: str | Path,
    doc: dict[str, Any] | None = None,
    theme: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from .design import resolve_workspace_theme

    ws = Path(workspace)
    if doc is None:
        doc = load_document(ws)
    if theme is None:
        theme = resolve_workspace_theme(doc)
    artifacts = discover_exports(ws)
    language = document_language(doc) or theme.get("language") or "en"
    direction = theme.get("direction") or document_direction(doc)
    options = {**(theme.get("options") or {})}
    title = str((doc.get("metadata") or {}).get("title") or "")
    structure = build_structure(doc)

    checks: list[dict[str, Any]] = []
    checks.extend(_check_rights(doc, artifacts))
    checks.extend(_check_fidelity(doc, artifacts))
    checks.append(_check_assets_workspace(ws, doc))
    checks.extend(_check_contrast(theme))
    checks.extend(_check_conflicts(theme))
    checks.extend(_check_structure(doc, theme))

    if not artifacts:
        checks.append(_check("exports.present", "Exported artifacts", "warn", "No exports exist yet. Run `rea-book export` to build HTML, Markdown, DOCX and EPUB outputs."))
    else:
        checks.append(
            _check(
                "exports.present",
                "Exported artifacts",
                "pass",
                "Found exports: " + ", ".join(sorted(artifacts)),
                details={fmt: str(Path(art["path"]).relative_to(ws)) for fmt, art in artifacts.items()},
            )
        )

    if "html" in artifacts:
        idx = Path(artifacts["html"]["path"])
        checks.append(_check_html_a11y(idx, direction, language))
        checks.append(_check_html_links(idx))
    else:
        checks.append(_check("html.accessibility", "HTML accessibility basics", "skip", "No HTML export found."))

    if "md" in artifacts:
        checks.append(_check_markdown_assets(Path(artifacts["md"]["path"])))
    else:
        checks.append(_check("links.markdown", "Markdown links and assets", "skip", "No Markdown export found."))

    if "epub" in artifacts:
        checks.append(_check_epub_package(Path(artifacts["epub"]["path"]), direction=direction, language=language))
    else:
        checks.append(_check("epub.package", "EPUB package structure", "skip", "No EPUB export found."))

    if "docx" in artifacts:
        checks.append(
            _check_docx_package(
                Path(artifacts["docx"]["path"]),
                direction=direction,
                title=title,
                has_chapters=bool(structure.get("chapters")),
                options=options,
            )
        )
    else:
        checks.append(_check("docx.package", "DOCX package structure", "skip", "No DOCX export found."))

    # Format coverage note (missing formats are not failures—user may export selectively).
    missing_formats = [f for f in ("html", "md", "docx", "epub") if f not in artifacts]
    if artifacts and missing_formats:
        checks.append(
            _check(
                "exports.coverage",
                "Export format coverage",
                "warn",
                "Not exported yet: " + ", ".join(missing_formats),
                details={"missing": missing_formats},
            )
        )

    counts = Counter(c["status"] for c in checks)
    summary = {
        "total": len(checks),
        "passed": counts.get("pass", 0),
        "warnings": counts.get("warn", 0),
        "errors": counts.get("fail", 0),
        "skipped": counts.get("skip", 0),
        "ok": counts.get("fail", 0) == 0,
    }
    return {
        "schema": SCHEMA_AUDIT,
        "generated_at": now_iso(),
        "workspace": str(ws),
        "book": {
            "title": title,
            "mode": rights_summary(doc)["mode"],
            "mode_label": rights_summary(doc)["mode_label"],
            "preset": theme.get("preset", ""),
            "language": language,
            "direction": direction,
        },
        "exports": {fmt: str(Path(art["path"]).relative_to(ws)) for fmt, art in sorted(artifacts.items())},
        "summary": summary,
        "checks": checks,
    }


def write_audit(workspace: str | Path, audit: dict[str, Any]) -> Path:
    path = Path(workspace) / AUDIT_FILE
    write_json(path, audit)
    return path


def audit_failures(audit: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in audit.get("checks") or [] if c.get("status") == "fail"]

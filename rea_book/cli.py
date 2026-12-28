"""Command-line interface for rea-book."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from . import pipeline
from .models import BLOCK_TYPES, MODE_LABELS
from .utils import ReaBookError, read_text, truncate


# ---------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------


def _emit_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _print_warnings(warnings: list[Any], limit: int = 20) -> None:
    if not warnings:
        return
    print("Warnings:")
    for w in warnings[:limit]:
        if isinstance(w, dict):
            print(f"  - {w.get('message', w)}")
        else:
            print(f"  - {w}")
    if len(warnings) > limit:
        print(f"  ... and {len(warnings) - limit} more")


def _print_state(state: dict[str, Any]) -> None:
    rights = state.get("rights") or {}
    mode = rights.get("mode", "layout_restoration")
    if rights.get("authorized"):
        auth = "authorized"
    elif mode == "layout_restoration":
        auth = "authorization needed before export"
    else:
        auth = "no authorization needed"
    print(f"Workspace : {state.get('workspace', '')}")
    print(f"Book      : {state.get('title') or '(untitled)'}")
    print(f"Mode      : {mode} ({auth})")
    stats = state.get("stats") or {}
    chapters = state.get("chapters") or []
    print(
        f"Content   : {stats.get('blocks', 0)} blocks · {stats.get('words', 0)} words · "
        f"{len(chapters)} chapters · {stats.get('assets', 0)} assets"
    )
    design = state.get("design") or {}
    direction = design.get("direction") or ""
    lang = design.get("language") or ""
    print(
        f"Design    : {design.get('preset', '')} ({design.get('label', '')}) "
        f"[{direction}{'/' + lang if lang else ''}]"
    )
    queue_count = state.get("review_queue", 0)
    if queue_count:
        print(f"Review    : {queue_count} block(s) waiting for review")
    files = state.get("files") or {}
    if files:
        print("Files     : " + ", ".join(str(v) for v in files.values()))


def _print_block(block: dict[str, Any]) -> None:
    btype = block.get("type", "")
    level = block.get("level")
    type_part = f"{btype} h{level}" if btype == "heading" and level else btype
    preview = truncate(str(block.get("text") or ""), 100)
    meta = block.get("meta") or {}
    extra = ""
    if meta.get("kind"):
        extra = f" · kind={meta['kind']}"
    print(f"Block     : {block.get('id')} · {type_part}{extra} · {preview}")


# ---------------------------------------------------------------------------
# argument helpers
# ---------------------------------------------------------------------------


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")


def _add_design_args(parser: argparse.ArgumentParser, *, allow_reset: bool = False) -> None:
    parser.add_argument("--preset", metavar="ID", help="Design preset ID (see `rea-book presets`).")
    parser.add_argument("--preset-file", metavar="PATH", help="Load a custom preset YAML file.")
    parser.add_argument(
        "--override",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="Override one design token, e.g. color.accent=#8c6d3f (repeatable).",
    )
    parser.add_argument("--overrides-file", metavar="PATH", help="YAML/JSON file with nested token overrides.")
    if allow_reset:
        parser.add_argument("--reset", action="store_true", help="Reset to the recommended preset, default options and no overrides.")
        parser.add_argument("--reset-overrides", action="store_true", help="Remove all token overrides.")


def _add_option_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--option",
        action="append",
        default=None,
        metavar="KEY=BOOL",
        help="Design option toggle, e.g. toc=false or cover=true (repeatable).",
    )


def _parse_option_pairs(pairs: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in pairs or []:
        if "=" not in item:
            raise ReaBookError(
                "invalid_option",
                f"Design option must look like key=value, got: {item!r}",
                hint="Example: --option toc=false",
            )
        key, value = item.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def _parse_meta_json(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReaBookError("invalid_meta", f"--meta is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ReaBookError("invalid_meta", "--meta must be a JSON object, e.g. '{\"rows\": [[\"a\", \"b\"]]}'.")
    return data


def _resolve_text(args: argparse.Namespace) -> str | None:
    text = getattr(args, "text", None)
    text_file = getattr(args, "text_file", None)
    if text is not None and text_file:
        raise ReaBookError("invalid_arguments", "Use either --text or --text-file, not both.")
    if text_file:
        path = Path(text_file).expanduser()
        if not path.exists():
            raise ReaBookError("file_not_found", f"Text file not found: {text_file}")
        return read_text(path)
    return text


# ---------------------------------------------------------------------------
# handlers: info & inspect
# ---------------------------------------------------------------------------


def cmd_info(args: argparse.Namespace) -> int:
    info = pipeline.product_info()
    if args.json:
        _emit_json(info)
        return 0
    print(f"rea-book {info['version']} — {info['description']}")
    print(f"Input formats  : {', '.join(info['input_formats'])}")
    print(f"Export formats : {', '.join(info['export_formats'])}")
    print(f"Presets        : {', '.join(info['presets'])}")
    print(f"Rights modes   : {', '.join(info['rights_modes'])}")
    print(f"Study kinds    : {', '.join(info['study_kinds'])}")
    print(f"AI providers   : {', '.join(info['ai_providers'])}")
    print(f"Env vars       : {', '.join(info['env_vars'])}")
    print(f"Workspace files: {', '.join(info['workspace_files'])}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    report = pipeline.run_doctor(check_ollama=not args.no_network)
    if args.json:
        _emit_json(report)
        return 0 if report["ok"] else 1
    for check in report["checks"]:
        if check["ok"]:
            mark = "ok"
        elif check.get("severity") == "error":
            mark = "FAIL"
        else:
            mark = "warn"
        print(f"[{mark}] {check['name']}: {check['detail']}")
        if check.get("hint") and not check["ok"]:
            print(f"       hint: {check['hint']}")
    print("Doctor   : " + ("all required checks passed" if report["ok"] else "required checks failed"))
    return 0 if report["ok"] else 1


def cmd_presets(args: argparse.Namespace) -> int:
    data = pipeline.list_design_presets(
        language=args.language,
        direction=args.direction,
        query=args.query,
        limit=args.limit,
    )
    if args.json:
        _emit_json(data)
        return 0
    recs = {r["id"]: r for r in data["recommended"]}
    for p in data["presets"]:
        mark = "*" if p["id"] in recs else " "
        print(f"{mark} {p['id']:<18} {p['label']} [{p['direction']}]")
        print(f"    {p.get('description', '')}")
        if p.get("best_for"):
            print(f"    Best for: {p['best_for']}")
    if data["recommended"]:
        print("\nRecommended:")
        for r in data["recommended"]:
            reasons = "; ".join(r.get("reasons") or []) or "closest match"
            print(f"  {r['id']} — {reasons}")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    result = pipeline.analyze_book(
        args.source,
        args.workspace,
        mode=args.mode,
        preset=args.preset,
        preset_file=args.preset_file,
        overrides=args.override,
        overrides_file=args.overrides_file,
        options=_parse_option_pairs(args.option),
        format_hint=args.format,
        language=args.language,
        force=args.force,
        collect_assets=False if args.no_assets else None,
    )
    if args.json:
        _emit_json(result)
        return 0
    source = result.get("source") or {}
    pages = f"{source['pages']} pages" if source.get("pages") else "page count unknown"
    kept = source.get("workspace_file")
    print(f"Analyzed  : {source.get('filename')} ({str(source.get('format', '')).upper()}, {pages})")
    _print_state(result)
    if source.get("workspace_file"):
        print(f"Source    : copied to {source['workspace_file']}")
    else:
        print("Source    : not copied into the workspace (structure-only mode)")

    by_type = result.get("by_type") or {}
    if by_type:
        print("Block types: " + ", ".join(f"{k}={v}" for k, v in by_type.items()))
    _print_warnings(result.get("warnings") or [])
    ws = result["workspace"]
    mode = (result.get("rights") or {}).get("mode")
    print("\nNext steps:")
    if mode == "layout_restoration" and not (result.get("rights") or {}).get("authorized"):
        print(f"  1. Review structure and queue: rea-book outline {ws}")
        print(f"  2. If you own this book or have permission, authorize export: rea-book rights {ws} --authorized --note \"...\"")
        print(f"  3. Fine-tune design: rea-book redesign {ws} --preset <id>")
        print(f"  4. Export: rea-book export {ws} --format all")
    elif mode == "study_edition":
        print(f"  1. Review structure: rea-book outline {ws}")
        print(f"  2. Generate original study notes: rea-book study {ws}")
        print(f"  3. Export and audit: rea-book export {ws} && rea-book audit {ws}")
    else:
        print(f"  1. Inspect the outline: rea-book outline {ws}")
        print(f"  2. Export the heading scaffold: rea-book export {ws}")
    print(f"  Read BOOK.md: rea-book show {ws} --json (or open {ws}/BOOK.md)")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    data = pipeline.inspect_workspace(args.workspace)
    if args.json:
        _emit_json(data)
        return 0
    _print_state(data)
    meta = data.get("metadata") or {}
    if meta:
        print("\nMetadata:")
        for key in ("title", "subtitle", "author", "publisher", "year", "isbn", "edition", "language"):
            if meta.get(key):
                print(f"  {key:<10}: {meta[key]}")
    src = data.get("source") or {}
    if src:
        print("\nSource:")
        print(
            f"  {str(src.get('format', '')).upper()} · {src.get('pages') or '?'} pages · "
            f"{src.get('filename')} · sha256 {str(src.get('sha256') or '')[:12]}"
        )
        if src.get("workspace_file"):
            print(f"  Workspace copy: {src['workspace_file']}")
        elif src.get("source_removed_for_structure_only"):
            print("  Workspace copy: removed (structure-only mode)")
    src_analysis = data.get("source_analysis") or {}
    notes = src_analysis.get("notes") or []
    if notes:
        print("\nSource design analysis:")
        for line in notes:
            print(f"  - {line}")
    design_detail = data.get("design_detail") or {}
    theme = design_detail.get("theme") or {}
    if theme:
        page = theme.get("page") or {}
        typo = theme.get("typography") or {}
        print("\nDesign:")
        print(f"  Preset      : {theme.get('id')} — {theme.get('label')} [{theme.get('direction')}]")
        if design_detail.get("custom_preset"):
            print(f"  Custom file : {design_detail.get('preset_file')}")
        if page:
            print(
                f"  Page        : {page.get('width_mm')} × {page.get('height_mm')} mm · margins "
                f"top {page.get('margin_top_mm')} / bottom {page.get('margin_bottom_mm')} / "
                f"inner {page.get('margin_inner_mm')} / outer {page.get('margin_outer_mm')}"
            )
        if typo:
            print(f"  Body font   : {typo.get('body_font')}")
            print(f"  Heading font: {typo.get('heading_font')}")
            print(
                f"  Body size   : {typo.get('body_size_pt')} pt · leading {typo.get('body_leading')} · "
                f"align {typo.get('body_align')}"
            )
        options = theme.get("options") or {}
        if options:
            print("  Options     : " + ", ".join(f"{k}={str(v).lower()}" for k, v in options.items()))
        overrides = design_detail.get("overrides") or {}
        if overrides:
            print("  Overrides   : " + ", ".join(sorted(_flatten_override_keys(overrides))))
    if data.get("recommended_presets"):
        print("\nRecommended presets:")
        for rec in data["recommended_presets"]:
            print(f"  {rec['id']} — {rec.get('label', '')}: {', '.join(rec.get('reasons') or [])}")
    warnings = []
    for w in (data.get("theme_warnings") or []) + (data.get("source_warnings") or []):
        if w not in warnings:
            warnings.append(w)
    if warnings:
        print()
        _print_warnings(warnings)
    return 0


def _flatten_override_keys(data: dict[str, Any], prefix: str = "") -> list[str]:
    out: list[str] = []
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and value:
            out.extend(_flatten_override_keys(value, path))
        else:
            out.append(path)
    return out


def cmd_outline(args: argparse.Namespace) -> int:
    data = pipeline.outline_workspace(args.workspace)
    if args.json:
        _emit_json(data)
        return 0
    print(f"Workspace : {data['workspace']}")
    print(f"Book      : {data.get('title') or '(untitled)'} · mode {data.get('mode')}")
    stats = data.get("stats") or {}
    print(
        f"Structure : {stats.get('blocks', 0)} blocks · {stats.get('words', 0)} words · "
        f"{len(data.get('chapters') or [])} chapters · front matter {data['structure'].get('front_matter_blocks', 0)} block(s)"
    )
    chapters = data.get("chapters") or []
    if chapters:
        print("\nChapters:")
        for ch in chapters:
            print(
                f"  {ch['index']:>2}. [{ch['id']}] {ch['title']}  "
                f"(blocks {ch['start']}–{ch['end']}, {ch['word_count']} words, heading {ch['block_id']})"
            )
            for sec in ch.get("sections") or []:
                indent = "      " + "  " * max(0, int(sec.get("level", 2)) - 2)
                print(f"{indent}- h{sec.get('level')} {sec.get('title')} ({sec.get('block_id')})")
    else:
        print("\nNo chapters detected. Review heading blocks or insert chapter headings.")
    queue = data.get("review_queue") or []
    if queue:
        print(f"\nReview queue ({len(queue)}):")
        for item in queue[:25]:
            print(
                f"  - {item['id']} · {item['type']} · conf {item['confidence']:.2f} · "
                f"{','.join(item['reasons'])} · {item['preview']}"
            )
        if len(queue) > 25:
            print(f"  ... and {len(queue) - 25} more")
        print("  Use: rea-book review <workspace> set <block-id> --type heading --level 1")
        print("       rea-book review <workspace> approve <block-id>   # accept as-is")
    structure_warnings = data["structure"].get("warnings") or []
    if structure_warnings:
        print("\nStructure warnings:")
        for w in structure_warnings:
            print(f"  - {w}")
    toc = data["structure"].get("toc_alignment")
    if toc:
        print(
            f"\nSource TOC alignment: {toc.get('matched')}/{toc.get('toc_entries')} entries matched "
            f"({toc.get('coverage', 0):.0%})"
        )
    return 0


def cmd_read_bookmd(args: argparse.Namespace) -> int:
    data = pipeline.read_bookmd(
        args.workspace,
        start_line=args.start_line,
        end_line=args.end_line,
        max_chars=args.max_chars,
    )
    if args.json:
        _emit_json(data)
    else:
        if args.start_line or args.end_line or args.max_chars:
            print(f"# {data['path']} lines {data['start_line']}-{data['end_line']} of {data['total_lines']}", file=sys.stderr)
        sys.stdout.write(data["text"])
        if not data["text"].endswith("\n"):
            print()
    return 0


# ---------------------------------------------------------------------------
# handlers: review
# ---------------------------------------------------------------------------


def cmd_review(args: argparse.Namespace) -> int:
    action = args.action
    ws = args.workspace
    if action == "set":
        result = pipeline.review_set(
            ws,
            args.block_id,
            block_type=args.type,
            level=args.level,
            text=_resolve_text(args),
            meta=_parse_meta_json(args.meta),
            note=args.note or "",
        )
    elif action == "approve":
        result = pipeline.review_approve(ws, args.block_id, note=args.note or "")
    elif action == "move":
        result = pipeline.review_move(
            ws,
            args.block_id,
            before=args.before,
            after=args.after,
            index=args.index,
            note=args.note or "",
        )
    elif action == "merge":
        result = pipeline.review_merge(ws, list(args.block_ids), separator=args.separator, note=args.note or "")
    elif action == "delete":
        result = pipeline.review_delete(ws, args.block_id, note=args.note or "")
    elif action == "insert":
        result = pipeline.review_insert(
            ws,
            block_type=args.type,
            text=_resolve_text(args) or "",
            level=args.level,
            meta=_parse_meta_json(args.meta),
            before=args.before,
            after=args.after,
            note=args.note or "",
        )
    elif action == "log":
        result = pipeline.review_log(ws)
    else:  # pragma: no cover - argparse restricts choices
        raise ReaBookError("unknown_action", f"Unknown review action: {action}")

    if args.json:
        _emit_json(result)
        return 0
    if action == "log":
        print(f"Review log ({result['count']} entries):")
        for entry in result["log"]:
            note = f" — {entry['note']}" if entry.get("note") else ""
            detail = ", ".join(
                f"{k}={v}" for k, v in entry.items() if k not in ("at", "action", "note")
            )
            print(f"  {entry['at']}  {entry['action']:<14} {detail}{note}")
        return 0
    if action == "delete":
        deleted = result.get("deleted") or {}
        print(f"Deleted   : block {deleted.get('id')} ({deleted.get('type')})")
    elif action == "merge":
        print(f"Merged    : {', '.join(result.get('merged') or [])}")
        if result.get("block"):
            _print_block(result["block"])
    else:
        if result.get("block"):
            _print_block(result["block"])
    print(
        f"Updated   : {result.get('stats', {}).get('blocks', 0)} blocks · "
        f"{len(result.get('chapters') or [])} chapters · {result.get('review_queue', 0)} in review queue"
    )
    _print_warnings(result.get("warnings") or [])
    return 0


# ---------------------------------------------------------------------------
# handlers: redesign & rights
# ---------------------------------------------------------------------------


def cmd_redesign(args: argparse.Namespace) -> int:
    result = pipeline.apply_design(
        args.workspace,
        preset=args.preset,
        preset_file=args.preset_file,
        overrides=args.override,
        overrides_file=args.overrides_file,
        options=_parse_option_pairs(args.option) if args.option else None,
        reset=args.reset,
        reset_overrides=args.reset_overrides,
        note=args.note or "",
    )
    if args.json:
        _emit_json(result)
        return 0
    changes = result.get("design_changes") or {}
    print(f"Workspace : {result['workspace']}")
    print(f"Preset    : {changes.get('preset')} — {(result.get('design') or {}).get('label', '')}")
    applied = changes.get("overrides_applied") or []
    if applied:
        print("Overrides : " + ", ".join(applied))
    if changes.get("reset"):
        print("Reset     : preset, overrides and options restored to defaults")
    elif changes.get("reset_overrides"):
        print("Overrides : cleared")
    theme = result.get("theme") or {}
    page = theme.get("page") or {}
    typo = theme.get("typography") or {}
    if page:
        print(f"Page      : {page.get('width_mm')} × {page.get('height_mm')} mm")
    if typo:
        print(f"Body size : {typo.get('body_size_pt')} pt · leading {typo.get('body_leading')} · {typo.get('body_align')} align")
    options = theme.get("options") or {}
    if options:
        print("Options   : " + ", ".join(f"{k}={str(v).lower()}" for k, v in options.items()))
    _print_warnings(theme.get("warnings") or [])
    print(f"Next      : rea-book export {result['workspace']} && rea-book audit {result['workspace']}")
    return 0


def cmd_rights(args: argparse.Namespace) -> int:
    result = pipeline.set_rights(
        args.workspace,
        mode=args.mode,
        authorized=True if args.authorized else None,
        note=args.note or "",
        revoke=args.revoke,
    )
    if args.json:
        _emit_json(result)
        return 0
    rights = result.get("rights_raw") or {}
    allowed = result.get("export_allowed")
    print(f"Workspace : {result['workspace']}")
    print(f"Mode      : {rights.get('mode')} — {MODE_LABELS.get(str(rights.get('mode')), '')}")
    if rights.get("authorized"):
        print(f"Authorized: yes ({rights.get('authorized_at') or 'timestamp unavailable'})")
        if rights.get("authorization_note"):
            print(f"Note      : {rights['authorization_note']}")
    else:
        print("Authorized: no")
    print(f"Export    : {'allowed' if allowed else 'blocked until authorized'}")
    if result.get("removed_asset_files"):
        print(f"Removed   : {result['removed_asset_files']} asset file(s) stripped for structure-only mode")
    if result.get("removed_stale_exports"):
        print(f"Cleared   : {result['removed_stale_exports']} stale export file(s) from the previous mode")
    print(f"Notice    : {MODE_LABELS.get(str(rights.get('mode')), '')}")
    return 0


# ---------------------------------------------------------------------------
# handlers: study, export, audit
# ---------------------------------------------------------------------------


def cmd_study(args: argparse.Namespace) -> int:
    result = pipeline.generate_study(
        args.workspace,
        provider=args.provider,
        model=args.model,
        base_url=args.base_url,
        api_key=args.api_key,
        offline=args.offline,
        kinds=args.kinds,
        language=args.language,
        replace=args.replace,
        max_chapters=args.max_chapters,
        note=args.note or "",
    )
    if args.json:
        _emit_json(result)
        return 0
    provider = result.get("provider") or {}
    print(f"Workspace : {result['workspace']}")
    print(f"Provider  : {provider.get('provider')}" + (f" · model {provider['model']}" if provider.get("model") else ""))
    print(f"Language  : {result.get('language')} · kinds: {', '.join(result.get('kinds') or [])}")
    reports = result.get("chapter_reports") or []
    print(f"Chapters  : {len(reports)} processed · {result.get('notes_added', 0)} note(s) added · {result.get('notes_removed', 0)} replaced")
    for rep in reports:
        if rep.get("skipped"):
            print(f"  - {rep.get('title')} (skipped: no textual content)")
        else:
            kinds = ", ".join(n.get("kind", "") for n in rep.get("notes") or [])
            print(f"  - {rep.get('title')}: {kinds or 'no notes'}")
    _print_warnings(result.get("warnings") or [])
    if result.get("next_step"):
        print(f"Next      : {result['next_step']}")
    else:
        print(f"Next      : rea-book export {result['workspace']} --format all")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    result = pipeline.export_workspace(
        args.workspace,
        fmt=args.format,
        preset=args.preset,
        preset_file=args.preset_file,
        overrides=args.override,
        overrides_file=args.overrides_file,
        options=_parse_option_pairs(args.option) if args.option else None,
    )
    if args.json:
        _emit_json(result)
        return 0
    print(f"Workspace : {result['workspace']}")
    print(f"Mode      : {(result.get('rights') or {}).get('mode')} · preset {(result.get('design') or {}).get('preset')}")
    print("Exports   :")
    for item in result.get("exports") or []:
        print(f"  - {item['format']:<4} {item['output']} ({item['bytes']:,} bytes, {item['files']} file(s))")
        for w in item.get("warnings") or []:
            print(f"      warning: {w}")
    print(f"Total     : {result.get('total_bytes', 0):,} bytes")
    _print_warnings(result.get("warnings") or [])
    print(f"Next      : rea-book audit {result['workspace']}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    audit = pipeline.audit_workspace(args.workspace)
    summary = audit.get("summary") or {}
    failed = summary.get("errors", 0) > 0 or (args.strict and summary.get("warnings", 0) > 0)
    if args.json:
        _emit_json(audit)
        return 1 if failed else 0
    book = audit.get("book") or {}
    print(f"Workspace : {audit.get('workspace')}")
    print(f"Book      : {book.get('title') or '(untitled)'} · mode {book.get('mode')} · preset {book.get('preset')}")
    exports = audit.get("exports") or {}
    print("Exports   : " + (", ".join(f"{k}={v}" for k, v in exports.items()) or "none yet"))
    print()
    marks = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
    for check in audit.get("checks") or []:
        status = check.get("status", "skip")
        print(f"[{marks.get(status, status.upper()):<4}] {check.get('id')} — {check.get('message')}")
    print(
        f"\nSummary   : {summary.get('passed', 0)} passed · {summary.get('warnings', 0)} warnings · "
        f"{summary.get('errors', 0)} errors · {summary.get('skipped', 0)} skipped"
    )
    failures = [c for c in audit.get("checks") or [] if c.get("status") == "fail"]
    if failures:
        print("\nFailures:")
        for check in failures:
            print(f"  - {check.get('id')}: {check.get('message')}")
            details = check.get("details") or {}
            issues = details.get("issues") or []
            for issue in issues[:8]:
                if isinstance(issue, dict):
                    print(f"      · {issue.get('code', '')}: {issue.get('message', '')}")
    print("Audit saved to audit.json.")
    return 1 if failed else 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import run_stdio

    run_stdio()
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rea-book",
        description=(
            "REA Book — reverse-engineer books into editable, redesigned editions "
            "with rights-aware export. CLI and MCP server for agents."
        ),
    )
    parser.add_argument("--version", action="version", version=f"rea-book {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    # info
    p = sub.add_parser("info", help="Show product capabilities, formats and environment variables.")
    _add_json(p)
    p.set_defaults(func=cmd_info)

    # doctor
    p = sub.add_parser("doctor", help="Check Python, dependencies, AI provider configuration.")
    _add_json(p)
    p.add_argument("--no-network", action="store_true", help="Skip probing the local Ollama endpoint.")
    p.set_defaults(func=cmd_doctor)

    # presets
    p = sub.add_parser("presets", help="List built-in design presets and recommendations.")
    _add_json(p)
    p.add_argument("--language", metavar="CODE", help="Language code to match, e.g. ar or en.")
    p.add_argument("--direction", choices=["ltr", "rtl"], help="Reading direction to match.")
    p.add_argument("--query", help="Search presets by tag or text (e.g. academic, rtl, minimal).")
    p.add_argument("--limit", type=int, default=3, help="Number of recommendations (default 3).")
    p.set_defaults(func=cmd_presets)

    # analyze
    p = sub.add_parser(
        "analyze",
        help="Import a book (PDF/EPUB/DOCX/Markdown/HTML/TXT) into a workspace and analyze structure.",
    )
    _add_json(p)
    p.add_argument("source", help="Path to the source book file.")
    p.add_argument("--workspace", "-w", metavar="DIR", help="Workspace directory to create (default: ./<name>-workspace).")
    p.add_argument(
        "--mode",
        choices=["layout_restoration", "study_edition", "structure_only"],
        default="layout_restoration",
        help="Rights mode (default: layout_restoration).",
    )
    _add_design_args(p)
    _add_option_args(p)
    p.add_argument("--format", metavar="FMT", help="Force the input format: pdf, epub, docx, md, html, text.")
    p.add_argument("--language", metavar="CODE", help="Override detected language (e.g. ar, en).")
    p.add_argument("--no-assets", action="store_true", help="Do not extract images/assets.")
    p.add_argument("--force", action="store_true", help="Replace an existing REA Book workspace at --workspace.")
    p.set_defaults(func=cmd_analyze)

    # show
    p = sub.add_parser("show", help="Inspect a workspace: metadata, source analysis, design, warnings.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.set_defaults(func=cmd_show)

    # outline
    p = sub.add_parser("outline", help="Show chapters, sections and the review queue.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.set_defaults(func=cmd_outline)

    # review
    rv = sub.add_parser("review", help="Inspect and correct detected structure before rebuilding.")
    rv.add_argument("workspace", help="Workspace directory.")
    rsub = rv.add_subparsers(dest="action", required=True, metavar="<action>")

    p = rsub.add_parser("set", help="Edit a block's type, heading level, text or metadata.")
    p.add_argument("block_id")
    p.add_argument("--type", choices=sorted(BLOCK_TYPES), help="Block type.")
    p.add_argument("--level", type=int, help="Heading level 1-6 (for heading blocks).")
    p.add_argument("--text", help="Replacement text.")
    p.add_argument("--text-file", metavar="PATH", help="Read replacement text from a file.")
    p.add_argument("--meta", metavar="JSON", help="JSON object merged into block metadata, e.g. '{\"rows\": [[\"a\",\"b\"]]}'.")
    p.add_argument("--note", help="Review note recorded in the log.")
    _add_json(p)
    p.set_defaults(func=cmd_review)

    p = rsub.add_parser("approve", help="Mark a block as reviewed and keep it as-is.")
    p.add_argument("block_id")
    p.add_argument("--note", help="Review note.") 
    _add_json(p)
    p.set_defaults(func=cmd_review)

    p = rsub.add_parser("move", help="Move a block before/after another block or to an index.")
    p.add_argument("block_id")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--before", metavar="ID", help="Insert before this block ID.")
    group.add_argument("--after", metavar="ID", help="Insert after this block ID.")
    group.add_argument("--index", type=int, help="Move to this 0-based position.")
    p.add_argument("--note", help="Review note.")
    _add_json(p)
    p.set_defaults(func=cmd_review)

    p = rsub.add_parser("merge", help="Merge consecutive blocks into the first block.")
    p.add_argument("block_ids", nargs="+", metavar="ID", help="Block IDs to merge, in reading order.")
    p.add_argument("--separator", default=" ", help="Text inserted between merged blocks (default: space).")
    p.add_argument("--note", help="Review note.")
    _add_json(p)
    p.set_defaults(func=cmd_review)

    p = rsub.add_parser("delete", help="Delete a block.")
    p.add_argument("block_id")
    p.add_argument("--note", help="Review note.")
    _add_json(p)
    p.set_defaults(func=cmd_review)

    p = rsub.add_parser("insert", help="Insert a new block.")
    p.add_argument("--type", default="paragraph", choices=sorted(BLOCK_TYPES), help="Block type (default: paragraph).")
    p.add_argument("--level", type=int, help="Heading level (for heading blocks).")
    p.add_argument("--text", help="Block text.")
    p.add_argument("--text-file", metavar="PATH", help="Read block text from a file.")
    p.add_argument("--meta", metavar="JSON", help="JSON object with block metadata.")
    anchor = p.add_mutually_exclusive_group()
    anchor.add_argument("--before", metavar="ID", help="Insert before this block ID.")
    anchor.add_argument("--after", metavar="ID", help="Insert after this block ID.")
    p.add_argument("--note", help="Review note.")
    _add_json(p)
    p.set_defaults(func=cmd_review)

    p = rsub.add_parser("log", help="Show the workspace review log.")
    _add_json(p)
    p.set_defaults(func=cmd_review)

    # read-bookmd
    p = sub.add_parser("read", help="Read BOOK.md (optionally a line range / character budget).")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.add_argument("--start-line", type=int, help="1-based first line to return.")
    p.add_argument("--end-line", type=int, help="Last line to return (inclusive).")
    p.add_argument("--max-chars", type=int, help="Truncate returned text to this many characters.")
    p.set_defaults(func=cmd_read_bookmd)

    # redesign
    p = sub.add_parser("redesign", help="Change the design preset, options or typography tokens.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    _add_design_args(p, allow_reset=True)
    _add_option_args(p)
    p.add_argument("--note", help="Review note.")
    p.set_defaults(func=cmd_redesign)

    # rights
    p = sub.add_parser("rights", help="Set the rights mode or record authorization for layout restoration.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.add_argument(
        "--mode",
        metavar="MODE",
        help="Rights mode: layout_restoration, study_edition or structure_only.",
    )
    p.add_argument(
        "--authorized",
        action="store_true",
        help="Attest that you own the source book or have permission to transform it (layout_restoration only).",
    )
    p.add_argument("--note", help="Authorization or review note.")
    p.add_argument("--revoke", action="store_true", help="Revoke a previous authorization attestation.")
    p.set_defaults(func=cmd_rights)

    # study
    p = sub.add_parser("study", help="Generate original study notes per chapter for a study edition.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.add_argument("--provider", choices=["auto", "openai", "ollama", "offline"], default="auto", help="AI provider (default: auto).")
    p.add_argument("--model", help="Model name for the selected provider.")
    p.add_argument("--base-url", help="Base URL for the OpenAI-compatible or Ollama endpoint.")
    p.add_argument("--api-key", help="API key (prefer REA_BOOK_AI_API_KEY in the environment).")
    p.add_argument("--offline", action="store_true", help="Generate an editable scaffold without calling an AI provider.")
    p.add_argument("--kinds", metavar="LIST", help="Comma-separated note kinds: summary,key_points,questions,concepts or all.")
    p.add_argument("--language", metavar="CODE", help="Language for generated notes (default: book language).")
    p.add_argument("--replace", action="store_true", help="Also regenerate notes of kinds not listed in --kinds.")
    p.add_argument("--max-chapters", type=int, help="Only process the first N chapters.")
    p.add_argument("--note", help="Review note.")
    p.set_defaults(func=cmd_study)

    # export
    p = sub.add_parser("export", help="Export the workspace to HTML, Markdown, DOCX and/or EPUB.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.add_argument("--format", "-f", default="all", metavar="LIST", help="all or a comma-separated list: html,md,docx,epub.")
    p.add_argument("--preset", metavar="ID", help="Apply a preset before exporting.")
    p.add_argument("--preset-file", metavar="PATH", help="Apply a custom preset YAML before exporting.")
    p.add_argument("--override", action="append", default=None, metavar="KEY=VALUE", help="Apply a token override before exporting (repeatable).")
    p.add_argument("--overrides-file", metavar="PATH", help="Apply overrides from a file before exporting.")
    _add_option_args(p)
    p.set_defaults(func=cmd_export)

    # audit
    p = sub.add_parser("audit", help="Audit rights compliance, fidelity, contrast, accessibility and packages.")
    _add_json(p)
    p.add_argument("workspace", help="Workspace directory.")
    p.add_argument("--strict", action="store_true", help="Exit non-zero on warnings as well as errors.")
    p.set_defaults(func=cmd_audit)

    # mcp
    p = sub.add_parser("mcp", help="Run the REA Book MCP server over stdio.")
    p.set_defaults(func=cmd_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "format", None) and args.command == "export" and isinstance(args.format, str):
        raw = args.format.strip()
        args.format = "all" if raw.lower() == "all" else [p.strip() for p in raw.split(",") if p.strip()]
    try:
        result = args.func(args)
        return int(result or 0) if isinstance(result, int) else 0
    except ReaBookError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": exc.to_dict()}, ensure_ascii=False, indent=2))
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
            if exc.hint:
                print(f"hint: {exc.hint}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

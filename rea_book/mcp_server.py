"""Model Context Protocol server exposing the REA Book workspace pipeline.

Run over stdio with ``rea-book mcp``. Every tool is a thin wrapper around
:mod:`rea_book.pipeline`; workspaces are plain directories on disk so the CLI
and the MCP server can operate on the same book interchangeably.
"""

from __future__ import annotations

import functools
from typing import Any, Callable, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, pipeline
from .utils import ReaBookError

F = TypeVar("F", bound=Callable[..., Any])

INSTRUCTIONS = """\
REA Book reverse-engineers books into editable, redesigned editions. Typical flow:
1. rea_book_analyze a PDF/EPUB/DOCX/Markdown/HTML/TXT file into a workspace.
2. Inspect the result with rea_book_outline / rea_book_inspect and read BOOK.md with rea_book_read_bookmd.
3. Correct structure with rea_book_review_block, rea_book_move_block, rea_book_merge_blocks, rea_book_delete_block.
4. Choose a preset and token tweaks with rea_book_presets and rea_book_redesign.
5. For study editions, run rea_book_study to generate original notes per chapter.
6. Run rea_book_export then rea_book_audit and report any failed checks.

Rights rules (important):
- layout_restoration (default) reproduces the supplied book's text and is BLOCKED from export until
  an authorization attestation is recorded with rea_book_rights(authorized=true).
- ONLY call rea_book_rights with authorized=true or revoke=true after the user explicitly confirms in
  the conversation that they own the source book or have permission to transform it. Never infer,
  assume, or self-authorize on the user's behalf, and never call it silently as a side step of export.
- study_edition exports only headings, titles and original study notes; structure_only keeps only
  metadata and high-level structure. Neither needs authorization.
- Structure-only workspaces discard the source copy and expressive text; switching away requires
  analyzing the original book again with a different mode.

Prefer relative workspace paths inside the current project. All tools return JSON-serializable objects.
"""

server = MCPServer(
    name="rea-book",
    title="REA Book",
    description="Reverse-engineer books into editable, redesigned editions (PDF/EPUB/DOCX/MD/HTML/TXT -> HTML/DOCX/Markdown/EPUB).",
    instructions=INSTRUCTIONS,
    version=__version__,
)


def _tool_error(exc: ReaBookError) -> ToolError:
    message = f"[{exc.code}] {exc.message}"
    if exc.hint:
        message += f" Hint: {exc.hint}"
    if exc.details:
        message += f" Details: {exc.details}"
    return ToolError(message)


def _handle_errors(fn: F) -> F:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except ReaBookError as exc:
            raise _tool_error(exc) from exc

    return wrapper  # type: ignore[return-value]


def _split_formats(formats: str | list[str] | None) -> str | list[str]:
    if formats is None:
        return "all"
    if isinstance(formats, str):
        raw = formats.strip()
        if not raw or raw.lower() == "all":
            return "all"
        return [part.strip() for part in raw.split(",") if part.strip()]
    return list(formats)


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


@server.tool(
    name="rea_book_analyze",
    title="Analyze a book into a workspace",
    description=(
        "Import a book (PDF, EPUB, DOCX, Markdown, HTML or TXT) into a REA Book workspace. "
        "Extracts metadata, chapters/headings, paragraphs, lists, quotes, footnotes, tables, images "
        "and typography/page clues; picks a design preset; writes document.json, analysis.json, "
        "theme.json and BOOK.md. Choose mode=layout_restoration (default, full text preserved), "
        "study_edition (headings/title only, expression filtered) or structure_only (metadata and "
        "high-level headings only; source copy is not kept). Returns workspace state, warnings and next steps."
    ),
    annotations=ToolAnnotations(title="Analyze a book", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_analyze(
    source: str,
    workspace: str | None = None,
    mode: str | None = None,
    preset: str | None = None,
    preset_file: str | None = None,
    options: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    tokens: list[str] | None = None,
    format: str | None = None,
    language: str | None = None,
    assets: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Import a book file into a workspace and analyze it.

    Args:
        source: Path to the source book file (pdf, epub, docx, md, html, txt).
        workspace: Target workspace directory. Defaults to ./<source-name>-workspace next to the source.
        mode: Rights mode: layout_restoration (default), study_edition, structure_only.
        preset: Design preset ID to use instead of the recommendation (see rea_book_presets).
        preset_file: Path to a custom preset YAML file.
        options: Design option toggles such as {"toc": false, "cover": true}.
        overrides: Nested token overrides, e.g. {"color": {"accent": "#8c6d3f"}}.
        tokens: Token override strings like "typography.body_size_pt=12" (same syntax as --override).
        format: Force input format: pdf, epub, docx, md, html, text.
        language: Override language detection (e.g. "ar", "en").
        assets: Extract images/assets (default true).
        force: Replace an existing REA Book workspace at the target directory.
    """
    return pipeline.analyze_book(
        source,
        workspace,
        mode=mode,
        preset=preset,
        preset_file=preset_file,
        overrides=overrides,
        tokens=tokens,
        options=options,
        format_hint=format,
        language=language,
        force=force,
        collect_assets=assets,
    )


@server.tool(
    name="rea_book_presets",
    title="List design presets",
    description=(
        "List built-in design presets (editorial, classic, minimal, Arabic RTL, study notes...) with "
        "recommendations for a language, reading direction or query. Use the returned preset IDs with "
        "rea_book_analyze or rea_book_redesign."
    ),
    annotations=ToolAnnotations(title="List design presets", readOnlyHint=True, idempotentHint=True),
)
@_handle_errors
def rea_book_presets(
    language: str | None = None,
    direction: str | None = None,
    query: str | None = None,
    limit: int = 3,
) -> dict[str, Any]:
    """List design presets and recommendations.

    Args:
        language: Language code to match, e.g. "ar" or "en".
        direction: Reading direction to match: "ltr" or "rtl".
        query: Free-text/tag filter such as "academic", "arabic" or "minimal".
        limit: Maximum number of recommendations (default 3).
    """
    return pipeline.list_design_presets(language=language, direction=direction, query=query, limit=limit)


@server.tool(
    name="rea_book_outline",
    title="Show book outline and review queue",
    description=(
        "Return detected chapters, their sections, block ranges and word counts, plus the review queue "
        "of low-confidence blocks (e.g. pseudo-headings, merged paragraphs, suspicious tables) that "
        "need a human decision. Call this before exporting so structure errors get fixed."
    ),
    annotations=ToolAnnotations(title="Show outline", readOnlyHint=True, idempotentHint=True),
)
@_handle_errors
def rea_book_outline(workspace: str) -> dict[str, Any]:
    """Show chapters, sections, structure warnings and the review queue.

    Args:
        workspace: Workspace directory created by rea_book_analyze.
    """
    return pipeline.outline_workspace(workspace)


@server.tool(
    name="rea_book_inspect",
    title="Inspect workspace state and design",
    description=(
        "Return the full workspace summary: metadata, source file analysis (format, pages, detected "
        "direction/language/typography clues), rights status, resolved design tokens/theme, preset "
        "recommendations, warnings and file paths. Read this before redesigning or exporting."
    ),
    annotations=ToolAnnotations(title="Inspect workspace", readOnlyHint=True, idempotentHint=True),
)
@_handle_errors
def rea_book_inspect(workspace: str) -> dict[str, Any]:
    """Inspect a workspace's metadata, rights, design and warnings.

    Args:
        workspace: Workspace directory created by rea_book_analyze.
    """
    return pipeline.inspect_workspace(workspace)


@server.tool(
    name="rea_book_review_block",
    title="Edit, approve or insert a block",
    description=(
        "Review and correct detected structure. action='set' edits a block's type (heading, paragraph, "
        "quote, footnote, table, image, study_note...), heading level, text or metadata; action='approve' "
        "accepts a block as-is and clears it from the review queue; action='insert' adds a new block "
        "(optionally before/after an anchor block) and works for headings, missing paragraphs, tables or images. "
        "Every change is logged in the review log. Read the current block list via rea_book_read_bookmd or rea_book_inspect."
    ),
    annotations=ToolAnnotations(title="Review block", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_review_block(
    workspace: str,
    action: str = "set",
    block_id: str | None = None,
    block_type: str | None = None,
    level: int | None = None,
    text: str | None = None,
    meta: dict[str, Any] | None = None,
    before: str | None = None,
    after: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Set, approve or insert a block.

    Args:
        workspace: Workspace directory.
        action: One of "set", "approve", "insert".
        block_id: Target block ID for set/approve (e.g. "b0007"); omit for insert.
        block_type: New block type for set/insert (heading, paragraph, list_item, quote, caption, footnote, table, image, code, divider, epigraph, study_note, title).
        level: Heading level 1-6 for heading/study_note blocks.
        text: Replacement or inserted text. For tables, put rows in meta.
        meta: JSON object merged into (set) or set as (insert) block metadata, e.g. {"rows": [["a","b"]], "header": true} for tables or {"asset_id": "a0001", "alt": "..."} for images.
        before: Insert before this block ID (insert only).
        after: Insert after this block ID (insert only).
        note: Review note recorded in the log.
    """
    action_norm = (action or "set").strip().lower()
    if action_norm == "set":
        if not block_id:
            raise ToolError("[invalid_arguments] action='set' requires block_id.")
        return pipeline.review_set(
            workspace,
            block_id,
            block_type=block_type,
            level=level,
            text=text,
            meta=meta,
            note=note,
        )
    if action_norm == "approve":
        if not block_id:
            raise ToolError("[invalid_arguments] action='approve' requires block_id.")
        return pipeline.review_approve(workspace, block_id, note=note)
    if action_norm == "insert":
        if before and after:
            raise ToolError("[invalid_arguments] Specify before or after, not both.")
        return pipeline.review_insert(
            workspace,
            block_type=block_type or "paragraph",
            text=text or "",
            level=level,
            meta=meta,
            before=before,
            after=after,
            note=note,
        )
    raise ToolError("[invalid_arguments] action must be one of: set, approve, insert.")


@server.tool(
    name="rea_book_move_block",
    title="Move a block",
    description="Reorder a block by placing it before/after another block ID or at a 0-based index. Useful when PDF extraction shuffled reading order.",
    annotations=ToolAnnotations(title="Move block", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_move_block(
    workspace: str,
    block_id: str,
    before: str | None = None,
    after: str | None = None,
    index: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Move a block before/after another or to an index.

    Args:
        workspace: Workspace directory.
        block_id: ID of the block to move.
        before: Anchor block ID; the block is placed immediately before it.
        after: Anchor block ID; the block is placed immediately after it.
        index: 0-based destination index in the block list.
        note: Review note.
    """
    return pipeline.review_move(workspace, block_id, before=before, after=after, index=index, note=note)


@server.tool(
    name="rea_book_merge_blocks",
    title="Merge consecutive blocks",
    description="Merge consecutive blocks (e.g. shattered PDF lines or footnotes split across blocks) into the first block of the list, joining text with the separator.",
    annotations=ToolAnnotations(title="Merge blocks", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_merge_blocks(
    workspace: str,
    block_ids: list[str],
    separator: str = " ",
    note: str = "",
) -> dict[str, Any]:
    """Merge blocks in reading order into the first one.

    Args:
        workspace: Workspace directory.
        block_ids: Block IDs in reading order; the first ID is kept.
        separator: Text inserted between merged texts (default single space).
        note: Review note.
    """
    return pipeline.review_merge(workspace, list(block_ids), separator=separator, note=note)


@server.tool(
    name="rea_book_delete_block",
    title="Delete a block",
    description="Remove a spurious block (running header/footer, duplicate title, page number garbage) from the workspace.",
    annotations=ToolAnnotations(title="Delete block", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_delete_block(workspace: str, block_id: str, note: str = "") -> dict[str, Any]:
    """Delete a block.

    Args:
        workspace: Workspace directory.
        block_id: ID of the block to delete.
        note: Review note.
    """
    return pipeline.review_delete(workspace, block_id, note=note)


@server.tool(
    name="rea_book_redesign",
    title="Redesign the book theme",
    description=(
        "Change the design preset, toggle options (cover, toc, page_numbers, chapter_breaks, justify_body) "
        "and override typography, spacing, page-size, color or component tokens. Changes only affect "
        "presentation, never the source text. Overrides are validated against the resolved theme and "
        "unknown keys are reported back as warnings."
    ),
    annotations=ToolAnnotations(title="Redesign theme", readOnlyHint=False, idempotentHint=False),
)
@_handle_errors
def rea_book_redesign(
    workspace: str,
    preset: str | None = None,
    preset_file: str | None = None,
    overrides: dict[str, Any] | None = None,
    tokens: list[str] | None = None,
    options: dict[str, Any] | None = None,
    reset: bool = False,
    reset_overrides: bool = False,
    note: str = "",
) -> dict[str, Any]:
    """Apply preset/option/token changes to the workspace theme.

    Args:
        workspace: Workspace directory.
        preset: Built-in preset ID. Omit to keep the current preset.
        preset_file: Custom preset YAML path (mutually exclusive with preset).
        overrides: Nested token overrides, e.g. {"typography": {"body_size_pt": 12}, "color": {"accent": "#8c6d3f"}}.
        tokens: Token override strings like "spacing.paragraph_after_mm=3" (repeatable list).
        options: Design toggles such as {"cover": false, "page_numbers": true}.
        reset: Reset preset, options and overrides to defaults.
        reset_overrides: Clear only token overrides.
        note: Review note.
    """
    return pipeline.apply_design(
        workspace,
        preset=preset,
        preset_file=preset_file,
        overrides=overrides,
        tokens=tokens,
        options=options,
        reset=reset,
        reset_overrides=reset_overrides,
        note=note,
    )


@server.tool(
    name="rea_book_rights",
    title="Set rights mode or record authorization",
    description=(
        "Inspect or change the rights posture of a workspace. Modes: layout_restoration (reproduces the "
        "supplied book's text after redesign; export requires authorization), study_edition (exports only "
        "headings and original study notes), structure_only (metadata/high-level structure only). "
        "IMPORTANT: setting authorized=true is a legal attestation that the user owns the source book or has "
        "permission to transform it. Call it ONLY after the user explicitly confirms that they own the book "
        "or have permission in the conversation; never assume or self-authorize. Passing revoke=true also "
        "requires explicit user confirmation. Switching mode clears stale exports; structure_only also strips "
        "expressive blocks, assets and the workspace source copy."
    ),
    annotations=ToolAnnotations(title="Rights & authorization", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_rights(
    workspace: str,
    mode: str | None = None,
    authorized: bool | None = None,
    note: str = "",
    revoke: bool = False,
) -> dict[str, Any]:
    """Inspect or update rights mode and authorization.

    Args:
        workspace: Workspace directory.
        mode: Optional new mode: layout_restoration, study_edition or structure_only.
        authorized: True records the user's authorization attestation for layout_restoration only. Requires explicit user confirmation before calling.
        note: Authorization note (who authorized, source of permission) or review note.
        revoke: True revokes a previous authorization. Requires explicit user confirmation before calling.
    """
    return pipeline.set_rights(workspace, mode=mode, authorized=authorized, note=note, revoke=revoke)


@server.tool(
    name="rea_book_study",
    title="Generate study notes",
    description=(
        "Generate original per-chapter study notes (summaries, key points, questions, concepts) for a "
        "study edition, using an OpenAI-compatible API, local Ollama, or offline scaffold mode. Notes are "
        "newly written content inserted into the workspace; they never reproduce the book's expression. "
        "Intended for study_edition workspaces (export only includes headings and study_note blocks; notes "
        "stored in a layout_restoration workspace are kept but omitted from exports until you switch mode, "
        "and structure_only workspaces have no body text and are refused). Providers are configured via "
        "environment variables: REA_BOOK_AI_API_KEY, REA_BOOK_AI_BASE_URL, REA_BOOK_AI_MODEL for 'openai'; "
        "REA_BOOK_OLLAMA_URL/REA_BOOK_OLLAMA_MODEL for 'ollama'. Use offline=true to generate editable "
        "placeholders without network."
    ),
    annotations=ToolAnnotations(title="Generate study notes", readOnlyHint=False, idempotentHint=False, openWorldHint=True),
)
@_handle_errors
def rea_book_study(
    workspace: str,
    provider: str = "auto",
    model: str | None = None,
    base_url: str | None = None,
    offline: bool = False,
    kinds: str | list[str] | None = None,
    language: str | None = None,
    replace: bool = False,
    max_chapters: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Generate original study notes for a study edition.

    Args:
        workspace: Workspace directory.
        provider: "auto", "openai", "ollama" or "offline". Default auto uses OpenAI env vars, then Ollama, else fails (use offline to skip network).
        model: Model name override for the provider.
        base_url: Base URL override for the provider endpoint.
        offline: Generate heading-based placeholder notes without calling any AI provider.
        kinds: Note kinds: comma-separated string or list from summary, key_points, questions, concepts, or "all".
        language: Language for generated notes (defaults to the book language).
        replace: Replace existing notes of the specified kinds; otherwise existing kinds are kept.
        max_chapters: Only process the first N chapters (useful for a quick trial).
        note: Review note.
    """
    return pipeline.generate_study(
        workspace,
        provider=provider,
        model=model,
        base_url=base_url,
        offline=offline,
        kinds=kinds,
        language=language,
        replace=replace,
        max_chapters=max_chapters,
        note=note,
    )


@server.tool(
    name="rea_book_export",
    title="Export the redesigned book",
    description=(
        "Export the workspace to semantic HTML, Markdown, DOCX (Word) and/or EPUB 3 into export/<format>/. "
        "Blocked with rights_not_authorized when the workspace is in layout_restoration mode without an "
        "authorization attestation — ask the user to confirm ownership/permission and call rea_book_rights "
        "only with their explicit approval. Optionally applies preset/override/option changes first. "
        "After export, call rea_book_audit to verify fidelity, rights compliance, accessibility and packages."
    ),
    annotations=ToolAnnotations(title="Export book", readOnlyHint=False, destructiveHint=True, idempotentHint=False),
)
@_handle_errors
def rea_book_export(
    workspace: str,
    formats: str | list[str] = "all",
    preset: str | None = None,
    preset_file: str | None = None,
    overrides: dict[str, Any] | None = None,
    tokens: list[str] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export the book to one or more formats.

    Args:
        workspace: Workspace directory.
        formats: "all" or a comma-separated string / list of: html, md (aliases markdown), docx, epub.
        preset: Optional design preset ID to apply before exporting.
        preset_file: Optional custom preset YAML to apply before exporting.
        overrides: Optional nested token overrides applied before exporting.
        tokens: Optional token override strings like "color.accent=#8c6d3f" applied before exporting.
        options: Optional design option toggles applied before exporting.
    """
    return pipeline.export_workspace(
        workspace,
        fmt=_split_formats(formats),
        preset=preset,
        preset_file=preset_file,
        overrides=overrides,
        tokens=tokens,
        options=options,
    )


@server.tool(
    name="rea_book_audit",
    title="Audit exports and workspace",
    description=(
        "Run the full audit: rights compliance and body-text leakage, text fidelity (word/n-gram recall "
        "against source blocks), color contrast, HTML accessibility/links/images, Markdown front matter, "
        "EPUB package validity, DOCX RTL/TOC/page-setup checks, asset integrity, theme warnings and export "
        "coverage. Writes audit.json and returns checks with pass/warn/fail/skip statuses and a summary. "
        "Report any failures to the user before declaring the book finished."
    ),
    annotations=ToolAnnotations(title="Audit workspace", readOnlyHint=False, idempotentHint=True),
)
@_handle_errors
def rea_book_audit(workspace: str) -> dict[str, Any]:
    """Audit the workspace exports and write audit.json.

    Args:
        workspace: Workspace directory.
    """
    return pipeline.audit_workspace(workspace)


@server.tool(
    name="rea_book_read_bookmd",
    title="Read BOOK.md",
    description=(
        "Read the generated BOOK.md overview (front matter, rights notice, outline, review guidance) "
        "optionally limited to a line range or character budget. Use this to understand a workspace "
        "cheaply before calling heavier tools."
    ),
    annotations=ToolAnnotations(title="Read BOOK.md", readOnlyHint=True, idempotentHint=True),
)
@_handle_errors
def rea_book_read_bookmd(
    workspace: str,
    start_line: int | None = None,
    end_line: int | None = None,
    max_chars: int | None = None,
) -> dict[str, Any]:
    """Read BOOK.md from a workspace.

    Args:
        workspace: Workspace directory.
        start_line: 1-based first line to return.
        end_line: Last line to return (inclusive).
        max_chars: Truncate the returned text to at most this many characters.
    """
    return pipeline.read_bookmd(workspace, start_line=start_line, end_line=end_line, max_chars=max_chars)


# ---------------------------------------------------------------------------
# entry points
# ---------------------------------------------------------------------------


def run_stdio() -> None:
    """Run the MCP server over stdin/stdout."""
    server.run(transport="stdio")


if __name__ == "__main__":  # pragma: no cover
    run_stdio()

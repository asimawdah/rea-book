---
name: rea-book
description: >-
  Reverse-engineer books (PDF, EPUB, DOCX, Markdown, HTML, TXT) into rights-aware
  editable editions with design presets and export to HTML, Markdown, DOCX, EPUB.
  Use when the user mentions REA Book, /rea-book, book reconstruction, redesign a
  book, study edition, layout restoration, rea-book analyze/export, or MCP tools
  rea_book_*.
---

# REA Book — agent workflow

REA Book turns a source book into a **workspace directory** (`document.json`, `BOOK.md`, exports). Agents should use either:

1. **MCP** — tools named `rea_book_*` (preferred when the `rea-book` MCP server is connected), or
2. **CLI** — shell command `rea-book` (must be on `PATH`; run `scripts/install.sh` from the repo).

Run `rea-book doctor` before the first real job.

## Rights (mandatory)

| Mode | What exports contain | Authorization |
| --- | --- | --- |
| `layout_restoration` (default) | Full text, new typography/layout | **Blocked** until user explicitly confirms they own the book or have permission; then `rea-book rights <ws> --authorized --note "..."` |
| `study_edition` | Headings + **original** study notes only | No authorization |
| `structure_only` | Metadata + heading scaffold only | No authorization; source copy is not kept |

**Never** call `rea_book_rights` with `authorized=true` or `rea-book rights --authorized` unless the user clearly attests ownership/permission in the conversation.

## Default pipeline: “make a new book from this file”

When the user wants a redesigned editable book from `SOURCE` (e.g. `/path/to/book.pdf`):

1. **Analyze** — create workspace next to the project or under `./<slug>-workspace`:
   - MCP: `rea_book_analyze(source=SOURCE, workspace=optional)`
   - CLI: `rea-book analyze SOURCE --workspace ./<slug>-workspace --json`
2. **Inspect** — `rea_book_outline` / `rea-book outline <workspace>`; fix structure with `rea_book_review_*` / `rea-book review` if the queue is large.
3. **Design** (optional) — `rea-book presets`, then `rea-book redesign <ws> --preset <id>`.
4. **Authorize** (layout only) — ask the user; only then rights + authorize.
5. **Export** — `rea-book export <ws> --format all`
6. **Audit** — `rea-book audit <ws>`; report any `fail` checks.

Study edition: `--mode study_edition` at analyze, then `rea-book study <ws> --offline` or with AI configured, then export.

## Parsing `/rea-book …` requests

Treat everything after `/rea-book` as the task description. Extract:

- **Source path** — first path ending in `.pdf`, `.epub`, `.docx`, `.md`, `.html`, `.htm`, `.txt`, or a quoted path.
- **Mode** — “study”, “structure only”, “metadata only” → `study_edition` or `structure_only`; else `layout_restoration`.
- **Workspace** — if user names a folder, use it; else `./<basename>-workspace` in the current project directory.
- **Preset** — if user names a style (arabic, minimal, classic), map via `rea-book presets --query <term>`.

## MCP server config (stdio)

```json
"rea-book": {
  "command": "/absolute/path/to/rea-book/.venv/bin/rea-book",
  "args": ["mcp"]
}
```

Use the repo venv after `scripts/install.sh`, or `command`: `rea-book` if installed globally.

## CLI cheat sheet

```bash
rea-book info
rea-book analyze SOURCE -w ./book-workspace
rea-book outline ./book-workspace
rea-book rights ./book-workspace --authorized --note "User confirmed ownership"
rea-book export ./book-workspace -f all
rea-book audit ./book-workspace
```

## Output etiquette

- After analyze, summarize: title, chapters, review queue size, recommended preset.
- After export, list paths under `export/` and byte sizes.
- If audit warns on contrast or accessibility, mention fixes (redesign tokens or review blocks).

See `reference-rights.md` and `reference-mcp.md` in this folder for detail.
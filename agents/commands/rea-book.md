---
name: rea-book
description: >-
  Build or redesign a book edition from PDF/EPUB/DOCX/Markdown/HTML/TXT using
  REA Book (analyze, review, export). Use for /rea-book slash invocations.
allowed-tools: ["Bash", "Read", "Write", "Grep", "Glob"]
---

# /rea-book

The user message after `/rea-book` is the task (any language). Examples:

- `/rea-book make a new book based on /path/to/book.pdf`
- `/rea-book حوّل هذا الكتاب إلى نسخة منسقة: ./books/sample.epub`

## Before you start

1. Read **`agents/skills/rea-book/SKILL.md`** (or **`.cursor/skills/rea-book/SKILL.md`** if install linked it).
2. Prefer **MCP** tools `rea_book_*` when connected; otherwise run **`rea-book`** in the shell.
3. If `rea-book` is missing, tell the user to run **`./scripts/install.sh`** from the REA Book repo (or `pip install -e .`).

## Default workflow (redesigned full edition)

1. Resolve **SOURCE** path from the user's text; fail fast if missing or not a file.
2. **Analyze**: `rea-book analyze SOURCE --workspace ./<slug>-workspace --json` (or `rea_book_analyze`).
3. **Outline** and briefly summarize chapters + review queue.
4. Propose **preset** from `rea-book presets --json` if the user did not specify a style.
5. **Authorization** — for default layout restoration, ask explicitly whether the user owns the book or has permission to transform it. **Do not export** until they confirm, then:
   `rea-book rights <workspace> --authorized --note "<short quote of their confirmation>"`
6. **Export**: `rea-book export <workspace> --format all`
7. **Audit**: `rea-book audit <workspace>` and report failures.

## Variants

| User intent | Analyze mode | Extra steps |
| --- | --- | --- |
| Study guide, notes only | `--mode study_edition` | `rea-book study <ws> --offline` or with AI env vars |
| TOC / structure only | `--mode structure_only` | export heading scaffold; no authorize step |

## Deliverables

Tell the user:

- Workspace path
- Export files under `<workspace>/export/`
- Audit summary (pass/warn/fail)
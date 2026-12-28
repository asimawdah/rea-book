# REA Book

**Reverse-engineer books into beautiful, editable documents.**

REA Book is an AI-assisted book reconstruction workspace. It ingests books, extracts their structure and assets, analyzes the layout and content, and rebuilds them as polished, editable documents.

## Product direction

- Import PDF, EPUB, DOCX, and text-based books.
- Extract chapters, headings, paragraphs, footnotes, tables, images, page dimensions, and typography clues.
- Inspect and correct the detected book structure before rebuilding.
- Rebuild into an editable DOCX, semantic HTML, or Markdown project.
- Offer design presets and per-document typography, spacing, and page-layout controls.
- Use pluggable AI providers, including OpenAI-compatible APIs and local Ollama endpoints.
- Keep source files and generated artifacts separate, with provenance and review status.

## Rights-aware processing

REA Book distinguishes between:
1. **Layout restoration** — preserve user-provided text while changing its visual presentation, for material the user owns or is authorized to transform.
2. **Study edition** — create original summaries, explanations, study notes, and concept maps rather than reproducing a copyrighted book.
3. **Structure-only analysis** — extract metadata and high-level structure without reproducing the book's expressive text.

The application should never silently generate a substitute copy of a copyrighted book.

## Current stack (v0.1)

The first milestone is a **Python CLI + MCP server** that implements the full workspace pipeline on disk. A separate web/API monorepo layout is still planned, but not required to use the product today.

| Layer | Role |
| --- | --- |
| `rea_book/` | Extractors, structure analysis, design presets, rights model, exporters (HTML/MD/DOCX/EPUB), audit |
| `rea-book` CLI | `analyze`, `outline`, `review`, `redesign`, `rights`, `study`, `export`, `audit`, `doctor`, `mcp` |
| MCP (`rea-book mcp`) | Same pipeline as tools for agents (stdio) |

### Installation

Full guide (English + Arabic): [`docs/INSTALL.md`](docs/INSTALL.md)

| Method | Command |
| --- | --- |
| **Interactive agents** | `./scripts/install.sh` (pick agents like `npx skills`) |
| **Direct URL (Unix)** | `curl -fsSL .../bootstrap.sh \| bash -s -- --bin-link` |
| **Direct URL (Windows)** | `irm .../bootstrap.ps1 \| iex` |
| **GitHub clone** | `git clone https://github.com/asimawdah/rea-book.git && cd rea-book && ./scripts/install.sh` |
| **pip from GitHub** (CLI only) | `./scripts/install.sh --pip-git --bin-link` |

See [`agents/README.md`](agents/README.md) for MCP and `/rea-book` slash command setup.

**Claude Code:** `/rea-book make a new book based on /path/to/book.pdf`

### Quick start (manual)

```bash
python3 -m venv .venv && source .venv/bin/activate
uv pip install -e ".[dev]"   # or: pip install -e ".[dev]"

rea-book doctor
rea-book analyze path/to/book.pdf --workspace ./mybook-workspace
rea-book outline ./mybook-workspace
rea-book rights ./mybook-workspace --authorized --note "I own this copy"
rea-book export ./mybook-workspace --format all
rea-book audit ./mybook-workspace
```

Run tests: `pytest`

### Planned architecture (next)

- `apps/web`: Next.js + TypeScript user interface.
- `apps/api`: FastAPI service wrapping the same workspace pipeline with job-friendly boundaries.
- `packages/shared`: shared API contracts and types.
- `docs`: architecture and product documentation.

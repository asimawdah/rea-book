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

## Planned architecture

- `apps/web`: Next.js + TypeScript user interface.
- `apps/api`: FastAPI service for ingestion, extraction, analysis, and export.
- `packages/shared`: shared API contracts and types.
- `docs`: architecture and product documentation.

## Development status

The repository is being initialized. The first implementation milestone is the end-to-end foundation: upload, inspect, structure, and export, with background-job-friendly API boundaries.

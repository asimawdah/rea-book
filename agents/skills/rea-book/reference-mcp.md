# REA Book MCP tools

Server: `rea-book mcp` (stdio). Tool names match the CLI capabilities.

| Tool | Purpose |
| --- | --- |
| `rea_book_analyze` | Import source → workspace |
| `rea_book_inspect` | Workspace metadata, design, warnings |
| `rea_book_outline` | Chapters, review queue |
| `rea_book_read_bookmd` | Read generated BOOK.md (cheap context) |
| `rea_book_review_block` | Set block type/level/text |
| `rea_book_move_block` / `rea_book_merge_blocks` / `rea_book_delete_block` | Structure edits |
| `rea_book_redesign` | Preset and typography tokens |
| `rea_book_rights` | Mode and authorization (**authorized only after user confirms**) |
| `rea_book_study` | Study notes per chapter |
| `rea_book_export` | HTML, MD, DOCX, EPUB |
| `rea_book_audit` | Compliance and quality checks |
| `rea_book_presets` | List design presets |
| `rea_book_doctor` | Dependency and AI config check |

### Cursor

Add to project `.cursor/mcp.json` or user `~/.cursor/mcp.json` under `mcpServers` (see `agents/mcp/rea-book.mcp.json`).

### Claude Code / Claude Desktop

Add the same block to `~/.claude.json` → `mcpServers`, or use the copied command `/rea-book` which uses CLI when MCP is unavailable.

### Other agents (Codex, Windsurf, Gemini CLI, Cline)

Any host that supports stdio MCP can run `rea-book mcp`. Otherwise use the CLI via Bash and read `agents/skills/rea-book/SKILL.md`.
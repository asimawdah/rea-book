# REA Book — AI agents

This folder wires REA Book into **Cursor**, **Claude Code**, and any MCP-capable agent.

## Install

See **[README — Installation](../README.md#installation)** for all methods. Shortcuts:

**Direct URL (clone + agents):**

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --agent --bin-link
```

**GitHub:**

```bash
git clone https://github.com/asimawdah/rea-book.git && cd rea-book && ./scripts/install.sh --agent
```

**Already in repo:**

```bash
chmod +x scripts/install.sh && ./scripts/install.sh --agent
```

### Flags

| Flag | Effect |
| --- | --- |
| (none) | venv + `pip install -e .` + `rea-book doctor` |
| `--dev` | Include pytest dev dependencies |
| `--agent` | Link `.cursor/skills/rea-book`, `.claude/commands/rea-book.md`, project `.cursor/mcp.json` snippet |
| `--global` | Also copy skill + command to user `~/.cursor/skills` and `~/.claude/commands` |
| `--print-mcp` | Print merged MCP server block and exit |
| `--bin-link` | Symlink `rea-book` to `~/.local/bin` |
| `--pip-git` | CLI-only from GitHub (no slash skill files) |

## Slash command: `/rea-book`

After `--agent`, use in **Claude Code**:

```text
/rea-book make a new book based on /path/to/book.pdf
```

The command tells the agent to read `agents/skills/rea-book/SKILL.md` and run analyze → outline → (ask authorization) → export → audit.

In **Cursor**, invoke the skill by name (`rea-book`) or paste the same `/rea-book …` prompt; ensure MCP is enabled (see below).

## MCP

Template: `agents/mcp/rea-book.mcp.json`. After install, open `.cursor/mcp.json` in this repo (created with absolute paths to `.venv/bin/rea-book`).

**Claude Desktop / Claude Code** — add the `rea-book` entry under `mcpServers` in `~/.claude.json`.

Tools are prefixed `rea_book_*` (see `reference-mcp.md`).

## Layout

```
agents/
  skills/rea-book/SKILL.md      # Main agent skill
  commands/rea-book.md          # Claude slash command
  mcp/rea-book.mcp.json         # MCP template
```

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero.svg" />
    <img src="docs/assets/hero.svg" alt="REA Book — reverse-engineer books into editable documents" width="100%" />
  </picture>
</p>

<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.10+-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" /></a>
  <a href="https://github.com/asimawdah/rea-book"><img src="https://img.shields.io/badge/version-0.1.0-1a3358?style=flat-square" alt="Version 0.1.0" /></a>
  <a href="https://modelcontextprotocol.io"><img src="https://img.shields.io/badge/MCP-stdio-c9a227?style=flat-square" alt="MCP server" /></a>
  <a href="https://github.com/asimawdah/rea-book/stargazers"><img src="https://img.shields.io/github/stars/asimawdah/rea-book?style=flat-square&color=1a3358" alt="GitHub stars" /></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#ai-agents">AI agents</a> ·
  <a href="https://github.com/asimawdah/rea-book/issues">Issues</a>
</p>

REA Book turns a source book into a reviewable workspace, then rebuilds it as an editable edition. You inspect structure, authorize layout restoration when you have the right to do so, and export HTML, Markdown, DOCX, or EPUB with typography presets.

---

## Install

**Python 3.10+** required.

**Linux / macOS** — clone, then pick agents in the installer (same idea as `npx skills`):

```bash
git clone https://github.com/asimawdah/rea-book.git
cd rea-book
./scripts/install.sh
```

**Windows (PowerShell):**

```powershell
git clone https://github.com/asimawdah/rea-book.git
cd rea-book
.\scripts\install.ps1
```

**One-line remote install:**

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --bin-link
```

```powershell
irm https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.ps1 | iex
```

| Goal | Command |
| --- | --- |
| Interactive agent picker | `./scripts/install.sh` |
| Named agents | `./scripts/install.sh --agents cursor,claude-code --scope both` |
| Dev + tests | `./scripts/install.sh --dev` |
| CLI only from Git | `./scripts/install.sh --pip-git --bin-link` |
| Editable (developers) | `uv pip install -e ".[dev]"` |

After `--bin-link`, keep `~/.local/bin` on your `PATH`. Agent paths live in [`agents/manifest.json`](agents/manifest.json).

<details>
<summary>Bootstrap environment variables</summary>

| Variable | Default | Meaning |
| --- | --- | --- |
| `REA_BOOK_INSTALL_DIR` | `~/.local/share/rea-book` | Clone location |
| `REA_BOOK_REPO` | `https://github.com/asimawdah/rea-book.git` | Git remote |
| `REA_BOOK_BRANCH` | `main` | Branch |
| `REA_BOOK_UPDATE` | `1` | Reuse the directory and `git pull` |
| `REA_BOOK_PIP_REV` | `main` | Tag or commit for `--pip-git` |

Windows bootstrap default: `%USERPROFILE%\.local\share\rea-book`.

</details>

<details>
<summary>Manual pip install from GitHub</summary>

```bash
python3 -m venv ~/.local/share/rea-book/venv
~/.local/share/rea-book/venv/bin/pip install "git+https://github.com/asimawdah/rea-book.git@main#egg=rea-book"
ln -sf ~/.local/share/rea-book/venv/bin/rea-book ~/.local/bin/rea-book
```

This installs the CLI and MCP server. Slash skills need a clone plus `./scripts/install.sh`.

</details>

<details>
<summary>Verify the install</summary>

```bash
rea-book doctor
rea-book info
```

</details>

---

## Quick start

```bash
rea-book analyze path/to/book.pdf --workspace ./mybook-workspace
rea-book outline ./mybook-workspace
rea-book rights ./mybook-workspace --authorized --note "I own this copy"
rea-book export ./mybook-workspace --format all
rea-book audit ./mybook-workspace
```

Outputs land in `<workspace>/export/`. If the review queue is non-empty, fix items with `rea-book review` before export.

**Claude Code** after agent install:

```text
/rea-book make a new book based on /path/to/book.pdf
```

---

## How it works

**Source → analyze → review → rights → export → audit.** The on-disk workspace keeps structure, assets, the review queue, and design choices. Import PDF, EPUB, DOCX, Markdown, HTML, or text; export HTML, Markdown, DOCX, or EPUB. The same steps run from the **`rea-book` CLI** and from **`rea_book_*` MCP tools**.

## Features

| | |
| --- | --- |
| **Import** | PDF, EPUB, DOCX, Markdown, HTML, plain text |
| **Structure** | Chapters, headings, lists, tables, footnotes, figures, page geometry |
| **Review** | Outline, flagged blocks, merge and split before export |
| **Design** | YAML presets, fonts, spacing, running heads |
| **Export** | Semantic HTML, Markdown project, DOCX, EPUB, audit report |
| **Study** | Summaries and review prompts when layout restoration is not the goal |
| **Agents** | Skill, `/rea-book` slash command, MCP, interactive installer |

## Rights-aware processing

| Mode | Use when |
| --- | --- |
| **Layout restoration** | You own the text or are authorized to transform it |
| **Study edition** | You need original summaries, notes, and concept maps |
| **Structure-only** | You need metadata and hierarchy without expressive text |

Full layout export requires `rea-book rights … --authorized`. The tool does not publish a substitute copy of a copyrighted book on its own.

## Stack

| Layer | Role |
| --- | --- |
| [`rea_book/`](rea_book/) | Extractors, structure, presets, rights, exporters, audit |
| **CLI** | `analyze` `outline` `review` `redesign` `rights` `study` `export` `audit` `doctor` `mcp` |
| **MCP** | `rea-book mcp` — stdio server for Cursor, Claude Code, and other hosts |

---

## AI agents

Your agent (skill or `/rea-book`) calls **`rea-book mcp`**, which runs the same workspace commands as the CLI.

After `./scripts/install.sh` (or `--agents …`):

- **Claude Code** — `/rea-book make a new book based on /path/to/book.pdf`
- **Cursor** — skill `rea-book` and the MCP entry in `.cursor/mcp.json`
- **Other hosts** — merge [`agents/mcp/rea-book.mcp.json`](agents/mcp/rea-book.mcp.json) and read [`agents/skills/rea-book/SKILL.md`](agents/skills/rea-book/SKILL.md)

More detail: [`agents/README.md`](agents/README.md).

## Roadmap

| Planned | Description |
| --- | --- |
| `apps/web` | Next.js UI on the same workspace model |
| `apps/api` | FastAPI jobs wrapping the CLI pipeline |
| `packages/shared` | Shared API types and contracts |

---

<p align="center">
  <sub><a href="https://github.com/asimawdah/rea-book">github.com/asimawdah/rea-book</a></sub>
</p>
#!/usr/bin/env bash
# Install REA Book (Python CLI + optional agent skills, slash command, MCP snippet).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${ROOT}/.venv"
PY="${PYTHON:-python3}"
INSTALL_DEV=0
INSTALL_AGENT=0
INSTALL_GLOBAL=0
PRINT_MCP=0
BIN_LINK=0
PIP_MODE=0
INTERACTIVE=0
NONINTERACTIVE=0
AGENTS_LIST=""
AGENT_SCOPE="project"
PIP_GIT_URL="${REA_BOOK_PIP_URL:-https://github.com/asimawdah/rea-book.git}"
PIP_REV="${REA_BOOK_PIP_REV:-main}"

usage() {
  cat <<EOF
Usage: $0 [options]

  --dev        Install with pytest (extras dev)
  --agent      Link Cursor/Claude skills, slash command, write .cursor/mcp.json
  --global     Copy skill + command to ~/.cursor and ~/.claude (user scope)
  --print-mcp  Print MCP JSON for manual merge into ~/.cursor/mcp.json or ~/.claude.json
  --bin-link   Symlink rea-book into ~/.local/bin (for remote/bootstrap installs)

  --pip-git    CLI-only: pip install from Git URL (no agent files).
  -y, --yes    Non-interactive: default agents (cursor,claude-code) project scope
  -i, --interactive  Force agent selection wizard (like npx skills)
  --agents LIST    Comma-separated agent ids (see agents/manifest.json)
  --scope SCOPE    project | global | both (with --agents)

Remote install (clone + this script):
  curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --bin-link
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dev) INSTALL_DEV=1 ;;
    --agent) INSTALL_AGENT=1 ;;
    --global) INSTALL_GLOBAL=1 ;;
    --print-mcp) PRINT_MCP=1 ;;
    --bin-link) BIN_LINK=1 ;;
    --pip-git) PIP_MODE=1 ;;
    -y|--yes) NONINTERACTIVE=1 ;;
    -i|--interactive) INTERACTIVE=1 ;;
    --agents) shift; AGENTS_LIST="${1:-}"; [[ -n "$AGENTS_LIST" ]] || { echo "--agents requires a list" >&2; exit 1; } ;;
    --scope) shift; AGENT_SCOPE="${1:-project}" ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
  shift
done

if [[ "$PIP_MODE" -eq 1 ]]; then
  PY="${PYTHON:-python3}"
  PIP_ROOT="${REA_BOOK_INSTALL_DIR:-${HOME}/.local/share/rea-book}"
  VENV="${PIP_ROOT}/venv"
  if ! command -v "$PY" >/dev/null 2>&1; then
    echo "error: $PY not found" >&2
    exit 1
  fi
  mkdir -p "$PIP_ROOT"
  if [[ ! -d "$VENV" ]]; then
    "$PY" -m venv "$VENV"
  fi
  SPEC="git+${PIP_GIT_URL}@${PIP_REV}"
  echo "Installing $SPEC into $VENV"
  if command -v uv >/dev/null 2>&1; then
    if [[ "$INSTALL_DEV" -eq 1 ]]; then
      uv pip install "rea-book[dev] @ ${SPEC}" --python "$VENV/bin/python"
    else
      uv pip install "rea-book @ ${SPEC}" --python "$VENV/bin/python"
    fi
  else
    "$VENV/bin/python" -m pip install -U pip wheel
    if [[ "$INSTALL_DEV" -eq 1 ]]; then
      "$VENV/bin/python" -m pip install "${SPEC}#egg=rea-book[dev]"
    else
      "$VENV/bin/python" -m pip install "${SPEC}#egg=rea-book"
    fi
  fi
  REA_BOOK="$VENV/bin/rea-book"
  if [[ "$BIN_LINK" -eq 1 ]]; then
    mkdir -p "${HOME}/.local/bin"
    ln -sfn "$REA_BOOK" "${HOME}/.local/bin/rea-book"
    echo "Linked ${HOME}/.local/bin/rea-book"
  fi
  echo "CLI-only install done. For /rea-book skills use clone + --agent, or bootstrap.sh -- --agent"
  "$REA_BOOK" doctor || true
  exit 0
fi

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "error: $PY not found (need Python 3.10+)" >&2
  exit 1
fi

if [[ ! -d "$VENV" ]]; then
  echo "Creating venv at $VENV"
  "$PY" -m venv "$VENV"
fi

if ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  "$VENV/bin/python" -m ensurepip --upgrade >/dev/null 2>&1 || true
fi

PIP=("$VENV/bin/python" -m pip)
if command -v uv >/dev/null 2>&1; then
  echo "Installing package (uv)..."
  if [[ "$INSTALL_DEV" -eq 1 ]]; then
    uv pip install -e "${ROOT}[dev]" --python "$VENV/bin/python"
  else
    uv pip install -e "$ROOT" --python "$VENV/bin/python"
  fi
else
  echo "Installing package (pip)..."
  "${PIP[@]}" install -U pip wheel
  if [[ "$INSTALL_DEV" -eq 1 ]]; then
    "${PIP[@]}" install -e "${ROOT}[dev]"
  else
    "${PIP[@]}" install -e "$ROOT"
  fi
fi

REA_BOOK="$VENV/bin/rea-book"
if [[ ! -x "$REA_BOOK" ]]; then
  echo "error: rea-book entry point missing after install" >&2
  exit 1
fi

echo "Running doctor..."
"$REA_BOOK" doctor || true

# shellcheck source=install-agents-lib.sh
source "${ROOT}/scripts/install-agents-lib.sh"

if [[ "$PRINT_MCP" -eq 1 ]]; then
  cat <<EOF
{
  "mcpServers": {
    "rea-book": { "command": "$REA_BOOK", "args": ["mcp"] }
  }
}
EOF
  exit 0
fi

# Agent installation (interactive by default on a TTY).
RUN_WIZARD=0
if [[ "$INTERACTIVE" -eq 1 ]]; then
  RUN_WIZARD=1
elif [[ -n "$AGENTS_LIST" ]] || [[ "$INSTALL_AGENT" -eq 1 ]]; then
  RUN_WIZARD=0
elif [[ -t 0 ]]; then
  RUN_WIZARD=1
fi

if [[ "$INSTALL_GLOBAL" -eq 1 ]] && [[ -z "$AGENTS_LIST" ]] && [[ "$RUN_WIZARD" -eq 0 ]]; then
  AGENT_SCOPE="both"
fi

if [[ "$RUN_WIZARD" -eq 1 ]]; then
  if [[ "$INSTALL_DEV" -eq 0 ]]; then
    read -r -p "Install dev dependencies (pytest)? [y/N]: " dev_pick
    if [[ "${dev_pick,,}" == "y" ]]; then
      if command -v uv >/dev/null 2>&1; then
        uv pip install -e "${ROOT}[dev]" --python "$VENV/bin/python"
      else
        "${PIP[@]}" install -e "${ROOT}[dev]"
      fi
    fi
  fi
  if [[ "$BIN_LINK" -eq 0 ]]; then
    read -r -p "Add rea-book to ~/.local/bin? [Y/n]: " bin_pick
    [[ "${bin_pick,,}" != "n" ]] && BIN_LINK=1
  fi
  run_interactive_wizard
elif [[ -n "$AGENTS_LIST" ]]; then
  apply_agents_noninteractive "$AGENTS_LIST" "$AGENT_SCOPE"
elif [[ "$INSTALL_AGENT" -eq 1 ]]; then
  scope="project"
  [[ "$INSTALL_GLOBAL" -eq 1 ]] && scope="both"
  apply_agents_noninteractive "cursor,claude-code" "$scope"
fi

if [[ "$BIN_LINK" -eq 1 ]]; then
  mkdir -p "${HOME}/.local/bin"
  ln -sfn "$REA_BOOK" "${HOME}/.local/bin/rea-book"
  echo "Linked ${HOME}/.local/bin/rea-book (ensure ~/.local/bin is on your PATH)"
fi

cat <<EOF

REA Book installed.

  CLI:  $REA_BOOK
  MCP:  $REA_BOOK mcp

Agent setup:
  ./scripts/install.sh -i               # interactive agent picker (like npx skills)
  ./scripts/install.sh --agents cursor,claude-code --scope project

Claude Code example:
  /rea-book make a new book based on /path/to/book.pdf

Docs: ${ROOT}/agents/README.md

EOF
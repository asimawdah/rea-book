#!/usr/bin/env bash
# Remote bootstrap: clone or download REA Book, then run scripts/install.sh.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --agent
#   curl -fsSL .../bootstrap.sh | bash -s -- --dev --agent --global
set -euo pipefail

REPO="${REA_BOOK_REPO:-https://github.com/asimawdah/rea-book.git}"
BRANCH="${REA_BOOK_BRANCH:-main}"
INSTALL_DIR="${REA_BOOK_INSTALL_DIR:-${HOME}/.local/share/rea-book}"
UPDATE="${REA_BOOK_UPDATE:-1}"

usage() {
  cat <<EOF
REA Book bootstrap — installs into: ${INSTALL_DIR}

Environment:
  REA_BOOK_REPO         Git URL (default: ${REPO})
  REA_BOOK_BRANCH       Branch (default: ${BRANCH})
  REA_BOOK_INSTALL_DIR  Clone directory (default: ~/.local/share/rea-book)
  REA_BOOK_UPDATE       1 = git pull / re-download if dir exists (default: 1)

Pass-through flags go to scripts/install.sh:
  --dev --agent --global --print-mcp --bin-link

Examples:
  curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --agent --bin-link
EOF
}

if [[ "${1:-}" == "-h" ]] || [[ "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

INSTALL_ARGS=()
if [[ "${1:-}" == "--" ]]; then
  shift
fi
while [[ $# -gt 0 ]]; do
  INSTALL_ARGS+=("$1")
  shift
done

mkdir -p "$(dirname "$INSTALL_DIR")"

fetch_with_git() {
  if [[ -d "$INSTALL_DIR/.git" ]]; then
    if [[ "$UPDATE" == "1" ]]; then
      echo "Updating existing clone in $INSTALL_DIR"
      git -C "$INSTALL_DIR" fetch origin "$BRANCH"
      git -C "$INSTALL_DIR" checkout "$BRANCH"
      git -C "$INSTALL_DIR" pull --ff-only origin "$BRANCH" || true
    else
      echo "Using existing clone in $INSTALL_DIR"
    fi
    return 0
  fi
  if [[ -e "$INSTALL_DIR" ]]; then
    echo "error: $INSTALL_DIR exists and is not a git repository" >&2
    exit 1
  fi
  echo "Cloning $REPO (branch $BRANCH) -> $INSTALL_DIR"
  git clone --depth 1 --branch "$BRANCH" "$REPO" "$INSTALL_DIR"
}

fetch_with_archive() {
  local tmp archive="rea-book-${BRANCH}.tar.gz"
  local slug
  slug="$(echo "$REPO" | sed -E 's#.*github.com[:/](.+/.+)\.git$#\1#')"
  local url="https://github.com/${slug}/archive/refs/heads/${BRANCH}.tar.gz"
  if [[ -d "$INSTALL_DIR" ]] && [[ "$UPDATE" != "1" ]]; then
    echo "Using existing directory $INSTALL_DIR"
    return 0
  fi
  if ! command -v curl >/dev/null 2>&1; then
    echo "error: curl required when git is unavailable" >&2
    exit 1
  fi
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  echo "Downloading $url"
  curl -fsSL "$url" -o "$tmp/$archive"
  tar -xzf "$tmp/$archive" -C "$tmp"
  rm -rf "$INSTALL_DIR"
  mv "$tmp/rea-book-${BRANCH}" "$INSTALL_DIR"
}

if command -v git >/dev/null 2>&1; then
  fetch_with_git
else
  echo "git not found; falling back to GitHub source archive"
  fetch_with_archive
fi

if [[ ! -f "$INSTALL_DIR/scripts/install.sh" ]]; then
  echo "error: install.sh missing in $INSTALL_DIR" >&2
  exit 1
fi

chmod +x "$INSTALL_DIR/scripts/install.sh"
exec "$INSTALL_DIR/scripts/install.sh" "${INSTALL_ARGS[@]}"
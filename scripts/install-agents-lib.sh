# shellcheck shell=bash
# Agent install helpers — source from install.sh (do not execute directly).

install_agent_scope() {
  local agent_id="$1" scope="$2" rea_book_cmd="$3" use_copy="${4:-0}"
  "$ROOT/.venv/bin/python" - <<'PY' "$ROOT/agents/manifest.json" "$agent_id" "$scope" "$ROOT" "$rea_book_cmd" "$use_copy"
import json, os, shutil, subprocess, sys
from pathlib import Path

manifest_path, agent_id, scope, root_s, rea_book, use_copy_s = sys.argv[1:7]
use_copy = use_copy_s == "1"
root = Path(root_s)
data = json.load(open(manifest_path, encoding="utf-8"))
agent = next((a for a in data["agents"] if a["id"] == agent_id), None)
if not agent:
    raise SystemExit(f"unknown agent: {agent_id}")
cfg = (agent.get("scopes") or {}).get(scope)
if not cfg:
    raise SystemExit(f"no scope {scope} for {agent_id}")

skill_src = root / "agents/skills/rea-book"
cmd_src = root / "agents/commands/rea-book.md"

def expand(p: str) -> Path:
    return Path(os.path.expanduser(p))

def place(src: Path, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() or dest.is_symlink():
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    if use_copy:
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dest)
        print(f"Copied {dest}")
        return
    try:
        dest.symlink_to(src.resolve())
        print(f"Linked {dest} -> {src}")
    except OSError:
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dest)
        print(f"Copied {dest} (symlink unavailable)")

if cfg.get("skill_dir"):
    dest = expand(cfg["skill_dir"]) if cfg["skill_dir"].startswith("~") else root / cfg["skill_dir"]
    place(skill_src, dest)
if cfg.get("command_file"):
    dest = expand(cfg["command_file"]) if str(cfg["command_file"]).startswith("~") else root / cfg["command_file"]
    place(cmd_src, dest)
mcp = cfg.get("mcp")
if mcp and mcp.get("file"):
    mcp_path = expand(mcp["file"]) if mcp["file"].startswith("~") else root / mcp["file"]
    fmt = mcp.get("format", "cursor")
    subprocess.run(
        [str(root / ".venv/bin/python"), str(root / "scripts/merge_mcp.py"), str(mcp_path),
         "--command", rea_book, "--format", fmt],
        check=False,
    )
PY
}

manifest_agent_ids() {
  "$ROOT/.venv/bin/python" - <<'PY' "$ROOT/agents/manifest.json"
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
for i, a in enumerate(data.get("agents") or [], start=1):
    print(f"{i}\t{a['id']}\t{a['label']}\t{a.get('description','')}")
PY
}

manifest_npx_repo() {
  "$ROOT/.venv/bin/python" - <<'PY' "$ROOT/agents/manifest.json"
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8")).get("npx_skills_repo", "asimawdah/rea-book"))
PY
}

try_npx_skills_install() {
  local agent_id="$1" scope_flag="$2"
  command -v npx >/dev/null 2>&1 || return 1
  local repo scope_args=()
  repo="$(manifest_npx_repo)"
  [[ "$scope_flag" == "global" ]] && scope_args=(--global)
  echo "Trying: npx -y skills add $repo --agent $agent_id --skill rea-book ${scope_args[*]} --yes"
  npx -y skills add "$repo" --agent "$agent_id" --skill rea-book "${scope_args[@]}" --yes 2>/dev/null
}

print_agent_menu() {
  echo ""
  echo "╔══════════════════════════════════════════════════════════════╗"
  echo "║  REA Book — choose AI agents (like: npx skills add …)        ║"
  echo "╚══════════════════════════════════════════════════════════════╝"
  echo ""
  manifest_agent_ids | while IFS=$'\t' read -r num id label desc; do
    printf "  %2s) %-14s  %s\n   %s\n" "$num" "$label ($id)" "$desc"
  done
  echo ""
  echo "  a) All agents listed above"
  echo "  s) Skip (CLI only)"
  echo ""
}

run_interactive_wizard() {
  local pick scope_pick npx_yes mcp_yes npx_ok aid npx_agent
  SELECTED_AGENTS=()

  print_agent_menu
  read -r -p "Select agents [1,2 / cursor,claude-code / a / s]: " pick
  pick="$(echo "$pick" | tr -d ' ')"
  if [[ "$pick" == "s" ]] || [[ -z "$pick" ]]; then
    return 0
  fi
  if [[ "$pick" == "a" ]]; then
    while IFS=$'\t' read -r _ id _ _; do SELECTED_AGENTS+=("$id"); done < <(manifest_agent_ids)
  else
    IFS=',' read -ra parts <<<"$pick"
    for part in "${parts[@]}"; do
      if [[ "$part" =~ ^[0-9]+$ ]]; then
        id="$(manifest_agent_ids | awk -F'\t' -v n="$part" '$1==n {print $2; exit}')"
        [[ -n "$id" ]] && SELECTED_AGENTS+=("$id")
      else
        SELECTED_AGENTS+=("$part")
      fi
    done
  fi
  if [[ ${#SELECTED_AGENTS[@]} -eq 0 ]]; then
    echo "No agents selected; skipping."
    return 0
  fi

  echo ""
  echo "Install scope:"
  echo "  1) This project only"
  echo "  2) Global (all projects)"
  echo "  3) Both"
  read -r -p "Choice [1]: " scope_pick
  scope_pick="${scope_pick:-1}"
  AGENT_SCOPE="project"
  case "$scope_pick" in
    2) AGENT_SCOPE="global" ;;
    3) AGENT_SCOPE="both" ;;
  esac

  USE_NPX=0
  if command -v npx >/dev/null 2>&1; then
    read -r -p "Try npx skills CLI first? [Y/n]: " npx_yes
    [[ "${npx_yes,,}" != "n" ]] && USE_NPX=1
  fi

  for aid in "${SELECTED_AGENTS[@]}"; do
    echo ""
    echo "==> $aid"
    npx_ok=0
  if [[ "$USE_NPX" -eq 1 ]]; then
      npx_agent="$aid"
      if [[ "$AGENT_SCOPE" == "global" ]] || [[ "$AGENT_SCOPE" == "both" ]]; then
        try_npx_skills_install "$npx_agent" global && npx_ok=1
      fi
      if [[ "$npx_ok" -eq 0 ]] && [[ "$AGENT_SCOPE" != "global" ]]; then
        try_npx_skills_install "$npx_agent" project && npx_ok=1
      fi
    fi
    if [[ "$npx_ok" -eq 1 ]]; then
      echo "Installed via npx skills."
      continue
    fi
    if [[ "$AGENT_SCOPE" == "project" ]] || [[ "$AGENT_SCOPE" == "both" ]]; then
      install_agent_scope "$aid" project "$REA_BOOK" 0
    fi
    if [[ "$AGENT_SCOPE" == "global" ]] || [[ "$AGENT_SCOPE" == "both" ]]; then
      install_agent_scope "$aid" global "$REA_BOOK" 0
    fi
  done
}

apply_agents_noninteractive() {
  local list="$1" scope="$2"
  IFS=',' read -ra ids <<<"$list"
  for aid in "${ids[@]}"; do
    aid="$(echo "$aid" | xargs)"
    [[ -z "$aid" ]] && continue
    if [[ "$scope" == "global" ]] || [[ "$scope" == "both" ]]; then
      install_agent_scope "$aid" global "$REA_BOOK" 0
    fi
    if [[ "$scope" == "project" ]] || [[ "$scope" == "both" ]]; then
      install_agent_scope "$aid" project "$REA_BOOK" 0
    fi
  done
}
#!/usr/bin/env python3
"""Merge REA Book MCP server entry into an agent MCP config file."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def rea_book_server(command: str, fmt: str) -> dict[str, Any]:
    if fmt == "vscode":
        return {"type": "stdio", "command": command, "args": ["mcp"]}
    return {"command": command, "args": ["mcp"]}


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a JSON object")
    return data


def merge_into(data: dict[str, Any], server: dict[str, Any], fmt: str) -> dict[str, Any]:
    out = dict(data)
    if fmt == "vscode":
        mcp = out.setdefault("mcp", {})
        if not isinstance(mcp, dict):
            mcp = {}
            out["mcp"] = mcp
        servers = mcp.setdefault("servers", {})
        if not isinstance(servers, dict):
            servers = {}
            mcp["servers"] = servers
        servers["rea-book"] = server
        return out
    servers = out.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        servers = {}
        out["mcpServers"] = servers
    servers["rea-book"] = server
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge rea-book MCP config")
    parser.add_argument("config_file", help="Path to mcp.json (created if missing)")
    parser.add_argument("--command", required=True, help="Path to rea-book executable")
    parser.add_argument(
        "--format",
        choices=("cursor", "vscode"),
        default="cursor",
        help="cursor = mcpServers; vscode = mcp.servers with type stdio",
    )
    args = parser.parse_args()
    path = Path(args.config_file).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = load_json(path)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    merged = merge_into(data, rea_book_server(args.command, args.format), args.format)
    path.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(str(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
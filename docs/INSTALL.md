# Installing REA Book

Repository: [github.com/asimawdah/rea-book](https://github.com/asimawdah/rea-book)

Python **3.10+** required.

### Interactive agent picker (like `npx skills`)

On Linux/macOS, run `./scripts/install.sh` in a terminal — you will see a numbered list of agents (Cursor, Claude Code, Copilot, Windsurf, …) and choose scope (project / global / both). Optional: install via `npx skills add` when Node is installed.

```bash
./scripts/install.sh -i          # force wizard
./scripts/install.sh             # wizard on interactive TTY
./scripts/install.sh --agents cursor,windsurf --scope both
```

Windows: `.\scripts\install.ps1` (same menu in PowerShell).

Agent definitions: `agents/manifest.json`.

---

## 1. Direct install from URL (no manual clone)

Downloads the latest `main` via `bootstrap.sh`, installs under `~/.local/share/rea-book` by default, then runs `install.sh`.

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --agent --bin-link
```

With dev dependencies and global agent skill (all projects):

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --dev --agent --global --bin-link
```

Optional environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `REA_BOOK_INSTALL_DIR` | `~/.local/share/rea-book` | Where the repo is cloned |
| `REA_BOOK_REPO` | `https://github.com/asimawdah/rea-book.git` | Git remote |
| `REA_BOOK_BRANCH` | `main` | Branch to install |
| `REA_BOOK_UPDATE` | `1` | Re-use directory and `git pull` when possible |

After `--bin-link`, add to your shell profile if needed:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

---

## 2. Clone from GitHub (full repo + agents)

```bash
git clone https://github.com/asimawdah/rea-book.git
cd rea-book
chmod +x scripts/install.sh
./scripts/install.sh --dev --agent
```

Fork or private repo:

```bash
git clone git@github.com:YOU/rea-book.git
cd rea-book
./scripts/install.sh --agent
```

---

## 3. Pip install from GitHub (CLI + MCP only)

Installs the package from Git without keeping a full working tree. **Does not** install `/rea-book` slash skills unless you also clone and use `--agent`, or run bootstrap.

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/install.sh | bash -s -- --pip-git --bin-link
```

Or from a local clone:

```bash
./scripts/install.sh --pip-git --bin-link
```

One-liner with `pip` (same result, manual venv):

```bash
python3 -m venv ~/.local/share/rea-book/venv
~/.local/share/rea-book/venv/bin/pip install "git+https://github.com/asimawdah/rea-book.git@main#egg=rea-book"
ln -sf ~/.local/share/rea-book/venv/bin/rea-book ~/.local/bin/rea-book
```

Pin a tag or commit:

```bash
REA_BOOK_PIP_REV=v0.1.0 ./scripts/install.sh --pip-git --bin-link
```

---

## 4. Editable install (developers)

You already have the repo checked out:

```bash
python3 -m venv .venv && source .venv/bin/activate
uv pip install -e ".[dev]"
rea-book doctor
pytest
```

---

## 5. Windows (PowerShell)

**From URL:**

```powershell
irm https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.ps1 | iex
```

**Already cloned:**

```powershell
cd rea-book
.\scripts\install.ps1 -Dev -BinLink
.\scripts\install.ps1 -Agents cursor,claude-code -Scope project
```

Install directory for remote bootstrap (default `%USERPROFILE%\.local\share\rea-book`).

---

## 6. Verify

```bash
rea-book doctor
rea-book info
```

MCP (agents): point your host at `rea-book mcp` — see [agents/README.md](../agents/README.md).

---

# التثبيت (عربي)

## اختيار الوكلاء (مثل npx skills)

```bash
./scripts/install.sh
```

اختر أرقام الوكلاء (مثلاً `1,2` لـ Cursor و Claude Code)، ثم النطاق: مشروع / عام / الاثنين.

**ويندوز:**

```powershell
irm https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.ps1 | iex
```

## من رابط مباشر

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/bootstrap.sh | bash -s -- --agent --bin-link
```

## تنزيل من GitHub

```bash
git clone https://github.com/asimawdah/rea-book.git
cd rea-book
./scripts/install.sh --dev --agent
```

## pip من GitHub (سطر أوامر فقط)

```bash
curl -fsSL https://raw.githubusercontent.com/asimawdah/rea-book/main/scripts/install.sh | bash -s -- --pip-git --bin-link
```

لتفعيل أمر `/rea-book` في Claude Code أو مهارة Cursor، استخدم **bootstrap** أو **clone** مع `--agent` (أو `--global`).
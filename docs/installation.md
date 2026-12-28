# Installation

This guide takes you from nothing to a running Fiskal. It works on Linux,
macOS and Windows. Spanish: [Instalación](installation.es.md).

## Prerequisites

You need three tools: git, Python 3.12 or newer, and uv. Open a terminal
(on Windows, PowerShell) and check each one:

```bash
git --version
python3 --version   # on Windows: python --version
uv --version
```

Each command prints a version. If one fails, install that tool:

- **git**: <https://git-scm.com/downloads>
- **Python 3.12+**: <https://www.python.org/downloads/>. On Windows, tick
  "Add python.exe to PATH" in the installer.
- **uv**: <https://docs.astral.sh/uv/getting-started/installation/>
  - Linux and macOS: `curl -LsSf https://astral.sh/uv/install.sh | sh`
  - Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

Close and reopen the terminal after installing, then check again.

## Install

1. Download Fiskal:

   ```bash
   git clone https://github.com/Ibizus/fiskal.git
   cd fiskal
   ```

2. Install it. This needs the internet and takes a minute:

   ```bash
   uv sync
   ```

## Start

In the `fiskal` folder, run (same command on every system):

```bash
uv run streamlit run src/fiskal/ui/launcher.py
```

Your browser opens on Fiskal. If it does not, open the address yourself:
normally <http://localhost:8501>. If that port is busy, Streamlit uses the next
free one (8502 and up) and still opens the browser. The terminal does not print
the address.

To stop, press `Ctrl+C` in the terminal.

To start again later, open a terminal, `cd fiskal`, and run the start command.

## Next

Read the [User guide](usage.md) ([Spanish](usage.es.md)). Your data stays on
your computer. See [Local profile directory](profile-directory.md).

# Install

Part of litwik's documentation; the short introduction is the [README](../README.md).

## The download (Windows and Linux, x86-64)

No release is published yet. Until one is, install from a checkout (below); this is what the download will be.

One file, in two kinds: `cu128` for a computer with an NVIDIA graphics card (CUDA 12.8: a driver that `nvidia-smi`
shows as CUDA 12.8 or later), `cpu` for any other. The search then runs on the processor, which is slower (a reranked
search takes seconds rather than a fraction of one).

| System | File |
|---|---|
| Windows | `litwik-<version>-x86_64-pc-windows-msvc-cu128.exe` or `...-cpu.exe` |
| Linux | `litwik-<version>-x86_64-unknown-linux-gnu-cu128` or `...-cpu` (`chmod +x` it; `~/.local/bin/litwik` is a good place) |

- **First run.** It installs Python 3.12, litwik and every package it needs, at the versions litwik was tested with,
  into a folder of its own under your user's data folder (`PYAPP_INSTALL_DIR_LITWIK` moves it): about 1 GB with
  `cpu`, about 5 GB with `cu128`. Started with nothing after it (a double click), it opens the app;
  with arguments it is the `litwik` command (`litwik doctor`, `litwik new ...`).
- **The search models** (3.4 GB) are downloaded when the app first starts with a wiki, with the progress at the foot
  of its rail. From then on nothing is asked of Hugging Face.
- **`litwik doctor`** says whether everything is there, and builds and searches a small wiki in a temp folder.
- **Updates.** The download does not update itself. A newer release is a newer file: run it, and it installs beside
  the old one (each release pins its own packages). To take an installation away, delete its folder:
  `%LOCALAPPDATA%\pyapp\data\litwik` on Windows, `~/.local/share/pyapp/litwik` on Linux. Wikis, `~/.litwik` and the
  model caches stay where they are.
- **Windows Smart App Control** blocks programs that are not signed. A launcher built without a code-signing
  certificate, and the Python build it downloads, are refused where it is on (Windows Security, App & browser
  control). Releases are not signed yet.

What the release is made of, and how to build it (CI does it, `.github/workflows/ci.yml`, when it is started by hand
under Actions on GitHub or a tag `v*` is pushed; it does not run on every push to main):
`packaging/locked_wheel.py` builds the wheel with the app inside and every package pinned to `uv.lock`;
`packaging/pyapp.py` compiles a [PyApp](https://ofek.dev/pyapp/) launcher around it for one variant (needs Rust).

## Other programs (each needed for one feature only)

| Program | For | Windows | Debian, Ubuntu |
|---|---|---|---|
| Poppler (`pdftotext`, `pdfimages`) | papers read from a PDF, figures out of a PDF, PDF supplements | `winget install oschwartz10612.Poppler` | `sudo apt install poppler-utils` |
| antiword | `.doc` supplements | (none packaged) | `sudo apt install antiword` |
| Pandoc | citation styles in an export | pandoc.org | `sudo apt install pandoc` |
| Claude Code | only for Claude on your own Claude plan (Claude with an API key needs none) | code.claude.com/docs/en/setup | `curl -fsSL https://claude.ai/install.sh \| bash` |
| Microsoft Word | PDF export and tracked-change revisions | Office | not available: both stay greyed out |

`litwik doctor` and the app's setup list (Build) show which are found.

## From a checkout (development)

With [uv](https://docs.astral.sh/uv/), which brings Python 3.12 and the locked packages:

```
uv sync --extra cu128          # or --extra cpu
cd web && npm ci && npm run build && cd ..    # Node.js 20.19 or later; the app goes into src/litwik/web
uv run litwik doctor
python tests/run_portable.py   # with the environment's Python: the tests that need no private wiki
```

`uv.lock` holds the tested environment (Python 3.12, torch 2.11, sentence-transformers 6.3, transformers 5.23, and
the rest). `pip install -e .` also works in any Python 3.12 or later whose SQLite can load extensions, with PyTorch
installed first from pytorch.org's index for a CUDA build. The models are loaded at a fixed commit
(`config.MODEL_REVISIONS`), so every install embeds alike. `LITWIK_DEVICE` (cpu, cuda, cuda:1) overrides where they run.

## Linux

- **Python.** The download brings its own. A checkout needs a Python whose SQLite can load extensions: uv's,
  the distribution's on Debian and Ubuntu, or python.org's. pyenv's default build cannot, and every database open
  fails (`litwik doctor` says so).
- **Programs.** `sudo apt install poppler-utils antiword pandoc` (Fedora: `sudo dnf install poppler-utils antiword pandoc`).
  Supplements are read with Poppler's `pdftotext` on Linux and with Git for Windows' Xpdf on Windows (`parse.py`); a
  wiki built on one and rebuilt on the other may number some supplement passages differently.
- **Graphics card.** NVIDIA's driver; the `cu128` download brings CUDA itself.
- **Claude Code**, only for Claude on your own Claude plan. `curl -fsSL https://claude.ai/install.sh | bash`, or the
  apt, dnf or apk packages (code.claude.com/docs/en/setup). Sign in once with `claude auth login`, in a terminal of
  your own: the app shows the command and starts no sign-in. Claude with an API key needs no Claude Code.
- **The service at login.** `examples/linux/litwik.service` is a systemd user unit for `litwik service`:
  `cp examples/linux/litwik.service ~/.config/systemd/user/ && systemctl --user enable --now litwik.service`.

## The weekly run on Linux (or without Claude desktop)

On Windows the weekly run is a Claude desktop scheduled task. Elsewhere a timer starts Claude Code without a window
(`claude -p`) in the wiki's folder, on a prompt kept in that folder:

1. Copy `examples/linux/weekly-run.md` into the wiki's folder (or put your Claude desktop task's prompt there).
2. Copy `examples/linux/litwik-weekly.service` and `litwik-weekly.timer` to `~/.config/systemd/user/`, set
   `WorkingDirectory` to the wiki's folder, then `systemctl --user enable --now litwik-weekly.timer`.
   `loginctl enable-linger "$USER"` lets it run while nobody is logged in.
3. Or, with cron instead: `crontab -e` and
   `0 7 * * 0 cd "$HOME/Wikis/mywiki" && claude -p "$(cat weekly-run.md)" --permission-mode dontAsk >> "$HOME/.litwik/weekly-run.log" 2>&1`

Nobody is there to answer a permission question, so the run uses `--permission-mode dontAsk`: only what the wiki's
`.claude/settings.json` allows runs (the litwik command, the workflow tool, edits in the wiki), and anything else is
refused instead of waiting. `claude -p` uses the Claude Code sign-in; when `ANTHROPIC_API_KEY` is set it always
uses that key instead, billed to the API account. The run exits non-zero when it fails, which systemd records
(`journalctl --user -u litwik-weekly`).

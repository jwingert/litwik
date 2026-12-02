# Install

Part of litwik's documentation; the short introduction is the [README](../README.md).

## The download (Windows and Linux, x86-64)

No release is published yet. Until one is, install from a checkout (below); this is what the download will be.

One file, in three kinds: `cu128` for a computer with an NVIDIA graphics card of the RTX 20xx generation or newer
(capability 7.5 or newer; CUDA 12.8: a driver that `nvidia-smi` shows as CUDA 12.8 or later), `cu126` for an older
NVIDIA card (GTX 9xx and 10xx, capability 5.0 to 6.1, whose kernels the cu128 builds no longer carry; PyTorch keeps
them in cu126 up to 2.14), `cpu` for any other. The search then runs on the processor, which is slower (a reranked
search takes seconds rather than a fraction of one). `nvidia-smi --query-gpu=name,compute_cap --format=csv` shows a
card's capability, and `litwik doctor` names the kind that fits it.

| System | File |
|---|---|
| Windows | `litwik-<version>-x86_64-pc-windows-msvc-cu128.exe`, `...-cu126.exe` or `...-cpu.exe` |
| Linux | `litwik-<version>-x86_64-unknown-linux-gnu-cu128`, `...-cu126` or `...-cpu` (`chmod +x` it; `~/.local/bin/litwik` is a good place) |

- **First run.** It installs Python 3.12, litwik and every package it needs, at the versions litwik was tested with,
  into a folder of its own under your user's data folder (`PYAPP_INSTALL_DIR_LITWIK` moves it): about 1 GB with
  `cpu`, about 5 GB with `cu128` or `cu126`. Started with nothing after it (a double click), it opens the app;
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
| Xpdf 4 (`pdftotext`) | PDF supplements, read as every builder has read them | fetched by litwik on first need (or `litwik get-xpdf`; Git for Windows' copy also counts) | fetched by litwik on first need (or `litwik get-xpdf`) |
| antiword | `.doc` supplements | (none packaged) | `sudo apt install antiword` |
| Pandoc | citation styles in an export | pandoc.org | `sudo apt install pandoc` |
| Claude Code | only for Claude on your own Claude plan (Claude with an API key needs none) | code.claude.com/docs/en/setup | `curl -fsSL https://claude.ai/install.sh \| bash` |
| Microsoft Word | PDF export and tracked-change revisions | Office | not available: both stay greyed out |

`litwik doctor` and the app's setup list (Build) show which are found.

**Xpdf 4.** PDF supplements are read with Xpdf 4's `pdftotext`: it made every supplement passage indexed so far, and
Poppler's program of the same name lays the text out otherwise, so the claims citing those passages would lose their
words. litwik fetches it by itself, as it fetches the search models: the first time it needs Xpdf (`litwik doctor`,
or a build that reads a PDF supplement) and finds none, it downloads Xpdf 4.06's command-line tools for this computer
from xpdfreader.com, checks the archive against the SHA-256 pinned in litwik (`get_xpdf.py`, taken from copies whose
GPG signature by Xpdf's key was checked), and installs them, with Xpdf's GPL license files, into
`~/.litwik/programs/xpdf` (`LITWIK_HOME` moves it). One line says it did and from where. A download that fails (no
network, a file that does not match the pin, no build for this computer) installs nothing and leaves nothing
behind; a build then goes on as without Xpdf: an indexed paper whose supplements Xpdf read is kept as it was, with
the reason.

- `LITWIK_NO_DOWNLOADS=1` turns this off (offline or locked-down machines), and so does `HF_HUB_OFFLINE=1`, as for
  the models. `litwik doctor` then names the command.
- `litwik get-xpdf` does the same by hand, for scripted installs; running it again does nothing, `--force` installs
  again. `LITWIK_XPDF` (a `pdftotext`, or its folder) names another copy and comes first.
- Xpdf is GPL and is not part of litwik's repository: litwik carries only where to fetch it and its hash.
- Xpdf has no build for Linux or Windows on ARM: there new papers' supplements are read with Poppler's.
- Do not install Xpdf system-wide (`sudo`, `/usr/local/bin`, a distribution's `xpdf` package): its programs have
  Poppler's names, and the first `pdftotext`, `pdfimages` and `pdfinfo` on PATH must stay Poppler's, which litwik
  uses for papers (`-bbox-layout`) and figures.

## From a checkout (development)

With [uv](https://docs.astral.sh/uv/), which brings Python 3.12 and the locked packages:

```
uv sync --extra cu128          # or --extra cu126 (GTX 9xx, 10xx), or --extra cpu
cd web && npm ci && npm run build && cd ..    # Node.js 20.19 or later; the app goes into src/litwik/web
# (cd web && npm test)         # the app's tests: Node.js 22 or later (vitest and jsdom need it)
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
  Xpdf 4, which reads PDF supplements, is fetched by litwik into its own folder (above); a system-wide Xpdf would
  hide Poppler's programs. Without Xpdf, new papers' supplements are read with Poppler's `pdftotext` and stay read with it.
- **Graphics card.** NVIDIA's driver; the `cu128` and `cu126` downloads bring CUDA themselves. A GTX 9xx or 10xx
  needs `cu126`: with `cu128` PyTorch sees the card but has no kernels for it, and litwik runs the models on the
  processor (it says so once, and `litwik doctor` names the fix).
- **Claude Code**, only for Claude on your own Claude plan. `curl -fsSL https://claude.ai/install.sh | bash`, or the
  apt, dnf or apk packages (code.claude.com/docs/en/setup). Sign in once with `claude auth login`, in a terminal of
  your own: the app shows the command and starts no sign-in. Claude with an API key needs no Claude Code.
- **A launcher in the menu.** `litwik desktop` puts litwik in the desktop's menu and on the Desktop (KDE, GNOME and
  others that follow the freedesktop menu). A click starts the service in the background when it is not running
  (its output goes to `~/.litwik/service.log`) and opens the app; there is nothing to type, and the token never
  shows on a command line ([The local service](service.md#only-its-owner)). The launcher runs the Python that ran
  `litwik desktop`, so run it with the litwik it should use, for instance the `cu126` one on a GTX 9xx or 10xx.
  It also links `~/.local/bin/litwik` to that environment's `litwik`, so a terminal finds the command (a program
  already there, such as the download, is left alone; `--no-command` skips it). `litwik desktop --remove` takes both away.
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

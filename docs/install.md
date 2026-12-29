# Install

Part of litwik's documentation; the short introduction is the [README](../README.md).

## The download (Windows and Linux, x86-64)

No release is published yet. Until one is, install from a checkout (below); this is what the download will be.

### The installers

One installer for each system. Each installs litwik for your user only (no sudo, no administrator), downloads the
search models and puts litwik in the menu.

| System | File |
|---|---|
| Linux | `litwik-<version>-linux-x86_64-setup.run`: `bash litwik-<version>-linux-x86_64-setup.run` (or `chmod +x` it and run it) |
| Windows | `litwik-<version>-windows-x86_64-setup.exe`: double-click it |

- **What it asks.** Three things: the folder for the litwik program, the folder for the search models (3.4 GB) and
  the PyTorch build. Linux also asks for the folder of the `litwik` command. On Linux it asks with dialogs on a
  desktop (zenity), else in the terminal.

  | | Linux default | Windows default |
  |---|---|---|
  | Program | `~/.local/share/litwik/program` | `%LOCALAPPDATA%\Programs\litwik` |
  | Search models | `~/.local/share/litwik/models` | `%LOCALAPPDATA%\litwik\models` |
  | `litwik` command | `~/.local/bin/litwik` | (none: the Start menu entry runs `litwik.exe` in the program folder) |

- **The build.** `cpu`, `cu126` or `cu128` (what each is for: [the launchers](#the-launchers-the-manual-way), below).
  The installer preselects the build from the NVIDIA cards that `nvidia-smi` shows, and you can choose another. The
  rule is `install.build_for` in litwik: cards below capability 5.0 are ignored; no card left gives `cpu`; the lowest
  card below 7.5 gives `cu126`; else `cu128`. After the install, `litwik doctor` names the build that fits the card,
  and the fix when the installed one does not.
- **What it does.** It writes the launcher of the chosen build into the program folder, with its Python in
  `<program folder>/python`, runs `litwik get-models --dir <models folder>` (the first run also installs litwik's
  Python, which can take some minutes) and puts litwik in the menu. `<program folder>/litwik-setup.txt` records the
  build, the version and the models folder, and reads `done=1` only after the last step.
- **An install that stops** (a network failure, a cancel, a closed window) says `install not finished: run the
  installer again`. Run it again: it installs litwik's Python again, and the models already downloaded stay.
- **A refusal** (a folder that holds other files, a folder under `/usr` or `/opt` on Linux, two folders that
  overlap, a second setup or uninstall while one runs) writes nothing.

Linux flags (`setup.run`):

| Flag | Does |
|---|---|
| `--prefix DIR` | the program folder |
| `--models DIR` | the search models folder |
| `--bin DIR` | the folder of the `litwik` command |
| `--build cpu\|cu126\|cu128` | the PyTorch build |
| `--yes` | asks nothing: the flags, the earlier install's models folder and the defaults give the rest |
| `--no-models` | downloads no models now (the models folder is saved; `litwik get-models` downloads them later) |
| `--print-build` | prints the build it picks for this computer, then the cards, and exits |
| `--uninstall` | removes the program and the `litwik` command (give the same `--prefix` and `--bin` as the install) |

Windows flags (`setup.exe`):

| Flag | Does |
|---|---|
| `/S` | silent: shows no pages; the flags, the earlier install and the pick give the rest |
| `/BUILD=cpu\|cu126\|cu128` | the PyTorch build |
| `/MODELS=DIR` | the search models folder |
| `/NOMODELS` | downloads no models now (the models folder is saved; `litwik get-models` downloads them later) |
| `/D=DIR` | the program folder (last on the line, without quotes) |

For example `bash litwik-<version>-linux-x86_64-setup.run --yes --build cpu` or
`litwik-<version>-windows-x86_64-setup.exe /S /BUILD=cu128 /MODELS=D:\models`. Exit code: 0 done, 1 not finished
(run it again), 2 refused (nothing written).

- **`SHA256SUMS`.** Each release has a `SHA256SUMS` file with the SHA-256 of each of its files. Check a download
  before you run it: `sha256sum -c --ignore-missing SHA256SUMS` on Linux; on Windows,
  `Get-FileHash litwik-<version>-windows-x86_64-setup.exe` in PowerShell, and compare the hash with its line in
  `SHA256SUMS`.
- **Upgrading.** Run the newer installer. It replaces the program and its Python in place: on Windows it installs
  into the earlier install's folder; on Linux give the same `--prefix` and `--bin` as before (nothing, when the
  install used the defaults; a different `--prefix` is a second, separate install). It offers the earlier install's models folder. One litwik for each user: on Windows a second program folder is refused
  (`uninstall it first`).
- **Uninstalling.** Linux: `bash litwik-<version>-linux-x86_64-setup.run --uninstall` (with the `--prefix` and
  `--bin` of the install, when they were not the defaults). Windows: Settings, Apps, litwik, Uninstall (or
  `uninstall.exe /S` in the program folder). Each removes the program folder with its Python, the menu entry and,
  on Linux, the `litwik` command. It deletes only a folder that holds `litwik-setup.txt`. The models folder, the wikis and `~/.litwik` stay.
- **Windows Smart App Control** blocks programs that are not signed, and `setup.exe` is not signed yet: see
  [the launchers](#the-launchers-the-manual-way).

### The search models folder

`litwik get-models [--dir DIR] [--no-download]` downloads the search models (3.4 GB) into one folder for the whole
computer. The installers run it.

- `--dir DIR` (a full path) makes the folder, saves it as `[models] dir` in `~/.litwik/settings.toml`, then downloads
  into it. Without `--dir` it downloads into the folder already saved.
- `--no-download` downloads nothing: it only saves the folder (with `--dir`) and prints it.
- A model already in the folder is not downloaded again. Exit code: 0 the models are ready, 1 a download failed,
  2 no models folder (give `--dir`), or it cannot be made or saved.

The setting in `~/.litwik/settings.toml`:

```
[models]
dir = "/home/you/.local/share/litwik/models"
```

Wikis made after the folder is set load their models from it (their `hf_home`). A wiki made before keeps the model
cache it has.

### The launchers (the manual way)

A launcher is the program without an installer: one file to download and run. It asks nothing and puts nothing in
the menu.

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
`packaging/pyapp.py` compiles a [PyApp](https://ofek.dev/pyapp/) launcher around it for one variant (needs Rust);
`packaging/make_installers.py` packs the three launchers of one version into `setup.run` (`linux`) or `setup.exe`
(`windows`, needs NSIS 3's `makensis`). The release carries the wheel, the launchers, the installers and
`SHA256SUMS`.

## Other programs (each needed for one feature only)

| Program | For | Windows | Debian, Ubuntu |
|---|---|---|---|
| Poppler (`pdftotext`, `pdfimages`) | papers read from a PDF, figures out of a PDF, PDF supplements | `winget install oschwartz10612.Poppler` | `sudo apt install poppler-utils` |
| Xpdf 4 (`pdftotext`) | PDF supplements, read as every builder has read them | fetched by litwik on first need (or `litwik get-xpdf`; Git for Windows' copy also counts) | fetched by litwik on first need (or `litwik get-xpdf`) |
| antiword | `.doc` supplements | (none packaged) | `sudo apt install antiword` |
| Pandoc | citation styles in an export | fetched by litwik (Pandoc 3.14, into `~/.litwik/programs/pandoc`) on the first export when none is found (or `litwik get-pandoc`); a Pandoc on PATH is used first | fetched by litwik (Pandoc 3.14, into `~/.litwik/programs/pandoc`) on the first export when none is found (or `litwik get-pandoc`); a Pandoc on PATH is used first |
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

`uv run` without `--extra` syncs the default torch build again (CUDA 13), so run `uv run --extra cu126 litwik …`
(the build you synced) or `.venv/bin/litwik` directly. A venv that mixes two builds (`libcudnn.so.9` missing):
`rm -rf .venv` and `uv sync --extra <build>` again.

`uv.lock` holds the tested environment (Python 3.12, torch 2.11, sentence-transformers 6.3, transformers 5.23, and
the rest). `pip install -e .` also works in any Python 3.12 or later whose SQLite can load extensions, with PyTorch
installed first from pytorch.org's index for a CUDA build. The models are loaded at a fixed commit
(`config.MODEL_REVISIONS`), so every install embeds alike. `LITWIK_DEVICE` (cpu, cuda, cuda:1) overrides where they run.

## Linux

- **Python.** The download brings its own. A checkout needs a Python whose SQLite can load extensions: uv's,
  the distribution's on Debian and Ubuntu, or python.org's. pyenv's default build cannot, and every database open
  fails (`litwik doctor` says so).
- **Programs.** `sudo apt install poppler-utils antiword` (Fedora: `sudo dnf install poppler-utils antiword`).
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

No timer is needed while litwik runs: `litwik service` updates its wikis on their own schedules
([Build, Manage and Wiki](build.md)). The weekly run is the other way, a run outside litwik. On Windows it is a Claude
desktop scheduled task. Elsewhere a timer starts Claude Code without a window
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

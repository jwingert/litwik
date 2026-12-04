"""Download the search models into litwik's computer-wide models folder (config.models_root), where new wikis load them.

Usage:
  litwik get-models --dir DIR        save DIR as the models folder, then download the models into it
  litwik get-models                  download the models into the models folder already saved
  litwik get-models --no-download    only say which folder it is (with --dir: save it first)

The installers run it. Its output is zenity `--progress` input: a bare number is the percent done, and a line that
starts with `# ` is the text shown beside it. The models are config.DEFAULT_EMBED and config.DEFAULT_RERANK, each at its
pinned commit (install.download); a model already in the folder is not fetched again.

Exit code: 0 when the models are ready (or, with --no-download, the folder is known); 1 when a download failed; 2 when
there is no models folder, or it cannot be made or saved.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import config, install


def _say(line: str) -> None:
    print(line, flush=True)


def _fail(what: str, exc: BaseException) -> int:
    print(f"{what}: {exc}", file=sys.stderr, flush=True)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik get-models", description=(
        "Download the search models into litwik's models folder, where new wikis load them. The output is zenity "
        "--progress input: percent lines, and text lines that start with '# '."))
    parser.add_argument("--dir", metavar="DIR", help="the models folder's full path: it is made and saved first")
    parser.add_argument("--no-download", action="store_true", help="download nothing: only print the models folder")
    args = parser.parse_args(argv)

    if args.dir is not None:
        try:
            folder = Path(args.dir.strip()).expanduser()
            absolute = folder.is_absolute()
        except RuntimeError:  # "~someone" for a user this computer does not know
            absolute = False
        if not absolute:
            print("give the models folder's full path", file=sys.stderr, flush=True)
            return 2
        try:  # made first, so that a folder that cannot be made leaves the setting unchanged
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return _fail(f"cannot make the models folder {folder}", exc)
        try:
            config.set_models_root(str(folder))
        except (config.ConfigError, OSError) as exc:
            return _fail("cannot save the models folder", exc)

    try:
        folder = config.models_root()
    except (config.ConfigError, OSError) as exc:
        return _fail("cannot read the models folder setting", exc)
    if folder is None:
        print("no models folder: give --dir DIR", file=sys.stderr, flush=True)
        return 2

    if args.no_download:
        _say(f"models folder: {folder}")
        return 0

    if os.environ.pop("HF_HUB_CACHE", None) is not None:  # install.hub_dir would prefer it over the folder
        _say(f"# HF_HUB_CACHE ignored: the models go to {folder}")

    for i, model in enumerate((config.DEFAULT_EMBED, config.DEFAULT_RERANK)):
        if install.cached(model, folder):
            _say(f"# {model}: already downloaded")
            continue

        def report(done: int, total: int, i: int = i, model: str = model) -> None:
            _say(str(int(100 * (i + (done / total if total else 0)) / 2)))
            _say(f"# {model}: {install.gigabytes(done)} of {install.gigabytes(total)}")

        try:
            install.download(model, folder, report)
        except Exception as exc:  # noqa: BLE001 - a network, disk or Hugging Face error: said, and the run stops
            print(f"{model}: download failed: {exc}", file=sys.stderr, flush=True)
            return 1

    _say("100")
    _say(f"# models ready in {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

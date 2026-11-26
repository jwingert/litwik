"""Build a litwik launcher with PyApp: one program that installs litwik on its first run and updates it later.

Usage:  python packaging/pyapp.py --wheel dist/litwik-<version>-py3-none-any.whl --variant cpu|cu128 [--out dist]
                                  [--index URL] [--pyapp 0.31.0] [--uv 0.13.5]

What the launcher does (PyApp, ofek.dev/pyapp): on its first run it downloads a Python 3.12 build and uv, makes an
environment of its own, and installs the release wheel it carries (packaging/locked_wheel.py), with every package at
the version it was tested with and PyTorch for the variant: `cpu` for any computer, `cu128` for an NVIDIA graphics
card (CUDA 12.8). Later runs start litwik at once. Run with no arguments it opens the app (cli.py); with arguments it is
the `litwik` command. `litwik self update` installs the newest release from the package index (PyPI, or --index), and
`litwik self restore` / `self remove` reinstall or take the installation away. Nobody needs Python, pip, Node or a
PyTorch index of their own.

Needs Rust (cargo): the launcher is PyApp compiled with these settings. The output is named
litwik-<version>-<target>-<variant>[.exe].
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYAPP = "0.31.0"  # crates.io, 2026-10-27
UV = "0.13.5"     # the uv litwik's lock was made and tested with; it knows --torch-backend


def target() -> str:
    machine = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}[platform.machine().lower()]
    return f"{machine}-pc-windows-msvc" if os.name == "nt" else f"{machine}-unknown-linux-gnu" if sys.platform.startswith("linux") else f"{machine}-apple-darwin"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wheel", required=True, help="the release wheel (packaging/locked_wheel.py)")
    parser.add_argument("--variant", required=True, choices=("cpu", "cu128"), help="which PyTorch the launcher installs")
    parser.add_argument("--out", default=str(ROOT / "dist"))
    parser.add_argument("--index", default="", help="package index that `self update` looks in besides PyPI (a PEP 503 URL)")
    parser.add_argument("--pyapp", default=PYAPP, help="PyApp version (crates.io)")
    parser.add_argument("--uv", default=UV, help="uv version the launcher downloads")
    args = parser.parse_args()
    wheel = Path(args.wheel).resolve()
    if not wheel.is_file():
        print(f"no wheel at {wheel}", file=sys.stderr)
        return 2
    version = wheel.name.split("-")[1]
    installer = ["--torch-backend", args.variant] + (["--extra-index-url", args.index] if args.index else [])
    env = os.environ | {
        "PYAPP_PROJECT_PATH": str(wheel),
        "PYAPP_EXEC_SPEC": "litwik.cli:main",
        "PYAPP_PYTHON_VERSION": "3.12",
        "PYAPP_UV_ENABLED": "1",
        "PYAPP_UV_VERSION": args.uv,
        "PYAPP_PIP_EXTRA_ARGS": " ".join(installer),
        "PYAPP_EXPOSE_PYTHON_PATH": "1",  # `litwik self python-path`: where the installed Python is (CI runs the tests with it)
    }
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="litwik_pyapp_") as tmp:
        subprocess.run(["cargo", "install", "pyapp", "--version", args.pyapp, "--locked", "--force", "--root", tmp], env=env, check=True)
        built = Path(tmp) / "bin" / ("pyapp.exe" if os.name == "nt" else "pyapp")
        name = f"litwik-{version}-{target()}-{args.variant}{'.exe' if os.name == 'nt' else ''}"
        shutil.copyfile(built, out / name)
        if os.name != "nt":
            (out / name).chmod(0o755)
    print(out / name)
    return 0


if __name__ == "__main__":
    sys.exit(main())

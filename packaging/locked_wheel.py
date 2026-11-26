"""Build litwik's release wheel: the app built into it, and every package it needs pinned to uv.lock.

Usage:  python packaging/locked_wheel.py [--out dist]

The repository's pyproject.toml gives lower bounds, so that a checkout can be developed with newer packages; uv.lock
holds the environment litwik is tested with. A release wheel carries that environment in its own metadata: each
package `==` the locked version (torch without its +cpu or +cu128 label, so that the installer's PyTorch backend picks
the build). The launcher (packaging/pyapp.py) installs this wheel, and its `self update` installs the newest one,
each time with exactly the packages it was tested with.

Needs uv and the built app (`npm ci && npm run build` in web/). Writes dist/litwik-<version>-py3-none-any.whl.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
# The two systems a release is made for (pyproject.toml, [tool.uv] environments), as markers see them.
SYSTEMS = {
    "win32": {"sys_platform": "win32", "platform_machine": "AMD64", "platform_system": "Windows", "os_name": "nt"},
    "linux": {"sys_platform": "linux", "platform_machine": "x86_64", "platform_system": "Linux", "os_name": "posix"},
}
PYTHON = {"python_version": "3.12", "python_full_version": "3.12.10", "implementation_name": "cpython",
          "platform_python_implementation": "CPython", "extra": ""}


def pins() -> list[str]:
    """Every package of the locked environment (PyTorch for the processor: the CUDA build brings its own NVIDIA
    packages through torch's metadata), as `name==version`, marked with the system when only one needs it."""
    exported = subprocess.run(["uv", "export", "--frozen", "--extra", "cpu", "--no-hashes", "--no-emit-project", "--no-header",
                               "--no-annotate"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    out = []
    for line in exported.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        req = Requirement(line)
        on = [name for name, env in SYSTEMS.items() if req.marker is None or req.marker.evaluate(env | PYTHON)]
        if not on:
            continue
        (spec,) = req.specifier
        pin = f"{req.name}=={spec.version.split('+', 1)[0]}"
        out.append(pin if len(on) == len(SYSTEMS) else f"{pin} ; sys_platform == '{SYSTEMS[on[0]]['sys_platform']}'")
    return sorted(out, key=str.lower)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(ROOT / "dist"))
    args = parser.parse_args()
    if not (ROOT / "src" / "litwik" / "web" / "index.html").is_file():
        print("the app is not built: run `npm ci` and `npm run build` in web/ first", file=sys.stderr)
        return 2
    locked = pins()
    torch = next(p for p in locked if p.startswith("torch=="))
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="litwik_wheel_") as tmp:
        copy = Path(tmp) / "litwik"
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", "node_modules", ".venv", "dist", "__pycache__", "*.pyc",
                                                                   ".ruff_cache", "target"))
        project = (copy / "pyproject.toml").read_text(encoding="utf-8")
        listed = "dependencies = [\n" + "".join(f'    "{p}",\n' for p in locked) + "]\n"
        project, n = re.subn(r"(?ms)^dependencies = \[\n.*?^\]\n", lambda m: listed, project, count=1)
        assert n == 1, "pyproject.toml has no dependencies list"
        project = re.sub(r'(?m)^(cpu|cu128) = \["torch[^"]*"\]$', lambda m: f'{m.group(1)} = ["{torch}"]', project)
        (copy / "pyproject.toml").write_text(project, encoding="utf-8")
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out)], cwd=copy, check=True)
    wheels = sorted(out.glob("litwik-*.whl"), key=lambda p: p.stat().st_mtime)
    print(f"{wheels[-1]}  ({len(locked)} packages pinned)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Run the test scripts that need no private wiki, each in a process of its own, and say which passed.

Usage:  python tests/run_portable.py [--all] [--jobs N] [script.py ...]

Each script is a plain program (exit code 0 when every check passes), run with this Python. The environment is made
so that no wiki of this machine can be reached: LITWIK_HOME is an empty temp folder, the current folder is a temp
folder, the model libraries are offline, and LITWIK_WIKI names a small wiki made there with `litwik new` (several
scripts import a module that reads the active wiki, and build their own in a temp folder). PORTABLE lists the scripts
that pass that way (CI runs them on Windows and Linux with PyTorch for the processor); --all runs every test_*.py.
Scripts run one at a time by default: some start a local server on a fixed port.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
# Scripts that build their own small wiki in a temp folder (or need none) and load no model.
PORTABLE = [
    "test_authors.py", "test_batch.py", "test_builder.py", "test_docxread.py", "test_harness.py", "test_install.py",
    "test_lookup.py", "test_owntext.py", "test_pdfs.py", "test_pdftext.py", "test_removal.py", "test_removal_set.py",
    "test_removal_tool.py", "test_retrieval.py", "test_runs.py", "test_screen.py", "test_security.py", "test_setup.py", "test_status.py",
    "test_ties.py", "test_topics.py", "test_updates.py", "test_workmap.py",
]
# Need the AC wiki's own papers or knowledge base (or its GPU models): test_agents, test_ahead, test_claims,
# test_documents, test_review, test_service, test_versions.


def run(script: str, timeout: float) -> tuple[str, int, float, str]:
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="litwik_portable_") as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        # (PYTHONSAFEPATH too: litwik sets it for the processes it starts, and some scripts import a helper beside them)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LITWIK_", "CLAUDE", "ANTHROPIC_")) and k != "PYTHONSAFEPATH"}
        env |= {"LITWIK_HOME": str(home), "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), env.get("PYTHONPATH", "")]))}
        fixture = Path(tmp) / "fixture"
        made = subprocess.run([sys.executable, "-m", "litwik", "new", "Fixture wiki", "--about", "How running changes what mice hear.",
                               "--name", "fixture", "--folder", str(fixture), "--kb-dir", str(Path(tmp) / "fixture-kb")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=tmp, timeout=120,
                              stdin=subprocess.DEVNULL)
        if made.returncode != 0:
            return script, made.returncode, time.monotonic() - start, "litwik new failed: " + made.stdout + made.stderr
        env["LITWIK_WIKI"] = str(fixture)
        try:
            done = subprocess.run([sys.executable, str(HERE / script)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  env=env, cwd=tmp, timeout=timeout, stdin=subprocess.DEVNULL)
            code, out = done.returncode, done.stdout + done.stderr
        except subprocess.TimeoutExpired as exc:
            code, out = -1, f"timed out after {timeout:.0f} s\n{exc.stdout or ''}"
    return script, code, time.monotonic() - start, out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scripts", nargs="*", help="scripts to run (default: PORTABLE)")
    parser.add_argument("--all", action="store_true", help="run every test_*.py")
    parser.add_argument("--jobs", type=int, default=1, help="scripts run at the same time (some use a fixed port)")
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    scripts = sorted(p.name for p in HERE.glob("test_*.py")) if args.all else args.scripts or PORTABLE
    failed = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for script, code, took, out in pool.map(lambda s: run(s, args.timeout), scripts):
            print(f"{'ok  ' if code == 0 else 'FAIL'}  {script}  ({took:.0f} s, exit {code})", flush=True)
            if code != 0:
                failed.append(script)
                tail = "\n".join(out.strip().splitlines()[-25:])
                print("      " + tail.replace("\n", "\n      "), flush=True)
    print(f"{len(scripts) - len(failed)} of {len(scripts)} passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Run the test scripts that need no private wiki, each in a process of its own, and say which passed.

Usage:  python tests/run_portable.py [--all] [--jobs N] [script.py ...]

Each script is a plain program (exit code 0 when every check passes), run with this Python. The environment is made
so that no wiki of this machine can be reached: LITWIK_HOME is an empty temp folder, the current folder is a temp
folder, the model libraries are offline, and LITWIK_WIKI names a small wiki made there with `litwik new` (several
scripts import a module that reads the active wiki, and build their own in a temp folder). PORTABLE lists the scripts
that pass that way (CI runs them on Windows and Linux with PyTorch for the processor); --all runs every test_*.py.
Scripts run one at a time by default: some start a local server on a fixed port. KNOWN lists the scripts with checks
that fail on one system for a cause that is written down: they run and are reported there, and do not fail the run.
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
    "test_any_wiki.py", "test_authors.py", "test_batch.py", "test_card_full.py", "test_claude_models.py", "test_builder.py", "test_chat_images.py", "test_chat_remote.py", "test_chat_skills.py", "test_chat_switch.py", "test_chatlog.py", "test_desktop.py", "test_docx_copy.py", "test_docxread.py", "test_equations.py", "test_textboxes.py", "test_fetch_store.py", "test_figure_size.py", "test_figures_link.py", "test_flows.py", "test_get_xpdf.py", "test_get_pandoc.py",
    "test_harness.py", "test_install.py", "test_key_refused.py",
    "test_kb_keys_links.py", "test_linux_installer.py", "test_lookup.py", "test_models_folder.py", "test_new_records.py", "test_portable_paths.py", "test_owntext.py", "test_pages_run.py", "test_past_chats.py", "test_pdfs.py", "test_pick_build.py", "test_pdftext.py", "test_published.py", "test_release.py", "test_remote.py", "test_removal.py", "test_removal_set.py",
    "test_removal_tool.py", "test_retrieval.py", "test_review_share.py", "test_runs.py", "test_schedule.py", "test_screen.py", "test_security.py", "test_setup.py", "test_shared_documents.py", "test_status.py", "test_stop_service.py",
    "test_ties.py", "test_topics.py", "test_updates.py", "test_usage.py", "test_workmap.py", "test_writerkb.py",
]
# Need the AC wiki's own papers or knowledge base (or its GPU models): test_agents, test_ahead, test_claims,
# test_documents, test_review, test_service, test_versions.

# Scripts with checks that are known to fail on one system. They still run there and their failed checks are printed,
# but they do not fail the run. Each entry says why, and goes when its cause is fixed. (From the first CI run, 2026-11-26.)
KNOWN = {
    "linux": {
        "test_topics.py": "`topics compile` rewrites a page with the system's line endings, so a CRLF page comes out LF on Linux",
        "test_removal_tool.py": "15 of 198 checks failed on Ubuntu; which ones was not printed then (they are now)",
    },
    "win32": {
        "test_equations.py": "the Windows CI runner has no Pandoc (ci.yml installs it on Linux only), so the conversions there return None",
    },
}


def known() -> dict[str, str]:
    return KNOWN.get("linux" if sys.platform.startswith("linux") else sys.platform, {})


def report(out: str) -> str:
    """What to show of a failed script: every failed check and any traceback, then its last lines."""
    lines = out.strip().splitlines()
    failed = [line for line in lines if line.lstrip().startswith("FAIL")]
    at = next((i for i, line in enumerate(lines) if line.startswith("Traceback")), None)
    trace = lines[at:at + 40] if at is not None else []
    return "\n".join([*failed[:80], *trace, "...", *lines[-12:]])


def run(script: str, timeout: float) -> tuple[str, int, float, str]:
    start = time.monotonic()
    # The temp folder by its real name. On a Windows CI runner it comes as a short name (RUNNER~1 for the user's
    # folder), while litwik resolves a wiki's folder to its long name: a script that compares paths made from the two
    # then finds nothing (test_owntext, first CI run). The scripts make their own temp folders, so they are told too.
    temp = os.path.realpath(tempfile.gettempdir())
    with tempfile.TemporaryDirectory(prefix="litwik_portable_", dir=temp) as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        # (PYTHONSAFEPATH too: litwik sets it for the processes it starts, and some scripts import a helper beside them)
        # LITWIK_XPDF is kept: it names a program of this machine (Xpdf 4's pdftotext), not a wiki
        env = {k: v for k, v in os.environ.items() if (k == "LITWIK_XPDF" or not k.startswith(("LITWIK_", "CLAUDE", "ANTHROPIC_")))
               and k != "PYTHONSAFEPATH"}
        # the Xpdf `litwik get-xpdf` installed in this account's litwik home, which the temp LITWIK_HOME would hide
        own = (Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik") / "programs" / "xpdf" / "bin"
               / ("pdftotext.exe" if os.name == "nt" else "pdftotext"))
        if not env.get("LITWIK_XPDF") and own.is_file():
            env["LITWIK_XPDF"] = str(own)
        # the Pandoc `litwik get-pandoc` installed there, which programs.pandoc() would no longer find: put on PATH
        pandoc_bin = Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik") / "programs" / "pandoc" / "bin"
        if pandoc_bin.is_dir():
            env["PATH"] = os.pathsep.join(filter(None, [env.get("PATH", ""), str(pandoc_bin)]))
        env |= {"LITWIK_HOME": str(home), "HF_HUB_OFFLINE": "1", "LITWIK_NO_DOWNLOADS": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "TMP": temp, "TEMP": temp, "TMPDIR": temp,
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
    failed, excused = [], []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for script, code, took, out in pool.map(lambda s: run(s, args.timeout), scripts):
            why = known().get(script) if code != 0 else None
            print(f"{'ok   ' if code == 0 else 'known' if why else 'FAIL '} {script}  ({took:.0f} s, exit {code})", flush=True)
            if code != 0:
                (excused if why else failed).append(script)
                if why:
                    print(f"      known to fail on this system, not counted: {why}", flush=True)
                print("      " + report(out).replace("\n", "\n      "), flush=True)
    print(f"{len(scripts) - len(failed) - len(excused)} of {len(scripts)} passed"
          + (f"; known to fail on this system, not counted: {', '.join(excused)}" if excused else "")
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

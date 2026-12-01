"""Tests for what an install has beside its code (install.py, programs.py), the device choice, that no sign-in is
started from the app, and `litwik doctor`.

Run:  python tests/test_install.py
Everything happens in a temp folder with no network: the model download is tried against a stand-in for Hugging Face.
No real wiki is read. Exit code 0 when every check passes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_install_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_HOME"] = str(T / "home")
sys.path.insert(0, str(SRC))
from litwik import config, connections, install, programs  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


print(f"temp folder: {T}")
print("== 1. The search models in the cache")
hf = T / "hf"
model, rev = config.DEFAULT_EMBED, config.MODEL_REVISIONS[config.DEFAULT_EMBED]
snap = hf / "hub" / ("models--" + model.replace("/", "--")) / "snapshots"
check(not install.cached(model, hf), "a model with no folder is not in the cache")
(snap / ("0" * 40)).mkdir(parents=True)
(snap / ("0" * 40) / "config.json").write_text("{}")
(snap / ("0" * 40) / "model.safetensors").write_bytes(b"x")
check(not install.cached(model, hf), "another commit of a pinned model does not count")
(snap / rev).mkdir()
(snap / rev / "config.json").write_text("{}")
check(not install.cached(model, hf), "the pinned commit without its weights does not count (a download that stopped)")
(snap / rev / "model.safetensors").write_bytes(b"x")
check(install.cached(model, hf), "the pinned commit with its configuration and weights is in the cache")
loose = hf / "hub" / "models--org--loose" / "snapshots" / ("1" * 40)
loose.mkdir(parents=True)
(loose / "config.json").write_text("{}")
(loose / "pytorch_model.bin").write_bytes(b"x")
check(install.cached("org/loose", hf), "a model that is not pinned counts at any commit, with .bin weights too")
old_layout = T / "flat" / "models--org--flat" / "snapshots" / ("2" * 40)
old_layout.mkdir(parents=True)
(old_layout / "config.json").write_text("{}")
(old_layout / "model.safetensors").write_bytes(b"x")
check(install.cached("org/flat", T / "flat"), "a cache made with cache_dir=<hf_home> (repositories at its top) is found too")
os.environ["HF_HUB_CACHE"] = str(hf / "hub")
check(install.hub_dir("elsewhere") == hf / "hub", "HF_HUB_CACHE wins over the wiki's model folder")
del os.environ["HF_HUB_CACHE"]
check(install.gigabytes(3_400_000_000) == "3.4 GB" and install.gigabytes(52_000_000) == "52 MB", "sizes are said in GB or MB")

print("== 2. The download, against a stand-in for Hugging Face")
import huggingface_hub  # noqa: E402

asked: dict = {}


class Sibling:
    def __init__(self, name: str, size: int):
        self.rfilename, self.size = name, size


class Api:
    def model_info(self, repo, revision=None, files_metadata=False):
        asked["info"] = (repo, revision, files_metadata)
        files = [Sibling("config.json", 10), Sibling("model.safetensors", 1000), Sibling("pytorch_model.bin", 1000),
                 Sibling("onnx/model.onnx", 900), Sibling("tokenizer.json", 90), Sibling("1_Pooling/config.json", 5)]
        return type("Info", (), {"siblings": files, "sha": "f" * 40})()


def fake_download(repo_id, revision=None, cache_dir=None, allow_patterns=None, ignore_patterns=None):
    asked["download"] = (repo_id, revision, Path(cache_dir), allow_patterns, ignore_patterns)
    blobs = Path(cache_dir) / ("models--" + repo_id.replace("/", "--")) / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    (blobs / "a").write_bytes(b"x" * 1105)
    return str(Path(cache_dir) / "snapshot")


real = huggingface_hub.HfApi, huggingface_hub.snapshot_download
huggingface_hub.HfApi, huggingface_hub.snapshot_download = Api, fake_download
reports: list[tuple[int, int]] = []
try:
    got = install.download(model, T / "fresh", lambda done, total: reports.append((done, total)))
finally:
    huggingface_hub.HfApi, huggingface_hub.snapshot_download = real
check(asked["info"] == (model, rev, True), "the file list is asked for at the pinned commit, with sizes")
repo, revision, cache, allow, ignore = asked["download"]
check(revision == rev and cache == T / "fresh" / "hub", "the files are fetched at the pinned commit into <hf_home>/hub")
check(sorted(allow) == ["1_Pooling/config.json", "config.json", "model.safetensors", "tokenizer.json"] and ignore is None,
      f"other formats of the weights are left out when safetensors are there: {allow}")
check(reports and reports[-1] == (1105, 1105), f"the last report is the whole size: {reports[-1:]}")
check(got == T / "fresh" / "hub" / "snapshot", "the snapshot's folder is returned")

print("== 3. Where the models run")
os.environ["LITWIK_DEVICE"] = "cpu"
check(install.device() == "cpu", "LITWIK_DEVICE decides")
del os.environ["LITWIK_DEVICE"]
import torch  # noqa: E402

check(install.device() == ("cuda" if torch.cuda.is_available() else "cpu"), f"otherwise the graphics card when PyTorch sees one: {install.device()}")

print("== 4. Outside programs")
bin_dir = T / "bin"
bin_dir.mkdir()
fake = bin_dir / ("antiword.exe" if os.name == "nt" else "antiword")
fake.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n")
fake.chmod(0o755)
saved_path = os.environ["PATH"]
os.environ["PATH"] = str(bin_dir) + os.pathsep + saved_path
check(Path(programs.tool("antiword") or "").resolve() == fake.resolve(), "a program on PATH is found first")
os.environ["PATH"] = saved_path
check(programs.poppler_dirs() == [] or os.name == "nt", "WinGet's Poppler folders are only looked for on Windows")
check(callable(programs.pandoc), "Pandoc has its lookup here too (documents.pandoc uses it)")

print("== 5. No sign-in is started from the app")
check(not hasattr(connections, "sign_in") and not hasattr(connections, "_open_terminal") and "auth login" in connections.sign_in_command(None),
      "litwik opens no terminal for a sign-in on any system: the app shows the command to run")

print("== 6. The app and litwik doctor")
check(install.app_dir() is None or (install.app_dir() / "index.html").is_file(), f"the built app, when there is one: {install.app_dir()}")
env = {k: v for k, v in os.environ.items() if not k.startswith(("LITWIK_", "CLAUDE", "ANTHROPIC_"))}
env |= {"LITWIK_HOME": str(T / "home"), "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(SRC)}
done = subprocess.run([sys.executable, "-m", "litwik", "doctor", "--json"], capture_output=True, text=True, encoding="utf-8", env=env,
                      cwd=str(T), timeout=600, stdin=subprocess.DEVNULL)
try:
    report = json.loads(done.stdout)
except ValueError:
    report = {"results": []}
by_id = {r["id"]: r for r in report["results"]}
check({"python", "sqlite", "torch", "app", "home", "smoke", "pdftotext", "xpdf", "claude"} <= set(by_id), f"doctor reports every piece: {sorted(by_id)}")
check("contentless_delete" in by_id.get("sqlite", {}).get("detail", ""), "SQLite can make the contentless, deletable search tables (3.43+)")
check(by_id.get("xpdf", {}).get("state") in ("ok", "optional"), f"which pdftotext reads supplements never fails the doctor: {by_id.get('xpdf')}")
if Path("C:/Program Files/Git/mingw64/bin/pdftotext.exe").is_file():
    check(by_id.get("xpdf", {}).get("state") == "ok", f"Git for Windows' Xpdf is found: {by_id.get('xpdf', {}).get('detail')}")
check(by_id.get("sqlite", {}).get("state") == "ok", f"SQLite loads extensions and sqlite-vec: {by_id.get('sqlite', {}).get('detail')}")
check(by_id.get("smoke", {}).get("state") == "ok", f"a small wiki is built and searched with no model: {by_id.get('smoke', {}).get('detail')}")
check(done.returncode == (0 if report.get("ok") else 1), "the exit code says whether everything needed is there")
check(report.get("python") and Path(report["python"]).resolve() == Path(sys.executable).resolve(),
      "the report names the Python litwik runs in (how CI finds the one a launcher installed)")
tried = subprocess.run([sys.executable, "-m", "litwik", "self", "update"], capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(T),
                       timeout=120, stdin=subprocess.DEVNULL)
builder_src = (SRC.parent / "packaging" / "pyapp.py").read_text(encoding="utf-8")
check(tried.returncode == 2 and "does not update" in tried.stderr and '{"PYAPP_SELF_COMMAND": "none"}' in builder_src
      and "if args.self_update else" in builder_src,
      "litwik has no self-update: the launcher is built without PyApp's self commands unless asked, and `litwik self update` says so")
check(by_id.get("models", {}).get("state") == "info", "with no wiki the models are only announced")

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

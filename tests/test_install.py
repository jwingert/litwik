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
os.environ["LITWIK_NO_DOWNLOADS"] = "1"  # no network in the tests: litwik must not fetch Xpdf by itself here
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

usable = torch.cuda.is_available() and not install.card_unusable(torch)
check(install.device() == ("cuda" if usable else "cpu"), f"otherwise the graphics card when PyTorch sees one it has kernels for: {install.device()}")


class FakeCuda:
    """torch.cuda for a card of capability `cap` and a build with kernels `arches`; no card needed."""

    def __init__(self, cap, arches, bf16=None, available=True):
        self.cap, self.arches, self.available = cap, arches, available
        self.bf16 = cap >= (8, 0) if bf16 is None else bf16

    def is_available(self):
        return self.available

    def get_device_capability(self, _=0):
        return self.cap

    def get_arch_list(self):
        return list(self.arches)

    def get_device_name(self, _=0):
        return f"card {self.cap[0]}.{self.cap[1]}"

    def is_bf16_supported(self, including_emulation=True):
        return self.bf16 or including_emulation  # PyTorch's default counts emulation: litwik must ask without it

    def device(self, _):
        import contextlib

        return contextlib.nullcontext()


def with_fake(cuda, work):
    """What work() returns with torch.cuda replaced by `cuda` (the real torch module, the rest of it untouched)."""
    real = torch.cuda
    torch.cuda = cuda
    try:
        return work()
    finally:
        torch.cuda = real


CU128 = ["sm_75", "sm_80", "sm_86", "sm_90", "sm_100", "sm_120", "compute_120"]
CU126 = ["sm_50", "sm_60", "sm_70", "sm_75", "sm_80", "sm_86", "sm_90"]
import contextlib  # noqa: E402
import io  # noqa: E402

said = io.StringIO()
with contextlib.redirect_stderr(said):
    on = with_fake(FakeCuda((5, 2), CU128), install.device)
    again = with_fake(FakeCuda((5, 2), CU128), install.device)
check(on == "cpu" and again == "cpu", f"a GTX 980 Ti (5.2) with a cu128 build runs the models on the processor: {on}")
check(said.getvalue().count("no kernels for this card") == 1 and "cu126" in said.getvalue(),
      f"and says why once on stderr, naming cu126: {said.getvalue().strip()[:160]}")
check(with_fake(FakeCuda((5, 2), CU126), install.device) == "cuda", "the same card with a cu126 build uses the card (sm_50 runs on 5.2)")
check(with_fake(FakeCuda((6, 1), CU126), install.device) == "cuda", "a GTX 1080 (6.1) with cu126 uses the card (sm_60)")
check(with_fake(FakeCuda((12, 0), CU128), install.device) == "cuda", "an RTX 5060 Ti (12.0) with cu128 uses the card")
with contextlib.redirect_stderr(io.StringIO()):
    check(with_fake(FakeCuda((12, 0), CU126), install.device) == "cpu", "an RTX 5060 Ti with cu126 (no sm_120, no PTX) does not")
check(with_fake(FakeCuda((8, 9), ["sm_80", "compute_80"]), install.device) == "cuda", "portable code (compute_80) counts for a newer card")
check(with_fake(FakeCuda((7, 5), []), install.device) == "cuda", "a build that lists no kernels is trusted")
check(with_fake(FakeCuda((5, 2), CU128, available=False), install.device) == "cpu", "no card seen: the processor")
os.environ["LITWIK_DEVICE"] = "cuda"
check(with_fake(FakeCuda((5, 2), CU128), install.device) == "cuda", "LITWIK_DEVICE still overrides the fallback")
del os.environ["LITWIK_DEVICE"]

print("== 3b. The precision for each card")
f16, f32 = torch.float16, torch.float32
opal, pascal, maxwell, volta, turing = FakeCuda((12, 0), CU128), FakeCuda((6, 1), CU126), FakeCuda((5, 2), CU126), FakeCuda((7, 0), CU126), FakeCuda((7, 5), CU128)
check(with_fake(opal, lambda: (install.dtype("cuda", "rerank"), install.dtype("cuda", "embed"))) == (f16, None),
      "Opal's card (12.0) as before: the reranker in fp16, the embedder in its configuration's bf16")
check(with_fake(maxwell, lambda: (install.dtype("cuda", "rerank"), install.dtype("cuda", "embed"))) == (f32, f32),
      "a GTX 980 Ti (5.2): both in fp32 (no fast fp16, no bf16)")
check(with_fake(pascal, lambda: (install.dtype("cuda:0", "rerank"), install.dtype("cuda:0", "embed"))) == (f32, f32),
      "a GTX 1080 (6.1): both in fp32")
check(with_fake(volta, lambda: (install.dtype("cuda", "rerank"), install.dtype("cuda", "embed"))) == (f16, f32),
      "a V100 (7.0): reranker fp16; embedder fp32, not fp16 (no bf16)")
check(with_fake(turing, lambda: install.dtype("cuda", "embed")) == f32, "a 7.5 card with emulated bf16 only: embedder fp32")
check((install.dtype("cpu", "embed"), install.dtype("cpu", "rerank"), install.dtype("mps", "embed")) == (f32, None, None),
      "the processor as before: the embedder in fp32, the reranker in its own (fp32); mps keeps the model's own")
check([install.extra_for(c) for c in ((5, 2), (6, 1), (7, 0), (7, 5), (12, 0))] == ["cu126", "cu126", "cu126", "cu128", "cu128"],
      "the extra named for a card: cu126 below 7.5, cu128 from 7.5")
check([with_fake(c, lambda: install.rerank_batch("cuda")) for c in (opal, turing, volta, pascal, maxwell)] == [8, 8, 8, 2, 2],
      "the reranker reads 8 passages at a time on a 7.0+ card (fp16), 2 on an older one (fp32)")
check((install.rerank_batch("cpu"), install.rerank_batch("mps"), install.rerank_batch("cpu", 5)) == (8, 8, 5),
      "the processor and mps keep the default batch")



def test_build_for_table() -> None:
    """The PyTorch build an installer picks for the cards nvidia-smi lists: the lowest usable card decides."""
    gtx, rtx, k80 = ("GTX 980 Ti", (5, 2)), ("RTX 3090", (8, 6)), ("K80", (3, 7))
    table = [([], "cpu"), ([gtx], "cu126"), ([rtx], "cu128"), ([gtx, rtx], "cu126"), ([k80], "cpu"), ([k80, rtx], "cu128")]
    for cards, want in table:
        got = install.build_for(cards)
        check(got == want, f"test_build_for_table: {[name for name, _ in cards]} -> {want} ({got})")


test_build_for_table()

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

"""What an install of litwik has beside its code: the built app, the search models and where they run.

Standard library only at import, and nothing happens then: the service asks before it has a wiki, and `litwik doctor`
asks on a machine that may have none.

The built app is a folder of static files that `npm run build` (in web/) writes into the package, at
src/litwik/web, so that the wheel carries it. A checkout built before 2026-11-26 has it at web/dist instead, which
is still served.

The search models come from Hugging Face. Each is loaded at the commit config.MODEL_REVISIONS pins; a model that is
not in the cache yet is downloaded once, on the first start, with its progress shown in the app (service.py), and
everything after runs offline.
"""

from __future__ import annotations

import fnmatch
import os
import threading
from pathlib import Path

from .config import MODEL_REVISIONS

# Files of a model repository that the sentence-transformers loader never reads when the safetensors weights are
# there: other formats of the same weights, and exports for other runtimes. They can be gigabytes.
NOT_NEEDED = ("*.bin", "*.pt", "*.pth", "*.onnx", "*.onnx_data", "onnx/*", "openvino/*", "*.h5", "*.msgpack", "*.ot",
              "*.gguf", "*.mlmodel", "coreml/*", "*.tflite", "flax_model*", "tf_model*", "rust_model*", "*.ckpt")


def device() -> str:
    """Where the models run: LITWIK_DEVICE when it is set (cpu, cuda, cuda:1, mps), else the graphics card when
    PyTorch sees a CUDA one, else the processor (slower: a reranked search takes seconds instead of a fraction)."""
    chosen = os.environ.get("LITWIK_DEVICE", "").strip()
    if chosen:
        return chosen
    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def app_dir() -> Path | None:
    """The folder of the built app, or None when it has not been built."""
    here = Path(__file__).resolve().parent
    for folder in (here / "web", here.parents[1] / "web" / "dist"):
        if (folder / "index.html").is_file():
            return folder
    return None


def hub_dir(hf_home: Path | str | None = None) -> Path:
    """Hugging Face's cache of model files: HF_HUB_CACHE, else <hf_home>/hub (hf_home: the wiki's, else HF_HOME,
    else Hugging Face's default)."""
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    home = hf_home or os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface"
    return Path(home).expanduser() / "hub"


def _repo(model: str, hf_home: Path | str | None) -> list[Path]:
    name = "models--" + model.replace("/", "--")
    places = [hub_dir(hf_home) / name]
    if hf_home:  # a cache made with cache_dir=<hf_home> keeps the repositories at its top
        places.append(Path(hf_home).expanduser() / name)
    return places


def cached(model: str, hf_home: Path | str | None = None) -> bool:
    """Whether the model's files are on disk: its configuration and its weights, at the pinned commit (at any commit
    for a model that is not pinned). A file is in a snapshot only once it has been downloaded whole."""
    revision = MODEL_REVISIONS.get(model)
    for repo in _repo(model, hf_home):
        folder = repo / "snapshots"
        snapshots = [folder / revision] if revision else (sorted(folder.iterdir()) if folder.is_dir() else [])
        for snap in snapshots:
            if (snap / "config.json").is_file() and any(True for p in snap.iterdir() if p.suffix in (".safetensors", ".bin")):
                return True
    return False


def _size(folder: Path) -> int:
    total = 0
    if folder.is_dir():
        for path in folder.iterdir():
            try:
                total += path.stat().st_size
            except OSError:  # a temporary file renamed between the listing and the look
                pass
    return total


def download(model: str, hf_home: Path | str | None = None, report=None) -> Path:
    """Fetch the files the model is loaded from (at its pinned commit) into the cache, and return their folder.
    `report(done_bytes, total_bytes)` is called about once a second while they arrive (total 0 when Hugging Face did
    not say). Files already in the cache are not fetched again."""
    from huggingface_hub import HfApi, snapshot_download

    revision = MODEL_REVISIONS.get(model)
    names, total = None, 0
    try:
        info = HfApi().model_info(model, revision=revision, files_metadata=True)
        files = [(s.rfilename, s.size or 0) for s in info.siblings or []]
        weights = [n for n, _ in files if n.endswith(".safetensors")]
        skip = NOT_NEEDED if weights else tuple(p for p in NOT_NEEDED if p not in ("*.bin", "*.pt", "*.pth"))
        names = [n for n, _ in files if not any(fnmatch.fnmatch(n, p) for p in skip)]
        total = sum(size for n, size in files if n in set(names))
        revision = revision or info.sha
    except Exception:  # noqa: BLE001 - the listing is for the progress only; the download says what is wrong
        pass
    cache = hub_dir(hf_home)
    blobs = _repo(model, hf_home)[0] / "blobs"
    before = _size(blobs)
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(1.0):
            if report:
                report(min(max(_size(blobs) - before, 0), total or 1 << 62), total)

    watcher = threading.Thread(target=watch, name="litwik-model-download", daemon=True)
    watcher.start()
    try:
        path = snapshot_download(repo_id=model, revision=revision, cache_dir=str(cache),
                                 allow_patterns=names, ignore_patterns=None if names else list(NOT_NEEDED))
    finally:
        stop.set()
        watcher.join()
    if report:
        report(total, total)
    return Path(path)


def gigabytes(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


def go_offline() -> None:
    """From now on the model libraries ask Hugging Face nothing: in this process, and in the steps it starts."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        from huggingface_hub import constants

        constants.HF_HUB_OFFLINE = True
    except Exception:  # noqa: BLE001 - not imported yet, or another version: the variable is read at its import
        pass

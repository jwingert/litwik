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
import sys
import threading
from pathlib import Path

from .config import MODEL_REVISIONS

# Files of a model repository that the sentence-transformers loader never reads when the safetensors weights are
# there: other formats of the same weights, and exports for other runtimes. They can be gigabytes.
NOT_NEEDED = ("*.bin", "*.pt", "*.pth", "*.onnx", "*.onnx_data", "onnx/*", "openvino/*", "*.h5", "*.msgpack", "*.ot",
              "*.gguf", "*.mlmodel", "coreml/*", "*.tflite", "flax_model*", "tf_model*", "rust_model*", "*.ckpt")


_SAID: set[str] = set()


def _say_once(text: str) -> None:
    """Print a line on stderr once per process."""
    if text not in _SAID:
        _SAID.add(text)
        print(f"litwik: {text}", file=sys.stderr, flush=True)


def _capability(torch, on: str = "cuda") -> tuple[int, int]:
    """The card's (major, minor); torch is passed in so that the tests can stand one in."""
    return tuple(torch.cuda.get_device_capability(on if ":" in on else 0))


def card_unusable(torch, on: str = "cuda") -> str:
    """Why this PyTorch cannot run kernels on the card it sees, or "" when it can. A build carries kernels (sm_XY) for
    some cards and portable code (compute_XY) that newer cards compile: the cu128 wheels start at sm_75, so a GTX 980 Ti
    (5.2) is seen but every kernel fails ("no kernel image"). An empty list (a build that does not say) counts as usable."""
    arches = list(torch.cuda.get_arch_list() or [])
    if not arches:
        return ""
    major, minor = _capability(torch, on)
    for arch in arches:
        kind, _, number = arch.partition("_")
        if not number.isdigit() or len(number) < 2:
            continue
        a_major, a_minor = int(number[:-1]), int(number[-1])
        if kind == "sm" and a_major == major and a_minor <= minor:
            return ""  # the same generation's kernels run on a later card of it
        if kind == "compute" and (a_major, a_minor) <= (major, minor):
            return ""
    return (f"PyTorch {torch.__version__} has no kernels for this card ({torch.cuda.get_device_name(on if ':' in on else 0)}, "
            f"capability {major}.{minor}; the build has {' '.join(arches)}): the models run on the processor. "
            f"Install the {extra_for((major, minor))} PyTorch for it (`uv sync --extra {extra_for((major, minor))}` in a checkout).")


def device() -> str:
    """Where the models run: LITWIK_DEVICE when it is set (cpu, cuda, cuda:1, mps), else the graphics card when
    PyTorch sees a CUDA one it has kernels for, else the processor (slower: a reranked search takes seconds instead of a
    fraction). A card that this PyTorch build cannot use (a cu128 build on a GTX 9xx or 10xx) is said once on stderr."""
    chosen = os.environ.get("LITWIK_DEVICE", "").strip()
    if chosen:
        return chosen
    import torch

    if not torch.cuda.is_available():
        return "cpu"
    why = card_unusable(torch)
    if why:
        _say_once(why)
        return "cpu"
    return "cuda"


def dtype(on: str, kind: str):
    """The precision a search model is loaded in on `on`, for kind "embed" or "rerank"; None leaves it to the model's
    own configuration (what transformers loads by default).
    - reranker: fp16 on a card of capability 7.0 or newer (3.4x faster than fp32 with the same hit@1/5/10, measured
      2026-11-21); fp32 on older cards (Maxwell and Pascal have no fast fp16); the model's own (fp32) elsewhere.
    - embedder: the configuration's bf16 on a card that has bf16; fp32 on a card without it (fp16 is risky for Qwen3)
      and on the processor (transformers 5 otherwise loads Qwen3-Embedding in bf16 there, several times slower).
    Other devices (mps) keep the model's own."""
    import torch

    on = on.lower()
    if on == "cpu":
        return torch.float32 if kind == "embed" else None
    if not on.startswith("cuda"):
        return None
    cap = _capability(torch, on)
    if kind == "rerank":
        return torch.float16 if cap >= (7, 0) else torch.float32
    with torch.cuda.device(torch.device(on if ":" in on else "cuda:0")):
        try:
            bf16 = torch.cuda.is_bf16_supported(including_emulation=False)
        except TypeError:  # a PyTorch without the argument (before 2.4) does not emulate
            bf16 = torch.cuda.is_bf16_supported()
    return None if bf16 else torch.float32


def rerank_batch(on: str, default: int = 8) -> int:
    """Passages the reranker reads at a time on `on`. A card older than capability 7.0 runs it in fp32, which holds
    twice the activations: 2 there (on a 6 GB GTX 980 Ti the eval's peak went from 6030 to 5032 MiB, with the same
    scores and a faster median, 3.8 s against 4.8 s; measured 2026-12-01). `default` everywhere else."""
    on = on.lower()
    if not on.startswith("cuda"):
        return default
    import torch

    return default if _capability(torch, on) >= (7, 0) else 2


def extra_for(cap: tuple[int, int]) -> str:
    """The PyTorch extra (and download) for a card of this capability: cu128 from 7.5 (Turing) on; cu126 below that,
    whose wheels still have Maxwell and Pascal kernels, up to PyTorch 2.14."""
    return "cu128" if tuple(cap) >= (7, 5) else "cu126"


def build_for(cards: list[tuple[str, tuple[int, int]]]) -> str:
    """The PyTorch build an installer picks for these cards, (name, capability) as nvidia_cards() lists them: "cpu",
    "cu126" or "cu128". The lowest usable card decides, because cu128 has no kernels below capability 7.5 and cu126 has
    them from 5.0; a card below 5.0 (Kepler) is ignored. No usable card: "cpu"."""
    usable = [tuple(cap) for _, cap in cards if tuple(cap) >= (5, 0)]
    if not usable:
        return "cpu"
    return extra_for(min(usable))


def nvidia_cards() -> list[tuple[str, tuple[int, int]]]:
    """The NVIDIA cards the driver sees, as (name, capability), without a CUDA build of PyTorch: from nvidia-smi
    (driver 510 or newer reports compute_cap). Empty without nvidia-smi or a card."""
    import shutil
    import subprocess

    smi = shutil.which("nvidia-smi")
    if not smi:
        return []
    try:
        out = subprocess.run([smi, "--query-gpu=name,compute_cap", "--format=csv,noheader"], capture_output=True, text=True,
                             timeout=20, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    cards = []
    for line in out.splitlines():
        name, _, cap = line.rpartition(",")
        major, _, minor = cap.strip().partition(".")
        if name.strip() and major.isdigit() and minor.isdigit():
            cards.append((name.strip(), (int(major), int(minor))))
    return cards


def gpu_fix(torch=None) -> str:
    """What to do when the models do not run on a graphics card: the extra that fits the card nvidia-smi shows, the
    PyTorch build that cannot use it, or the general advice when no NVIDIA card is seen."""
    if torch is not None and torch.cuda.is_available():
        why = card_unusable(torch)
        if why:
            return why
    cards = nvidia_cards()
    if cards:
        name, cap = cards[0]
        extra = extra_for(cap)
        return (f"This computer has an {name} (capability {cap[0]}.{cap[1]}): use litwik's {extra} download "
                f"(or `uv sync --extra {extra}` in a checkout){'; cu126 is for GTX 9xx and 10xx cards, up to PyTorch 2.14' if extra == 'cu126' else ''}.")
    return ("With an NVIDIA card, use litwik's CUDA download (or `uv sync --extra cu128` in a checkout; "
            "`--extra cu126` for a GTX 9xx or 10xx).")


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
    """From now on the model libraries ask Hugging Face nothing: in this process, and in the steps it starts.
    LITWIK_HF_OFFLINE_SELF marks that litwik set it (only for the models), not the person: get_xpdf.downloads_off then
    still lets litwik fetch Xpdf."""
    if os.environ.get("HF_HUB_OFFLINE") != "1":
        os.environ["LITWIK_HF_OFFLINE_SELF"] = "1"
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        from huggingface_hub import constants

        constants.HF_HUB_OFFLINE = True
    except Exception:  # noqa: BLE001 - not imported yet, or another version: the variable is read at its import
        pass

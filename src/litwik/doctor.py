"""`litwik doctor`: whether this install of litwik works, piece by piece. Needs no wiki and changes none.

Usage:
  litwik doctor            Python, SQLite (extensions, sqlite-vec, full-text search), PyTorch and where the models run,
                           the app, the search models, the outside programs and Claude Code; then a small wiki is
                           built and searched in a temp folder, with no model and no network
  litwik doctor --models   also load the two search models and embed and rerank a sentence (they are downloaded first
                           when they are not in the cache: about 3.4 GB)
  litwik doctor --json     the same, as JSON

Exit code 0 when everything litwik needs works; 1 when something it needs is missing or failed. What only one
feature needs (a graphics card, Poppler, Pandoc, Claude Code) is reported and does not fail the check.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from . import __version__, config, install, programs

RESULTS: list[dict] = []
PAPER_KEY = "doctor-2026-check"
WORD = "zebrafinchdoctor"  # a word no other text has, to find the test passage by


def add(ident: str, state: str, what: str, detail: str, fix: str = "") -> None:
    """state: ok, missing (litwik will not work), optional (one feature will not) or info."""
    RESULTS.append({"id": ident, "state": state, "what": what, "detail": detail, "fix": "" if state in ("ok", "info") else fix})


def check_python() -> None:
    good = sys.version_info >= (3, 12)
    add("python", "ok" if good else "missing", "Python", f"{platform.python_version()} ({sys.executable})", "litwik needs Python 3.12 or later.")


def check_sqlite() -> None:
    try:
        conn = sqlite3.connect(":memory:")
        if not hasattr(conn, "enable_load_extension"):
            raise RuntimeError("this Python's SQLite cannot load extensions")
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        vec = conn.execute("SELECT vec_version()").fetchone()[0]
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        try:  # the knowledge base's search tables are contentless and deletable (build.py, paperindex.py): SQLite 3.43 or later
            conn.execute("CREATE VIRTUAL TABLE t2 USING fts5(x, content='', contentless_delete=1)")
        except sqlite3.Error as exc:
            add("sqlite", "missing", "SQLite", f"{sqlite3.sqlite_version} ({exc}): SQLite older than 3.43 can't open this database's search "
                "tables (FTS5 contentless_delete)", "Run litwik with a Python 3.12 that uv manages (`uv python install 3.12`; litwik's "
                "download and `uv sync` use one): its SQLite is current. An older distribution's Python is not enough.")
            return
        add("sqlite", "ok", "SQLite", f"{sqlite3.sqlite_version}, extensions load, sqlite-vec {vec}, full-text search (FTS5, contentless_delete)")
    except Exception as exc:  # noqa: BLE001 - every failure here is one line of the report
        add("sqlite", "missing", "SQLite", f"{type(exc).__name__}: {exc}",
            "Use a Python whose SQLite can load extensions and has FTS5: uv's Pythons (python-build-standalone), python.org's, or the "
            "distribution's on Debian and Ubuntu. pyenv's default build cannot load extensions.")


def check_torch() -> None:
    try:
        import torch

        on = install.device()
        name = torch.cuda.get_device_name(0) if on.startswith("cuda") and torch.cuda.is_available() else ""
        add("torch", "ok", "PyTorch", f"{torch.__version__}; the models run on {on}{f' ({name})' if name else ''}")
        if not on.startswith("cuda"):
            unusable = torch.cuda.is_available() and not os.environ.get("LITWIK_DEVICE", "").strip() and install.card_unusable(torch)
            add("gpu", "optional", "Graphics card",
                f"PyTorch {torch.__version__} is a CUDA build that cannot use this card ({torch.cuda.get_device_name(0)}): the models run "
                "on the processor, slower." if unusable else
                "PyTorch sees no CUDA graphics card: the models run on the processor, slower.", install.gpu_fix(torch))
    except Exception as exc:  # noqa: BLE001
        add("torch", "missing", "PyTorch", f"{type(exc).__name__}: {exc}", "Install PyTorch in litwik's Python (litwik's download brings it).")


def check_app() -> None:
    built = install.app_dir()
    add("app", "ok" if built else "missing", "The app", f"built, in {built}" if built else "not built",
        "In a checkout: `npm ci` and `npm run build` in web/ (Node.js 20.19 or later builds it; `npm test` needs Node.js 22). "
        "A downloaded litwik has it.")


def check_models() -> None:
    wikis = config.registry()
    homes: dict[str, Path] = {}
    for name, path in wikis.items():
        with contextlib.suppress(SystemExit, OSError, KeyError):
            wiki = config.load(config.find(str(path)))
            for model in (wiki.embed_model, wiki.rerank_model):
                homes.setdefault(f"{model} for {name}", wiki.hf_home)
    if not homes:
        add("models", "info", "Search models", f"No wiki yet. The first start after one is made downloads {config.DEFAULT_EMBED} and "
            f"{config.DEFAULT_RERANK} (about 3.4 GB), with the progress in the app.")
        return
    for label, hf in homes.items():
        model = label.split(" for ")[0]
        here = install.cached(model, hf)
        add(f"model:{label}", "ok" if here else "optional", "Search model", f"{label}: {'in the cache' if here else 'not downloaded yet'} ({hf})",
            "The app downloads it when it starts (`litwik service`), with the progress shown.")


def load_models() -> None:
    """Load both default models at their pinned commits and use them once (downloads them when they are missing)."""
    hf = os.environ.get("HF_HOME") or next((str(config.load(config.find(str(p))).hf_home) for p in config.registry().values()), None)
    try:
        for model in (config.DEFAULT_EMBED, config.DEFAULT_RERANK):
            if not install.cached(model, hf):
                print(f"  downloading {model} ...", flush=True)
                install.download(model, hf)
        if hf:
            os.environ.setdefault("HF_HOME", hf)
        from sentence_transformers import CrossEncoder, SentenceTransformer

        on, start = install.device(), time.monotonic()
        rev = config.MODEL_REVISIONS
        # in the precision the search loads them in (install.dtype)
        embed_dtype, rerank_dtype = install.dtype(on, "embed"), install.dtype(on, "rerank")
        embedder = SentenceTransformer(config.DEFAULT_EMBED, device=on, revision=rev.get(config.DEFAULT_EMBED),
                                       model_kwargs={"dtype": embed_dtype} if embed_dtype is not None else {})
        vector = embedder.encode(["Locomotion suppresses sound-evoked responses."], normalize_embeddings=True)[0]
        reranker = CrossEncoder(config.DEFAULT_RERANK, device=on, revision=rev.get(config.DEFAULT_RERANK),
                                model_kwargs={"torch_dtype": rerank_dtype} if rerank_dtype is not None else {})
        near, far = reranker.predict([("running and hearing", "Running suppresses sound responses in auditory cortex."),
                                      ("running and hearing", "The recipe needs two eggs.")])
        good = len(vector) > 0 and float(near) > float(far)
        add("models-run", "ok" if good else "missing", "Search models, used",
            f"embedding of {len(vector)} numbers; the reranker puts the related sentence first ({float(near):.2f} > {float(far):.2f}); "
            f"{time.monotonic() - start:.0f} s on {on} ({_precision(embedder)} and {_precision(reranker)})", "The models load but do not answer as they should: tell the litwik maintainer.")
    except Exception as exc:  # noqa: BLE001
        add("models-run", "missing", "Search models, used", f"{type(exc).__name__}: {str(exc)[:300]}",
            "Check the network on the first run (Hugging Face), and the free disk space (about 3.4 GB).")


def _precision(model) -> str:
    """The dtype a loaded sentence-transformers model's weights are in, e.g. float32."""
    try:
        import torch

        found = model.model if hasattr(model, "model") and isinstance(getattr(model, "model"), torch.nn.Module) else model
        return str(next(found.parameters()).dtype).replace("torch.", "")
    except Exception:  # noqa: BLE001
        return "?"


def check_programs() -> None:
    from . import pdftext

    found = pdftext.poppler()
    add("pdftotext", "ok" if found else "optional", "Poppler (pdftotext)", f"{found[0]} (Poppler {found[1]})" if found else "not found",
        "For papers read from a PDF and for PDF supplements: `winget install oschwartz10612.Poppler` on Windows, "
        "`sudo apt install poppler-utils` on Debian or Ubuntu.")
    from . import get_xpdf

    # What reads PDF supplements: their passages, which claims cite, were made with Xpdf 4 (parse.pdftotext). Downloaded
    # here when missing, unless downloads are off (get_xpdf.downloads_off).
    xpdf = get_xpdf.ensure()
    add("xpdf", "ok" if xpdf else "optional", "Xpdf (pdftotext, supplements)",
        f"Xpdf {xpdf[1]} reads PDF supplements: {xpdf[0]}" if xpdf else
        "Poppler only: already-indexed papers' supplements will not be re-read (new papers' are read with Poppler)",
        "Xpdf 4 reads PDF supplements as every builder has (Poppler's pdftotext lays them out otherwise, and the "
        f"claims citing their passages would lose their words): `litwik get-xpdf` installs it into {programs.xpdf_home()}"
        + (f" ({get_xpdf.downloads_off()}, so litwik did not download it by itself)." if get_xpdf.downloads_off() else "."))
    tesseract = programs.tesseract()  # what reads scanned PDFs (`litwik get-tesseract`)
    add("tesseract", "ok" if tesseract else "optional", "Tesseract (scanned PDFs)",
        f"{tesseract} (Tesseract {programs.version_of(tesseract) or 'version not read'})" if tesseract else "not found",
        f"scanned PDFs cannot be read: `litwik get-tesseract` installs Tesseract into {programs.tesseract_home()}")
    for name, what, fix in (("pdfimages", "Poppler (pdfimages)", "Comes with Poppler, as above."),
                            ("antiword", "antiword", "For .doc supplements: `sudo apt install antiword` on Debian or Ubuntu.")):
        where = programs.tool(name)
        add(name, "ok" if where else "optional", what, where or "not found", fix)
    from . import get_pandoc

    where = get_pandoc.ensure()  # downloaded here when missing, unless downloads are off, as Xpdf above
    add("pandoc", "ok" if where else "optional", "Pandoc", where or "not found",
        f"For citation styles in an export: `litwik get-pandoc` installs it into {programs.pandoc_home()}"
        + (f" ({get_xpdf.downloads_off()}, so litwik did not download it by itself)." if get_xpdf.downloads_off() else "."))
    claude = next((str(c) for c in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude") if c.is_file()), None)
    claude = claude or shutil.which("claude")
    behind = programs.claude_behind(claude)
    if behind:  # found, and older than the program litwik is built for: a newer model would be refused
        add("claude", "optional", "Claude Code", f"{claude} ({programs.version_of(claude)})", behind)
    else:
        add("claude", "ok" if claude else "optional", "Claude Code", f"{claude} ({programs.version_of(claude) or 'version not read'})" if claude else "not found",
            "Only for Claude on your own Claude plan: install it yourself (code.claude.com/docs/en/setup) and sign in to it. Claude with an "
            "API key, OpenRouter and a local model need no Claude Code.")


def check_home() -> None:
    home = config.home()
    there = next((p for p in (home, *home.parents) if p.exists()), None)
    writable = there is not None and os.access(there, os.W_OK)
    known = config.registry()
    add("home", "ok" if writable else "missing", "Settings folder", f"{home} ({len(known)} wiki{'' if len(known) == 1 else 's'} registered)",
        "litwik keeps its settings here; set LITWIK_HOME to a folder you can write to.")


def check_documents() -> None:
    """Where the documents written in the app are kept (one folder for every wiki), each registered wiki whose
    wiki.toml still sets the old [writer] dir, which litwik no longer reads, and, by name, each registered wiki that
    cannot be read on this computer."""
    try:
        root = config.documents_root()
    except config.ConfigError as exc:
        add("documents", "missing", "Documents folder", str(exc))
        return
    add("documents", "ok", "Documents folder", str(root))
    for name, spec in sorted(config.registry().items()):
        try:
            path = config.find(str(spec))
            with path.open("rb") as f:
                writer = tomllib.load(f).get("writer")
        except (config.ConfigError, OSError, tomllib.TOMLDecodeError) as exc:
            add(f"wiki-{name}", "optional", "Registered wiki", f"wiki '{name}' is registered at {spec}, but it cannot be read here: {exc}",
                f"connect the folder that holds it, or remove '{name}' from {config.home() / 'wikis.toml'}")
            continue
        if isinstance(writer, dict) and "dir" in writer:
            add(f"writer-{name}", "optional", "Old documents setting", f"wiki '{name}' sets [writer] dir, which litwik no longer reads",
                f"remove [writer] from {path}; documents are in {root}")


JATS = ('<article><front><article-meta><title-group><article-title>Running and hearing in the doctor\'s test</article-title>'
        '</title-group><abstract><p>A paper made by litwik doctor.</p></abstract></article-meta></front><body>'
        f'<sec><title>Results</title><p>Firing fell by a fifth while the {WORD} ran on the treadmill, and rose again at rest.</p></sec>'
        '<sec><title>Methods</title><p>Probes recorded for an hour while running speed was read from an encoder.</p></sec>'
        '</body><back></back></article>')


def smoke() -> None:
    """Make a wiki of one paper in a temp folder, build its index with no model, and search it."""
    start = time.monotonic()
    folder = Path(tempfile.mkdtemp(prefix="litwik_doctor_"))
    root = folder / "wiki"
    for sub in ("raw/papers", "wiki/sources", "kb", "home"):
        (root / sub).mkdir(parents=True)
    (root / "wiki.toml").write_text(f'name = "doctor"\ntitle = "Doctor\'s test"\n[kb]\ndir = "{(root / "kb").as_posix()}"\n', encoding="utf-8")
    (root / "raw" / "papers" / f"{PAPER_KEY}.xml").write_text(JATS, encoding="utf-8")
    (root / "wiki" / "sources" / f"{PAPER_KEY}.md").write_text("\n".join([
        "---", "type: source", 'title: "Running and hearing in the doctor\'s test"', "tags: [species/mouse, area/a1, state/locomotion]",
        f"citekey: {PAPER_KEY}", "authors: [Doctor A, Check B]", "year: 2026", "journal: Test", "doi: 10.0000/doctor", "species: [mouse]",
        "areas: [A1]", "state_variables: [locomotion]", f"raw: raw/papers/{PAPER_KEY}.xml", "evidence_basis: full-text", "figures: none",
        "---", "", "# Running and hearing", ""]), encoding="utf-8")
    keep = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG", "PYTHONPATH")
    env = {k: v for k, v in os.environ.items() if k in keep or k.startswith(("LC_", "PYAPP"))}
    env |= {"LITWIK_WIKI": str(root), "LITWIK_HOME": str(root / "home"), "LITWIK_DOCUMENTS": str(folder / "documents"),
            "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8", "LITWIK_NO_WIKIINDEX": "1"}

    def run(*argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "litwik", *argv], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=env, cwd=str(folder), timeout=600, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    try:
        built = run("build", "--no-embed")
        if built.returncode != 0:
            raise RuntimeError("build: " + (built.stderr or built.stdout).strip()[-400:])
        found = run("search", WORD, "--no-rerank", "-k", "3")
        if found.returncode != 0 or f"{PAPER_KEY}#p" not in found.stdout:
            raise RuntimeError("search: " + (found.stderr or found.stdout).strip()[-400:])
        add("smoke", "ok", "A small wiki, built and searched", f"one paper indexed and found by its words in {time.monotonic() - start:.0f} s")
    except Exception as exc:  # noqa: BLE001
        add("smoke", "missing", "A small wiki, built and searched", f"{type(exc).__name__}: {exc}",
            f"The steps ran in {folder}; run `litwik --wiki {root} build --no-embed` there to see the whole error.")
        return
    with contextlib.suppress(OSError):
        shutil.rmtree(folder)


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik doctor", description="Check that this install of litwik works.")
    parser.add_argument("--models", action="store_true", help="also load and use the two search models (downloads them when missing)")
    parser.add_argument("--no-smoke", action="store_true", help="skip building and searching a small wiki")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    args = parser.parse_args()
    # check_models after load_models: it downloads the models that are missing, which are then in the cache
    for step in (check_python, check_sqlite, check_torch, check_app, check_programs, check_home, check_documents):
        step()
    if args.models:
        load_models()
    check_models()
    if not args.no_smoke:
        smoke()
    failed = any(r["state"] == "missing" for r in RESULTS)
    if args.json:
        # "python": the interpreter litwik runs in (a launcher's own; CI runs the tests with it)
        print(json.dumps({"version": __version__, "ok": not failed, "python": sys.executable, "results": RESULTS}, indent=1))
    else:
        print(f"litwik {__version__} on {platform.system()} {platform.machine()}")
        mark = {"ok": "ok      ", "missing": "MISSING ", "optional": "optional", "info": "        "}
        for r in RESULTS:
            print(f"  {mark[r['state']]}  {r['what']}: {r['detail']}")
            if r["fix"]:
                print(f"            {r['fix']}")
        print("All that litwik needs is here." if not failed else "Something litwik needs is missing (MISSING above).")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

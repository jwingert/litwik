"""Tests for the shared review copy: send writes <doc>/share/<doc>-round-N.docx once, and Documents.check_shared takes
each changed snapshot of it in through Documents.receive, never the same bytes twice.

Run:  litwik's Python:  python tests/test_review_share.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki with its
knowledge base, and the documents folder. No model is loaded: documents.coverage is a stand-in. Drafts cite nothing,
so no Pandoc is needed. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_review_share_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)


def make_wiki(name: str) -> Path:
    root = T / "wikis" / name
    root.mkdir(parents=True)
    kb = T / "kb" / name
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "Wiki {name}"\n\n[kb]\ndir = "{kb.as_posix()}"\n', encoding="utf-8")
    return root / "wiki.toml"


WIKI = make_wiki("a")
os.environ["LITWIK_WIKI"] = str(WIKI)  # common.py reads the active wiki when it is imported

from litwik import build, common, config, documents  # noqa: E402

documents.coverage = lambda statement, passages, *args, **kwargs: [0.9 for _ in passages]  # no model

_wiki = config.load(WIKI)
_wiki.kb_dir.mkdir(parents=True, exist_ok=True)
_conn = common.connect(_wiki.db_path)
_conn.executescript(build.SCHEMA)
_conn.commit()
_conn.close()

RESULTS: list[tuple[bool, str]] = []
DRAFT = '<p data-id="p1">One paragraph.</p>\n<p data-id="p2">Two.</p>\n'


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def docs() -> documents.Documents:
    return documents.Documents(config.load(WIKI))


def new_doc(title: str, draft: str = DRAFT) -> tuple[documents.Documents, str, Path]:
    d = docs()
    doc = d.create(title)["id"]
    d.save(doc, draft)
    return d, doc, d.folder(doc)


def share_of(folder: Path, doc: str, n: int = 1) -> Path:
    return folder / "share" / f"{doc}-round-{n}.docx"


def round_json(folder: Path, n: int = 1) -> dict:
    return json.loads((folder / "reviews" / f"round-{n}" / "round.json").read_text(encoding="utf-8"))


def write_round_json(folder: Path, data: dict, n: int = 1) -> None:
    (folder / "reviews" / f"round-{n}" / "round.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def edited(source: Path, out: Path, text: str = " Added words.", wid: int = 901) -> None:
    """A copy of `source` with a tracked insertion at the end of the paragraph that holds the p1 bookmark."""
    with zipfile.ZipFile(source) as z:
        entries = {n: z.read(n) for n in z.namelist()}
    x = entries["word/document.xml"].decode("utf-8")
    para = re.search(r'<w:p>(?:(?!</w:p>).)*w:name="_lw_p1"(?:(?!</w:p>).)*</w:p>', x, flags=re.S).group(0)
    ins = (f'<w:ins w:id="{wid}" w:author="Boss" w:date="2026-12-10T00:00:00Z"><w:r><w:t xml:space="preserve">{text}</w:t>'
           "</w:r></w:ins>")
    x = x.replace(para, para[:-len("</w:p>")] + ins + "</w:p>")
    entries["word/document.xml"] = x.encode("utf-8")
    data = Path(str(out) + ".building")
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for name, blob in entries.items():
            z.writestr(name, blob)
    os.replace(data, out)


def states(result: dict) -> list[tuple[int, str]]:
    return [(r["n"], r["state"]) for r in result["rounds"]]


def test_send_writes_share_copy():
    d, doc, folder = new_doc("Share copy")
    sent = d.send(doc)
    share = share_of(folder, doc)
    data = (folder / "reviews" / "round-1" / "sent.docx").read_bytes()
    check(share.is_file() and share.read_bytes() == data, "send writes share/<doc>-round-1.docx with the bytes of sent.docx")
    check(round_json(folder).get("shared") == {"file": f"share/{doc}-round-1.docx", "sent": hashlib.sha256(data).hexdigest(), "taken": []},
          "round.json records the share file, the sha256 of what was sent and nothing taken")
    check(sent.get("shared") == f"share/{doc}-round-1.docx", "send returns the share file's path")
    check([r.get("shared") for r in d.rounds(doc)] == [f"share/{doc}-round-1.docx"], "rounds() lists the share file of each round")
    check([p.name for p in (folder / "share").iterdir()] == [share.name], "no temp file is left in share/")


def test_send_refuses_taken_share_name():
    d, doc, folder = new_doc("Share taken", "<p>One paragraph.</p>\n<p>Two.</p>\n")
    share = share_of(folder, doc)
    share.parent.mkdir()
    share.write_bytes(b"mine")
    draft = (folder / "draft.html").read_bytes()
    status = None
    try:
        d.send(doc)
    except documents.DocumentError as exc:
        status = exc.status
    check(status == 409, f"send refuses a share file name already taken with 409 ({status})")
    check(not (folder / "reviews" / "round-1").exists(), "no reviews/round-1 is made")
    check(share.read_bytes() == b"mine", "the file already there is left as it was")
    check((folder / "draft.html").read_bytes() == draft, "draft.html is unchanged (no block ids written)")


def test_check_unchanged_takes_nothing():
    d, doc, folder = new_doc("Share unchanged")
    d.send(doc)
    got = d.check_shared(doc)
    check(states(got) == [(1, "unchanged")], f"a check right after send finds the copy unchanged ({states(got)})")
    check(round_json(folder)["returned"] == [], "nothing is taken in")


def test_check_takes_changed_copy_once():
    d, doc, folder = new_doc("Share changed")
    d.send(doc)
    edited(folder / "reviews" / "round-1" / "sent.docx", share_of(folder, doc))
    got = d.check_shared(doc)["rounds"]
    items = round_json(folder)["returned"][-1]["items"] if round_json(folder)["returned"] else []
    check(len(got) == 1 and got[0]["state"] == "taken" and got[0].get("items") == 1, f"a changed copy is taken in, one item ({got})")
    check([(i["kind"], i.get("unit")) for i in items] == [("edit", "p1")], f"the item is the edit of p1 ({items})")
    again = d.check_shared(doc)["rounds"]
    check([r["state"] for r in again] == ["seen"], f"checking again finds the same bytes seen ({again})")
    check(len(round_json(folder)["returned"]) == 1, "the same bytes are never taken in twice")


def test_check_new_snapshot_new_copy():
    d, doc, folder = new_doc("Share second")
    d.send(doc)
    share = share_of(folder, doc)
    edited(folder / "reviews" / "round-1" / "sent.docx", share)
    d.check_shared(doc)
    edited(folder / "reviews" / "round-1" / "sent.docx", share, " More words.", 902)
    got = d.check_shared(doc)["rounds"]
    check(len(got) == 1 and got[0]["state"] == "taken" and got[0].get("returned") == 1, f"a second edit is taken in as returned 1 ({got})")
    check(len(round_json(folder)["returned"]) == 2, "round 1 has two returned copies")


def test_check_unreadable_stamps_nothing():
    d, doc, folder = new_doc("Share unreadable")
    d.send(doc)
    share = share_of(folder, doc)
    share.write_bytes(b"PK\x03\x04")
    got = d.check_shared(doc)["rounds"]
    check(len(got) == 1 and got[0]["state"] == "unreadable" and got[0].get("why"), f"a share file that cannot be read is reported ({got})")
    check(round_json(folder)["shared"]["taken"] == [] and round_json(folder)["returned"] == [], "nothing is stamped or taken in")
    edited(folder / "reviews" / "round-1" / "sent.docx", share)
    got = d.check_shared(doc)["rounds"]
    check([r["state"] for r in got] == ["taken"], f"the next check takes the edited copy ({got})")


def test_check_skips_legacy_round():
    d, doc, folder = new_doc("Share legacy")
    d.send(doc)
    data = round_json(folder)
    data.pop("shared")
    write_round_json(folder, data)
    got = d.check_shared(doc)
    check(got == {"rounds": []}, f"a round with no shared copy is skipped ({got})")


def test_check_missing_file():
    d, doc, folder = new_doc("Share missing")
    d.send(doc)
    share_of(folder, doc).unlink()
    before = (folder / "reviews" / "round-1" / "round.json").read_bytes()
    got = d.check_shared(doc)
    check(states(got) == [(1, "missing")], f"a deleted share file is missing ({states(got)})")
    check((folder / "reviews" / "round-1" / "round.json").read_bytes() == before, "round.json is unchanged")


def test_check_share_folder_not_traversable():
    d, doc, folder = new_doc("Share no access")
    d.send(doc)
    share_dir = share_of(folder, doc).parent
    # a folder that cannot be searched makes even asking whether the file is a link fail. chmod cannot make one on
    # Windows (or for a privileged process), so the PermissionError is raised at that question for files in the folder
    original = Path.is_symlink

    def refused(self: Path) -> bool:
        if self.parent == share_dir:
            raise PermissionError(13, "Permission denied", str(self))
        return original(self)

    Path.is_symlink = refused
    try:
        got = d.check_shared(doc)["rounds"]
    except Exception as exc:  # noqa: BLE001 - the check must report the round, not raise
        got = [{"raised": f"{type(exc).__name__}: {exc}"}]
    finally:
        Path.is_symlink = original
    check(len(got) == 1 and got[0].get("state") == "unreadable" and got[0].get("why"),
          f"a share folder that cannot be searched makes the round unreadable, with why ({got})")
    check(round_json(folder)["shared"]["taken"] == [] and round_json(folder)["returned"] == [], "nothing is stamped or taken in")


def test_check_reads_derived_path():
    d, doc, folder = new_doc("Share derived")
    d.send(doc)
    data = round_json(folder)
    data["shared"]["file"] = "../draft.html"
    write_round_json(folder, data)
    got = d.check_shared(doc)
    check(states(got) == [(1, "unchanged")], f"the check reads share/<doc>-round-1.docx, not the path in round.json ({states(got)})")


def test_upload_unchanged():
    d, doc, folder = new_doc("Share upload")
    d.send(doc)
    copy = T / "upload-edited.docx"
    edited(folder / "reviews" / "round-1" / "sent.docx", copy)
    d.receive(doc, 0, "back.docx", copy.read_bytes())
    data = round_json(folder)
    check(data["shared"]["taken"] == [] and len(data["returned"]) == 1, "an upload is taken in and stamps nothing")


SERVICE: list[str] = []  # the address of the one service the route tests share, once started


def call(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """One request to a service made by create_app with wiki a alone (started on first use), as the web app sends it."""
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request

    from litwik import service, servicetoken

    if not SERVICE:
        import uvicorn

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = service.create_app({"a": config.load(WIKI)}, port)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        SERVICE.append(f"http://127.0.0.1:{port}")
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(urllib.request.Request(SERVICE[0] + "/api/health", headers={"X-Litwik": "1", **servicetoken.header()}), timeout=5):
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(SERVICE[0] + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:  # an answer that is not JSON (no such route): its text, for the message
        return status, {"error": raw.decode("utf-8", "replace")}


def test_route_checks_shared():
    d, doc, folder = new_doc("Share route check")
    base = f"/api/wikis/a/documents/{doc}/reviews"
    status, sent = call("POST", base, {})
    check(status == 200, f"POST .../reviews sends round 1 ({status} {sent})")
    edited(folder / "reviews" / "round-1" / "sent.docx", share_of(folder, doc))
    status, got = call("POST", base + "/shared", {})
    rounds = got.get("rounds") if isinstance(got, dict) else None
    check(status == 200 and bool(rounds) and rounds[0]["state"] == "taken",
          f"POST .../reviews/shared takes the edited copy in ({status} {got})")
    status, listed = call("GET", base)
    check(status == 200 and isinstance(listed, list) and [r.get("shared") for r in listed] == [f"share/{doc}-round-1.docx"],
          f"GET .../reviews lists the round's share file ({status} {listed})")


def test_route_send_answers_shared():
    d, doc, folder = new_doc("Share route send")
    status, sent = call("POST", f"/api/wikis/a/documents/{doc}/reviews", {})
    check(status == 200 and sent.get("shared") == f"share/{doc}-round-1.docx", f"POST .../reviews answers the share file ({status} {sent})")


if __name__ == "__main__":
    for test in (test_send_writes_share_copy, test_send_refuses_taken_share_name, test_check_unchanged_takes_nothing,
                 test_check_takes_changed_copy_once, test_check_new_snapshot_new_copy, test_check_unreadable_stamps_nothing,
                 test_check_skips_legacy_round, test_check_missing_file, test_check_share_folder_not_traversable,
                 test_check_reads_derived_path, test_upload_unchanged,
                 test_route_checks_shared, test_route_send_answers_shared):
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - one broken test is reported and the rest still run
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

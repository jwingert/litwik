"""Tests for the writer (documents.py) through the service's routes.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_documents.py

Documents are written in a temp folder. The AC knowledge base is only read: citations, figures and the sentence
check use its real papers. The lookup of bibliographic records by DOI is replaced by a stand-in, so nothing is
fetched. Export runs the real Pandoc, and the PDF check runs the real Word when it is installed. Needs the GPU
models (the check scores sentences with the reranker). Exit code 0 when every check passes.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
T = Path(tempfile.mkdtemp(prefix="litwik_documents_test_"))
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
from litwik import config, service  # noqa: E402

AC = config.active()
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
DOCS = "/api/wikis/ac/documents"
import uvicorn  # noqa: E402

app = service.create_app({"ac": AC}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
from litwik import documents  # noqa: E402

LOOKUPS: list[str] = []


def stand_in(doi: str):
    """What doi.org would answer: a full record for one DOI, nothing for the rest."""
    LOOKUPS.append(doi)
    if doi == "10.1038/nature13724":
        return {"type": "article-journal", "title": "A synaptic and circuit basis for corollary discharge in the auditory cortex",
                "author": [{"family": "Schneider", "given": "David M."}, {"family": "Nelson", "given": "Anders"},
                           {"family": "Mooney", "given": "Richard"}],
                "issued": {"date-parts": [[2014, 9, 11]]}, "container-title": "Nature", "volume": "513", "page": "189-194",
                "DOI": "10.1038/nature13724"}
    return None


documents.csl_by_doi = stand_in


def call(path: str, body: dict | None = None, method: str | None = None, raw: bool = False):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            payload, status, headers = r.read(), r.status, r.headers
    except urllib.error.HTTPError as exc:
        payload, status, headers = exc.read(), exc.code, exc.headers
    return status, (payload if raw else json.loads(payload or b"{}")), headers


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)

KEY = "schneider-2014-corollary-discharge"
print("== 1. Documents are folders")
status, listing, _ = call(DOCS)
check(status == 200 and listing["documents"] == [] and Path(listing["folder"]) == T / "documents", "an empty documents folder lists nothing")
status, doc, _ = call(DOCS, {"title": "Motor signals in auditory cortex: a review"})
D = f"{DOCS}/{doc['id']}"
folder = Path(doc["path"])
check(status == 200 and doc["id"] == "motor-signals-in-auditory-cortex-a-review" and doc["markdown"].startswith("# Motor signals")
      and all((folder / n).exists() for n in ("draft.md", "document.json", "refs.json", "figures", "context", "exports")),
      "a new document gets its folder, draft, bibliography and subfolders")
check(call(DOCS, {"title": "Motor signals in auditory cortex: a review"})[1]["id"].endswith("-2"), "a second document of the same title gets its own folder")
check(call(f"{DOCS}/no-such-document")[0] == 404 and call(f"{DOCS}/..%2F..")[0] == 404, "an unknown or unsafe name is 404")

print("\n== 2. Citations and the bibliography")
status, cited, _ = call(f"{D}/cite", {"citekey": KEY})
check(status == 200 and cited == {"key": KEY, "label": "Schneider et al. 2014", "title": cited["title"], "incomplete": False}
      and LOOKUPS == ["10.1038/nature13724"], "citing a paper of the corpus looks its record up by DOI")
call(f"{D}/cite", {"citekey": KEY})
check(LOOKUPS == ["10.1038/nature13724"] and len(json.loads((folder / "refs.json").read_text(encoding="utf-8"))) == 1,
      "citing it again adds nothing and looks nothing up")
status, other, _ = call(f"{D}/cite", {"citekey": "zhou-2014-scaling-down"})
check(status == 200 and other["incomplete"] and other["label"].startswith("Zhou") and other["key"] == "zhou-2014-scaling-down",
      "when the lookup fails the entry is built from the wiki and marked incomplete")
status, wl, _ = call("/api/wikis/ac/works?ingested=0&limit=1")
work = wl["items"][0]
status, w, _ = call(f"{D}/cite", {"work": work["id"]})
check(status == 200 and w["key"] and w["key"] != work["id"] and str(work["year"]) in w["key"] and w["incomplete"],
      f"a work that is not ingested gets a key of its own ({w.get('key')})")
check(call(f"{D}/cite", {"citekey": "no-such-paper"})[0] == 404 and call(f"{D}/cite", {})[0] == 400, "citing nothing, or an unknown paper, is refused")
check(call(f"{D}/cite", {"doi": "10.9999/unknown"})[0] == 502, "a DOI that cannot be looked up is not cited from nothing")

print("\n== 3. Figures")
import sqlite3  # noqa: E402

c = sqlite3.connect(f"file:{AC.db_path.as_posix()}?mode=ro", uri=True)
fig_id, fig_path = c.execute("SELECT pid, image FROM passages WHERE kind = 'figure' AND image != '' AND citekey = ? LIMIT 1",
                             ("kuchibhotla-2017-parallel-inhibition",)).fetchone()
c.close()
CLAIM = ("Movement suppresses sound-evoked responses of excitatory neurons in mouse auditory cortex, through local inhibition "
         "recruited by motor cortex")
# the passage of that paper the claim rests on: the best match the search finds
status, found, _ = call(f"/api/wikis/ac/search?q={urllib.request.quote(CLAIM)}&paper={KEY}&kind=body&k=1")
passage = (found["hits"][0]["pid"], found["hits"][0]["text"])
status, fig, _ = call(f"{D}/figures", {"figure": fig_id})
check(status == 200 and (folder / fig["file"]).read_bytes() == Path(fig_path).read_bytes() and fig["markdown"].startswith("![")
      and f"@{fig_id.split('#')[0]}#" in fig["markdown"], "a figure of the corpus is copied in, with a caption that cites it")
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
status, up, _ = call(f"{D}/figures", {"name": "my result (v2).png", "data": base64.b64encode(PNG).decode()})
check(status == 200 and up["file"] == "figures/my-result-v2-.png".replace("-.png", ".png") or (folder / up.get("file", "x")).read_bytes() == PNG,
      f"an uploaded image is saved under a safe name ({up.get('file')})")
check(call(f"{D}/figures", {"name": "notes.exe", "data": "AAAA"})[0] == 400 and call(f"{D}/figures", {"figure": "nope#fig9"})[0] == 404,
      "a file that is not an image, or an unknown figure, is refused")
status, img, headers = call(f"{D}/file?path={up['file']}", raw=True)
check(status == 200 and img == PNG and call(f"{D}/file?path=..%2F..%2Fwiki.toml")[0] == 404, "the document's own files are served, and nothing outside it")

print("\n== 4. Saving")
pid = passage[0].split("#")[1]
DRAFT = f"""# Motor signals in auditory cortex: a review

## Movement suppresses auditory responses

{CLAIM} [@{KEY}#{pid}].
Adult neurogenesis in the dentate gyrus declines with chronic stress in rodents [@{KEY}#{pid}].
Locomotion scales down both excitatory and inhibitory synaptic input to layer 2/3 neurons of auditory cortex.
A second paper is cited by hand here [@zhou-2014-scaling-down; @never-added-2020-key].

{fig['markdown']}

```
[@{KEY}] inside code is not a citation
```
"""
status, saved, _ = call(D, {"markdown": DRAFT, "stamp": doc["stamp"], "style": ""}, "PUT")
check(status == 200 and not saved["conflict"] and saved["stamp"] != doc["stamp"] and (folder / "draft.md").read_text(encoding="utf-8") == DRAFT,
      "a save writes the draft and returns its new stamp")
status, stale, _ = call(D, {"markdown": "overwritten", "stamp": doc["stamp"]}, "PUT")
check(status == 200 and stale["conflict"] and stale["markdown"] == DRAFT and (folder / "draft.md").read_text(encoding="utf-8") == DRAFT,
      "a save from a stale copy changes nothing and returns the current text")
check(documents.citations(DRAFT)[:2] == [(KEY, pid), (KEY, pid)] and len(documents.citations(DRAFT)) == 5
      and "#" + pid not in documents.without_passages(DRAFT).split("```")[0].replace("![", ""),
      "citations are read with their passage parts, and code is skipped")
status, listing, _ = call(DOCS)
mine = next(d for d in listing["documents"] if d["id"] == doc["id"])
check(mine["citations"] == 5 and mine["words"] > 50, "the list shows each document's size")

print("\n== 5. Checking sentences against the corpus")
status, report, _ = call(f"{D}/check", {})
sents = report["sentences"]
by = {s["sentence"][:24]: s for s in sents}
good, bad, uncited, hand = by["Movement suppresses soun"], by["Adult neurogenesis in th"], by["Locomotion scales down b"], by["A second paper is cited "]
check(status == 200 and report["summary"]["sentences"] == 4 and report["cutoff"] > 0, f"four sentences are checked (cutoff {report['cutoff']})")
check(not good["flags"] and good["citations"][0]["pid"] == passage[0] and good["citations"][0]["relevance"] >= report["cutoff"],
      f"a sentence that matches its cited passage passes (relevance {good['citations'][0]['relevance']})")
check(any("does not clearly match the cited passage" in f for f in bad["flags"]) and bad["citations"][0]["relevance"] < report["cutoff"],
      f"a sentence that does not match its cited passage is flagged (relevance {bad['citations'][0]['relevance']})")
check(not uncited["citations"] and uncited["suggestion"] and uncited["suggestion"]["pid"].startswith("zhou-2014-scaling-down#"),
      f"an uncited sentence the corpus covers gets a passage to consider ({(uncited['suggestion'] or {}).get('pid')})")
check(any("never-added-2020-key: not in this document's bibliography yet" in f for f in hand["flags"])
      and [c["in_corpus"] for c in hand["citations"]] == [True, False] and hand["citations"][0].get("suggested"),
      "a key cited by hand is checked against its paper, and an unknown key is flagged")

print("\n== 6. Export")
check(doc["can_export"]["docx"], "Pandoc is found")
status, out, _ = call(f"{D}/export", {"format": "docx"})
docx = Path(out.get("path", ""))
check(status == 200 and docx.is_file() and docx.parent == folder / "exports" and any("never-added-2020-key" in w for w in out["warnings"]),
      "a .docx is written, and Pandoc's warning about the unknown key is passed on")
with zipfile.ZipFile(docx) as z:
    xml = z.read("word/document.xml").decode("utf-8")
    media = [n for n in z.namelist() if n.startswith("word/media/")]
check("Schneider" in xml and "2014" in xml and "References" in xml and "Nature" in xml, "citations are formatted and a reference list is added")
check(f"#{pid}" not in xml and xml.count(f"@{KEY}") == 1 and "inside code is not a citation" in xml,
      "passage parts do not reach the Word file, and the key inside the code block is left as text")
check(len(media) == 1, "the embedded figure is in the Word file")
check("zhou-2014-scaling-down" in {r["id"] for r in json.loads((folder / "refs.json").read_text(encoding="utf-8"))},
      "a corpus paper cited by hand is added to the bibliography at export")
status, dl, headers = call(out["url"], raw=True)
check(status == 200 and dl[:2] == b"PK" and "attachment" in (headers.get("content-disposition") or ""), "the export can be downloaded")
check(call(f"{D}/export", {"format": "rtf"})[0] == 400, "an unknown format is refused")
status, styled, _ = call(D, {"markdown": DRAFT, "style": "../x"}, "PUT")
check(status == 400, "a citation style name is checked")
if doc["can_export"]["pdf"]:
    status, out, _ = call(f"{D}/export", {"format": "pdf"})
    pdf = Path(out.get("path", "x"))
    check(status == 200 and pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-", "a PDF is made through Word"
          + ("" if status == 200 else f": {out.get('error', '')[:200]}"))
else:
    print("  skipped: PDF export needs Word on Windows")

print("\n== 7. Agents can read the drafts")
from litwik.agents import WikiTools  # noqa: E402

tools = WikiTools(AC)
ok, text = tools.call("list_documents", {})
ok2, draft = tools.call("read_document", {"document": doc["id"]})
check(ok and doc["id"] in text and ok2 and "Movement suppresses" in draft and KEY in json.loads(draft)["cited"], "the agent tools list and read documents")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

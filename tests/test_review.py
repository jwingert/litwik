"""Tests for the Word round trip (review.py, and the rounds in documents.py) through the service's routes.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_review.py

Documents are written in a temp folder; the files that are "sent" are real .docx files from litwik's own writer.
The reviewed copies are made two ways: by editing the sent file's XML the way Word records tracked changes
(always), and by Microsoft Word itself with change tracking on (when Word is installed), so that the reader is
tried on what Word really writes. Exit code 0 when every check passes.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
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
T = Path(tempfile.mkdtemp(prefix="litwik_review_test_"))
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
from litwik import config, review, richdoc, service, servicetoken  # noqa: E402

AC = config.active()
RESULTS: list[tuple[bool, str]] = []
KEY = "schneider-2014-corollary-discharge"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


print("== 1. Carrying a reviewer's changes into the draft, on its own")
BLOCK = f'<p data-id="p1">Movement <strong>suppresses</strong> responses in <em>auditory cortex</em> <span data-cite="{KEY}#p7"></span>. A second sentence follows.</p>'
SENT = "Movement suppresses responses in auditory cortex (Schneider et al. 2014). A second sentence follows."


def merged(revised: str, block: str = BLOCK, sent: str = SENT) -> tuple[str, list[str]]:
    node = richdoc.parse(block).find("p")[0]
    skipped = review.merge_inline(node, sent, revised)
    return richdoc.serialize(node, inner=False), skipped


out, left = merged("Movement strongly suppresses responses in auditory cortex (Schneider et al. 2014).")
check(out == f'<p data-id="p1">Movement strongly <strong>suppresses</strong> responses in <em>auditory cortex</em> <span data-cite="{KEY}#p7"></span>.</p>' and not left,
      "an edit is carried into the block, leaving its formatting and the citation as they were")
out, left = merged(SENT.replace("auditory cortex", "auditory sensory cortex") + " And a third.")
check("<em>auditory sensory cortex</em>" in out and out.endswith("A second sentence follows. And a third.</p>") and not left,
      "a word added inside italic text is italic; text added at the end is added at the end")
out, left = merged(SENT.replace("2014", "2015"))
check(out == BLOCK and len(left) == 1 and '"2014" changed to "2015"' in left[0], "an edit that falls on a formatted citation is named, not guessed at")
out, left = merged("Movement strongly suppresses responses in auditory cortex (Schneider et al. 2014, their Fig. 2). A second sentence follows.")
check("Movement strongly <strong>suppresses</strong>" in out and len(left) == 1 and "their Fig. 2" in left[0], "what has a certain place is applied, and the rest is named")
out, left = merged("Responses fall in auditory cortex (Schneider et al 2014).", f'<p>Responses fall in auditory cortex <span data-cite="{KEY}"></span>.</p>',
                   "Responses fall in auditory cortex (Schneider et al. 2014).")
check(out.endswith("</span>.</p>") and left, "a full stop inside the formatted citation is not mistaken for the sentence's own")
check(merged(SENT)[0] == BLOCK, "no change gives the same block")
check(review.merge_parts("See `x_1` and $a_2$ in [the docs](https://example.org/a_2).", "See x_1 and a2 in the docs.", "See x_1 and a2 in the manual.")
      == ("See `x_1` and $a_2$ in [the manual](https://example.org/a_2).", []), "plain text held as Markdown is merged the same way, code and addresses left alone")
blank = {"anchor": None, "original": "", "revised": "", "changes": [], "comments": [], "inserted": False, "deleted": False, "joined": None}
got = review.review([blank | {"anchor": "p1", "original": "One.", "revised": "One."}, blank | {"original": "A reference", "revised": "A reference"}],
                    [blank | {"anchor": "p1", "original": "One.", "revised": "One.", "joined": {"author": "R", "date": "2026-11-21"}},
                     blank | {"original": "A reference", "revised": "A reference"}, blank | {"original": "Retyped without tracking.", "revised": "Retyped without tracking."}],
                    [{"id": "p1", "kind": "paragraph"}])
check([(i["kind"], i.get("structural", False)) for i in got] == [("comment", True), ("added", False)] and got[1]["text"] == "Retyped without tracking.",
      "a joined paragraph is reported; an unanchored paragraph that was sent is not an addition, a new one is")
M = review.NOTE_MARK  # how a footnote's number reads in a paragraph's text from Word
NOTED = ('<p data-id="p1">Movement <strong>suppresses</strong> responses<span data-footnote="true" data-id="f1">In <em>mouse</em> cortex.</span> during locomotion.</p>')
NOTED_SENT = f"Movement suppresses responses{M} during locomotion."
out, left = merged(f"Movement strongly suppresses responses{M} during running.", NOTED, NOTED_SENT)
check(out == NOTED.replace("Movement ", "Movement strongly ").replace("locomotion", "running") and not left,
      "an edit around a footnote's number leaves the footnote where it stands, with its text")
out, left = merged("Movement suppresses responses during locomotion.", NOTED, NOTED_SENT)
check(out == '<p data-id="p1">Movement <strong>suppresses</strong> responses during locomotion.</p>' and not left,
      "a footnote whose number the reviewer deleted is taken out")
out, left = merged(f"Movement suppresses responses{M} during locomotion.{M}", NOTED, NOTED_SENT)
check(out == NOTED and len(left) == 1 and left[0].startswith("a footnote added after") and M not in left[0],
      "a footnote the reviewer added is named for the author, and its mark is never put in the draft as text")

# ---------------------------------------------------------------- the service
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app({"ac": AC}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
from litwik import documents  # noqa: E402

documents.csl_by_doi = lambda doi: {"type": "article-journal", "title": "A synaptic and circuit basis for corollary discharge in the auditory cortex",
                                    "author": [{"family": "Schneider", "given": "David M."}, {"family": "Nelson", "given": "Anders"},
                                               {"family": "Mooney", "given": "Richard"}],
                                    "issued": {"date-parts": [[2014]]}, "container-title": "Nature", "DOI": doi}


def call(path: str, body: dict | None = None, method: str | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)

DRAFT = (f'<p data-style="title" data-id="t0">Round trip</p>\n'
         f'<p data-id="p1" style="text-align: justify">Movement <strong>suppresses</strong> tone-evoked responses in mouse auditory cortex <span data-cite="{KEY}#p7"></span>. '
         'A second sentence follows here.</p>\n'
         '<p data-id="p2">Locomotion scales down <em>synaptic input</em> to layer 2/3 neurons.</p>\n'
         '<p data-id="p3">This paragraph will be removed by the reviewer.</p>\n'
         '<ul><li><p data-id="l1">first item</p></li><li><p data-id="l2">second item</p></li></ul>\n'
         '<table data-id="tb"><tbody><tr><td><p data-id="c1">cell one</p></td><td><p data-id="c2">cell two</p></td></tr></tbody></table>\n')
status, doc = call("/api/wikis/ac/documents", {"title": "Round trip"})
D = f"/api/wikis/ac/documents/{doc['id']}"
folder = Path(doc["path"])
call(f"{D}/cite", {"citekey": KEY})
status, saved = call(D, {"html": DRAFT, "stamp": doc["stamp"]}, "PUT")


def draft() -> str:
    return (folder / "draft.html").read_text(encoding="utf-8")


print("\n== 2. Sending a round")
status, sent = call(f"{D}/reviews", {"note": "first full draft"})
sent_docx = Path(sent.get("path", ""))
xml = zipfile.ZipFile(sent_docx).read("word/document.xml").decode("utf-8") if sent_docx.is_file() else ""
check(status == 200 and sent["n"] == 1 and sent["units"] == 8 and sent_docx.name == "sent.docx", "a round writes the file to send")
check(set(re.findall(r'w:name="_lw_(\w+)"', xml)) == {"t0", "p1", "p2", "p3", "l1", "l2", "c1", "c2"}, "every block has a hidden bookmark in the Word file, table cells too")
plain = re.sub(r"<[^>]+>", "", xml)
check("(Schneider et al. 2014)" in plain and "#p7" not in plain and '<w:jc w:val="both"/>' in xml and "<w:b/>" in xml,
      "the file reads as a normal manuscript: citations formatted, formatting kept, no markup")
check((sent_docx.parent / "sent.html").read_text(encoding="utf-8") == DRAFT and draft() == DRAFT, "what was sent is kept beside it, and the draft is untouched")
status, rounds = call(f"{D}/reviews")
check(status == 200 and [(r["n"], r["note"], r["returned"]) for r in rounds] == [(1, "first full draft", [])], "the round is listed")
with urllib.request.urlopen(urllib.request.Request(BASE + sent["url"], headers=servicetoken.header()), timeout=60) as got:
    named, body = got.headers.get("Content-Disposition", ""), got.read()
check(f"{doc['id']}-round-1.docx" in named and body[:2] == b"PK", f"the download is named after the document and the round: {named}")

A = 'w:author="Reviewer A" w:date="2026-11-20T10:00:00Z"'
B = 'w:author="Reviewer B" w:date="2026-11-21T09:00:00Z"'
RUN = '<w:r><w:t xml:space="preserve">'


def ins(text: str, who: str, n: int) -> str:
    return f'<w:ins w:id="{n}" {who}><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:ins>'


def gone(text: str, who: str, n: int) -> str:
    return f'<w:del w:id="{n}" {who}><w:r><w:delText xml:space="preserve">{text}</w:delText></w:r></w:del>'


def reviewed(source: Path, out: Path, edits) -> None:
    """A copy of `source` whose document.xml has been edited as Word records tracked changes."""
    with zipfile.ZipFile(source) as z:
        entries = {n: z.read(n) for n in z.namelist()}
    x = entries["word/document.xml"].decode("utf-8")
    for old, new in edits:
        assert x.count(old) == 1, (old[:80], x.count(old))
        x = x.replace(old, new)
    entries["word/document.xml"] = x.encode("utf-8")
    entries["word/comments.xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?><w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:comment w:id="77" w:author="Reviewer A" w:date="2026-11-20T10:05:00Z"><w:p><w:r><w:t>Both excitatory and inhibitory?</w:t></w:r></w:p>'
        "</w:comment></w:comments>").encode("utf-8")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)


def para(text: str, name: str) -> str:
    """The whole <w:p> that carries a block's bookmark."""
    return re.search(rf'<w:p>(?:(?!</w:p>).)*w:name="_lw_{name}"(?:(?!</w:p>).)*</w:p>', text, flags=re.S).group(0)


def upload(path: Path, name: str, n: int | None = None, where: str | None = None):
    address = f"{where or D}/reviews/{n}/returned" if n else f"{where or D}/reviews/returned"
    return call(address, {"name": name, "data": base64.b64encode(path.read_bytes()).decode()})


def decide(item: str, decision: str, returned: int = 0, n: int = 1):
    return call(f"{D}/reviews/{n}/decide", {"returned": returned, "item": item, "decision": decision})[1]


p2, p3 = para(xml, "p2"), para(xml, "p3")
first = [
    (f"{RUN}Movement </w:t></w:r>", f'{RUN}Movement </w:t></w:r>{ins("strongly ", A, 901)}'),
    (f"{RUN}. A second sentence follows here.</w:t></w:r>", f'{RUN}.</w:t></w:r>{gone(" A second sentence follows here.", A, 903)}'),
    (p2, p2.replace("<w:bookmarkEnd", '<w:commentRangeStart w:id="77"/><w:bookmarkEnd', 1).replace("</w:p>", '<w:commentRangeEnd w:id="77"/><w:r><w:commentReference w:id="77"/></w:r></w:p>')
     + f'<w:p>{ins("A paragraph the reviewer added.", A, 904)}</w:p>'),
    (p3, re.sub(r"<w:r><w:t[^>]*>([^<]*)</w:t></w:r>", lambda m: gone(m.group(1), A, 905), p3)),
    (f"{RUN}first item</w:t></w:r>", f'{gone("first", A, 906)}{ins("primary", A, 907)}{RUN} item</w:t></w:r>'),
    (f"{RUN}cell two</w:t></w:r>", f'{RUN}cell two</w:t></w:r>{ins(" edited", A, 908)}'),
]
reviewed(sent_docx, T / "from-a.docx", first)

print("\n== 3. Reading a reviewed copy")
status, state = upload(T / "from-a.docx", "Round trip - Reviewer A.docx", 1)
items = state["returned"][0]["items"] if status == 200 else []
kinds = [(i["kind"], i.get("unit") or i.get("after")) for i in items]
check(status == 200 and kinds == [("edit", "p1"), ("edit", "p1"), ("comment", "p2"), ("added", "p2"), ("removed", "p3"), ("edit", "l1"), ("edit", "c2")],
      f"the reviewer's work is read as items in order; the reference list is not taken for additions: {kinds}")
if len(items) != 7:
    print("\nthe items are not as expected, so the rest cannot run")
    server.should_exit = True
    sys.exit(1)
e1, e1b, c1, a1, r1, e2, e3 = items
check(e1["revised"] == "Movement strongly suppresses tone-evoked responses in mouse auditory cortex (Schneider et al. 2014). A second sentence follows here."
      and e1b["revised"] == "Movement suppresses tone-evoked responses in mouse auditory cortex (Schneider et al. 2014)."
      and all(e["author"] == "Reviewer A" and e["date"] == "2026-11-20" and not e["untracked"] and e["where"].startswith("Movement suppresses") for e in (e1, e1b)),
      "each edit of a paragraph gives the text before and after it alone, who, when, and where it is")
check([e["diff"] for e in (e1, e1b)] == [[{"op": "ins", "text": "strongly "}], [{"op": "del", "text": " A second sentence follows here."}]], "and a diff to show")
check(a1["text"] == "A paragraph the reviewer added." and a1["author"] == "Reviewer A" and c1["text"] == "Both excitatory and inhibitory?"
      and c1["quote"].startswith("Locomotion scales down") and r1["sent"] == "This paragraph will be removed by the reviewer." and r1["tracked"],
      "an added paragraph, a comment with the text it is on, and a removed paragraph")
check(call(f"{D}/reviews/1/returned", {"name": "x.docx", "data": base64.b64encode(b"not a docx").decode()})[0] == 400
      and call(f"{D}/reviews/9/returned", {"name": "x.docx", "data": "UEs="})[0] == 404, "a file that is not a .docx, or an unknown round, is refused")

status, places = call(f"{D}/reviews/1/marks?returned=0")
check(status == 200 and set(places["marks"]) == {i["id"] for i in items} and call(f"{D}/reviews/1/marks?returned=9")[0] == 404,
      f"the service gives a place in the draft for each item, and 404 for a copy that is not there ({status})")

print("\n== 4. Deciding")
first_half = decide(e1["id"], "accept")
r = decide(e1b["id"], "accept")
check(first_half["outcome"] == r["outcome"] == "accepted" and f'<p data-id="p1" style="text-align: justify">Movement strongly <strong>suppresses</strong> tone-evoked responses in mouse auditory cortex '
      f'<span data-cite="{KEY}#p7"></span>.</p>' in draft() and r["html"] == draft() and r["stamp"] != saved["stamp"],
      "accepting both edits changes the draft, with its formatting, the citation and the passage it rests on intact")
r = decide(a1["id"], "accept")
check(re.search(r'to layer 2/3 neurons\.</p>\n<p data-id="\w+">A paragraph the reviewer added\.</p>\n<p data-id="p3">', draft()), "an added paragraph goes in after the one it followed, with an id of its own")
r = decide(r1["id"], "accept")
check('data-id="p3"' not in draft() and "will be removed" not in draft(), "a removed paragraph is taken out")
r = decide(e2["id"], "reject")
check(r["outcome"] == "rejected" and ">first item<" in draft(), "rejecting leaves the draft as it was")
r = decide(e3["id"], "accept")
check(r["outcome"] == "accepted" and '<td><p data-id="c2">cell two edited</p></td>' in draft(), "an edit inside a table cell is applied in the cell")
decide(c1["id"], "resolve")
status, state = call(f"{D}/reviews/1")
decisions = {k: v["outcome"] for k, v in state["returned"][0]["decisions"].items()}
check(decisions == {e1["id"]: "accepted", e1b["id"]: "accepted", a1["id"]: "accepted", r1["id"]: "accepted", e2["id"]: "rejected", e3["id"]: "accepted", c1["id"]: "resolved"}
      and call(f"{D}/reviews")[1][0]["open"] == 0, "each decision is recorded, and the round shows nothing left open")
decide(e2["id"], "reopen")
check(call(f"{D}/reviews")[1][0]["open"] == 1 and call(f"{D}/reviews/1/decide", {"returned": 0, "item": "nope", "decision": "accept"})[0] == 404
      and call(f"{D}/reviews/1/decide", {"returned": 0, "item": e2["id"], "decision": "maybe"})[0] == 400,
      "a decision can be reopened; an unknown item or decision is refused")
r = decide(e2["id"], "accept")
check(r["outcome"] == "accepted" and '<li><p data-id="l1">primary item</p></li>' in draft(), "a list item is edited in place")

print("\n== 5. A second reviewer, and what is not applied by guesswork")
second = [(f"{RUN}(Schneider et al. 2014)</w:t></w:r>", f'{RUN}(Schneider et al. </w:t></w:r>{gone("2014", B, 911)}{ins("2015", B, 912)}{RUN})</w:t></w:r>'),
          (f"{RUN}Locomotion scales down </w:t></w:r>", f'{RUN}Locomotion </w:t></w:r>{ins("reliably ", B, 913)}{RUN}scales down </w:t></w:r>'),
          (para(xml, "l2"), para(xml, "l2") + f'<w:p><w:pPr><w:rPr><w:ins w:id="916" {B}/></w:rPr></w:pPr>{ins("third item", B, 917)}</w:p>'),
          (f"{RUN}second item</w:t></w:r>", f'{RUN}second item</w:t></w:r>{ins(" of two", B, 914)}'),
          (f"{RUN}References</w:t></w:r>", f'{RUN}References</w:t></w:r>{ins(" cited", B, 915)}')]
reviewed(sent_docx, T / "from-b.docx", second)
status, state = upload(T / "from-b.docx", "from B.docx", 1)
b_items = state["returned"][1]["items"] if status == 200 else []
b_kinds = [(i["kind"], i.get("unit") or i.get("after")) for i in b_items]
check(status == 200 and b_kinds == [("edit", "p1"), ("edit", "p2"), ("edit", "l2"), ("added", "l2"), ("edit", None)],
      f"a second reviewer's copy is read beside the first: {b_kinds}")
if len(b_items) != 5:
    print("\nthe items are not as expected, so the rest cannot run")
    server.should_exit = True
    sys.exit(1)
b1, b2, b3, b4, b5 = b_items
before = draft()
r = decide(b1["id"], "accept", 1)
check(r["outcome"] == "by hand" and "citation" in r["why"] and '"2014" changed to "2015"' in r["why"] and draft() == before,
      f"an edit on a citation is left for the author: {r['why'][:60]}...")
(folder / "draft.html").write_text(draft().replace("Locomotion scales down", "Locomotion clearly scales down"), encoding="utf-8")
r = decide(b2["id"], "accept", 1)
check(r["outcome"] == "accepted" and "edited since" in r["why"] and '<p data-id="p2">Locomotion clearly reliably scales down <em>synaptic input</em> to layer 2/3 neurons.</p>' in draft(),
      "an edit to a paragraph the author has changed since is applied to the paragraph as it stands, and says so")
r = decide(b4["id"], "accept", 1)
check(r["outcome"] == "accepted" and re.search(r'<li><p data-id="l2">second item</p></li><li><p data-id="\w+">third item</p></li></ul>', draft()),
      "a paragraph added after a list item becomes a list item")
(folder / "draft.html").write_text(draft().replace('<li><p data-id="l2">second item</p></li>', ""), encoding="utf-8")
before = draft()
r = decide(b3["id"], "accept", 1)
check(r["outcome"] == "by hand" and "no longer in the draft" in r["why"] and draft() == before, "an edit to a paragraph the author has deleted is left for the author")
r = decide(b5["id"], "accept", 1)
check(r["outcome"] == "by hand" and "reference list" in r["why"] and draft() == before, "a change outside the draft's own paragraphs is shown, and left for the author")
decide(b1["id"], "resolve", 1)
check(state["returned"][1]["name"] == "from B.docx" and [x["open"] for x in call(f"{D}/reviews")[1][0]["returned"]] == [0, 2],
      "each returned copy keeps its own name and its own count of open items; what waits to be applied by hand stays open")

WORD = shutil.which("pwsh") or shutil.which("powershell")
has_word = os.name == "nt" and WORD and any(Path(p, "Microsoft Office").is_dir() for p in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if p)
print("\n== 6. A copy reviewed in Microsoft Word itself")
if not has_word:
    print("  skipped: Microsoft Word was not found")
else:
    status, sent2 = call(f"{D}/reviews", {"note": "second draft"})
    script = T / "review.ps1"
    script.write_text(r"""
param([string]$Sent, [string]$Returned)
$ErrorActionPreference = 'Stop'
Copy-Item $Sent $Returned -Force
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($Returned)
    $doc.TrackRevisions = $true
    $r = $doc.Content
    $null = $r.Find.Execute('strongly', $true, $true, $false, $false, $false, $true, 0, $false, 'robustly', 1)
    $r = $doc.Content
    $null = $r.Find.Execute('2014)', $true, $false, $false, $false, $false, $true, 0, $false, '2014, their Fig. 2)', 1)
    $r = $doc.Content
    if ($r.Find.Execute('A paragraph the reviewer added.')) { $r.InsertParagraphAfter(); $r.InsertAfter('Word added this paragraph.') }
    $r = $doc.Content
    if ($r.Find.Execute('primary item')) { $null = $doc.Comments.Add($r, 'Is this item needed?') }
    $doc.Save()
    $doc.Close($false)
} finally { $word.Quit() }
""", encoding="utf-8")
    back = T / "from-word.docx"
    done = subprocess.run([WORD, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Sent", sent2["path"], "-Returned", str(back)],
                          capture_output=True, text=True, timeout=240)
    check(done.returncode == 0 and back.is_file(), "Word opened the file litwik wrote, tracked four changes and saved it" + ("" if done.returncode == 0 else f": {done.stderr[:300]}"))
    status, state = upload(back, "from Word.docx") if back.is_file() else (0, {})
    check(status == 200 and state["n"] == 2, "a copy sent in without naming its round is filed under the round it was made from")
    w_items = state["returned"][0]["items"] if status == 200 else []
    w_kinds = sorted((i["kind"], i.get("unit") or i.get("after") or "") for i in w_items)
    check(status == 200 and [k for k, _ in w_kinds] == ["added", "comment", "edit", "edit"], f"Word's own tracked changes and comment are read, and nothing else: {w_kinds}")
    w_edits = [i for i in w_items if i["kind"] == "edit"]
    if len(w_edits) == 2:
        word, cited = w_edits
        r = decide(word["id"], "accept", 0, 2)
        check(r["outcome"] == "accepted"
              and f'Movement robustly <strong>suppresses</strong> tone-evoked responses in mouse auditory cortex <span data-cite="{KEY}#p7"></span>.' in draft(),
              f"accepting Word's edit of a word changes the prose: {r['outcome']}")
        before = draft()
        r = decide(cited["id"], "accept", 0, 2)
        check(r["outcome"] == "by hand" and "their Fig. 2" in r["why"] and "citation" in r["why"] and draft() == before,
              f"the change inside the citation is left to the author: {r['why'][:80]}...")
        check(call(f"{D}/reviews")[1][1]["returned"][0]["open"] == 3, "an edit left to apply by hand stays open until it is finished")
        check(decide(cited["id"], "resolve", 0, 2)["outcome"] == "resolved" and call(f"{D}/reviews")[1][1]["returned"][0]["open"] == 2, "and can then be marked done")
    added = next((i for i in w_items if i["kind"] == "added"), None)
    if added:
        r = decide(added["id"], "accept", 0, 2)
        check(r["outcome"] == "accepted" and re.search(r'A paragraph the reviewer added\.</p>\n<p data-id="\w+">Word added this paragraph\.</p>', draft()),
              "and Word's new paragraph goes in where it was put")
    comment = next((i for i in w_items if i["kind"] == "comment"), {})
    check(comment.get("text") == "Is this item needed?" and comment.get("quote") == "primary item" and comment.get("author"), "the comment has its text, its place and its author")

    print("\n== 7. Sending the next round as tracked changes")
    status, sent3 = call(f"{D}/reviews", {"note": "revision", "tracked": True})
    tracked = Path(sent3.get("path", "x"))
    check(status == 200 and tracked.name == "tracked.docx" and tracked.is_file(), "the revision is written as a file with tracked changes"
          + ("" if status == 200 else f": {sent3.get('error', '')[:300]}"))
    if tracked.is_file():
        raw = review.read(tracked)
        authors = {c["author"] for p in raw for c in p["changes"]}
        marked = " ".join(c["text"] for p in raw for c in p["changes"] if c["kind"] == "ins")
        check(authors == {documents.REVISION_AUTHOR} and "robustly" in marked and "Word added this paragraph." in marked,
              f"Word's comparison marks what changed since the last round, under one author name: {sorted(authors)}")
        clean = review.read(tracked, accept={documents.REVISION_AUTHOR})
        fresh = review.read(tracked.with_name("sent.docx"))
        check([" ".join(p["revised"].split()) for p in clean] == [" ".join(p["original"].split()) for p in fresh] and not any(p["changes"] for p in clean),
              "with those marks taken as made, the file reads as the new draft")
        kept = [p["anchor"] for p in clean if p["anchor"]]
        check(kept == [p["anchor"] for p in fresh if p["anchor"]], f"the bookmarks survive Word's comparison ({len(kept)} of {len([p for p in fresh if p['anchor']])})")
        status, state = upload(tracked, "unchanged.docx")
        left_items = state["returned"][0]["items"] if status == 200 and state["n"] == 3 else ["?"]
        check(status == 200 and state["n"] == 3 and left_items == [], f"a copy that comes back unchanged is filed under its round and holds nothing to decide ({len(left_items)} items)")
        reviewed(tracked, T / "tracked-back.docx", [("Word added this paragraph.", f'Word added this </w:t></w:r>{ins("short ", A, 990)}{RUN}paragraph.')])
        status, state = upload(T / "tracked-back.docx", "tracked back.docx")
        t_items = state["returned"][1]["items"] if status == 200 else []
        check(len(t_items) == 1 and t_items[0]["kind"] == "edit" and t_items[0]["author"] == "Reviewer A" and "short" in t_items[0]["revised"],
              f"a reviewer's change on top of the revision marks is told apart from them ({[(i['kind'], i.get('author')) for i in t_items]})")
        if len(t_items) == 1:
            r = decide(t_items[0]["id"], "accept", 1, 3)
            check(r["outcome"] == "accepted" and "Word added this short paragraph." in draft(), "and is merged into the draft")
        status, state = upload(T / "from-a.docx", "late.docx")
        check(status == 200 and state["n"] == 1 and len(state["returned"]) == 3, "a late copy of the first round still finds the first round")
print("\n== 8. Footnotes in the round trip")
NOTES_DRAFT = ('<p data-style="title" data-id="t0">Notes</p>\n'
               f'<p data-id="a1">Movement suppresses responses<span data-footnote="true" data-id="fa">Measured in <em>mouse</em> auditory cortex <span data-cite="{KEY}#p7"></span>.</span> '
               'during locomotion.</p>\n'
               '<p data-id="a2">A second paragraph with its own note.<span data-footnote="true" data-id="fb">This note will lose its number.</span> And more.</p>\n'
               '<p data-id="a3">A third paragraph.</p>\n')
status, ndoc = call("/api/wikis/ac/documents", {"title": "Notes in a round"})
N = f"/api/wikis/ac/documents/{ndoc['id']}"
nfolder = Path(ndoc["path"])
call(f"{N}/cite", {"citekey": KEY})
call(N, {"html": NOTES_DRAFT, "stamp": ndoc["stamp"]}, "PUT")


def ndraft() -> str:
    return (nfolder / "draft.html").read_text(encoding="utf-8")


def ndecide(item: str, decision: str, returned: int = 0, n: int = 1):
    return call(f"{N}/reviews/{n}/decide", {"returned": returned, "item": item, "decision": decision})[1]


status, nsent = call(f"{N}/reviews", {"note": "with footnotes"})
nsent_docx = Path(nsent.get("path", ""))
with zipfile.ZipFile(nsent_docx) as z:
    body_xml, notes_xml = z.read("word/document.xml").decode("utf-8"), z.read("word/footnotes.xml").decode("utf-8")
check(status == 200 and nsent["units"] == 6 and set(re.findall(r'w:name="_lw_(\w+)"', body_xml)) == {"t0", "a1", "a2", "a3"}
      and re.findall(r'w:name="_lw_(\w+)"', notes_xml) == ["fa", "fb"], "a round sends each footnote with a hidden bookmark of its own, in the footnotes part")
as_sent = review.read(nsent_docx)
by_anchor = {p["anchor"]: p for p in as_sent if p["anchor"]}
check([(p["anchor"], p["note"]) for p in as_sent if p["anchor"]] == [("t0", False), ("a1", False), ("a2", False), ("a3", False), ("fa", True), ("fb", True)]
      and by_anchor["a1"]["original"] == f"Movement suppresses responses{M} during locomotion."
      and by_anchor["fa"]["original"] == "Measured in mouse auditory cortex (Schneider et al. 2014)." and not any(p["changes"] for p in as_sent),
      "the file reads back as its paragraphs, then its footnotes; a footnote's number is a mark in its paragraph, not a change")
REF = '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="{}"/></w:r>'
fb_para = re.search(r'<w:footnote w:id="2">(<w:p>.*?</w:p>)</w:footnote>', notes_xml).group(1)
new_note = (f'<w:footnote w:id="3"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr><w:ins w:id="941" {A}><w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
            f'<w:footnoteRef/></w:r></w:ins>{ins(" A note the reviewer added.", A, 942)}</w:p></w:footnote>')
with zipfile.ZipFile(nsent_docx) as z:
    entries = {n: z.read(n) for n in z.namelist()}
changed_body = body_xml
for old, new in ((REF.format(2), f'<w:del w:id="930" {A}>{REF.format(2)}</w:del>'),
                 (f"{RUN}A third paragraph.</w:t></w:r>", f'{RUN}A third paragraph.</w:t></w:r><w:ins w:id="931" {A}>{REF.format(3)}</w:ins>')):
    assert changed_body.count(old) == 1, (old[:80], changed_body.count(old))
    changed_body = changed_body.replace(old, new)
changed_notes = notes_xml
for old, new in ((f"{RUN}Measured in </w:t></w:r>", f'{RUN}Measured in </w:t></w:r>{ins("awake ", A, 932)}'),
                 (fb_para, fb_para.replace("<w:bookmarkEnd", '<w:commentRangeStart w:id="77"/><w:bookmarkEnd', 1)
                  .replace("</w:p>", '<w:commentRangeEnd w:id="77"/><w:r><w:commentReference w:id="77"/></w:r></w:p>')),
                 ("</w:footnotes>", new_note + "</w:footnotes>")):
    assert changed_notes.count(old) == 1, (old[:80], changed_notes.count(old))
    changed_notes = changed_notes.replace(old, new)
entries["word/document.xml"], entries["word/footnotes.xml"] = changed_body.encode("utf-8"), changed_notes.encode("utf-8")
entries["word/comments.xml"] = ('<?xml version="1.0" encoding="UTF-8"?><w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                                '<w:comment w:id="77" w:author="Reviewer A" w:date="2026-11-20T10:05:00Z"><w:p><w:r><w:t>Why a footnote?</w:t></w:r></w:p>'
                                "</w:comment></w:comments>").encode("utf-8")
with zipfile.ZipFile(T / "notes-from-a.docx", "w", zipfile.ZIP_DEFLATED) as z:
    for name, data in entries.items():
        z.writestr(name, data)
status, state = upload(T / "notes-from-a.docx", "notes from A.docx", 1, N)
n_items = state["returned"][0]["items"] if status == 200 else []
n_kinds = [(i["kind"], i.get("unit") or i.get("after"), bool(i.get("note"))) for i in n_items]
check(status == 200 and n_kinds == [("edit", "a2", False), ("edit", "a3", False), ("edit", "fa", True), ("comment", "fb", True), ("added", "fb", True)],
      f"changes and a comment inside footnotes are read, and so are a footnote taken out and one put in: {n_kinds}")
if len(n_items) == 5:
    gone_ref, new_ref, in_note, on_note, new_one = n_items
    check(in_note["revised"] == "Measured in awake mouse auditory cortex (Schneider et al. 2014)." and in_note["author"] == "Reviewer A"
          and on_note["text"] == "Why a footnote?" and on_note["quote"] == "This note will lose its number." and new_one["text"] == "A note the reviewer added.",
          "an edit in a footnote has its text before and after; a comment has the footnote's words; a new footnote has its own")
    r = ndecide(in_note["id"], "accept")
    check(r["outcome"] == "accepted" and f'<span data-footnote="true" data-id="fa">Measured in awake <em>mouse</em> auditory cortex <span data-cite="{KEY}#p7"></span>.</span>' in ndraft(),
          "accepting an edit in a footnote changes the footnote, with its formatting and citation intact")
    before = ndraft()
    r = ndecide(new_ref["id"], "accept")
    check(r["outcome"] == "by hand" and "a footnote added after" in r["why"] and ndraft() == before and M not in ndraft(),
          f"a footnote number the reviewer put in is left for the author, and no mark reaches the draft: {r['why'][:70]}")
    r = ndecide(new_one["id"], "accept")
    check(r["outcome"] == "by hand" and "new footnote" in r["why"] and ndraft() == before, "and so are the new footnote's words")
    r = ndecide(gone_ref["id"], "accept")
    check(r["outcome"] == "accepted" and '<p data-id="a2">A second paragraph with its own note. And more.</p>' in ndraft() and 'data-id="fb"' not in ndraft(),
          "accepting the deletion of a footnote's number takes the footnote out of the draft")
if has_word:
    call(N, {"html": NOTES_DRAFT, "stamp": call(N)[1]["stamp"]}, "PUT")
    status, nsent2 = call(f"{N}/reviews", {"note": "for Word"})
    script = T / "notes.ps1"
    script.write_text(r"""
param([string]$Sent, [string]$Returned)
$ErrorActionPreference = 'Stop'
Copy-Item $Sent $Returned -Force
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($Returned)
    "notes=$($doc.Footnotes.Count)"
    $doc.TrackRevisions = $true
    $r = $doc.Footnotes.Item(1).Range
    $null = $r.Find.Execute('mouse', $true, $true, $false, $false, $false, $true, 0, $false, 'awake mouse', 1)
    $r = $doc.Content
    $null = $r.Find.Execute('during locomotion', $true, $false, $false, $false, $false, $true, 0, $false, 'during running', 1)
    $doc.Save()
    $doc.Close($false)
} finally { $word.Quit() }
""", encoding="utf-8")
    back = T / "notes-from-word.docx"
    done = subprocess.run([WORD, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Sent", nsent2["path"], "-Returned", str(back)],
                          capture_output=True, text=True, timeout=240)
    check(done.returncode == 0 and "notes=2" in done.stdout and back.is_file(), "Word opens the round's file, finds its two footnotes, and tracks a change in one and one in the text"
          + ("" if done.returncode == 0 else f": {done.stderr[:300]}"))
    status, state = upload(back, "notes from Word.docx", where=N) if back.is_file() else (0, {})
    w_items = state["returned"][0]["items"] if status == 200 else []
    w_kinds = sorted((i["kind"], i.get("unit") or "", bool(i.get("note"))) for i in w_items)
    check(status == 200 and state["n"] == 2 and w_kinds == [("edit", "a1", False), ("edit", "fa", True)],
          f"in the copy Word saved, the two changes are read and the footnotes' numbers are not taken for changes: {w_kinds}")
    for item in w_items:
        ndecide(item["id"], "accept", 0, 2)
    check('Movement suppresses responses<span data-footnote="true" data-id="fa">Measured in awake <em>mouse</em> auditory cortex ' in ndraft()
          and "</span> during running.</p>" in ndraft() and ndraft().count("data-footnote") == 2, "both are merged, the footnotes staying where they stand")
    status, nsent3 = call(f"{N}/reviews", {"note": "revision", "tracked": True})
    tracked = Path(nsent3.get("path", "x"))
    check(status == 200 and tracked.name == "tracked.docx" and tracked.is_file(), "a revision with footnotes is sent as tracked changes"
          + ("" if status == 200 else f": {nsent3.get('error', '')[:300]}"))
    if tracked.is_file():
        clean = review.read(tracked, accept={documents.REVISION_AUTHOR})
        fresh = review.read(tracked.with_name("sent.docx"))
        flat = lambda text: " ".join(text.split())  # noqa: E731
        check([(p["note"], flat(p["revised"])) for p in clean] == [(p["note"], flat(p["original"])) for p in fresh] and not any(p["changes"] for p in clean)
              and sum(p["note"] for p in clean) == 2 and sum(p["revised"].count(M) for p in clean) == 2,
              "Word's comparison keeps the footnotes: with its marks taken as made, the file reads as the new draft, notes and all")
        marked = " ".join(c["text"] for p in review.read(tracked) for c in p["changes"] if c["kind"] == "ins")
        check("awake" in marked and "running" in marked, "what changed since the last round is marked, in the text and in the footnote")
        # Word's comparison keeps the bookmarks of the text and can drop a footnote's: such a footnote is matched by its wording
        status, state = upload(tracked, "notes unchanged.docx", where=N)
        left_items = state["returned"][0]["items"] if status == 200 and state["n"] == 3 else ["?"]
        check([p["anchor"] for p in clean if p["anchor"] and not p["note"]] == ["t0", "a1", "a2", "a3"] and left_items == [],
              f"an unchanged copy of it holds nothing to decide, whichever bookmarks Word kept in the footnotes ({[p['anchor'] for p in clean if p['note']]})")
        with zipfile.ZipFile(tracked) as z:
            entries = {n: z.read(n) for n in z.namelist()}
        notes_now = entries["word/footnotes.xml"].decode("utf-8")
        found = re.search(r"This note will lose its number\.</w:t></w:r>", notes_now)
        check(found is not None, "the second footnote's words are in the compared file as one run")
        if found:
            entries["word/footnotes.xml"] = (notes_now[:found.end()] + ins(" Or will it?", A, 995) + notes_now[found.end():]).encode("utf-8")
            with zipfile.ZipFile(T / "notes-tracked-back.docx", "w", zipfile.ZIP_DEFLATED) as z:
                for name, data in entries.items():
                    z.writestr(name, data)
            status, state = upload(T / "notes-tracked-back.docx", "notes tracked back.docx", where=N)
            t_items = state["returned"][1]["items"] if status == 200 else []
            check([(i["kind"], i.get("unit"), bool(i.get("note")), i.get("author")) for i in t_items] == [("edit", "fb", True, "Reviewer A")],
                  f"a reviewer's change in a footnote, on top of the revision marks, is read as that footnote's: {[(i['kind'], i.get('unit')) for i in t_items]}")
            if len(t_items) == 1:
                r = ndecide(t_items[0]["id"], "accept", 1, 3)
                check(r["outcome"] == "accepted" and '<span data-footnote="true" data-id="fb">This note will lose its number. Or will it?</span>' in ndraft(),
                      "and is merged into the footnote")
else:
    print("  skipped: Microsoft Word was not found, so a copy with footnotes was not reviewed in Word")

status, other = call("/api/wikis/ac/documents", {"title": "No rounds yet"})
O = f"/api/wikis/ac/documents/{other['id']}"
check(call(f"{O}/reviews", {"tracked": True})[0] == 400 and upload(T / "from-a.docx", "x.docx", where=O)[0] == 404,
      "tracked changes need an earlier round to compare with, and a returned copy needs a round to belong to")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

"""Tests for the Word round trip (review.py, and the rounds in documents.py) through the service's routes.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_review.py

Documents are written in a temp folder; the real Pandoc writes the files that are "sent". The reviewed copies are
made two ways: by editing the sent file's XML the way Word records tracked changes (always), and by Microsoft Word
itself with change tracking on (when Word is installed), so that the reader is tried on what Word really writes.
Exit code 0 when every check passes.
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
from litwik import config, review, service  # noqa: E402

AC = config.active()
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


print("== 1. Anchors and the merge, on their own")
DRAFT = """# Round trip

Movement suppresses tone-evoked responses in mouse auditory cortex [@schneider-2014-corollary-discharge#p7]. A second sentence follows here.

Locomotion scales down *synaptic input* to layer 2/3 neurons.

This paragraph will be removed by the reviewer.

- first item
- second item

```
code is not anchored
```

| a | b |
|---|---|
| 1 | 2 |
"""
anchored, units = review.anchor(DRAFT)
check([(u["id"], u["kind"]) for u in units] == [("lwb0", "heading"), ("lwb1", "paragraph"), ("lwb2", "paragraph"), ("lwb3", "paragraph"),
                                                ("lwb4", "list item"), ("lwb5", "list item")], "headings, paragraphs and list items get anchors, in order")
check(anchored.replace("[]{#lwb0}", "").count("[]{#lwb") == 5 and re.sub(r"\[\]\{#lwb\d+\}", "", anchored) == DRAFT
      and "```\ncode is not anchored" in anchored and "\n| a | b |" in anchored, "removing the anchors gives the draft back; code and tables are untouched")
check(units[1]["markdown"].startswith("Movement suppresses") and units[4]["markdown"] == "first item", "each unit keeps its own Markdown")
M = "Movement *suppresses* responses in **auditory cortex** [@schneider-2014-corollary-discharge#p7]. A second sentence follows."
SENT = "Movement suppresses responses in auditory cortex (Schneider et al. 2014). A second sentence follows."
check(review.merge(M, SENT, "Movement strongly suppresses responses in auditory cortex (Schneider et al. 2014).")
      == ("Movement strongly *suppresses* responses in **auditory cortex** [@schneider-2014-corollary-discharge#p7].", ""),
      "an edit is carried into the Markdown, leaving emphasis and the citation as they were")
check(review.merge(M, SENT, SENT + " And a third.")[0] == M + " And a third.", "text added at the end is added at the end")
new, why = review.merge(M, SENT, SENT.replace("2014", "2015"))
check(new is None and "citation" in why, "an edit that falls on a rendered citation is not guessed at")
END = "Responses fall in auditory cortex [@schneider-2014-corollary-discharge]."
check(review.merge(END, "Responses fall in auditory cortex (Schneider et al. 2014).", "Responses fall in auditory cortex (Schneider et al 2014).")[0] is None
      and review.merge(END, "Responses fall in auditory cortex (Schneider et al. 2014).", "Responses fall sharply in auditory cortex (Schneider et al. 2014).")[0]
      == "Responses fall sharply in auditory cortex [@schneider-2014-corollary-discharge].",
      "a full stop inside the rendered citation is not mistaken for the sentence's own")
check(review.merge("See `x_1` and $a_2$ in [the docs](https://example.org/a_2) {#sec:one}.", "See x_1 and a2 in the docs.", "See x_1 and a2 in the manual.")
      == ("See `x_1` and $a_2$ in [the manual](https://example.org/a_2) {#sec:one}.", ""), "code, maths, link addresses and attributes are left alone")
check(review.merge("Plain text here.", "Plain text here.", "Plain text here.") == ("Plain text here.", ""), "no change gives the same text")
part, left = review.merge_parts(M, SENT, "Movement strongly suppresses responses in auditory cortex (Schneider et al. 2014, their Fig. 2). A second sentence follows.")
check(part == M.replace("Movement ", "Movement strongly ") and len(left) == 1 and "their Fig. 2" in left[0] and "2014" in left[0],
      f"changes with a certain place are carried over, and the one inside a citation is named: {left}")
blank = {"anchor": None, "original": "", "revised": "", "changes": [], "comments": [], "inserted": False, "deleted": False, "joined": None}
got = review.review([blank | {"anchor": "lwb0", "original": "One.", "revised": "One."}, blank | {"original": "Table cell", "revised": "Table cell"}],
                    [blank | {"anchor": "lwb0", "original": "One.", "revised": "One.", "joined": {"author": "R", "date": "2026-11-21"}},
                     blank | {"original": "Table cell", "revised": "Table cell"}, blank | {"original": "Retyped without tracking.", "revised": "Retyped without tracking."}],
                    [{"id": "lwb0", "kind": "paragraph", "markdown": "One."}])
check([(i["kind"], i.get("structural", False)) for i in got] == [("comment", True), ("added", False)] and got[1]["text"] == "Retyped without tracking.",
      "a joined paragraph is reported; an unanchored paragraph that was sent is not an addition, a new one is")
check([(d["op"], d["text"]) for d in review.inline_diff("a b c", "a x c")] == [("same", "a "), ("del", "b"), ("ins", "x"), ("same", " c")],
      "a word-level diff for display")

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
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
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

status, doc = call("/api/wikis/ac/documents", {"title": "Round trip"})
D = f"/api/wikis/ac/documents/{doc['id']}"
folder = Path(doc["path"])
call(f"{D}/cite", {"citekey": "schneider-2014-corollary-discharge"})
status, saved = call(D, {"markdown": DRAFT, "stamp": doc["stamp"]}, "PUT")

print("\n== 2. Sending a round")
status, sent = call(f"{D}/reviews", {"note": "first full draft"})
sent_docx = Path(sent.get("path", ""))
xml = zipfile.ZipFile(sent_docx).read("word/document.xml").decode("utf-8") if sent_docx.is_file() else ""
check(status == 200 and sent["n"] == 1 and sent["units"] == 6 and sent_docx.name == "sent.docx", "a round writes the file to send")
check(sorted(set(re.findall(r'w:name="_(lwb\d+)"', xml))) == [f"lwb{i}" for i in range(6)], "every unit has a hidden bookmark in the Word file")
check("Schneider et al. 2014" in xml and "#p7" not in xml and "[]{" not in xml, "the file reads as a normal manuscript: citations formatted, no markup")
check((sent_docx.parent / "sent.md").read_text(encoding="utf-8") == DRAFT, "what was sent is kept beside it")
status, rounds = call(f"{D}/reviews")
check(status == 200 and [(r["n"], r["note"], r["returned"]) for r in rounds] == [(1, "first full draft", [])], "the round is listed")
with urllib.request.urlopen(BASE + sent["url"], timeout=60) as got:
    named, body = got.headers.get("Content-Disposition", ""), got.read()
check(f"{doc['id']}-round-1.docx" in named and body[:2] == b"PK", f"the download is named after the document and the round: {named}")
with urllib.request.urlopen(BASE + sent["url"].split("&as=")[0] + "&as=..%2F..%2Fevil.exe", timeout=60) as got:
    check("sent.docx" in got.headers.get("Content-Disposition", ""), "a download name that is not a .docx file name is ignored")

A = 'w:author="Reviewer A" w:date="2026-11-20T10:00:00Z"'
RUN = '<w:r><w:t xml:space="preserve">'


def reviewed(source: Path, out: Path, edits) -> None:
    """A copy of `source` whose document.xml has been edited as Word records tracked changes."""
    with zipfile.ZipFile(source) as z:
        entries = {n: z.read(n) for n in z.namelist()}
    x = entries["word/document.xml"].decode("utf-8")
    for old, new in edits:
        assert x.count(old) == 1, (old, x.count(old))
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
    """The whole <w:p> that carries a bookmark."""
    return re.search(rf'<w:p>(?:(?!</w:p>).)*w:name="_{name}"(?:(?!</w:p>).)*</w:p>', text, flags=re.S).group(0)


p2, p3 = para(xml, "lwb2"), para(xml, "lwb3")
first = [
    ("Movement suppresses ", f"Movement </w:t></w:r><w:del w:id=\"901\" {A}><w:r><w:delText>suppresses</w:delText></w:r></w:del>"
                             f"<w:ins w:id=\"902\" {A}><w:r><w:t>strongly suppresses</w:t></w:r></w:ins>{RUN} "),
    (". A second sentence follows here.", f".</w:t></w:r><w:del w:id=\"903\" {A}><w:r><w:delText xml:space=\"preserve\"> A second sentence follows here.</w:delText></w:r></w:del>{RUN}"),
    (p2, p2.replace('<w:bookmarkEnd', '<w:commentRangeStart w:id="77"/><w:bookmarkEnd', 1).replace("</w:p>", '<w:commentRangeEnd w:id="77"/><w:r><w:commentReference w:id="77"/></w:r></w:p>')
     + f'<w:p><w:ins w:id="904" {A}><w:r><w:t>A paragraph the reviewer added.</w:t></w:r></w:ins></w:p>'),
    (p3, re.sub(r"<w:r><w:t[^>]*>([^<]*)</w:t></w:r>", rf'<w:del w:id="905" {A}><w:r><w:delText xml:space="preserve">\1</w:delText></w:r></w:del>', p3)),
    (">first item<", f"></w:t></w:r><w:del w:id=\"906\" {A}><w:r><w:delText>first</w:delText></w:r></w:del><w:ins w:id=\"907\" {A}><w:r><w:t>primary</w:t></w:r></w:ins>{RUN} item<"),
]
reviewed(sent_docx, T / "from-a.docx", first)

print("\n== 3. Reading a reviewed copy")
status, state = call(f"{D}/reviews/1/returned", {"name": "Round trip - Reviewer A.docx", "data": base64.b64encode((T / "from-a.docx").read_bytes()).decode()})
items = state["returned"][0]["items"] if status == 200 else []
kinds = [(i["kind"], i.get("unit") or i.get("after")) for i in items]
check(status == 200 and kinds == [("edit", "lwb1"), ("comment", "lwb2"), ("added", "lwb2"), ("removed", "lwb3"), ("edit", "lwb4")],
      f"the reviewer's work is read as items in order; the table, the code and the reference list are not taken for additions: {kinds}")
if len(items) != 5:
    print("\nthe items are not as expected, so the rest cannot run")
    server.should_exit = True
    sys.exit(1)
e1, c1, a1, r1, e2 = items
check(e1["revised"] == "Movement strongly suppresses tone-evoked responses in mouse auditory cortex (Schneider et al. 2014)."
      and e1["author"] == "Reviewer A" and e1["date"] == "2026-11-20" and not e1["untracked"],
      "an edited paragraph gives the text before and after, with who and when")
check([(d["op"], d["text"].strip()) for d in e1["diff"] if d["op"] != "same"] == [("ins", "strongly"), ("del", "A second sentence follows here.")],
      "and a diff to show")
check(a1["text"] == "A paragraph the reviewer added." and a1["author"] == "Reviewer A" and c1["text"] == "Both excitatory and inhibitory?"
      and c1["quote"].startswith("Locomotion scales down") and r1["sent"] == "This paragraph will be removed by the reviewer." and r1["tracked"],
      "an added paragraph, a comment with the text it is on, and a removed paragraph")
check(call(f"{D}/reviews/1/returned", {"name": "x.docx", "data": base64.b64encode(b"not a docx").decode()})[0] == 400
      and call(f"{D}/reviews/9/returned", {"name": "x.docx", "data": "UEs="})[0] == 404, "a file that is not a .docx, or an unknown round, is refused")


def decide(item: str, decision: str, returned: int = 0, n: int = 1):
    return call(f"{D}/reviews/{n}/decide", {"returned": returned, "item": item, "decision": decision})[1]


def draft() -> str:
    return (folder / "draft.md").read_text(encoding="utf-8")


print("\n== 4. Deciding")
r = decide(e1["id"], "accept")
check(r["outcome"] == "accepted" and "Movement strongly suppresses tone-evoked responses in mouse auditory cortex [@schneider-2014-corollary-discharge#p7].\n" in draft()
      and "A second sentence" not in draft() and r["markdown"] == draft() and r["stamp"] != saved["stamp"],
      "accepting an edit changes the draft's Markdown, with the citation and its passage intact")
r = decide(a1["id"], "accept")
check("to layer 2/3 neurons.\n\nA paragraph the reviewer added.\n\nThis paragraph will be removed" in draft(), "an added paragraph goes in after the one it followed")
r = decide(r1["id"], "accept")
check("This paragraph will be removed" not in draft() and "\n\n\n" not in draft() and "A paragraph the reviewer added.\n\n- first item" in draft(),
      "a removed paragraph is taken out")
r = decide(e2["id"], "reject")
check(r["outcome"] == "rejected" and "- first item\n" in draft(), "rejecting leaves the draft as it was")
r = decide(c1["id"], "resolve")
status, state = call(f"{D}/reviews/1")
decisions = {k: v["outcome"] for k, v in state["returned"][0]["decisions"].items()}
check(decisions == {e1["id"]: "accepted", a1["id"]: "accepted", r1["id"]: "accepted", e2["id"]: "rejected", c1["id"]: "resolved"}
      and call(f"{D}/reviews")[1][0]["open"] == 0, "each decision is recorded, and the round shows nothing left open")
decide(e2["id"], "reopen")
check(call(f"{D}/reviews")[1][0]["open"] == 1 and call(f"{D}/reviews/1/decide", {"returned": 0, "item": "nope", "decision": "accept"})[0] == 404
      and call(f"{D}/reviews/1/decide", {"returned": 0, "item": e2["id"], "decision": "maybe"})[0] == 400,
      "a decision can be reopened; an unknown item or decision is refused")
r = decide(e2["id"], "accept")
check(r["outcome"] == "accepted" and "- primary item\n- second item\n" in draft(), "a list item is edited in place")

print("\n== 5. A second reviewer, and what is not applied by guesswork")
B = 'w:author="Reviewer B" w:date="2026-11-21T09:00:00Z"'
second = [("Schneider et al. 2014", f"Schneider et al. </w:t></w:r><w:del w:id=\"911\" {B}><w:r><w:delText>2014</w:delText></w:r></w:del>"
                                    f"<w:ins w:id=\"912\" {B}><w:r><w:t>2015</w:t></w:r></w:ins>{RUN}"),
          ("Locomotion scales ", f"Locomotion </w:t></w:r><w:ins w:id=\"913\" {B}><w:r><w:t xml:space=\"preserve\">reliably </w:t></w:r></w:ins>{RUN}scales "),
          (para(xml, "lwb5"), para(xml, "lwb5") + f'<w:p><w:pPr><w:rPr><w:ins w:id="916" {B}/></w:rPr></w:pPr><w:ins w:id="917" {B}><w:r><w:t>third item</w:t></w:r></w:ins></w:p>'),
          (">second item<", f">second item</w:t></w:r><w:ins w:id=\"914\" {B}><w:r><w:t xml:space=\"preserve\"> of two</w:t></w:r></w:ins>{RUN}<"),
          ("code is not anchored", f"code is </w:t></w:r><w:ins w:id=\"915\" {B}><w:r><w:t xml:space=\"preserve\">now </w:t></w:r></w:ins>{RUN}not anchored")]
reviewed(sent_docx, T / "from-b.docx", second)
status, state = call(f"{D}/reviews/1/returned", {"name": "from B.docx", "data": base64.b64encode((T / "from-b.docx").read_bytes()).decode()})
b_items = state["returned"][1]["items"] if status == 200 else []
b_kinds = [(i["kind"], i.get("unit") or i.get("after")) for i in b_items]
check(status == 200 and b_kinds == [("edit", "lwb1"), ("edit", "lwb2"), ("edit", "lwb5"), ("added", "lwb5"), ("edit", None)],
      f"a second reviewer's copy is read beside the first: {b_kinds}")
if len(b_items) != 5:
    print("\nthe items are not as expected, so the rest cannot run")
    server.should_exit = True
    sys.exit(1)
b1, b2, b3, b4, b5 = b_items
before = draft()
r = decide(b1["id"], "accept", 1)
check(r["outcome"] == "by hand" and "citation" in r["why"] and draft() == before, f"an edit on a citation is left for the author: {r['why'][:60]}...")
(folder / "draft.md").write_text(draft().replace("Locomotion scales down", "Locomotion clearly scales down").replace("- second item", "- something else entirely"),
                                 encoding="utf-8")
r = decide(b2["id"], "accept", 1)
check(r["outcome"] == "accepted" and "edited since" in r["why"] and "Locomotion clearly reliably scales down *synaptic input* to layer 2/3 neurons." in draft(),
      "an edit to a paragraph the author has changed since is applied to the paragraph as it stands, and says so")
before = draft()
r = decide(b3["id"], "accept", 1)
check(r["outcome"] == "by hand" and "no longer in the draft" in r["why"] and draft() == before, "an edit to a paragraph that was rewritten is left for the author")
r = decide(b5["id"], "accept", 1)
check(r["outcome"] == "by hand" and "table, code" in r["why"] and draft() == before, "a change inside code or a table is shown, and left for the author")
(folder / "draft.md").write_text(draft().replace("- something else entirely", "- second item"), encoding="utf-8")
r = decide(b4["id"], "accept", 1)
check(r["outcome"] == "accepted" and "- primary item\n- second item\n- third item\n" in draft(), "a paragraph added after a list item becomes a list item")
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
    $null = $r.Find.Execute('strongly suppresses', $true, $true, $false, $false, $false, $true, 0, $false, 'robustly suppresses', 1)
    $r = $doc.Content
    $null = $r.Find.Execute('2014', $true, $true, $false, $false, $false, $true, 0, $false, '2014, their Fig. 2', 1)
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
    check(done.returncode == 0 and back.is_file(), "Word opened the sent file, tracked three changes and saved it" + ("" if done.returncode == 0 else f": {done.stderr[:300]}"))
    status, state = call(f"{D}/reviews/returned", {"name": "from Word.docx", "data": base64.b64encode(back.read_bytes()).decode()}) if back.is_file() else (0, {})
    check(status == 200 and state["n"] == 2, "a copy sent in without naming its round is filed under the round it was made from")
    w_items = state["returned"][0]["items"] if status == 200 else []
    w_kinds = sorted((i["kind"], i.get("unit") or i.get("after") or "") for i in w_items)
    check(status == 200 and [k for k, _ in w_kinds] == ["added", "comment", "edit"], f"Word's own tracked changes and comment are read, and nothing else: {w_kinds}")
    edit = next((i for i in w_items if i["kind"] == "edit"), None)
    if edit:
        r = decide(edit["id"], "accept", 0, 2)
        check(r["outcome"] == "in part" and "their Fig. 2" in r["why"] and "citation" in r["why"]
              and "Movement robustly suppresses tone-evoked responses in mouse auditory cortex [@schneider-2014-corollary-discharge#p7]." in draft(),
              f"accepting Word's edit changes the prose, and leaves the change inside the citation to the author: {r['why'][:80]}...")
        check(call(f"{D}/reviews")[1][1]["returned"][0]["open"] == 3, "an edit applied in part stays open until it is finished by hand")
        check(decide(edit["id"], "resolve", 0, 2)["outcome"] == "resolved" and call(f"{D}/reviews")[1][1]["returned"][0]["open"] == 2, "and can then be marked done")
    added = next((i for i in w_items if i["kind"] == "added"), None)
    if added:
        r = decide(added["id"], "accept", 0, 2)
        check(r["outcome"] == "accepted" and "A paragraph the reviewer added.\n\nWord added this paragraph.\n" in draft(), "and Word's new paragraph goes in where it was put")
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
        plain = review.read(tracked.with_name("sent.docx"))
        check([" ".join(p["revised"].split()) for p in clean] == [" ".join(p["original"].split()) for p in plain] and not any(p["changes"] for p in clean),
              "with those marks taken as made, the file reads as the new draft")
        kept = [p["anchor"] for p in clean if p["anchor"]]
        check(kept == [p["anchor"] for p in plain if p["anchor"]], f"the anchors survive Word's comparison ({len(kept)} of {len([p for p in plain if p['anchor']])})")
        status, state = call(f"{D}/reviews/returned", {"name": "unchanged.docx", "data": base64.b64encode(tracked.read_bytes()).decode()})
        left = state["returned"][0]["items"] if status == 200 and state["n"] == 3 else ["?"]
        check(status == 200 and state["n"] == 3 and left == [], f"a copy that comes back unchanged is filed under its round and holds nothing to decide ({len(left)} items)")
        status, state = call(f"{D}/reviews/returned", {"name": "late.docx", "data": base64.b64encode((T / "from-a.docx").read_bytes()).decode()})
        check(status == 200 and state["n"] == 1 and len(state["returned"]) == 3 and state["returned"][2]["items"][0]["where"].startswith("Movement suppresses"),
              "a late copy of the first round still finds the first round, and each item says which paragraph it is at")
        reviewed(tracked, T / "tracked-back.docx", [("Word added this paragraph.", f"Word added this </w:t></w:r><w:ins w:id=\"990\" {A}><w:r><w:t xml:space=\"preserve\">short </w:t></w:r></w:ins>{RUN}paragraph.")])
        status, state = call(f"{D}/reviews/3/returned", {"name": "tracked back.docx", "data": base64.b64encode((T / "tracked-back.docx").read_bytes()).decode()})
        t_items = state["returned"][1]["items"] if status == 200 else []
        check(len(t_items) == 1 and t_items[0]["kind"] == "edit" and t_items[0]["author"] == "Reviewer A" and "short" in t_items[0]["revised"],
              f"a reviewer's change on top of the revision marks is told apart from them ({[(i['kind'], i.get('author')) for i in t_items]})")
        if len(t_items) == 1:
            r = decide(t_items[0]["id"], "accept", 1, 3)
            check(r["outcome"] == "accepted" and "Word added this short paragraph." in draft(), "and is merged into the draft")
    status, fresh = call("/api/wikis/ac/documents", {"title": "No rounds yet"})
    check(call(f"/api/wikis/ac/documents/{fresh['id']}/reviews", {"tracked": True})[0] == 400
          and call(f"/api/wikis/ac/documents/{fresh['id']}/reviews/returned", {"name": "x.docx", "data": base64.b64encode((T / "from-a.docx").read_bytes()).decode()})[0] == 404,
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

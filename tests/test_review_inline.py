"""Tests for a returned copy split into single edits: review.read, review.hunks and review.review, what
Documents.receive keeps of them, where Documents.marks draws them, and how Documents.decide applies and undoes one.

Run:  litwik's Python:  python tests/test_review_inline.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki with its
knowledge base, and the documents folder. No model is loaded: documents.coverage is a stand-in. The Word files are zips
written here with a hand-written word/document.xml. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import json
import os
import random
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_review_inline_test_")))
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

from litwik import build, common, config, documents, review, richdoc  # noqa: E402

documents.coverage = lambda statement, passages, *args, **kwargs: [0.9 for _ in passages]  # no model

_wiki = config.load(WIKI)
_wiki.kb_dir.mkdir(parents=True, exist_ok=True)
_conn = common.connect(_wiki.db_path)
_conn.executescript(build.SCHEMA)
_conn.commit()
_conn.close()

RESULTS: list[tuple[bool, str]] = []
NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


# ------------------------------------------------------------------------------------------ Word files, written by hand
def run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def ins(text: str, who: str = "A", day: int = 1, inner: str = "") -> str:
    return f'<w:ins w:id="1" w:author="{who}" w:date="2026-12-{day:02d}T10:00:00Z">{run(text) if text else ""}{inner}</w:ins>'


def gone(text: str, who: str = "A", day: int = 1) -> str:
    return (f'<w:del w:id="1" w:author="{who}" w:date="2026-12-{day:02d}T10:00:00Z"><w:r><w:delText xml:space="preserve">{escape(text)}'
            "</w:delText></w:r></w:del>")


def on(words: str, cid: int = 7) -> str:
    """`words` (runs) with the comment `cid` on them."""
    return f'<w:commentRangeStart w:id="{cid}"/>{words}<w:commentRangeEnd w:id="{cid}"/><w:r><w:commentReference w:id="{cid}"/></w:r>'


def para(content: str, name: str = "p1") -> str:
    """A paragraph with the hidden bookmark of the block `name` ("" for a paragraph that has none)."""
    mark = f'<w:bookmarkStart w:id="1" w:name="_lw_{name}"/><w:bookmarkEnd w:id="1"/>' if name else ""
    return f"<w:p>{mark}{content}</w:p>"


def docx(name: str, *paras: str, comments: tuple[int, ...] = ()) -> Path:
    path = T / f"{name}.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:document {NS}><w:body>{"".join(paras)}</w:body></w:document>')
        if comments:
            z.writestr("word/comments.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:comments {NS}>' + "".join(
                f'<w:comment w:id="{c}" w:author="A" w:date="2026-12-01T10:00:00Z"><w:p>{run(f"Comment {c}")}</w:p></w:comment>' for c in comments)
                + "</w:comments>")
    return path


def items_of(sent: list[str], back: list[str], comments: tuple[int, ...] = ()) -> list[dict]:
    """The items of a copy whose paragraphs are `back` (<w:p>...), of a draft sent with the texts `sent` as p1, p2, ..."""
    units = [{"id": f"p{i}", "kind": "paragraph"} for i, _ in enumerate(sent, 1)]
    out = docx("sent", *(para(run(text), u["id"]) for text, u in zip(sent, units)))
    return review.review(review.read(out), review.read(docx("back", *back, comments=comments)), units)


def applied(text: str, edits: list[dict]) -> str:
    """All edits made, from the last to the first."""
    for e in reversed(edits):
        text = text[:e["start"]] + e["new"] + text[e["end"]:]
    return text


def flat(text: str) -> str:
    return " ".join(text.split())


# ------------------------------------------------------------------------------------------ the tests
def test_two_edits_two_items() -> None:
    sent = "Movement suppresses responses. A second sentence follows here."
    items = items_of([sent], [para(run("Movement ") + ins("strongly ") + run("suppresses responses.") + gone(" A second sentence follows here."))])
    check([i["kind"] for i in items] == ["edit", "edit"], f"two edits in one paragraph are two items ({[i['kind'] for i in items]})")
    check([i["revised"] for i in items] == ["Movement strongly suppresses responses. A second sentence follows here.", "Movement suppresses responses."],
          "each has the paragraph with only its own change")
    check(all(i["unit"] == "p1" and i["sent"] == sent and i["old"] == sent[i["start"]:i["end"]] and i["author"] == "A" and i["date"] == "2026-12-01"
              and i["untracked"] is False and "changes" not in i for i in items), "and its place, its author and its date")


def test_word_replaced_is_one_edit() -> None:
    items = items_of(["The cat sat."], [para(run("The ") + gone("cat", day=1) + ins("dog", day=3) + run(" sat."))])
    check([(i["old"], i["new"], i["date"]) for i in items] == [("cat", "dog", "2026-12-03")], f"a word replaced is one edit, of the later date ({items})")
    items = items_of(["The analyse step."], [para(run("The analy") + gone("s") + ins("z") + run("e") + ins("d") + run(" step."))])
    check([(i["old"], i["new"]) for i in items] == [("se", "zed")], f"two changes inside one word are one edit ({items})")
    items = items_of(["The cat sat."], [para(run("The ") + gone("cat") + ins("dog", "B") + run(" sat."))])
    check([(i["old"], i["new"], i["author"]) for i in items] == [("cat", "", "A"), ("", "dog", "B")], f"two people's changes stay apart ({items})")
    items = items_of(["The cat sat."], [para(run("The ") + ins("big ", day=1) + ins("old ", day=3) + run("cat sat."))])
    check([(i["new"], i["date"]) for i in items] == [("big old ", "2026-12-03")], f"words put in on two days are one edit, of the later date ({items})")
    items = items_of(["The big cat sat."], [para(run("The ") + gone("big ", day=3) + gone("cat ", day=1) + run("sat."))])
    check([(i["old"], i["date"]) for i in items] == [("big cat ", "2026-12-03")], f"and so are words taken out on two days ({items})")


def test_space_of_a_deletion() -> None:
    for put, end, theirs in (("big ", 8, "The big sat."), ("dog", 7, "The dog sat.")):
        items = items_of(["The cat sat."], [para(run("The ") + ins(put, "B") + gone("cat") + run(" sat."))])
        check([(i["start"], i["end"]) for i in items] == [(4, 4), (4, end)] and applied("The cat sat.", items) == theirs,
              f"a word taken out after {put!r} takes the space after it only when no words are joined ({items})")


def test_untracked_edit_apart() -> None:
    items = items_of(["Each neuron fires in the dark."], [para(run("Each ") + ins("single ") + run("neurons fires in the dark."))])
    check([(i["untracked"], i["old"], i["new"]) for i in items] == [(False, "", "single "), (True, "neuron", "neurons")],
          f"a word retyped without tracking is an edit apart from the tracked one ({items})")
    check(items[-1]["author"] == "" and items[-1]["date"] == "", "it has no author and no date")
    items = items_of(["Big old cats sat."], [para(gone("old ") + run("cats sat."))])
    check([(i["untracked"], i["old"]) for i in items] == [(True, "Big "), (False, "old ")],
          f"words missing without tracking, just before a tracked deletion, are not taken into it ({items})")


def test_no_join_across_untracked() -> None:
    sent = "In awake mice we find that movement strongly suppresses responses."
    theirs = "In awake mice we find that movement clearly reduces responses."
    back = para(run("In awake mice we find that movement ") + gone("strongly ") + run("clearly ") + gone("suppresses ") + ins("reduces ") + run("responses."))
    items = items_of([sent], [back])
    check([(i["untracked"], i["old"], i["new"]) for i in items] == [(False, "strongly ", ""), (True, "", "clearly "), (False, "suppresses ", "reduces ")],
          f"one author's edits are not joined across words added without tracking ({items})")
    check(applied(sent, items) == theirs, f"and together they give the reviewer's text ({applied(sent, items)!r})")
    d = documents.Documents(config.load(WIKI))
    for order in (1, -1):
        doc = d.create("Not joined")["id"]
        d.save(doc, f'<p data-id="p1">{sent}</p>\n')
        d.send(doc)
        d.receive(doc, 1, "back.docx", docx("apart", back).read_bytes())
        got = [d.decide(doc, 1, 0, i["id"], "accept") for i in items[::order]]
        check([g["outcome"] for g in got] == ["accepted"] * 3 and theirs in got[-1]["html"], f"accepted one by one they give it too ({got[-1]})")


def test_note_only_when_the_author_edited() -> None:
    d = documents.Documents(config.load(WIKI))
    sent = "The cat sat on the mat and slept."
    back = docx("three", para(run("The ") + ins("big ") + run("cat sat on the ") + ins("red ") + run("mat and ") + ins("then ") + run("slept."))).read_bytes()

    def start() -> str:
        doc = d.create("Notes")["id"]
        d.save(doc, f'<p data-id="p1">{sent}</p>\n')
        d.send(doc)
        d.receive(doc, 1, "back.docx", back)
        return doc

    doc = start()
    got = [d.decide(doc, 1, 0, f"i{k}", "accept") for k in range(3)]
    check([(g["outcome"], g["why"]) for g in got] == [("accepted", "")] * 3, f"edits accepted before are not taken for the author's own ({got})")
    doc = start()
    first = d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, first["html"].replace("slept", "dozed"))
    got = [d.decide(doc, 1, 0, f"i{k}", "accept") for k in (1, 2)]
    check(first["why"] == "" and all("edited since it was sent" in g["why"] for g in got), f"a paragraph the author changed himself says so at each accept ({got})")
    doc = start()
    d.receive(doc, 1, "again.docx", back)
    got = [d.decide(doc, 1, k, "i0", "accept") for k in (0, 1)]
    check(got[0]["why"] == "" and "edited since it was sent" in got[1]["why"], f"the same edit accepted from a second copy says so too ({got})")


def test_repeat_left_out() -> None:
    d = documents.Documents(config.load(WIKI))
    sent = "The cat sat on the mat. It slept all day."
    doc = d.create("A repeated ending")["id"]
    d.save(doc, f'<p data-id="p1">{sent}</p>\n')
    d.send(doc)
    got = d.receive(doc, 1, "back.docx", docx("repeat", para(run(sent + " It slept all day."))).read_bytes())["returned"][-1]
    check(got["items"] == [] and got["repeats"] == [{"unit": "p1", "text": " It slept all day."}],
          f"a paragraph that comes back with its ending once more gives no item, and the repeat is listed ({got['items']}, {got['repeats']})")
    got = d.receive(doc, 1, "back.docx", docx("long", para(run(sent[:-1] + " long."))).read_bytes())["returned"][-1]
    check([(i["kind"], i["untracked"], i["diff"]) for i in got["items"]] == [("edit", True, [{"op": "ins", "text": " long"}])] and got["repeats"] == [],
          f"a word added before the last full stop is an edit, not a repeat ({got['items']}, {got['repeats']})")
    check(all("old" not in i and "new" not in i for i in got["items"]), "what is kept of an edit is its diff")
    items = items_of([sent], [para(run(sent) + run(" It ") + gone("slept") + ins("sat") + run(" all day."))])
    check([(i["old"], i["new"]) for i in items] == [("slept", "sat")], f"an edit made in the repeat is an edit of the ending as sent ({items})")
    for was, now in (("10", "100"), ("5", "55"), ("0.3", "0.33"), ("Layer 2", "Layer 22")):
        edits, repeat, _ = review.hunks(was, now, [])
        check([e["untracked"] for e in edits] == [True] and applied(was, edits) == now and repeat == "",
              f"{was} changed to {now} without tracking is an edit, not a repeat ({edits}, {repeat!r})")
    edits, repeat, _ = review.hunks("Methods", "MethodsMethods", [])
    check(edits == [] and repeat == "Methods", f"a heading that stands twice is a repeat ({edits}, {repeat!r})")
    end = " It slept all day."
    first = gone(end) + run(end)  # the first of two equal endings is deleted with tracking, the second one left
    got = d.receive(doc, 1, "back.docx", docx("first", para(run(sent[:-len(end)]) + first)).read_bytes())["returned"][-1]
    check(got["items"] == [] and got["repeats"] == [{"unit": "p1", "text": end}],
          f"the first of two endings deleted with tracking gives no item, and the repeat is listed ({got['items']}, {got['repeats']})")
    for back, theirs in ((run("The cat sat on the ") + gone("mat.") + ins("rug.") + first, "The cat sat on the rug." + end),
                         (run("The cat sat on the") + gone(" mat." + end) + run(end), "The cat sat on the" + end),
                         (run("The cat sat on the big ") + gone("mat." + end) + run(end), "The cat sat on the big" + end),
                         (run("The cat sat on the mat.") + gone(end) + ins(" Then:", "B") + run(end), "The cat sat on the mat. Then:" + end),
                         (run("The cat sat on the mat.") + gone(end) + gone(end, "B"), "The cat sat on the mat.")):
        items = items_of([sent], [para(back)])
        check(flat(applied(sent, items)) == flat(theirs), f"and other edits beside it keep the ending once ({applied(sent, items)!r}, {items})")
    # one deletion that runs from the ending into its repeat (`big`: put in without tracking after "It ")
    for big, took, want in (("", "day. It ", [(" It ", "", False), ("day.", "", False)]),  # each part on the same words of the ending as sent
                            ("", "slept all day. It slept all ", [("slept all ", "", False)]),
                            ("", "all day. It slept ", []),  # what is left reads as sent
                            ("big ", "big slept all day. It slept ", [("slept ", "", True)]),
                            ("big ", "mat. It big slept all day. ", [("mat. ", "", True)]),
                            ("big ", "big slept all day. It", [(" It", "", False), ("slept all day.", "", True)])):
        whole = sent.replace("It ", "It " + big) + end
        x = whole.index(took)
        items = items_of([sent], [para(run(whole[:x]) + gone(took) + run(whole[x + len(took):]))])
        check([(i["old"], i["new"], i["untracked"]) for i in items] == want, f"{took!r} deleted across the start of the repeat is not lost ({items})")


def test_edits_rebuild_the_text() -> None:
    rng = random.Random(20261228)
    words = "the rate of a cell in deep layers falls when it moves , and so does its gain .".split()
    good, bad = 0, None
    for _ in range(500):
        sent = "Start " + " ".join(rng.choices(words, k=rng.randint(4, 25)))
        whole = rng.random() < 0.5  # changes of whole words, or cut anywhere
        places = [i for i in range(6, len(sent) + 1) if not whole or i == len(sent) or sent[i - 1] == " "]
        cuts = sorted({6, len(sent), *rng.sample(places, min(len(places), rng.randint(1, 10)))})
        out, theirs = run(sent[:6]), sent[:6]
        for a, b in zip(cuts, cuts[1:]):
            if rng.random() < 0.3:
                put = rng.choice(["new ", "x", " more", "one two "])
                out, theirs = out + ins(put, rng.choice("AB")), theirs + put
            if rng.random() < 0.4:
                out += gone(sent[a:b], rng.choice("AB"))
            else:
                out, theirs = out + run(sent[a:b]), theirs + sent[a:b]
        items = items_of([sent], [para(out)])
        same = all(i["kind"] == "edit" and i["revised"] == applied(sent, [i]) for i in items) and flat(applied(sent, items)) == flat(theirs)
        good += same
        bad = bad or (None if same else (sent, theirs, applied(sent, items)))
    check(good == 500, f"all edits made, from the last to the first, give the reviewer's text in {good} of 500 {bad or ''}")


def test_deleted_inside_untracked() -> None:
    items = items_of(["The cat sat."], [para(run("The big ") + gone("old ") + run("cat sat."))])
    check(len(items) == 1 and items[0]["untracked"] is True, f"words added without tracking, some deleted with it, are one untracked edit ({items})")
    check(flat(applied("The cat sat.", items)) == "The big cat sat.", f"which gives the reviewer's text ({applied('The cat sat.', items)!r})")


def test_comment_by_position() -> None:
    sent = "The rate and the rate."
    items = items_of([sent], [para(run("The rate and the ") + on(run("rate")) + run("."))], (7,))
    check([(i["kind"], i["start"], i["end"], i["quote"]) for i in items] == [("comment", 17, 21, "rate")], f"a comment is on the second of two equal words ({items})")
    items = items_of([sent], [para(run("The ") + ins("mean ") + run("rate and the ") + on(run("rate")) + ins(" of fire") + run("."))], (7,))
    check([(i["kind"], i["start"], i["end"]) for i in items] == [("edit", 4, 4), ("comment", 17, 21), ("edit", 21, 21)],
          f"its place is in the text as sent, and the items are in the order of their places ({items})")
    items = items_of([sent, "Two."], [para('<w:commentRangeStart w:id="7"/>' + run(sent)),
                                      para(run("Two") + '<w:commentRangeEnd w:id="7"/><w:r><w:commentReference w:id="7"/></w:r>' + run("."), "p2")], (7,))
    check([(i["unit"], i["start"], i["end"]) for i in items] == [("p2", 0, 3)], f"a range opened in an earlier paragraph starts at 0 ({items})")
    items = items_of([sent], [para(run(sent)), para(on(ins("A new one.")), "")], (7,))
    check([(i["kind"], i.get("unit"), i.get("start"), i.get("end")) for i in items] == [("added", None, None, None), ("comment", "p1", 22, 22)],
          f"a comment on an added paragraph is at the end of the one before it ({items})")
    items = items_of([sent], [para(on(ins("A new one.")), ""), para(run(sent))], (7,))
    check([(i.get("unit"), i["start"], i["end"]) for i in items if i["kind"] == "comment"] == [(None, 0, 0)], f"and at 0 when there is none ({items})")


def test_deletion_inside_insertion() -> None:
    inner = gone("very ", "B", 2) + '<w:r><w:t xml:space="preserve">old </w:t></w:r>'
    back = para(run("The ") + ins("big ", inner=inner) + run("cat sat."))
    got = review.read(docx("nested", back))[0]
    check(got["original"] == "The cat sat." and got["revised"] == "The big old cat sat.", f"text one put in and another took out is in neither text ({got})")
    items = items_of(["The cat sat."], [back])
    check([(i["kind"], i["new"], i["author"]) for i in items] == [("edit", "big old ", "A")], f"and the insertion is one edit ({items})")
    deep = gone("very ", "B", 2).replace("</w:del>", ins("so ", "C", 3) + "</w:del>")
    items = items_of(["The cat sat."], [para(run("The ") + ins("big ", inner=deep) + run("cat sat."))])
    check([(i["kind"], i["new"]) for i in items] == [("edit", "big ")], f"an insertion inside the text taken out does not come back ({items})")
    lost = gone("very ", "B", 2).replace("</w:del>", '<w:r><w:commentReference w:id="7"/></w:r></w:del>')
    items = items_of(["The cat sat."], [para(run("The ") + ins("big ", inner=lost) + run("cat sat."))], (7,))
    check([i["kind"] for i in items] == ["edit", "comment"], f"a comment whose mark is in the text taken out is still read ({items})")


def test_untracked_flags() -> None:
    items = items_of(["One stays here.", "Two is lost on the way."], [para(run("One stays here.")), para(run("Typed in with no tracking at all."), "")])
    check([(i["kind"], i["untracked"]) for i in items] == [("added", True), ("removed", True)], f"a paragraph typed, and one missing, without tracking ({items})")
    was = [{"anchor": a, "original": t, "revised": t, "changes": [], "comments": [], "inserted": False, "deleted": False, "joined": None,
            "note": n, "equations": []} for a, t, n in (("p1", "One stays here.", False), ("f1", "A footnote.", True), ("f2", "Another one.", True))]
    back = [dict(was[0]), dict(was[1], joined={"author": "A", "date": "2026-12-01"})]
    items = review.review(was, back, [{"id": p["anchor"]} for p in was])
    check([(i["kind"], i["unit"], i.get("note")) for i in items] == [("comment", "f1", True), ("removed", "f2", True)],
          f"a footnote joined with the next, and one missing, are marked as footnotes ({items})")
    items = items_of(["One stays here.", "Two is taken out."], [para(run("One stays here.")), para(ins("A tracked one."), ""), para(gone("Two is taken out."), "p2")])
    check([(i["kind"], i["untracked"]) for i in items] == [("added", False), ("removed", False)], f"and the same with tracking ({items})")
    items = items_of(["One stays here.", ""], [para(run("One stays here.")), para(run("Typed in later."), "p2")])
    check([(i["kind"], i["unit"], i["new"], i["untracked"]) for i in items] == [("edit", "p2", "Typed in later.", True)],
          f"words typed without tracking into a paragraph that was sent empty are an edit ({items})")


# ------------------------------------------------------------------------------------------ marks, accept and undo
def received(draft: str, *changes: tuple[str, str], after: str = "") -> tuple[documents.Documents, str, list[dict]]:
    """A document with this draft, sent, and a copy of the sent file taken in: each (old, new) is a replacement in its
    document.xml, made once. `after` is XML put in after the first paragraph. Returns its items too."""
    d = documents.Documents(config.load(WIKI))
    doc = d.create("Marks")["id"]
    (d.folder(doc) / "refs.json").write_text(json.dumps([{"id": "schneider-2014", "type": "article-journal", "title": "T", "container-title": "J",
                                                          "author": [{"family": "Schneider", "given": "D"}, {"family": "Mooney", "given": "R"}],
                                                          "issued": {"date-parts": [[2014]]}}]), encoding="utf-8")
    d.save(doc, draft)
    d.send(doc)
    with zipfile.ZipFile(d.folder(doc) / "reviews" / "round-1" / "sent.docx") as z:
        parts = {name: z.read(name) for name in z.namelist()}
    xml = parts["word/document.xml"].decode("utf-8")
    for old, new in changes:
        assert xml.count(old) == 1, (old, xml.count(old), xml)
        xml = xml.replace(old, new)
    if after:
        xml = xml.replace("</w:p>", "</w:p>" + after, 1)
    parts["word/document.xml"] = xml.encode("utf-8")
    back = T / "marked.docx"
    with zipfile.ZipFile(back, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return d, doc, d.receive(doc, 1, "back.docx", back.read_bytes())["returned"][-1]["items"]


def split(whole: str, at: str, put: str) -> tuple[str, str]:
    """A change of `received`: in the run of the sent file whose text is `whole`, `put` (runs) stands for `at`."""
    before, _, rest = whole.partition(at)
    return f">{escape(whole)}</w:t></w:r>", f'>{escape(before)}</w:t></w:r>{put}{run(rest)}'


def text_of(d: documents.Documents, doc: str) -> str:
    return (d.folder(doc) / "draft.html").read_text(encoding="utf-8")


def record(d: documents.Documents, doc: str) -> dict:
    return json.loads((d.folder(doc) / "reviews" / "round-1" / "round.json").read_text(encoding="utf-8"))


def refused(work) -> tuple[int, str]:
    try:
        work()
    except documents.DocumentError as exc:
        return exc.status, str(exc)
    return 0, "not refused"


def units_of(html: str, block: str) -> list[str]:
    """The units of a block as the page counts them: characters, white space as one, and everything else as one."""
    out: list[str] = []
    for leaf, _ in richdoc.flatten(richdoc.text_holder(richdoc.path_to(richdoc.parse(html), block)[-1])):
        for unit in leaf if isinstance(leaf, str) else ["\n" if leaf.tag == "br" else review.NOTE_MARK if richdoc.is_note(leaf) else richdoc.serialize(leaf, inner=False)]:
            if isinstance(leaf, str) and unit in " \t\r\n":
                if out and out[-1] not in (" ", "\n"):
                    out.append(" ")
            else:
                out.append(unit)
    return out[:-1] if out[-1:] == [" "] else out


def drawn(units: list[str], mark: dict) -> list[str]:
    for r in reversed(mark["runs"]):
        units = [*units[:r["from"]], *r["new"], *units[r["to"]:]]
    return units


RICH = ('<p data-id="p1">Start 😀 <strong>bold words </strong> here <span data-cite="schneider-2014"></span> with <span data-math="x^2"></span>'
        ' and a note<span data-footnote="true" data-id="f1">Its words.</span> then the end. </p>\n')
FIELDS = {"block", "size", "runs", "whole", "after", "why"}


def test_drawn_is_applied() -> None:
    changes = (split("bold words ", "words", gone("words") + ins("letters")), split(" and a note", "a note", gone("a note") + ins("one")),
               split(" then the end. ", "the", ins("at ") + run("the")))
    d, doc, items = received(RICH, *changes)
    check([i["kind"] for i in items] == ["edit"] * 3, f"three edits beside a citation, an equation, an emoji and a footnote ({items})")
    before = units_of(text_of(d, doc), "p1")
    for item in items:
        got = d.marks(doc, 1, 0)
        mark = got["marks"][item["id"]]
        have = text_of(d, doc)
        check(got["stamp"] == d.get(doc)["stamp"] and set(mark) == FIELDS and mark["block"] == "p1" and mark["size"] == len(units_of(have, "p1"))
              and mark["why"] == "" and mark["runs"], f"an edit has its place ({mark})")
        want = drawn(units_of(have, "p1"), mark)
        after = d.decide(doc, 1, 0, item["id"], "accept")
        check(after["outcome"] == "accepted" and units_of(after["html"], "p1") == want, f"what is drawn is what is applied ({want})")
        done = d.marks(doc, 1, 0)["marks"][item["id"]]
        check(done["block"] == "p1" and done["runs"] == [] and set(done) == FIELDS, f"a decided item has its block and no runs ({done})")
        d.decide(doc, 1, 0, item["id"], "reopen")
    check(units_of(text_of(d, doc), "p1") == before, "and each is undone")
    note = split(" then the end. ", " then", '<w:ins w:id="1" w:author="A" w:date="2026-12-01T10:00:00Z"><w:r><w:footnoteReference w:id="1"/></w:r></w:ins>' + run(" then"))
    d, doc, items = received(RICH, note)
    mark = d.marks(doc, 1, 0)["marks"][items[0]["id"]]
    check("a footnote added after" in mark["why"] and not any(review.NOTE_MARK in r["new"] for r in mark["runs"]), f"a footnote the reviewer added has no place ({mark})")
    held = review.cells(richdoc.parse("<p> A <em> b</em> <br> c </p>").children[0])
    check(review.edges(held) == [0, 0, 1, 2, 2, 3, 4, 5, 5, 6, 6], f"white space counts once, and not at the ends or after a line break ({review.edges(held)})")
    held = review.cells(richdoc.parse("<p>He sat. </p>").children[0])
    check(review.spots(held, "He sat. ", "He sat. More.")[0] == [{"from": 7, "to": 7, "new": " More."}], "a space at the end does before new words")


def test_two_changes_at_one_place() -> None:
    whole = "In this study we recorded from the auditory cortex."
    d, doc, _ = received(f'<p data-id="p1">{whole}</p>\n', split(whole, "auditory cortex", gone("auditory cortex") + ins("left primary auditory field")))
    d.save(doc, text_of(d, doc).replace("auditory ", ""))  # the word the reviewer kept between the two
    mark = d.marks(doc, 1, 0)["marks"]["i0"]
    want = "".join(drawn(units_of(text_of(d, doc), "p1"), mark))
    got = d.decide(doc, 1, 0, "i0", "accept")["html"]
    check([r["from"] for r in mark["runs"]] == [35, 35] and "from the left primary field." in want and want in got,
          f"words put in and words replaced at one place are both drawn and both applied ({mark}, {got})")
    text, skipped = review.merge_parts("the cortex.", "the auditory cortex.", "the left primary auditory field.")
    check((text, skipped) == ("the left primary field.", []), f"in Markdown too ({text})")


def test_marks_follow_the_draft() -> None:
    d, doc, items = received('<p data-id="p1">The cat sat.</p>\n<p data-id="p2">Two.</p>\n', split("The cat sat.", "cat", gone("cat") + ins("dog")))
    at = lambda: d.marks(doc, 1, 0)["marks"]["i0"]  # noqa: E731
    check(at()["runs"] == [{"from": 4, "to": 7, "new": "dog"}], f"an edit is drawn on its word ({at()})")
    d.save(doc, text_of(d, doc).replace("The cat", "Then the old cat"))
    check(at()["runs"] == [{"from": 13, "to": 16, "new": "dog"}], f"which it follows when the author writes before it ({at()})")
    d.save(doc, '<p data-id="p2">Two.</p>\n')
    check(at()["block"] is None and at()["runs"] == [] and "no longer in the draft" in at()["why"], f"with its paragraph gone it has no place ({at()})")
    check(refused(lambda: d.marks(doc, 1, 5))[0] == 404 and refused(lambda: d.marks(doc, 3, 0))[0] == 404, "a copy or round that is not there is 404")
    d, doc, items = received('<p data-id="p1">The rate and the rate.</p>\n<p data-id="p2">Taken out.</p>\n<div data-id="q1" data-math-display="x"></div>\n',
                             split("Taken out.", "Taken out.", gone("Taken out.")), after=f'<w:p>{ins("New one.")}</w:p>')
    marks = d.marks(doc, 1, 0)["marks"]
    kinds = {i["kind"]: marks[i["id"]] for i in items}
    check(kinds["added"] == {"block": "p1", "size": 22, "runs": [], "whole": False, "after": True, "why": ""}, f"an added paragraph is after its block ({kinds})")
    check(kinds["removed"] == {"block": "p2", "size": 10, "runs": [], "whole": True, "after": False, "why": ""}, f"a removed one is its whole block ({kinds})")
    d.save(doc, text_of(d, doc).replace("Taken out.", "Taken out, no."))
    mark = d.marks(doc, 1, 0)["marks"][next(i["id"] for i in items if i["kind"] == "removed")]
    check(mark["whole"] is False and "edited in the draft since" in mark["why"], f"not when it was edited since ({mark})")
    held = review.cells(richdoc.parse("<p>The rate and the rate.</p>").children[0])
    said = "The rate and the rate."
    check([review.span(held, said, 17, 21), review.span(held, said, 4, 4), review.span(held, "Quite other", 0, 5)] == [(17, 21), (4, 4), None],
          "a comment's place is where its words are; an empty one is a point; words that are not there give none")


def test_dropped_spaces_are_no_edit() -> None:
    first, second = "One here.  Two here. ", "The cat  sat. "
    as_word = lambda text: text.replace("  ", " ")  # noqa: E731  (the sent file has one space for two)
    d, doc, items = received(f'<p data-id="p1">Start.</p>\n<p data-id="p2">{first}</p>\n<p data-id="p3">{second}</p>\n',
                             split(as_word(first), as_word(first), gone(as_word(first))), split(as_word(second), "cat", gone("cat") + ins("dog")))
    ids = {i["kind"]: i["id"] for i in items}
    # as the editor writes the draft back after a word typed in the first paragraph
    d.save(doc, '<p data-id="p1">Start now.</p>\n<p data-id="p2">One here. Two here.</p>\n<p data-id="p3">The cat sat.</p>\n')
    mark = d.marks(doc, 1, 0)["marks"][ids["removed"]]
    check(mark["whole"] and mark["why"] == "", f"a paragraph the editor only dropped spaces from is not edited ({mark})")
    got = [d.decide(doc, 1, 0, ids[kind], "accept") for kind in ("removed", "edit")]
    check([(g["outcome"], g["why"]) for g in got] == [("accepted", "")] * 2 and "Two here" not in got[1]["html"] and "The dog sat." in got[1]["html"],
          f"so its removal is accepted, and an edit in one has no note ({got})")


def test_marks_of_comments_and_equations() -> None:
    d, doc, items = received(RICH + '<div data-id="q1" data-math-display="x"></div>\n')
    here = d.folder(doc) / "reviews" / "round-1"
    said = next(p["original"] for p in review.read(here / "sent.docx") if p["anchor"] == "p1")
    state = record(d, doc)
    x = said.index("then")
    base = {"author": "A", "date": "", "untracked": True}
    state["returned"][0]["items"] = [
        {"id": "i0", "kind": "comment", "unit": "p1", "text": "?", "quote": "then", "start": x, "end": x + 4, **base},
        {"id": "i1", "kind": "comment", "unit": "p1", "text": "?", "quote": "", "start": said.index("2014"), "end": said.index("2014") + 4, **base},
        {"id": "i2", "kind": "equation", "unit": "p1", "index": 0, "sent": "x^2", "revised": "x^3", **base},
        {"id": "i3", "kind": "equation", "unit": "q1", "index": 0, "sent": "x", "revised": "y", **base},
        {"id": "i4", "kind": "equation", "unit": "q1", "index": 0, "sent": "z", "revised": "y", **base},
        {"id": "i5", "kind": "added", "after": "p1", "text": "A note.", "note": True, **base},
        {"id": "i6", "kind": "added", "after": None, "text": "First.", **base},
        {"id": "i7", "kind": "edit", "unit": None, "sent": "a", "revised": "b", **base}]
    (here / "round.json").write_text(json.dumps(state), encoding="utf-8")
    marks, units = d.marks(doc, 1, 0)["marks"], units_of(text_of(d, doc), "p1")
    size = len(units)
    run_of = lambda k: "".join(units[marks[k]["runs"][0]["from"]:marks[k]["runs"][0]["to"]])  # noqa: E731
    check(run_of("i0") == "then" and marks["i0"]["runs"][0]["new"] == "", f"a comment is on its words ({marks['i0']})")
    check(marks["i1"]["runs"] == [{"from": size, "to": size, "new": ""}] and marks["i1"]["why"] == "", f"one on a formatted citation is at the end of the block ({marks['i1']})")
    check("x^2" in run_of("i2") and marks["i3"]["whole"] and marks["i3"]["runs"] == [], "an equation is its own unit, or its whole block")
    check(marks["i4"]["why"] == "this equation has changed in the draft since it was sent" and not marks["i4"]["whole"], f"unless it has changed ({marks['i4']})")
    check(marks["i5"]["why"].startswith("this is a new footnote") and not marks["i5"]["after"], f"a new footnote is left to the author ({marks['i5']})")
    check(marks["i6"] == {"block": None, "size": 0, "runs": [], "whole": False, "after": True, "why": ""}, f"a paragraph before the first block ({marks['i6']})")
    check(marks["i7"]["block"] is None and "outside the paragraphs" in marks["i7"]["why"], f"an item with no paragraph ({marks['i7']})")


def test_edit_on_a_citation_has_no_place() -> None:
    d, doc, _ = received(RICH)
    said = next(p["original"] for p in review.read(d.folder(doc) / "reviews" / "round-1" / "sent.docx") if p["anchor"] == "p1")
    x = said.index("2014")
    back = docx("cited", para(run(said[:x]) + gone("2014") + ins("2015") + run(said[x + 4:])))
    item = next(i for i in d.receive(doc, 1, "back.docx", back.read_bytes())["returned"][-1]["items"] if i["kind"] == "edit")
    mark = d.marks(doc, 1, 1)["marks"][item["id"]]
    check('"2014" changed to "2015"' in mark["why"] and mark["runs"] == [] and mark["block"] == "p1", f"a year changed in a formatted citation has no place ({mark})")
    before = text_of(d, doc)
    got = d.decide(doc, 1, 1, item["id"], "accept")
    check(got["outcome"] == "by hand" and got["why"] == mark["why"] and text_of(d, doc) == before, f"and accept leaves it to the author, in the same words ({got['why']})")
    check(d.decide(doc, 1, 1, item["id"], "accept")["outcome"] == "by hand" and d.decide(doc, 1, 1, item["id"], "reject")["outcome"] == "rejected",
          "what is not in the draft can be decided again")


def test_accept_twice_refused() -> None:
    d, doc, _ = received('<p data-id="p1">It suppresses responses.</p>\n', split("It suppresses responses.", "suppresses", ins("strongly ") + run("suppresses")))
    d.decide(doc, 1, 0, "i0", "accept")
    got = [refused(lambda how=how: d.decide(doc, 1, 0, "i0", how)) for how in ("accept", "reject", "resolve")]
    check(got == [(409, "already accepted")] * 3, f"an accepted edit is not decided again ({got})")
    kept = record(d, doc)["returned"][0]["decisions"]["i0"]
    check(text_of(d, doc).count("strongly") == 1 and kept["outcome"] == "accepted" and kept["applied"] is True, f"it is in the draft once ({kept})")
    shown = d.review_state(doc, 1)["returned"][0]["decisions"]["i0"]
    check("was" in kept and "now" in kept and "was" not in shown and "now" not in shown and shown["applied"] is True, f"the text kept for the undo is not sent out ({shown})")


def test_in_part() -> None:
    draft = '<p data-id="p1">The cat sat.</p>\n'
    for later in ("reopen", "resolve"):
        d, doc, _ = received(draft, split("The cat sat.", "cat", gone("cat") + ins("dog")))
        state = record(d, doc)
        state["returned"][0]["items"][0] |= {"sent": "The cat sat (2014).", "revised": "The dog sat (2015)."}
        (d.folder(doc) / "reviews" / "round-1" / "round.json").write_text(json.dumps(state), encoding="utf-8")
        got = d.decide(doc, 1, 0, "i0", "accept")
        check(got["outcome"] == "in part" and "dog" in got["html"], f"an edit goes in in part ({got})")
        if later == "resolve":
            check(d.decide(doc, 1, 0, "i0", "resolve")["outcome"] == "resolved" and refused(lambda: d.decide(doc, 1, 0, "i0", "accept"))[0] == 409,
                  "it can be marked done, and is still in the draft")
            d.save(doc, text_of(d, doc).replace("sat", "slept"))
            check(refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))[0] == 409, "with the paragraph changed it is not undone")
            d.save(doc, text_of(d, doc).replace("slept", "sat"))
        check(d.decide(doc, 1, 0, "i0", "reopen")["html"] == draft, "with the paragraph as it was left, it is")


def edited(draft: str, sent: str, revised: str) -> tuple[documents.Documents, str]:
    """A document with one returned edit of the block p1, from `sent` to `revised` as Word shows them."""
    d, doc, _ = received(draft)
    state = record(d, doc)
    state["returned"][0]["items"] = [{"id": "i0", "kind": "edit", "unit": "p1", "sent": sent, "revised": revised, "author": "A", "date": "", "untracked": False}]
    (d.folder(doc) / "reviews" / "round-1" / "round.json").write_text(json.dumps(state), encoding="utf-8")
    return d, doc


def test_footnote_alone_is_in_part() -> None:
    draft = ('<p data-id="p1">Mice hear well<span data-footnote="true" data-id="f1">A note.</span> <span data-cite="schneider-2014"></span> in noise.</p>\n')
    said = f"Mice hear well{review.NOTE_MARK} (Schneider & Mooney 2014) in noise."
    d, doc = edited(draft, said, "Mice hear well (Schneider & Mooney 2015) in noise.")
    mark = d.marks(doc, 1, 0)["marks"]["i0"]
    got = d.decide(doc, 1, 0, "i0", "accept")
    check(mark["runs"] == [{"from": 14, "to": 15, "new": ""}] and got["outcome"] == "in part" and "data-footnote" not in got["html"]
          and '"2014" changed to "2015"' in got["why"], f"a footnote taken out, with the rest left to the author, is in part ({mark}, {got})")
    check(d.decide(doc, 1, 0, "i0", "reopen")["html"] == draft, "and is undone")
    d, doc = edited(draft, said, said.replace("well", f"well{review.NOTE_MARK}"))
    check(d.decide(doc, 1, 0, "i0", "accept")["outcome"] == "by hand", "a footnote added, which has no place, is by hand")


def test_undo_after_the_editor_dropped_a_space() -> None:
    one, two = "We recorded from ferrets.", "They were awake."
    cases = ((f"{one} {two}", f"{one} "), (f"{one} {two}", f" {two}"), (f"{one} {two}", f"{one} {two} So it was. "),
             (f"{one} {two}", f"{one}  Often  {two}"))
    for sent, revised in cases:
        for more in (False, True):  # with a change of the author's own in the paragraph, it goes word by word
            draft = f'<p data-id="p1">{sent}</p>\n<p data-id="p2">Other.</p>\n'
            d, doc = edited(draft, sent, revised)
            html = d.decide(doc, 1, 0, "i0", "accept")["html"].replace("Other.", "Another.")
            text = " ".join(html.split("</p>")[0].partition(">")[2].split())  # as the editor writes it back
            draft = draft.replace("Other.", "Another.")
            if more:
                old, new = ("recorded", "measured") if "recorded" in text else ("awake", "asleep")
                text, draft = text.replace(old, new), draft.replace(old, new)
            d.save(doc, f'<p data-id="p1">{text}</p>\n<p data-id="p2">Another.</p>\n')
            try:
                got = d.decide(doc, 1, 0, "i0", "reopen")
            except documents.DocumentError as exc:
                got = {"html": str(exc), "why": ""}
            check(got["html"] == draft and bool(got["why"]) == more, f"{revised!r} is undone after the editor saved it ({got['html']})")
    d, doc = edited('<p data-id="p1">One <em>two</em> three.</p>\n', "One two three.", "One two three. ")
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, '<p data-id="p1">One <strong>two</strong> three.</p>\n')
    got = d.decide(doc, 1, 0, "i0", "reopen")
    check("<strong>two</strong>" in got["html"] and got["why"], f"formatting the author changed is not put back without a word ({got})")


def test_undo_gives_the_paragraph_back() -> None:
    draft = ('<p data-id="p1"><em>a</em> <strong>b</strong> and <em>quite</em> so<span data-footnote="true" data-id="f1">Its <em>words</em>.</span>, then.</p>\n')
    d, doc, _ = received(draft)
    said = f"a b and quite so{review.NOTE_MARK}, then."
    state = record(d, doc)
    state["returned"][0]["items"] = [{"id": "i0", "kind": "edit", "unit": "p1", "sent": said, "revised": "a b and so, then.", "author": "A", "date": "", "untracked": False}]
    (d.folder(doc) / "reviews" / "round-1" / "round.json").write_text(json.dumps(state), encoding="utf-8")
    before = text_of(d, doc)
    got = d.decide(doc, 1, 0, "i0", "accept")
    check(got["outcome"] == "accepted" and "quite" not in got["html"] and "data-footnote" not in got["html"], f"a word and a footnote are taken out ({got['html']})")
    got = d.decide(doc, 1, 0, "i0", "reopen")
    check(text_of(d, doc) == before == got["html"] and got["why"] == "" and got["outcome"] == "", f"and come back, byte for byte ({text_of(d, doc)})")
    check(record(d, doc)["returned"][0]["decisions"] == {}, "the item is open again")


def two_edits() -> tuple[documents.Documents, str]:
    whole = "The cat sat on the mat."
    d, doc, _ = received(f'<p data-id="p1">{whole}</p>\n',
                         (f">{whole}</w:t></w:r>", f'>The </w:t></w:r>{ins("big ")}{run("cat sat on the ")}{ins("red ")}{run("mat.")}'))
    return d, doc


def test_undo_first_of_two() -> None:
    d, doc = two_edits()
    d.decide(doc, 1, 0, "i0", "accept")
    d.decide(doc, 1, 0, "i1", "accept")
    got = d.decide(doc, 1, 0, "i0", "reopen")
    check("The cat sat on the red mat." in got["html"] and got["why"] == "put back word by word: check its formatting", f"only the second edit stays ({got})")
    got = d.decide(doc, 1, 0, "i0", "accept")
    check(got["why"] == "" and "The big cat sat on the red mat." in got["html"], f"the undo is not taken for the author's own change ({got})")


def test_undo_refused_when_changed() -> None:
    d, doc = two_edits()
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, text_of(d, doc).replace("big", "huge"))
    before, kept = text_of(d, doc), record(d, doc)
    got = refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))
    check(got == (409, "the paragraph has changed since: undo this by hand") and text_of(d, doc) == before and record(d, doc) == kept,
          f"words the author rewrote are not taken out ({got})")
    d.save(doc, '<p data-id="p9">Other.</p>\n')
    check(refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))[0] == 409, "nor with the paragraph gone")


def test_undo_after_an_earlier_version() -> None:
    whole = "The cat sat. It was a warm day. The dog left."
    draft = f'<p data-id="p1">{whole}</p>\n'
    for revised in ("The cat sat. The dog left.", "The cat often sat. It was a warm day. The dog left.", "The cat sat. It was a cold day. The dog left.",
                    whole + " So did we.", "It was a warm day. The dog left.", "The cat sat. It was a warm day."):
        for more in (False, True):  # with a change of the author's own elsewhere in the paragraph
            d, doc = edited(draft, whole, revised)
            shutil.rmtree(d.folder(doc) / "history", ignore_errors=True)  # accept keeps a version when none is recent
            taken = d.decide(doc, 1, 0, "i0", "accept")["html"]
            d.restore(doc, next(v["name"] for v in d.history(doc) if v["why"] == "before a review change"))
            if more:
                d.save(doc, draft.replace("warm day", "warm, dry day") if "warm day. The" in revised else draft.replace("The cat", "Our cat"))
            before = text_of(d, doc)
            try:
                got = d.decide(doc, 1, 0, "i0", "reopen")
            except documents.DocumentError as exc:
                got = {"html": str(exc), "why": ""}
            check(got["html"] == before and got["why"] == "" and record(d, doc)["returned"][0]["decisions"] == {},
                  f"{revised!r}, no longer in the draft, is open again and the draft stays ({got})")
            if not more:
                check(d.decide(doc, 1, 0, "i0", "accept")["html"] == taken, "and can be accepted again")
    d, doc, _ = received('<p data-id="p1">We heard it <span data-cite="schneider-2014"></span> often.</p>\n',
                         split("We heard it ", "it ", run("it ") + ins("clearly ")))
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, '<p data-id="p1">So we heard it <span data-cite="schneider-2014"></span> often.</p>\n')
    check("So we heard it <span" in d.decide(doc, 1, 0, "i0", "reopen")["html"], "also beside a citation")
    d, doc = edited(draft, whole, "The cat sat. The dog left.")
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, draft.replace("It was a warm day.", "Indeed! It was a warm day. Truly!"))
    before, kept = text_of(d, doc), record(d, doc)
    got = refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))
    check(got[0] == 409 and text_of(d, doc) == before and record(d, doc) == kept, f"words that stand there between other new words are not put in twice ({got})")
    whole = "The cells were small. The ferrets were trained on the task every day. The neurons were recorded later."
    draft = f'<p data-id="p1">{whole}</p>\n'
    d, doc = edited(draft, whole, "The cells were small. The neurons were recorded later.")
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, draft.replace("every", "each").replace("The neurons", "Some neurons"))
    before = text_of(d, doc)
    got = refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))
    check(got[0] == 409 and text_of(d, doc) == before, f"nor a sentence with one word changed since ({got})")


def test_undo_beside_a_new_sentence() -> None:
    whole = "Ferrets were trained daily. The task was easy. Neurons were recorded in the cortex."
    d, doc = edited(f'<p data-id="p1">{whole}</p>\n', whole, "Ferrets were trained daily. The task was easy.")
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, text_of(d, doc).replace("easy.", "easy. We then recorded neurons."))
    got = d.decide(doc, 1, 0, "i0", "reopen")
    check("easy. Neurons were recorded in the cortex. We then recorded neurons.</p>" in got["html"],
          f"a deletion is undone with another sentence written where it was ({got})")


def test_open_again_when_no_longer_in_the_draft() -> None:
    draft = '<p data-id="p1">One.</p>\n<p data-id="p2">Two.</p>\n<div data-id="q1" data-math-display="x"></div>\n'
    d, doc, _ = received(draft, split("Two.", "Two.", gone("Two.")), after=f'<w:p>{ins("New one.")}</w:p>')
    state = record(d, doc)
    items = state["returned"][0]["items"]
    items.append({"id": "q", "kind": "equation", "unit": "q1", "index": 0, "sent": "x", "revised": "y", "author": "A", "date": ""})
    items.append({"id": "part", "kind": "edit", "unit": "p1", "sent": "One (2014).", "revised": "Ones (2015).", "author": "A", "date": "", "untracked": False})
    (d.folder(doc) / "reviews" / "round-1" / "round.json").write_text(json.dumps(state), encoding="utf-8")
    check(sorted(i["kind"] for i in items) == ["added", "edit", "equation", "removed"], f"one item of each kind ({items})")
    for item in items:
        got = d.decide(doc, 1, 0, item["id"], "accept")
        taken = got["html"]
        check(taken != draft and got["outcome"] == ("in part" if item["id"] == "part" else "accepted"), f"{item['kind']} is accepted ({got})")
        d.save(doc, draft)
        got = d.decide(doc, 1, 0, item["id"], "reopen")
        check(got["html"] == draft and got["why"] == "" and record(d, doc)["returned"][0]["decisions"] == {}, f"{item['kind']} is open again, the draft stays ({got})")
        again = d.decide(doc, 1, 0, item["id"], "accept")["html"]
        check(richdoc.plain_text(richdoc.parse(again)) == richdoc.plain_text(richdoc.parse(taken)) and again != draft, f"{item['kind']} can be accepted again")
        d.save(doc, draft)
        d.decide(doc, 1, 0, item["id"], "reopen")


def test_failed_save_changes_nothing() -> None:
    d, doc = two_edits()
    before, kept = text_of(d, doc), record(d, doc)

    def full(*_args) -> None:
        raise OSError("No space left on device")

    d._save_round = full
    got = refused(lambda: d.decide(doc, 1, 0, "i0", "accept"))
    check(got[0] == 500 and "No space left" in got[1] and text_of(d, doc) == before and record(d, doc) == kept, f"a decision that cannot be recorded leaves the draft as it was ({got})")


def test_added_paragraphs_keep_their_order() -> None:
    draft = '<p data-id="p1">One.</p>\n<p data-id="p2">Two.</p>\n'
    for order in (("i0", "i1"), ("i1", "i0")):
        d, doc, items = received(draft, after=f'<w:p>{ins("First new.")}</w:p><w:p>{ins("Second new.")}</w:p>')
        check([(i["kind"], i["after"]) for i in items] == [("added", "p1")] * 2, f"two paragraphs added at one place ({items})")
        d.decide(doc, 1, 0, order[0], "accept")
        if order[0] == "i0":
            marks = d.marks(doc, 1, 0)["marks"]
            check(marks["i1"]["block"] == record(d, doc)["returned"][0]["decisions"]["i0"]["block"], f"the second is drawn after the first ({marks})")
        d.decide(doc, 1, 0, order[1], "accept")
        text = richdoc.plain_text(richdoc.parse(text_of(d, doc))).split("\n")
        check(text == ["One.", "First new.", "Second new.", "Two."], f"accepted as {order} they stand as in the copy ({text})")
        for k in order:
            d.decide(doc, 1, 0, k, "reopen")
        check(text_of(d, doc) == draft, "and both are taken back out")
    d.decide(doc, 1, 0, "i0", "accept")
    d.save(doc, text_of(d, doc).replace("First new.", 'First new.<span data-footnote="true" data-id="f9">Mine.</span>'))
    check(refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))[0] == 409 and "Mine." in text_of(d, doc), "not when the author put something in it")


def test_reopen_removed_refused() -> None:
    d, doc, _ = received('<p data-id="p1">One.</p>\n<p data-id="p2">Two.</p>\n', split("Two.", "Two.", gone("Two.")))
    d.decide(doc, 1, 0, "i0", "accept")
    got = refused(lambda: d.decide(doc, 1, 0, "i0", "reopen"))
    check(got == (409, "restore it from Versions") and record(d, doc)["returned"][0]["decisions"]["i0"]["outcome"] == "accepted" and "Two." not in text_of(d, doc),
          f"an accepted removal is not undone here ({got})")


def test_old_record_still_works() -> None:
    draft = '<p data-id="p1">The cat sat.</p>\n<p data-id="p2">Two.</p>\n'
    d, doc, _ = received(draft)
    state = record(d, doc)
    state["returned"][0]["items"] = [
        {"id": "i0", "kind": "edit", "unit": "p1", "sent": "The cat sat.", "revised": "The big cat slept.", "changes": [], "author": "A", "date": "",
         "diff": [{"op": "same", "text": "The "}, {"op": "ins", "text": "big "}]},
        {"id": "i1", "kind": "comment", "unit": "p2", "author": "A", "date": "", "text": "Why?", "quote": "Two"}]
    file = d.folder(doc) / "reviews" / "round-1" / "round.json"
    file.write_text(json.dumps(state), encoding="utf-8")
    marks = d.marks(doc, 1, 0)["marks"]
    check(marks["i0"]["runs"] == [{"from": 3, "to": 3, "new": " big"}, {"from": 8, "to": 11, "new": "slept"}]
          and marks["i1"]["runs"] == [{"from": 4, "to": 4, "new": ""}], f"an older record has its places ({marks})")
    check(d.decide(doc, 1, 0, "i0", "accept")["outcome"] == "accepted", "and is accepted")
    state = record(d, doc)
    state["returned"][0]["decisions"]["i0"] = {"outcome": "accepted", "why": "", "at": ""}  # as it was kept before
    file.write_text(json.dumps(state), encoding="utf-8")
    check(refused(lambda: d.decide(doc, 1, 0, "i0", "accept"))[0] == 409, "one accepted before is not accepted again")
    got = d.decide(doc, 1, 0, "i0", "reopen")
    check(got["html"] == draft and got["why"].startswith("put back word by word"), f"and is undone word by word ({got})")


if __name__ == "__main__":
    for test in (test_two_edits_two_items, test_word_replaced_is_one_edit, test_space_of_a_deletion, test_untracked_edit_apart, test_no_join_across_untracked,
                 test_note_only_when_the_author_edited, test_repeat_left_out,
                 test_edits_rebuild_the_text, test_deleted_inside_untracked, test_comment_by_position, test_deletion_inside_insertion,
                 test_untracked_flags, test_drawn_is_applied, test_two_changes_at_one_place, test_marks_follow_the_draft, test_dropped_spaces_are_no_edit,
                 test_marks_of_comments_and_equations,
                 test_edit_on_a_citation_has_no_place, test_accept_twice_refused, test_in_part, test_footnote_alone_is_in_part,
                 test_undo_after_the_editor_dropped_a_space, test_undo_gives_the_paragraph_back,
                 test_undo_first_of_two, test_undo_refused_when_changed, test_undo_after_an_earlier_version,
                 test_undo_beside_a_new_sentence, test_open_again_when_no_longer_in_the_draft, test_failed_save_changes_nothing,
                 test_added_paragraphs_keep_their_order, test_reopen_removed_refused, test_old_record_still_works):
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - one broken test is reported and the rest still run
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

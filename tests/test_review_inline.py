"""Tests for a returned copy split into single edits: review.read, review.hunks and review.review, and what
Documents.receive keeps of them.

Run:  litwik's Python:  python tests/test_review_inline.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki with its
knowledge base, and the documents folder. No model is loaded: documents.coverage is a stand-in. The Word files are zips
written here with a hand-written word/document.xml. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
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

from litwik import build, common, config, documents, review  # noqa: E402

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


if __name__ == "__main__":
    for test in (test_two_edits_two_items, test_word_replaced_is_one_edit, test_space_of_a_deletion, test_untracked_edit_apart, test_no_join_across_untracked,
                 test_note_only_when_the_author_edited, test_repeat_left_out,
                 test_edits_rebuild_the_text, test_deleted_inside_untracked, test_comment_by_position, test_deletion_inside_insertion,
                 test_untracked_flags):
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - one broken test is reported and the rest still run
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

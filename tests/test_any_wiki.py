"""Tests that the page tools work for any wiki: the order papers are read in (litwik batch select), the tags a reader
may set, and the four workflows' prompts. The AC wiki, whose scope file has no topic, keeps its own.

Run:  litwik's Python:  python tests/test_any_wiki.py

Everything happens in a temp folder: a wiki made for the test and its knowledge base. Node.js runs the workflow
scripts, and a stand-in plays the harness, so no model is asked; no network is used. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_any_wiki_test_")))
ROOT, KB = T / "wiki", T / "kb"
for d in (ROOT / "config", ROOT / "discovery", ROOT / "wiki" / "sources", ROOT / "raw" / "papers", KB / "runs"):
    d.mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f"""name = "any"
title = "Test wiki any"

[kb]
dir = "{KB.as_posix()}"
db = "any.sqlite"
""", encoding="utf-8")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_WIKI"] = str(ROOT)
for name in ("LITWIK_KB_DIR", "LITWIK_DB", "LITWIK_SPEND_DIR"):
    os.environ.pop(name, None)
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["LITWIK_NO_WIKIINDEX"] = "1"
sys.path.insert(0, str(SRC))
from litwik import batch, build, claims, common, findings, flows, harness, screen, topics  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
TOPIC = "sound localization in bats"
RESULTS: list[tuple[bool, str]] = []
batch.s3_listing = lambda pmcid: (pmcid, {"xml": True, "pdf": False, "imgs": 0})  # no network
# the year these tests are written for, whatever the day they run on
batch.time = types.SimpleNamespace(sleep=time.sleep, strftime=lambda form, *a: "2026" if form == "%Y" else time.strftime(form, *a))


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def quiet(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


def scope(topic: str | None = TOPIC) -> None:
    (ROOT / "config" / "scope.json").write_text(json.dumps({"rules": "Bats."} | ({"topic": topic} if topic else {})), encoding="utf-8")


def facets(tag_map: dict) -> None:
    (ROOT / "config" / "facets.json").write_text(json.dumps({"questions": {}, "tag_map": tag_map}), encoding="utf-8")


def day(n: int) -> str:
    return (dt.date(2026, 1, 1) + dt.timedelta(days=n)).isoformat()


def database(rows: list[dict], queued: tuple = ()):
    """The wiki's knowledge base, made anew with these candidates, and the user's queue."""
    common.DB_PATH.unlink(missing_ok=True)
    conn = common.connect()
    conn.executescript(build.SCHEMA)
    build.migrate_papers(conn)
    conn.executescript(common.CANDIDATES_DDL)
    for i, r in enumerate(rows, 1):
        r = {"doi": f"10.1/{r['openalex']}", "pmcid": str(i), "title": "Tones", "type": "article", "decision": "include",
             "paper_kind": "primary", "found_via": "", "cited_by": 0, **r}
        conn.execute(f"INSERT INTO candidates ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", list(r.values()))
    conn.commit()
    (KB / "runs" / "queue.jsonl").write_text("".join(json.dumps({"op": "add", "openalex": w, "when": day(0)}) + "\n" for w in queued), encoding="utf-8")
    return conn


def select(name: str) -> tuple[int, list[dict]]:
    code = quiet(batch.cmd_select, name, 20, ["primary"])
    return code, batch.load(KB / "ingest" / name / "selected.json")


def test_order_queue_new_backlog() -> None:
    scope()
    rows = [{"openalex": "W1", "year": 1995, "cited_by": 3, "score": 0.9, "added": day(30)},
            {"openalex": "W2", "year": 2005, "cited_by": 500, "score": 0.9, "added": day(0)},
            {"openalex": "W3", "year": 2026, "score": 0.6, "added": day(30)},
            {"openalex": "W4", "year": 2010, "added": day(0)}]
    database(rows, queued=("W4",)).close()
    _, got = select("order")
    check([p["source"] for p in got] == ["queue", "new", "priority", "priority"], f"the queue, then new papers, then the backlog ({[p['source'] for p in got]})")
    check([p["openalex"] for p in got] == ["W4", "W3", "W2", "W1"], f"the 500 citations come third ({[p['openalex'] for p in got]})")
    scope(None)
    _, got = select("order-ac")
    check([p["source"] for p in got] == ["queue", "new", "priority", "priority"], "a wiki without a topic takes new papers first too")
    scope()
    new = [{"openalex": w, "year": 2026, "score": s, "added": day(30)} for w, s in (("W99", 0.7), ("W100", 0.7), ("W5", 0.95), ("W6", None))]
    database([*new, {"openalex": "W7", "year": 2026, "score": 0.1, "cited_by": 1, "added": day(30)}, rows[1]]).close()
    _, got = select("order-new")
    check([p["openalex"] for p in got] == ["W7", "W5", "W100", "W99", "W6", "W2"],
          f"new papers go by score, then probability, then the later OpenAlex id ({[p['openalex'] for p in got]})")
    check(batch.is_new({"added": day(8), "year": 2025}, day(0), 2026) and not batch.is_new({"added": day(7), "year": 2025}, day(0), 2026),
          "new is more than 7 days after the first record")
    check(batch.is_new({"added": day(0), "year": 2027}, "", 2026) and not batch.is_new({"added": "", "year": 2026}, "", 2026)
          and not batch.is_new({"added": None, "year": 2026}, "", 2026) and not batch.is_new({"added": day(30), "year": None}, "", 2026),
          "with undated records in the table every dated one counts; an undated one, or one without a year, is not new")
    database([{"openalex": "W1", "year": 2026, "added": ""}, {"openalex": "W2", "year": 2026, "added": day(0)}]).close()
    _, got = select("order-undated")
    check({p["openalex"]: p["source"] for p in got} == {"W1": "priority", "W2": "new"}, "select takes the first day from the whole table")


def test_new_wiki_backlog() -> None:
    scope()
    database([{"openalex": f"W{i}", "year": 2026, "added": day(i)} for i in range(8)]).close()
    _, got = select("backlog")
    n = sum(p["source"] == "new" for p in got)
    check(len(got) == 8 and n == 0, f"a new wiki's first week of records is its backlog ({n} new)")


def test_general_priority() -> None:
    a, b = batch.general_priority(0.9, 10, 0), batch.general_priority(None, 10, 4)
    check(round(a, 3) == 2.158, f"(0.9, 10, 0) -> 2.158 ({a:.3f})")
    check(round(b, 3) == 2.398, f"(None, 10, 4) -> 2.398 ({b:.3f})")


def test_tags_other_wiki() -> None:
    scope()
    facets({"topic/adaptation": ["adaptation"], "status/stub": ["stub"], "area/ic": ["ic"]})
    check(batch.allowed_tags() == {"topic/adaptation", "area/ic"}, "the tag map's tags may be set, but no status/ tag")
    database([{"openalex": "W1", "year": 2026}, {"openalex": "W2", "year": 2026}]).close()
    b, keys = batch.bdir("tags"), ("alpha-2026-tones", "beta-2026-tones")
    (b / "text").mkdir(exist_ok=True)
    (b / "keys.tsv").write_text("".join(f"{k}\t10.1/W{i}\t{i}\n" for i, k in enumerate(keys, 1)), encoding="utf-8")
    batch.save(b / "meta.json", [{"openalex_candidate": f"W{i}", "openalex": f"W{i}", "title": "Tones", "journal": "J", "year": 2026, "pm_year": "2026",
                                  "pm_authors": ["Alpha A"], "oa_authors": [], "doi": f"10.1/W{i}", "doi_in": f"10.1/W{i}", "pmid": "1", "cand_pmid": "1"}
                                 for i in (1, 2)])
    for k in keys:
        (b / "text" / f"{k}.txt").write_text("Bats.", encoding="utf-8")
    quiet(batch.cmd_read_args, "tags")
    args = batch.load(b / "read-args.json")
    check(args["topic"] == TOPIC and args["tags"] == ["area/ic", "topic/adaptation"], "the readers are given the topic and the sorted tags")
    batch.save(b / "read.json", [{"citekey": k, "in_scope": True, "borderline": k == keys[1], "tags": ["topic/adaptation", "state/arousal"]} for k in keys])
    quiet(batch.cmd_drafts, "tags", str(b / "read.json"), "2026-02-01")
    page = ROOT / "wiki" / "sources" / f"{keys[0]}.md"
    check(common.frontmatter(page)["tags"] == "[topic/adaptation]", f"the draft keeps the wiki's own tag only ({common.frontmatter(page)['tags']})")
    check(batch.load(b / "rejudge-args.json")["topic"] == TOPIC, "the second reading is given the topic")
    page.unlink()
    facets({})
    quiet(batch.cmd_drafts, "tags", str(b / "read.json"), "2026-02-01")
    check(common.frontmatter(page)["tags"] == "[]", "with an empty tag map every tag is dropped")
    page.unlink()
    scope(None)
    quiet(batch.cmd_drafts, "tags", str(b / "read.json"), "2026-02-01")
    check(common.frontmatter(page)["tags"] == "[state/arousal]" and "topic" not in batch.load(b / "rejudge-args.json"), "without a topic, the AC wiki's tags and args")
    page.unlink()


def test_args_topic() -> None:
    conn = database([])
    claims.migrate(conn)
    findings.migrate(conn)
    topics.migrate(conn)
    for topic in (TOPIC, None):
        scope(topic)
        quiet(findings.cmd_candidates, conn, [], 5)
        quiet(topics.cmd_route, conn, [])
        got = [json.loads((KB / f / "args.json").read_text(encoding="utf-8")).get("topic") for f in ("findings", "topics")]
        check(got == [topic, topic], f"findings candidates and topics route write the topic, when there is one ({got})")
    conn.close()


def test_no_facet_file() -> None:
    scope()
    (ROOT / "discovery" / "facet-tags.jsonl").unlink(missing_ok=True)
    database([{"openalex": "W1", "year": 2020}]).close()
    code, got = select("no-facets")
    check(code == 0 and len(got) == 1, f"select exits 0 without a facet-tags.jsonl ({code})")


def test_kind_missing() -> None:
    scope()
    question = {"type": "noul", "text": "Is it about bats?"}
    (ROOT / "config" / "facets.json").write_text(json.dumps({"questions": {"in_scope": question}, "sets": {"screen": ["in_scope"]}, "tag_map": {}}), encoding="utf-8")
    types = {"W1": "article", "W2": "article", "W3": "article", "W4": "review"}
    conn = database([{"openalex": w, "year": 2020, "type": t, "decision": None, "status": "harvested", "paper_kind": None} for w, t in types.items()])
    conn.executescript(screen.facets.DDL + screen.DDL)
    name, h = screen.question()
    conn.executemany("INSERT INTO facet_qa VALUES (?, ?, ?, 'm', ?, 'x')", [(w, name, h, json.dumps({"type": "noul", "noul": 0.9})) for w in types])
    conn.commit()
    taken = screen.accept(conn, "m")["in"]
    code, got = select("kinds")
    check(taken == 4 and code == 0 and sorted(p["openalex"] for p in got) == ["W1", "W2", "W3"],
          f"of 4 papers the decision model took in, the 3 articles count as primary ({sorted(p['openalex'] for p in got)})")
    quiet(batch.cmd_select, "kinds-review", 20, ["review"])
    got = [p["openalex"] for p in batch.load(KB / "ingest" / "kinds-review" / "selected.json")]
    check(got == ["W4"], f"and the review as review ({got})")
    kinds = [r[0] for r in conn.execute("SELECT paper_kind FROM candidates")]
    check(kinds == [None] * 4, f"no kind is stored ({kinds})")
    conn.execute("UPDATE candidates SET paper_kind = 'methods' WHERE openalex = 'W1'")
    conn.commit()
    conn.close()
    _, got = select("kinds-known")
    check(sorted(p["openalex"] for p in got) == ["W2", "W3"], "a paper with a kind goes by that kind, whatever its type")


def test_area_other_wiki() -> None:
    def finding(area: str) -> dict:
        return {"statement": "Cells fire.", "area": area, "state_variable": "", "cell_type": "", "other_states": ""}
    mec, a1 = ["area/entorhinal"], ["area/a1"]
    check(topics.offered(mec, finding("medial entorhinal cortex"), mec), "a page on an area AC does not know is offered a paper with that tag")
    check(topics.offered(mec, finding("CA1"), mec), "every finding of it, as with topic/ tags")
    check(not topics.offered(mec, finding("medial entorhinal cortex"), a1), "but no paper without the tag")
    got = [topics.offered(a1, finding(area), a1) for area in ("A1 L2/3", "V1", "scalp EEG")]
    check(got == [True, False, False], f"area/a1 still goes by the finding's own area ({got})")


# ------------------------------------------------------------------------------------------------------- the prompts
class StandIn:
    """Plays the harness: keeps each piece of work and answers so that every stage of the script runs."""
    route = "claude"

    def __init__(self):
        self.pieces: list[harness.Piece] = []
        self.paused, self.warn_at = None, None

    async def run(self, piece: harness.Piece) -> harness.Outcome:
        self.pieces.append(piece)
        result = {"citekey": piece.name.split(":")[-1], "in_scope": False, "page_written": True, "problems": 1, "proposals": [],
                  "pairs": 1, "replicates": 1, "extends": 0, "qualifies": 0, "conflicts": 0, "unrelated": 0}
        return harness.Outcome(piece=piece.name, route="claude", ok=True, result=result, dollars="free")

    def stop(self) -> None:
        pass

    async def close(self) -> None:
        pass


def prompts(topic: str | None) -> dict[str, dict]:
    """Every agent of the four workflows: {"<workflow> <agent>": {"prompt", "read"}}, with the test's folders as /vault and /kb."""
    vault, kb = ROOT.as_posix(), KB.as_posix()
    text = f"{kb}/ingest/b1/text"
    paper = {"title": "Tones in bats", "year": 2026, "journal": "J", "first_author": "Alpha", "text": f"{text}/alpha-2026-tones.txt",
             "supp": ["alpha-2026-tones-supp-1.pdf"], "suppText": [f"{text}/alpha-2026-tones-supp-1.txt"], "reason": "Bats hear.", "jev": "none"}
    more = {"topic": topic} if topic else {}
    runs = {
        "read-scope": {"vault": vault, "metaFile": f"{kb}/ingest/b1/meta.json", "textDir": text,
                       "papers": [{"citekey": "alpha-2026-tones", **paper}, {"citekey": "beta-2026-tones"}],
                       **({"tags": ["area/ic", "topic/adaptation"]} if topic else {})},
        "rejudge-scope": {"vault": vault, "textDir": text, "papers": ["alpha-2026-tones"]},
        "link-findings": {"claimsInput": f"{kb}/claims/input", "findingsRoot": f"{kb}/findings", "papers": [{"citekey": "alpha-2026-tones", "pairs": 1}]},
        "integrate-topics": {"claimsInput": f"{kb}/claims/input", "topicsRoot": f"{kb}/topics", "date": "2026-02-01",
                             "pages": [{"page": "echoes", "wikiPage": f"{vault}/wiki/concepts/echoes.md", "members": 1, "candidates": 1}]},
    }
    out = {}
    for name, args in runs.items():
        stand_in = StandIn()
        asyncio.run(flows.run_flow(common.WIKI, name, {**args, **more}, harness_=stand_in, echo=False))
        for p in stand_in.pieces:
            out[f"{name} {p.name}"] = {"prompt": p.prompt.replace(vault, "/vault").replace(kb, "/kb"), "read": list(p.read)}
    return out


def test_prompts_other_wiki() -> None:
    got = prompts(TOPIC)
    check(sorted(got) == sorted(AC_PROMPTS), f"every agent of the four workflows is asked ({len(got)})")
    for words in ("zhou-2014", "behavioral-state-variables", "behavioural state", "non-auditory"):
        hold = [name for name, p in got.items() if words in p["prompt"] or any(words in r for r in p["read"])]
        check(len(hold) == 0, f"{len(hold)} prompts or read lists hold '{words}' {hold}")
    for name in ("link-findings link:alpha-2026-tones", "integrate-topics rewrite:echoes"):
        check(f"a research wiki on {TOPIC}" in got[name]["prompt"], f"{name}: the prompt holds the topic")
    read = got["read-scope read:alpha-2026-tones"]["prompt"]
    check("area/ic, topic/adaptation" in read and "section 4 vocabulary" not in read, "the reader is given the wiki's own tags")
    check(not any("undefined" in p["prompt"] for p in got.values()), "nothing in a prompt is undefined")


def test_prompts_ac() -> None:
    got = prompts(None)
    differ = [name for name in sorted(set(got) | set(AC_PROMPTS)) if got.get(name, {}).get("prompt") != AC_PROMPTS.get(name)]
    check(len(differ) == 0, f"without a topic {len(differ)} prompts differ from those before other wikis had their own {differ}")
    reads = got["read-scope read:alpha-2026-tones"]["read"]
    check(reads[-2:] == ["wiki/sources/zhou-2014-scaling-down.md", "wiki/concepts/behavioral-state-variables.md"], "and the reader may read its two pages")


# The prompts of the AC wiki, word for word as the scripts gave them on 2026-12-28, before a wiki's topic was asked for.
AC_PROMPTS = {
    "read-scope read:alpha-2026-tones": """You are doing Ingest steps 4 and 5 (CLAUDE.md section 6) for one paper of the wiki in /vault: read the paper and check its screening decision against the full text. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only. Write no files; return the fields.

Paper: alpha-2026-tones: "Tones in bats" (Alpha et al., 2026, J).
Full text with every figure legend: /kb/ingest/b1/text/alpha-2026-tones.txt. It was made from the JATS XML by `litwik jats_text`; read it in parts if a read stops early.
Supplement files in raw/papers/: alpha-2026-tones-supp-1.pdf. The supplements as text: /kb/ingest/b1/text/alpha-2026-tones-supp-1.txt. Read one only if the Methods send you there for something the fields below need.
The screeners included it from its title and abstract, with this reason: "Bats hear.".
Jev's provisional tags from the abstract (probabilities): none.
The scope rules are the "rules" string in /vault/config/scope.json; read them.

1. Read the abstract, the whole Methods, and enough of the Results and figure legends to know what was recorded, manipulated and measured, in which species, preparation, areas, layers and cell types.
2. Scope: decide whether the full text is in scope under the rules. "borderline" is true when a reasonable reader could differ on whether a condition of the rules is met (say which in "notes"), and false when the rules settle it. In "scope_reason" give one line naming the in-scope variable and area (or why it is out), and in "scope_quote" copy the full-text sentence that settles it (verbatim, at most 40 words).
3. If in scope, fill the source page's fields (CLAUDE.md section 3) from the full text, mainly the Methods. Look at the frontmatter of /vault/wiki/sources/zhou-2014-scaling-down.md for the level of detail: short items, not sentences.
   - "tags": only tags from the CLAUDE.md section 4 vocabulary (state/, area/, cell/, mod/, species/, method/), for what the paper actually studied or used. Follow the state-tag definitions in CLAUDE.md and /vault/wiki/concepts/behavioral-state-variables.md: state/arousal needs arousal directly monitored (pupil, cortical state) or manipulated; state/engagement needs a task contrasted with passive listening; state/context needs task rules, sets or environments, not every comparison of conditions. Add status/stub never.
   - "species" (e.g. mouse, with strain or Cre lines in "methods" or "preparation" if relevant), "preparation" (awake or anesthetized and the agent, head-fixed or freely moving, treadmill or wheel, task), "methods" (recording and manipulation methods, specific), "areas" (with layers where the paper restricts to them), "state_variables" (the state variables the study manipulated or measured, in the wiki's words: arousal, locomotion, movement, engagement, attention, expectation, reward, learning, context, sleep-anesthesia).
   - No commas inside a list item (the frontmatter is YAML flow lists); use parentheses or semicolons instead. Keep each item under about 12 words.
   - "source_kind": primary (a meta-analysis that pools data itself is primary) unless the full text is a review, commentary or other. Reviews and commentaries are listed and searchable, and are not read into the wiki, so decide it on whether the paper reports data of its own.
4. "supplement_read": which supplement you read and what it held, or "none".
5. "notes": anything the page writer must know: a conflict between the full text and the abstract, Methods that are only in a supplement, an author-manuscript title that differs, figures cited but missing from the text, or tags that differ from Jev's and why (one line each). Empty if nothing.
If the paper is out of scope, give empty lists for the fields and say why in scope_reason.""",
    "read-scope read:beta-2026-tones": """You are doing Ingest steps 4 and 5 (CLAUDE.md section 6) for one paper of the wiki in /vault: read the paper and check its screening decision against the full text. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only. Write no files; return the fields.

Paper: beta-2026-tones. Its details are in /kb/ingest/b1/meta.json: find the entry with "citekey": "beta-2026-tones" in its "papers" list. It gives the title, year, journal and first author; "text", the full text with every figure legend (made from the JATS XML by `litwik jats_text`; read it in parts if a read stops early); "supp", the supplement files in raw/papers/, if any; "suppText", those supplements as text (read one only if the Methods send you there for something the fields below need); "reason", the screeners' one-line inclusion reason from the title and abstract; and "jev", Jev's provisional tags from the abstract, with probabilities.
The scope rules are the "rules" string in /vault/config/scope.json; read them.

1. Read the abstract, the whole Methods, and enough of the Results and figure legends to know what was recorded, manipulated and measured, in which species, preparation, areas, layers and cell types.
2. Scope: decide whether the full text is in scope under the rules. "borderline" is true when a reasonable reader could differ on whether a condition of the rules is met (say which in "notes"), and false when the rules settle it. In "scope_reason" give one line naming the in-scope variable and area (or why it is out), and in "scope_quote" copy the full-text sentence that settles it (verbatim, at most 40 words).
3. If in scope, fill the source page's fields (CLAUDE.md section 3) from the full text, mainly the Methods. Look at the frontmatter of /vault/wiki/sources/zhou-2014-scaling-down.md for the level of detail: short items, not sentences.
   - "tags": only tags from the CLAUDE.md section 4 vocabulary (state/, area/, cell/, mod/, species/, method/), for what the paper actually studied or used. Follow the state-tag definitions in CLAUDE.md and /vault/wiki/concepts/behavioral-state-variables.md: state/arousal needs arousal directly monitored (pupil, cortical state) or manipulated; state/engagement needs a task contrasted with passive listening; state/context needs task rules, sets or environments, not every comparison of conditions. Add status/stub never.
   - "species" (e.g. mouse, with strain or Cre lines in "methods" or "preparation" if relevant), "preparation" (awake or anesthetized and the agent, head-fixed or freely moving, treadmill or wheel, task), "methods" (recording and manipulation methods, specific), "areas" (with layers where the paper restricts to them), "state_variables" (the state variables the study manipulated or measured, in the wiki's words: arousal, locomotion, movement, engagement, attention, expectation, reward, learning, context, sleep-anesthesia).
   - No commas inside a list item (the frontmatter is YAML flow lists); use parentheses or semicolons instead. Keep each item under about 12 words.
   - "source_kind": primary (a meta-analysis that pools data itself is primary) unless the full text is a review, commentary or other. Reviews and commentaries are listed and searchable, and are not read into the wiki, so decide it on whether the paper reports data of its own.
4. "supplement_read": which supplement you read and what it held, or "none".
5. "notes": anything the page writer must know: a conflict between the full text and the abstract, Methods that are only in a supplement, an author-manuscript title that differs, figures cited but missing from the text, or tags that differ from Jev's and why (one line each). Empty if nothing.
If the paper is out of scope, give empty lists for the fields and say why in scope_reason.""",
    "rejudge-scope judge:alpha-2026-tones": """You are deciding whether one scientific paper belongs in a research wiki, from its full text and the wiki's scope rules. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only. Write no files.

Paper: alpha-2026-tones.
Full text with every figure legend: /kb/ingest/b1/text/alpha-2026-tones.txt (read it in parts if a read stops early).
The scope rules are the "rules" string in /vault/config/scope.json. Read them first, word by word; they are the only standard.

1. Read the abstract, the Methods, and enough of the Results and legends to know what was recorded, manipulated and measured, in which species and areas, and under which behavioral or state conditions.
2. Decide. Judge what the study itself manipulates or measures, not what its topic is near to, and not what its Discussion or Introduction mentions. Ask which numbered part of the rules it falls under and whether each condition that part sets is met (for a non-auditory area: active or moving behavior, or arousal during behavior; for part 3: brainwide state or movement signals that bear on sensory cortex, or a measurement method central to this literature). Then ask whether any line of OUT OF SCOPE applies.
   A paper is in scope when a part of the rules covers what it measured, even if that is not the paper's main point. It is out of scope when no part does. When the rules leave it open, decide for the reading you find better supported and say "low" confidence.
3. Return: the citekey; in_scope; confidence (high: the rules settle it; medium: a reasonable reader could differ on one condition; low: the rules leave it open); "rule" (the part of the rules that decides it, in a few words); "reason" (at most 40 words: what the study measured and why that meets or fails the rule); "quote" (the full-text sentence that settles it, verbatim, at most 40 words).

Do not open the wiki's pages or any other file, and do not search the web.""",
    "rejudge-scope judge2:alpha-2026-tones": """You are deciding whether one scientific paper belongs in a research wiki, from its full text and the wiki's scope rules. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only. Write no files.

Paper: alpha-2026-tones.
Full text with every figure legend: /kb/ingest/b1/text/alpha-2026-tones.txt (read it in parts if a read stops early).
The scope rules are the "rules" string in /vault/config/scope.json. Read them first, word by word; they are the only standard.

1. Read the abstract, the Methods, and enough of the Results and legends to know what was recorded, manipulated and measured, in which species and areas, and under which behavioral or state conditions.
2. Decide. Judge what the study itself manipulates or measures, not what its topic is near to, and not what its Discussion or Introduction mentions. Ask which numbered part of the rules it falls under and whether each condition that part sets is met (for a non-auditory area: active or moving behavior, or arousal during behavior; for part 3: brainwide state or movement signals that bear on sensory cortex, or a measurement method central to this literature). Then ask whether any line of OUT OF SCOPE applies.
   A paper is in scope when a part of the rules covers what it measured, even if that is not the paper's main point. It is out of scope when no part does. When the rules leave it open, decide for the reading you find better supported and say "low" confidence.
3. Return: the citekey; in_scope; confidence (high: the rules settle it; medium: a reasonable reader could differ on one condition; low: the rules leave it open); "rule" (the part of the rules that decides it, in a few words); "reason" (at most 40 words: what the study measured and why that meets or fails the rule); "quote" (the full-text sentence that settles it, verbatim, at most 40 words).

Do not open the wiki's pages or any other file, and do not search the web.""",
    "link-findings link:alpha-2026-tones": """You are linking one paper's results to results of other papers, for a research wiki on how behavioural state, movement, task engagement and context shape sensory processing. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only.

The JSON file /kb/findings/input/alpha-2026-tones.json holds this paper's general findings (citekey alpha-2026-tones). Each has its scope (species, area, layer, cell type, state variable, direction), what the paper did about the other state variables ("other_states"), its main evidence (claims, each with the exact sentence it quotes), and candidate findings of other papers in the same form. There are 1 pairs.

For each general finding and each of its candidates, judge how the two results relate:
- "replicates": the same effect in the same direction, in comparable conditions (species, area, cell population, the state variable and how it was measured). Different labs and methods are fine.
- "extends": the same direction in a new condition (another area, layer, cell type, species, task or measure), or one result supplies a mechanism or cause for the other.
- "qualifies": one result limits the other: the effect holds only in some conditions, is smaller or absent in a related condition, or one paper separates a variable the other left confounded (for example pupil-linked arousal versus locomotion).
- "conflicts": opposite directions, or an effect against a clear null, in conditions comparable enough that both cannot hold as stated. When species, area, cell type, task or the measure of the state variable differ, prefer "qualifies", unless the papers themselves claim the generality that would make them clash.
- "unrelated": the results answer different questions.
Judge from the statements, scopes and quoted evidence. When they leave the relation unclear, read the passages they cite in the papers' text files under /kb/claims/input (<citekey>.txt; each passage starts with "=== <pid> |"). Nothing from outside the papers.

Write /kb/findings/out/alpha-2026-tones.links.jsonl: one JSON object per line, one per pair, exactly these keys:
{"gid": "G2", "other": "<the other paper's citekey>", "other_gid": "G4", "relation": "replicates" | "extends" | "qualifies" | "conflicts" | "unrelated", "confidence": 0.0, "note": "<at most 30 words: what differs between the two results, and why this relation>", "evidence": ["c012"], "other_evidence": ["c031"]}
"evidence" and "other_evidence": the ids of the evidence claims your judgment rests on, from the file.
Confidence: 0.9 or more only when the scopes clearly match (or clearly differ) and the quotes state both directions; 0.5 to 0.8 when one of them leaves room; below 0.5 when it is close to a guess.
Re-read the file you wrote and confirm it has one valid line per pair.

Return the citekey, the number of pairs judged, and the counts by relation.""",
    "integrate-topics rewrite:echoes": """You are integrating newly ingested papers into one topic page of a research wiki on how behavioural state, movement, task engagement and context shape sensory processing. This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.

The page: /vault/wiki/concepts/echoes.md (read it whole; do not edit it). Its input: /kb/topics/input/echoes.json, a JSON object with the page's current members (the verified general findings already assigned to it), the new candidates routed to it by their tags (1), and the links that involve a new candidate (replicates, extends, qualifies, conflicts, with a confidence and a note). Every finding gives its paper (citekey), its scope (species, area, layer, cell type, state variable, direction) and what the paper did about the other state variables. New candidates also give up to two evidence items: the exact sentence each quotes (span), with its passage id and figure. Current members give no quotes, because those were checked when they joined the page; if you need a member's exact wording, its paper's text is in /kb/claims/input/<citekey>.txt. The wiki's rules are in its CLAUDE.md (sections 2, 3 and 5): follow them.

1. Membership. For each candidate, decide whether it bears on this page's subject as the page defines it (its Summary, Definition / scope, and topic_tags). A finding that only shares a tag does not belong. Write /kb/topics/out/echoes.members.jsonl: one JSON object per line for every member, the current ones you keep and the new ones you add:
{"citekey": "...", "gid": "G3", "note": "<at most 20 words: which sub-claim of the page it bears on>"}
   Keep every current member unless it plainly does not bear on the page; never drop one silently: name it in your returned count of rejected.
2. Rewrite the page and write it to /kb/topics/out/echoes.md:
   - Frontmatter: the page's own, with "updated: 2026-02-01" and every cited paper's citekey in "sources". Keep "topic_tags" as they are.
   - Write the prose from the members: Summary; Definition / scope; Evidence, organised by sub-claim, each sub-claim stated with the papers that support, extend, qualify or contradict it, every empirical sentence citing its source pages as [[citekey|Author Year]] with the figure panel where the finding gives one, and the species, area, cell type and state-variable measure carried. A sentence or two per sub-claim: the evidence table, which "litwik topics compile" generates between the markers, carries the details.
   - Keep the existing text that is still right. Never silently drop or reverse an older claim: if a new finding contradicts it, keep it and add a "> [!warning] Contradiction" callout naming both papers and the condition that differs, under Contradictions and open questions. For a debate page, update the evidence-for and evidence-against tables and change the verdict only with a sentence saying why.
   - State-variable discipline: when a finding attributes an effect to one state variable, say which others were measured or controlled (its "other_states").
   - Your own synthesis is marked "*Wiki note:*". Nothing from outside the findings, their quotes and the page. A source page's "Flagged by the reviewer" section lists items that failed verification: never use them.
   - Keep the generated region exactly as it is (the lines from "<!-- litwik:generated start: findings -->" to "<!-- litwik:generated end -->"); if the page has none, add an "## Evidence table" heading with those two marker lines, empty between them, after the Evidence section.
3. If findings here need a topic page the wiki does not have, return it as a proposal (title, the tags it would cover, why). Do not create it.
Write only the two files named above.
Return the page name, the number of members, how many you added and rejected, how many Contradiction callouts you added, whether the page was written, and any proposals.""",
    "integrate-topics review:echoes": """You are checking a rewritten topic page of a research wiki, blind: you see what another agent wrote, not how. Be strict: a sentence that says more than its sources show is a problem. This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.

Read the page as it was (/vault/wiki/concepts/echoes.md), the rewritten page (/kb/topics/out/echoes.md), the findings it draws on (/kb/topics/input/echoes.json: members, candidates and the links that involve a candidate; every finding has its statement, scope and other_states, and the new candidates also have up to two quoted evidence sentences), and the membership file (/kb/topics/out/echoes.members.jsonl). A sentence that rests on a current member is checked against that member's statement and scope.
Check every sentence of the rewritten page that states an empirical result or cites a paper:
- the cited paper's findings (in the input) support it as written: direction, scope (species, area, layer, cell type), the state variable and how it was measured, and the figure panel if one is given;
- quantifiers and hedges are the papers' own; the sentence claims no more generality than the findings;
- a claim of the old page that the new page dropped or reversed without a Contradiction callout or a stated reason;
- statements not marked "*Wiki note:*" that no finding supports;
- the generated region between "<!-- litwik:generated start: findings -->" and "<!-- litwik:generated end -->" is not to be checked.
Write /kb/topics/out/echoes.review.json as one JSON object:
{"problems": [{"section": "", "quote": "<at most 20 words copied from the rewritten page>", "problem": "unsupported" | "overstated" | "wrong-citation" | "wrong-figure" | "missing-context" | "dropped-claim" | "unmarked-synthesis", "note": "<at most 25 words>"}]}
Do not edit the files you are checking.
Return the page name, the number of problems, and how many are dropped claims.""",
    "integrate-topics fix:echoes": """You are fixing a rewritten topic page after a blind review. This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.
Read the review (/kb/topics/out/echoes.review.json), the rewritten page (/kb/topics/out/echoes.md), the page as it was (/vault/wiki/concepts/echoes.md) and the findings (/kb/topics/input/echoes.json).
For each problem: correct the sentence so the cited findings support it exactly as written, restore a dropped claim (or add the Contradiction callout or the reason it is superseded), mark your own synthesis as "*Wiki note:*", or remove the sentence when nothing supports it. Change nothing else, and keep the generated region exactly as it is.
Rewrite /kb/topics/out/echoes.md. Do not edit other files.
Return the page name and how many problems you fixed and left unfixed.""",
}


if __name__ == "__main__":
    for test in (test_order_queue_new_backlog, test_new_wiki_backlog, test_general_priority, test_tags_other_wiki, test_args_topic, test_no_facet_file,
                 test_kind_missing, test_area_other_wiki, test_prompts_other_wiki, test_prompts_ac):
        print(f"\n== {test.__name__}")
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - a test that stops is a failed check, and the others still run
            check(False, f"{test.__name__} stopped: {type(exc).__name__}: {exc}")
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    shutil.rmtree(T, ignore_errors=True)
    sys.exit(1 if failed else 0)

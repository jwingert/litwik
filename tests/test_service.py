"""Tests for the local service (service.py): several wikis in one process, the JSON routes, MCP over HTTP.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_service.py

Two wikis are served. The AC wiki is read from its real knowledge base, which is only read. A second, small
wiki is built in a temp folder from two of the AC wiki's papers, text search only (no embeddings), to show that
each route answers from the wiki it names. Needs the GPU models (the reranker runs). Exit code 0 when every
check passes; the last lines report search timings, which are measurements and not checks.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
from litwik import config, service, servicetoken  # noqa: E402

T = Path(tempfile.mkdtemp(prefix="litwik_service_test_"))
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


# ---------------------------------------------------------------- a second, small wiki
AC = config.active()
MINI_KEYS = ["mcginley-2015-membrane-potential", "schneider-2014-corollary-discharge"]
mini = T / "mini"
for sub in ("raw/papers", "raw/assets", "wiki/sources", "kb"):
    (mini / sub).mkdir(parents=True)
for key in MINI_KEYS:
    shutil.copy(AC.root / "raw" / "papers" / f"{key}.xml", mini / "raw" / "papers")
    shutil.copy(AC.root / "wiki" / "sources" / f"{key}.md", mini / "wiki" / "sources")
# pages of the small wiki's own, for the wiki layer of the search (the two source pages copied above count too)
for sub in ("wiki/concepts", "wiki/hubs"):
    (mini / sub).mkdir(parents=True)
FENCE = "`" * 3
(mini / "wiki" / "concepts" / "pupil-linked-arousal.md").write_text("\n".join([
    "---", "type: concept", "title: Pupil-linked arousal and sound detection", "created: 2026-11-22", "updated: 2026-11-22",
    "tags: [state/arousal]", "sources: [mcginley-2015-membrane-potential]", "---", "",
    "# Pupil-linked arousal and sound detection", "",
    "**Summary:** Detection of a tone in noise is best at intermediate pupil size ([[mcginley-2015-membrane-potential|McGinley 2015]]).", "",
    "## Evidence", "", "### Inverted-U relation", "Performance peaks at intermediate arousal, where the membrane potential is quiet.", "",
    FENCE + "python", "# not a heading: a comment inside a code block", FENCE, "",
    "### Inverted-U relation", "A second section under the same heading, about zebrafinchwords.", "",
    "## Contradictions and open questions", "", "> [!question] Open question", "> Does the optimum shift with task difficulty?", "",
    "<!-- litwik:generated start: findings -->", "| Source | Finding |", "|---|---|", "| generatedtablemarker | must not be searchable |",
    "<!-- litwik:generated end -->", "", "## Long section", "",
    *[" ".join(f"quokkaword{i}" for i in range(n, n + 70)) for n in range(0, 700, 70)], ""]), encoding="utf-8")
(mini / "wiki" / "hubs" / "hub-arousal.md").write_text("\n".join([
    "---", "type: hub", "title: Arousal hub", "created: 2026-11-22", "updated: 2026-11-22", "tags: []", "sources: []", "---", "",
    "# Arousal hub", "", "## Scope", "Papers on pupil-linked arousal: the narwhalterm hub.", "",
    "## Papers", "<!-- litwik:generated start -->", "| Paper | Year |", "|---|---|", "| [[mcginley-2015-membrane-potential]] | 2015 |",
    "<!-- litwik:generated end -->", ""]), encoding="utf-8")
(mini / "wiki" / "overview.md").write_text("\n".join([
    "---", "type: overview", "title: Mini wiki overview", "created: 2026-11-22", "updated: 2026-11-22", "tags: []", "sources: []", "---", "",
    "# Mini wiki overview", "", "Motor signals reach auditory cortex before a movement begins, and arousal sets how well a faint sound is detected.", ""]),
    encoding="utf-8")
(mini / "wiki.toml").write_text(f'name = "mini"\ntitle = "Mini wiki"\n[kb]\ndir = "{(mini / "kb").as_posix()}"\n'
                                f'hf_home = "{AC.hf_home.as_posix()}"\n', encoding="utf-8")
print("== 1. Build the small wiki as its own command")
env = {k: v for k, v in os.environ.items() if not k.startswith("LITWIK_")} | {"PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
built = subprocess.run([sys.executable, "-m", "litwik", "--wiki", str(mini), "build", "--no-embed"],
                       capture_output=True, text=True, env=env, cwd=str(T))
MINI = config.load(config.find(str(mini)))
check(built.returncode == 0 and MINI.db_path.exists(), f"`litwik --wiki <folder> build --no-embed` builds {MINI.db_path.name}"
      + ("" if built.returncode == 0 else f": {built.stderr[-300:]}"))
import sqlite3  # noqa: E402

# three claims in the small wiki: one that passed both checks, one whose support check failed, one not checked yet
c = sqlite3.connect(MINI.db_path)
c.executemany("INSERT INTO claims (citekey, claim, verified_span, verified_support) VALUES (?, ?, ?, ?)",
              [(MINI_KEYS[0], "a claim that passed both checks", 1, 1), (MINI_KEYS[0], "a claim a second reader did not find supported", 1, 0),
               (MINI_KEYS[1], "a claim nobody has checked", None, None)])
c.commit()
c.close()
print("\n== 1b. The small wiki's own pages go into the search, by section")
from litwik import wikiindex  # noqa: E402  (plain functions: importing it binds to no wiki)


def index_wiki(*flags: str):
    return subprocess.run([sys.executable, "-m", "litwik.wikiindex", *flags], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(T),
                          env=env | {"LITWIK_WIKI": str(mini), "HF_HUB_OFFLINE": "1"})


def rows_of(sql: str, *args) -> list:
    c = sqlite3.connect(f"file:{MINI.db_path.as_posix()}?mode=ro", uri=True)
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


check(wikiindex.plain("Cooling **A1** lowers gain ([[wang-2022|Wang 2022]], Fig. 2H); see [[corticothalamic-feedback]] ![[fig1.jpg]]")
      == "Cooling A1 lowers gain (Wang 2022, Fig. 2H); see corticothalamic-feedback"
      and wikiindex.slug("Evidence for: *state* & task!") == "evidence-for-state-task" and len(wikiindex.windows(" ".join(["w"] * 320))) == 1
      and [len(w.split()) for w in wikiindex.windows("\n".join(" ".join(["w"] * 70) for _ in range(10)))] == [280, 280, 140],
      "a page's Markdown is read as words; a long section is cut between lines into pieces of a passage's size")
done = index_wiki("--no-embed")
pids = [r[0] for r in rows_of("SELECT pid FROM wiki_sections WHERE page = 'pupil-linked-arousal' ORDER BY ord")]
check(done.returncode == 0 and "5 of 5 pages indexed" in done.stdout and "full-text only" in done.stdout
      and pids == ["wiki:pupil-linked-arousal#top", "wiki:pupil-linked-arousal#inverted-u-relation", "wiki:pupil-linked-arousal#inverted-u-relation-2",
                   "wiki:pupil-linked-arousal#contradictions-and-open-questions", "wiki:pupil-linked-arousal#long-section",
                   "wiki:pupil-linked-arousal#long-section.2", "wiki:pupil-linked-arousal#long-section.3"],
      "each heading's own text is an entry with a stable ID; a repeated heading, a heading with no text of its own, a code block's "
      "comment and a long section are handled" + ("" if done.returncode == 0 else f": {done.stderr[-300:]}"))
meta = {r[0]: (r[1], r[2], r[3]) for r in rows_of("SELECT pid, type, title, section FROM wiki_sections")}
check(meta["wiki:pupil-linked-arousal#inverted-u-relation"] == ("concept", "Pupil-linked arousal and sound detection", "Evidence > Inverted-U relation")
      and meta["wiki:hub-arousal#scope"][0] == "hub" and {m[0] for m in meta.values()} == {"concept", "hub", "overview", "source"}
      and not rows_of("SELECT 1 FROM wiki_sections WHERE text LIKE '%generatedtablemarker%' OR plain LIKE '%generatedtablemarker%' OR text LIKE '%membrane-potential]] | 2015%'")
      and "wiki:hub-arousal#papers" not in meta and len(rows_of("SELECT 1 FROM wiki_pages")) == 5,
      "every entry carries its page's type and title and its heading path; what a tool generates between the markers, named or not, is left out")
named = wikiindex.entries("p", "# P" + chr(10) + "kept before" + chr(10) + "<!-- litwik:generated start: papers -->" + chr(10) + "| gone |" + chr(10)
                          + "<!-- litwik:generated end -->" + chr(10) + "kept after" + chr(10) + "<!--litwik:generated start-->x<!--litwik:generated end-->")[2]
check(len(named) == 1 and named[0]["plain"] == "kept before kept after", "a marker with a name, and one written without spaces, both end at the next end marker")
again = index_wiki("--no-embed")
check("0 of 5 pages indexed (5 unchanged, 0 removed)" in again.stdout, "a second run does nothing: no page has changed")
ac_db = AC.db_path.stat()

# ---------------------------------------------------------------- start the service
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
PORT = sock.getsockname()[1]
sock.close()
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app({"ac": AC, "mini": MINI})
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()


def call(path: str, body: dict | None = None, headers: dict | None = None, raw: bool = False):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()} | (headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            payload, status, got = r.read(), r.status, r.headers
    except urllib.error.HTTPError as exc:
        payload, status, got = exc.read(), exc.code, exc.headers
    return status, (payload if raw else json.loads(payload)), got


print("\n== 2. Start-up")
deadline = time.time() + 60
while time.time() < deadline:
    try:
        status, health, _ = call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)
check(status == 200 and health["status"] == "ok" and health["wikis"] == ["ac", "mini"], "the service answers and lists both wikis")
# the start downloads the models and loads none: both are "idle" until a search loads them (2026-12-04)
deadline = time.time() + 120
while time.time() < deadline and (len(health["models"]) < 2 or any(v.startswith("downloading") for v in health["models"].values())):
    time.sleep(0.5)
    status, health, _ = call("/api/health")
check(set(health["models"].values()) == {"idle"} and len(health["models"]) == 2, f"the start loads no model: {health['models']}")
# a search sent while the models are still loading must wait for them, not fail
status, early, _ = call("/api/wikis/ac/search?q=locomotion%20suppresses%20tone%20responses&k=3")
check(status == 200 and len(early["hits"]) == 3, "a search sent during model loading succeeds")
status, health, _ = call("/api/health")
check(set(health["models"].values()) == {"loaded"} and len(health["models"]) == 2, f"both models report loaded: {health['models']}")

print("\n== 3. Each route answers from the wiki it names")


def count(wiki, table, where: str = "1"):
    c = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True)
    try:
        return c.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]
    finally:
        c.close()


status, wikis, _ = call("/api/wikis")
by_name = {w["name"]: w for w in wikis}
check(by_name["ac"]["papers"] == count(AC, "papers") and by_name["mini"]["papers"] == 2,
      f"/api/wikis gives each wiki's own counts (ac {by_name['ac']['papers']} papers, mini {by_name['mini']['papers']})")
status, s_ac, _ = call("/api/wikis/ac/stats")
status, s_mini, _ = call("/api/wikis/mini/stats")
check(all(s["passages"] == count(w, "passages", w.searched()) and s["passages"] + s.get("passages_not_searched", 0) == count(w, "passages")
          for s, w in ((s_ac, AC), (s_mini, MINI))) and s_mini["embed_model"] == "none" and by_name["ac"]["passages"] == s_ac["passages"],
      "stats come from each wiki's own database: the passages a search can find, and apart from them those only read by their IDs "
      f"({s_ac['passages']} and {s_ac.get('passages_not_searched', 0)})")
check(s_mini["claims"] == 1 and s_mini["claims_flagged"] == 2,
      f"stats count only claims that passed both checks, and the rest as flagged ({s_mini['claims']} and {s_mini['claims_flagged']})")
PASSED = "verified_span = 1 AND verified_support = 1"
check(s_ac["claims"] == count(AC, "claims", PASSED) and s_ac["claims"] + s_ac["claims_flagged"] == count(AC, "claims"),
      f"the same on the AC knowledge base ({s_ac['claims']} verified, {s_ac['claims_flagged']} flagged)")
print("\n== 3a. Filters and boosts by the papers' tags")
status, choices, _ = call("/api/wikis/mini/search/filters")
check(status == 200 and choices["fields"]["species"] == {"mouse": 2} and choices["years"] == [2014, 2015], f"what a search of the small wiki can be limited to: {choices.get('years')}")
status, all_hits, _ = call("/api/wikis/mini/search?q=movement%20onset%20membrane%20potential&rerank=0&k=20")
status_f, kept, _ = call("/api/wikis/mini/search?q=movement%20onset%20membrane%20potential&rerank=0&k=20&tag=species/mouse&year_to=2014")
check(status_f == 200 and kept["hits"] and {h["pid"].split("#")[0] for h in kept["hits"]} == {"schneider-2014-corollary-discharge"}
      and len({h["pid"].split("#")[0] for h in all_hits["hits"]}) == 2, "a tag and a year leave the other paper out")
status_b, boosted, _ = call("/api/wikis/mini/search?q=movement%20onset%20membrane%20potential&rerank=0&k=20&prefer=area/m2")
check(status_b == 200 and any(h.get("boosted") for h in boosted["hits"]) and not any(h.get("boosted") for h in all_hits["hits"]), "a boost says which hits it put forward")
status_u, refused, _ = call("/api/wikis/mini/search?q=x&tag=species/unicorn")
check(status_u == 400 and "mouse" in refused["error"], "an unknown tag is refused, with the tags there are")
status_w, both_f, _ = call("/api/wikis/mini/search?q=pupil%20arousal&layer=both&rerank=0&tag=species/mouse")
check(status_w == 200 and {h["layer"] for h in both_f["hits"]} == {"paper"}, "a filtered search stays with the papers")

print("\n== 3b. Search over the papers and the wiki's own pages")
SEARCH = "/api/wikis/mini/search"
status, only_wiki, _ = call(f"{SEARCH}?q=zebrafinchwords&layer=wiki&rerank=0")
top = only_wiki["hits"][0] if only_wiki["hits"] else {}
check(status == 200 and top.get("pid") == "wiki:pupil-linked-arousal#inverted-u-relation-2" and top.get("layer") == "wiki" and top.get("type") == "concept"
      and top.get("page") == "pupil-linked-arousal" and top.get("title") == "Pupil-linked arousal and sound detection" and "cite" not in top,
      "a search of the wiki layer finds a page's section, with its ID, page, type and title")
status, both, _ = call(f"{SEARCH}?q=pupil%20arousal%20tone%20detection&layer=both&rerank=0&k=20")
status, plain_default, _ = call(f"{SEARCH}?q=pupil%20arousal%20tone%20detection&rerank=0&k=20")
both_papers = [h["pid"] for h in both["hits"] if h["layer"] == "paper"]
check({h["layer"] for h in both["hits"]} == {"paper", "wiki"} and {h["layer"] for h in plain_default["hits"]} == {"paper"}
      and both_papers == [h["pid"] for h in plain_default["hits"]][:len(both_papers)],
      "with layer=both the two layers come back together, each hit labelled; without it the search is of the papers, in the order it had before")
status, reranked, _ = call(f"{SEARCH}?q=pupil%20arousal%20tone%20detection&layer=both&k=20")
check(status == 200 and {h["layer"] for h in reranked["hits"]} == {"paper", "wiki"} and all("relevance" in h for h in reranked["hits"])
      and [h["score"] for h in reranked["hits"]] == sorted((h["score"] for h in reranked["hits"]), reverse=True),
      "reranked, the two layers are scored against the query together")
hub = call(f"{SEARCH}?q=narwhalterm%20arousal&layer=wiki&page_type=hub&rerank=0")[1]["hits"]
check(call(f"{SEARCH}?q=generatedtablemarker&layer=wiki&rerank=0")[1]["hits"] == [] and hub and {h["type"] for h in hub} == {"hub"}
      and call(f"{SEARCH}?q=arousal&layer=everything")[0] == 400
      and {h["layer"] for h in call(f"{SEARCH}?q=pupil%20arousal&layer=both&rerank=0&paper={MINI_KEYS[0]}")[1]["hits"]} == {"paper"},
      "generated text is not found; page types can be asked for; a search limited to a paper stays with the papers; an unknown layer is refused")
paged = call(f"{SEARCH}?q=pupil%20arousal%20tone%20detection&layer=both&rerank=0&k=20&in_wiki=1")[1]["hits"]
unpaged = call(f"{SEARCH}?q=pupil%20arousal%20tone%20detection&layer=both&rerank=0&k=20&in_wiki=0")
check({h["layer"] for h in paged} == {"paper", "wiki"} and all("in_wiki" not in h for h in paged) and unpaged[0] == 200 and unpaged[1]["hits"] == []
      and call(f"{SEARCH}?q=arousal&in_wiki=perhaps")[0] == 400,
      "in_wiki=1 keeps a search to the papers that have a source page and leaves the wiki's pages in; in_wiki=0 finds the papers indexed "
      "ahead of the wiki, none here; another value is refused")
status, ac_both, _ = call("/api/wikis/ac/search?q=locomotion%20suppresses%20tone%20responses&layer=both&rerank=0&k=5")
check(status == 200 and len(ac_both["hits"]) == 5 and all(h["layer"] in ("paper", "wiki") for h in ac_both["hits"]),
      "a knowledge base with or without wiki pages indexed answers a search of both layers")
status, s_mini2, _ = call("/api/wikis/mini/stats")
status, mini_papers, _ = call("/api/wikis/mini/papers")
check(s_mini2["wiki_pages"] == 5 and s_mini2["wiki_sections"] == count(MINI, "wiki_sections") > 8 and s_mini2["passages"] == count(MINI, "passages", MINI.searched())
      and s_mini2["papers"] == 2 and len(mini_papers) == 2 and "wiki_pages" in s_ac,
      "stats count the wiki's pages and sections apart; the papers' counts and the list of papers do not include them")

Q = "pupil-linked%20arousal%20and%20tone%20detection"
status, r_ac, _ = call(f"/api/wikis/ac/search?q={Q}&k=8")
status, r_mini, _ = call(f"/api/wikis/mini/search?q={Q}&k=8")
check(len(r_ac["hits"]) == 8 and r_ac["reranked"], "search on ac returns 8 reranked hits")
check(r_mini["hits"] and {h["pid"].split("#")[0] for h in r_mini["hits"]} <= set(MINI_KEYS),
      "search on mini returns only mini's two papers (text search, no embeddings)")
from litwik.kb import Kb  # noqa: E402

# the route searches the papers unless asked otherwise; the tool's own default is both layers, and the AC wiki's pages are indexed
direct = [h["pid"] for h in Kb(AC).search_literature("pupil-linked arousal and tone detection", k=8, layer="paper")]
check([h["pid"] for h in r_ac["hits"]] == direct, "the service's hits and order equal a direct search of the papers")
status, fast, _ = call(f"/api/wikis/ac/search?q={Q}&k=8&rerank=0")
check(status == 200 and not fast["reranked"] and len(fast["hits"]) == 8 and "relevance" not in fast["hits"][0],
      "rerank=0 returns first-stage hits")
status, only, _ = call(f"/api/wikis/ac/search?q={Q}&k=5&paper={MINI_KEYS[0]}&kind=figure")
check(status == 200 and only["hits"] and all(h["pid"].startswith(MINI_KEYS[0]) and h["kind"] == "figure" for h in only["hits"]),
      "paper and kind filters apply")
check(call("/api/wikis/ac/search")[0] == 400, "a search without q is refused (400)")
check(call("/api/wikis/nope/stats")[0] == 404, "an unknown wiki is 404")

IN_WIKI = "coalesce(source_page, '') != ''"  # the papers of the wiki; the table also holds those indexed ahead of it
print("\n== 4. Papers, passages, figures, pages")
status, papers, _ = call("/api/wikis/ac/papers")
check(len(papers) == count(AC, "papers", IN_WIKI), "papers lists the wiki's papers (those indexed ahead of it are listed only when asked for)")
status, ferret, _ = call("/api/wikis/ac/papers?species=ferret")
check(0 < len(ferret) < len(papers) and all("ferret" in p["species"] for p in ferret), "papers filters by species")
key = MINI_KEYS[0]
status, paper, _ = call(f"/api/wikis/ac/papers/{key}")
check(status == 200 and paper["citekey"] == key and paper["figures"] and paper["abstract"], "one paper with abstract and figures")
check(call("/api/wikis/ac/papers/no-such-paper")[0] == 404, "an unknown paper is 404")
status, related, _ = call(f"/api/wikis/ac/papers/{key}/related")
check(status == 200 and {"cites", "cited_by", "shared_references"} <= set(related), "related papers")
status, passages, _ = call(f"/api/wikis/ac/papers/{key}/passages")
check(status == 200 and [p["ord"] for p in passages] == sorted(p["ord"] for p in passages) and passages[0]["kind"] == "abstract",
      f"a paper's passages in document order ({len(passages)})")
status, ctx, _ = call(f"/api/wikis/ac/passage?pid={key}%23p3&context=1")
check(status == 200 and len(ctx) == 3 and [c["target"] for c in ctx] == [False, True, False], "a passage with its neighbours")
c = sqlite3.connect(f"file:{AC.db_path.as_posix()}?mode=ro", uri=True)
fig_id, fig_path = c.execute("SELECT pid, image FROM passages WHERE kind = 'figure' AND image != '' LIMIT 1").fetchone()
c.close()
from litwik.common import figure_path  # noqa: E402
fig_path = figure_path(fig_path, AC.root / "raw" / "assets")  # stored relative to raw/assets, or an older absolute path
fid = fig_id.replace("#", "%23")
status, fig, _ = call(f"/api/wikis/ac/figure?id={fid}")
check(status == 200 and fig["pid"] == fig_id and fig["has_image"] and fig["text"], "a figure's legend")
status, img, got = call(f"/api/wikis/ac/figure/image?id={fid}", raw=True)
check(status == 200 and got["content-type"].startswith("image/") and img == Path(fig_path).read_bytes(), "a figure's image file, unchanged")
status, small, got = call(f"/api/wikis/ac/figure/image?id={fid}&max=300", raw=True)
check(status == 200 and got["content-type"] == "image/jpeg" and 0 < len(small) < len(img), "the image downscaled on request")
mini_fig = f"{key}%23fig1"
status, mfig, _ = call(f"/api/wikis/mini/figure?id={mini_fig}")
check(status == 200 and not mfig["has_image"] and call(f"/api/wikis/mini/figure/image?id={mini_fig}")[0] == 404,
      "mini has the legend but no image, and serves none")
status, pages, _ = call("/api/wikis/ac/pages")
check(any(p["slug"] == "overview" for p in pages) and any(p["type"] == "source" for p in pages), f"wiki pages are listed ({len(pages)})")
status, page, _ = call("/api/wikis/ac/pages/overview")
check(status == 200 and page["markdown"].startswith("---") and page["frontmatter"].get("type") == "overview", "one wiki page with its text")
check(call("/api/wikis/ac/pages/no-such-page")[0] == 404, "an unknown page is 404")

print("\n== 5. Citation help")
status, cites, _ = call("/api/wikis/ac/citations", {"statement": "Locomotion reduces sound-evoked responses in auditory cortex", "k": 4})
check(status == 200 and len(cites) == 4 and len({c["pid"].split("#")[0] for c in cites}) == 4, "citations: one passage per paper")
draft = ("Locomotion suppresses tone-evoked responses in mouse auditory cortex (Schneider et al. 2014). "
         "Adult neurogenesis in the dentate gyrus declines with chronic stress.")
status, checked, _ = call("/api/wikis/ac/check-draft", {"text": draft, "k": 2})
check(status == 200 and len(checked) == 2 and not checked[0]["flags"] and checked[1]["flags"],
      "check-draft: the supported sentence passes, the off-topic one is flagged")
check(checked == json.loads(json.dumps(Kb(AC).check_draft(draft, 2))), "check-draft equals the direct call")
check(call("/api/wikis/ac/citations", {"k": 3})[0] == 400, "a citation request without a statement is refused (400)")

print("\n== 5b. Works in scope beyond the corpus, and related works")
c = sqlite3.connect(f"file:{AC.db_path.as_posix()}?mode=ro", uri=True)
kept = c.execute("SELECT count(*) FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL").fetchone()[0]
# Which works are read in full text is asked of the wiki's source pages (a page names its work by its OpenAlex id or
# its DOI), and of the candidates table, which records a citekey only once `discover seed` has run.
from litwik import pdfs as pdfs_mod  # noqa: E402

kept_doi = {(r[1] or "").lower(): r[0] for r in c.execute("SELECT openalex, doi FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL")}
kept_ids = set(kept_doi.values())
on_pages = {p["openalex"] if p["openalex"] in kept_ids else kept_doi.get(p["doi"].lower(), "") for p in pdfs_mod.papers(AC) if p["openalex"] or p["doi"]} - {""}
ingested = len(on_pages | {r[0] for r in c.execute("SELECT openalex FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL AND citekey IS NOT NULL")})
c.close()
status, wl, _ = call("/api/wikis/ac/works?limit=5")
cited = [w["cited_by"] or 0 for w in wl["items"]]
check(status == 200 and wl["total"] == kept and len(wl["items"]) == 5 and cited == sorted(cited, reverse=True),
      f"works lists every included work ({kept}), most cited first")
status, sem, _ = call("/api/wikis/ac/works?q=noradrenaline%20and%20cortical%20state&limit=5&tag=species/mouse")
scores = [w["score"] for w in sem["items"]]
check(status == 200 and sem["ranked_by"] == "similarity" and scores == sorted(scores, reverse=True) and 0 < sem["total"] < kept
      and all("species/mouse" in w["tags"] for w in sem["items"]), "a described query ranks works by closeness, within the tag filter")
status, ing, _ = call("/api/wikis/ac/works?ingested=1&limit=200")
check(ing["total"] == ingested and all(w["citekey"] for w in ing["items"]), f"the full-text filter gives the {ingested} works that have a source page")
status, need, _ = call("/api/wikis/ac/works?pdf=missing&limit=5")
want = sum(p["status"] == "missing" for p in pdfs_mod.needs(AC)["items"])
check(status == 200 and need["total"] == want and need["ranked_by"] == "use" and all(w["citekey"] and "links" in w["pdf"] for w in need["items"])
      and [w["pdf"]["rank"] for w in need["items"]] == sorted(w["pdf"]["rank"] for w in need["items"]),
      f"the Missing PDFs filter gives the {want} papers read in full text without their PDF, the most used by the wiki first")
status, tg, _ = call("/api/wikis/ac/works/tags")
check(tg["counts"]["included"] == kept and any(x["tag"] == "state/arousal" and x["count"] > 0 for x in tg["tags"]), "tag counts for the filters")
status, paper, _ = call(f"/api/wikis/ac/papers/{key}")
check(status == 200 and paper["work"] and "pdf" in paper, "a paper names its record among the works")
status, sim, _ = call(f"/api/wikis/ac/papers/{key}/similar?k=7")
scores = [w["score"] for w in sim]
check(status == 200 and len(sim) == 7 and paper["work"] not in [w["id"] for w in sim] and scores == sorted(scores, reverse=True)
      and all(w["status"] == "included" for w in sim), "similar works: seven included works, closest first, without the paper itself")
status, wk, _ = call(f"/api/wikis/ac/works/{urllib.request.quote(paper['work'])}")
check(status == 200 and wk["citekey"] == key and "doi" in wk["links"] and wk["links"].get("pmc", "/PMC").split("/")[-2].startswith("PMC")
      and wk["screening"]["decision"] == "include", "an ingested work in full: its citekey, links and how it was screened")
status, other, _ = call(f"/api/wikis/ac/works/{urllib.request.quote(sem['items'][0]['id'])}")
check(status == 200 and other["abstract"] and other["tags"] and other["has_embedding"], "a work known by its abstract: abstract and tags")
status, cit, _ = call(f"/api/wikis/ac/works/{urllib.request.quote(paper['work'])}/citations")
check(status == 200 and cit["cited_by"] and {"cites", "cited_by", "unresolved"} <= set(cit), "citation links between works")
status, refs, _ = call(f"/api/wikis/ac/papers/{key}/references")
check(status == 200 and len(refs) == paper["n_references"] and any(r["target"] or r["work"] for r in refs),
      f"the reference list ({len(refs)}), with entries matched to the corpus or the screened works")
check(call("/api/wikis/ac/works/W0000000000")[0] == 404, "an unknown work is 404")
with_pdf = next((p["citekey"] for p in papers if (AC.root / "raw" / "papers" / f"{p['citekey']}.pdf").is_file()), None)
without_pdf = next((p["citekey"] for p in papers if not (AC.root / "raw" / "papers" / f"{p['citekey']}.pdf").is_file()
                    and not (AC.root / "raw" / "papers" / f"{p['citekey']}-preprint.pdf").is_file()), None)
if with_pdf:
    status, pdf, got = call(f"/api/wikis/ac/papers/{with_pdf}/pdf", raw=True)
    check(status == 200 and pdf[:5] == b"%PDF-" and got["content-type"] == "application/pdf", "a paper's PDF is served from raw/papers")
if without_pdf:
    check(call(f"/api/wikis/ac/papers/{without_pdf}/pdf")[0] == 404, "a paper without a PDF on disk is 404")
check(call("/api/wikis/ac/papers/..%2F..%2Fwiki.toml/pdf")[0] == 404, "the PDF route takes citekeys only")
name = Path(fig_path).name
status, by_name, _ = call(f"/api/wikis/ac/asset?name={name}", raw=True)
check(status == 200 and by_name == Path(fig_path).read_bytes(), "a figure image by file name, as wiki pages embed it")
check(call("/api/wikis/ac/asset?name=..%5Cwiki.toml")[0] == 404 and call("/api/wikis/ac/asset?name=nope.jpg")[0] == 404,
      "the asset route serves figure images only")
status, mw, _ = call("/api/wikis/mini/works")
check(status == 200 and mw["total"] == 0 and call(f"/api/wikis/mini/papers/{key}/similar")[1] == [],
      "a wiki with no screened works answers with empty lists")
status, front, got = call("/", raw=True)
check(status == 200 and got["content-type"].startswith("text/"), "the root address answers with the app, or a note that it is not built")
check(call("/api/no-such-route")[0] == 404, "an unknown API route is 404, not the app")

print("\n== 6. Local requests only")
check(call("/api/health", headers={"Host": "evil.example"})[0] == 403, "a request addressed to another host name is refused")
check(call("/api/wikis", headers={"Origin": "https://evil.example"})[0] == 403, "a browser request from another site is refused")
status, _, got = call("/api/wikis", headers={"Origin": "http://localhost:5173"})
check(status == 200 and got.get("access-control-allow-origin") is None, "a local origin is served, with no cross-origin permission sent")
# litwik's browser extension (a repository of its own): its exact origin may use the two routes that hand a PDF to a wiki, and nothing else
from litwik import pdfs  # noqa: E402

EXT, OTHER = {"Origin": pdfs.EXTENSION_ORIGIN}, {"Origin": "chrome-extension://" + "a" * 32}
NOT_PDF = b"<html><body>a sign-in page</body></html>"  # the inbox refuses it as not a PDF (400), so nothing is ever saved


def post_bytes(path: str, data: bytes, headers: dict) -> int:
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/pdf", "X-Litwik": "1", **servicetoken.header()} | headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code


status, matched, _ = call("/api/pdfs/match?doi=10.1016/j.neuron.2015.05.038", headers=EXT)
check(status == 200 and matched["service"] == "litwik" and post_bytes("/api/pdfs/inbox?wiki=mini", NOT_PDF, EXT) == 400,
      "the pinned extension origin reaches its two routes: the DOI lookup, and the inbox (which refuses a web page itself)")
check(all(call(p, headers=EXT)[0] == 403 for p in ("/api/health", "/api/wikis", "/api/wikis/ac/pdfs", "/api/wikis/ac/papers", "/api/pdfs/match/"))
      and post_bytes("/api/wikis/ac/documents", b"{}", EXT) == 403, "the extension's origin is refused on every other route")
check(call("/api/pdfs/match?doi=10.1016/j.neuron.2015.05.038", headers=OTHER)[0] == 403 and post_bytes("/api/pdfs/inbox?wiki=mini", NOT_PDF, OTHER) == 403
      and call("/api/pdfs/match", headers={"Origin": pdfs.EXTENSION_ORIGIN + "x"})[0] == 403 and call("/api/wikis", headers=OTHER)[0] == 403,
      "another extension's origin is refused everywhere, the two routes included")

print("\n== 6c. Idle models are let go, and the next search loads them again")
from litwik import search as search_mod  # noqa: E402

call(f"{SEARCH}?q=pupil%20arousal&k=1")  # (in use: had this run sat idle past the wait, they would be loaded again now)
status, before_health, _ = call("/api/health")
let_go = search_mod.release()
status, idle_health, _ = call("/api/health")
status, after, _ = call(f"{SEARCH}?q=pupil%20arousal%20tone%20detection&k=3")
status2, back, _ = call("/api/health")
check(let_go and set(before_health["models"].values()) == {"loaded"} and set(idle_health["models"].values()) == {"idle"}
      and before_health["idle_minutes"] == 3 and status == 200 and after["hits"] and "relevance" in after["hits"][0]
      and "loaded" in back["models"].values() and set(back["models"].values()) <= {"loaded", "idle"},
      "the service says its models are idle once they were let go; a search then loads what it needs again and answers as before "
      f"({let_go}, {sorted(set(before_health['models'].values()))} -> {sorted(set(idle_health['models'].values()))} -> "
      f"{sorted(set(back['models'].values()))}, {len(after.get('hits', []))} hits)")

print("\n== 7. MCP over HTTP, one server per wiki")
from mcp import ClientSession  # noqa: E402
from litwik.works import LibraryTools  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402
from mcp.shared._httpx_utils import create_mcp_http_client  # noqa: E402  (with the service's token: servicetoken.py)


async def mcp_probe(name: str) -> dict:
    async with create_mcp_http_client(headers=servicetoken.header()) as client, streamable_http_client(f"{BASE}/mcp/{name}/", http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            init = await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            stats = json.loads((await session.call_tool("corpus_stats", {})).content[0].text)
            hits = await session.call_tool("search_literature", {"query": "tone-evoked responses during locomotion", "k": 3, "layer": "paper"})
            library = json.loads((await session.call_tool("library_overview", {})).content[0].text)
            return {"server": init.server_info.name, "tools": tools, "papers": stats["papers"], "library": library,
                    "hit_papers": {json.loads(c.text)["pid"].split("#")[0] for c in hits.content}}

for name, wiki in (("ac", AC), ("mini", MINI)):
    try:
        got = asyncio.run(mcp_probe(name))
        check(got["server"] == f"{name}-kb" and got["tools"] == [*Kb.TOOLS, *LibraryTools.TOOLS] and got["papers"] == count(wiki, "papers", IN_WIKI),
              f"/mcp/{name}/ is {name}-kb with the knowledge base's nine tools, the Library's five, and {got['papers']} papers")
        check(got["library"]["works_in_scope"] == sum(got["library"]["by_stage"].values()),
              f"its Library tools answer from that wiki ({got['library']['works_in_scope']} works in scope)")
        if name == "mini":
            check(got["hit_papers"] <= set(MINI_KEYS), "its search answers from mini only")
    except Exception as exc:  # noqa: BLE001
        check(False, f"/mcp/{name}/ failed: {type(exc).__name__}: {exc}")

print("\n== 7b. Wiki pages through MCP, and indexing again after pages change")


async def mcp_wiki() -> dict:
    async with create_mcp_http_client(headers=servicetoken.header()) as client, streamable_http_client(f"{BASE}/mcp/mini/", http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            passage = [json.loads(c.text) for c in (await session.call_tool("get_passage", {"pid": "wiki:pupil-linked-arousal#inverted-u-relation-2"})).content]
            missing = [json.loads(c.text) for c in (await session.call_tool("get_passage", {"pid": "wiki:pupil-linked-arousal#nothing"})).content]
            wiki_only = [json.loads(c.text) for c in (await session.call_tool("search_literature", {"query": "zebrafinchwords", "layer": "wiki", "k": 3})).content]
            cites = [json.loads(c.text) for c in (await session.call_tool("find_citations", {"statement": "pupil arousal and tone detection zebrafinchwords", "k": 5})).content]
            schema = getattr(tools["search_literature"], "input_schema", None) or getattr(tools["search_literature"], "inputSchema", {})
            return {"layer_arg": "layer" in schema.get("properties", {}), "passage": passage, "missing": missing,
                    "wiki_only": wiki_only, "cites": cites}

try:
    got = asyncio.run(mcp_wiki())
    target = next((p for p in got["passage"] if p.get("target")), {})
    check(got["layer_arg"] and target.get("pid") == "wiki:pupil-linked-arousal#inverted-u-relation-2" and target.get("layer") == "wiki" and len(got["passage"]) == 3
          and {p["pid"].split("#")[0] for p in got["passage"]} == {"wiki:pupil-linked-arousal"} and "error" in got["missing"][0]
          and got["wiki_only"] and all(h["layer"] == "wiki" for h in got["wiki_only"]),
          "agents can ask for a layer, and get a wiki section by its ID with its neighbours on the page")
    check(got["cites"] and all(h["layer"] == "paper" and h["pid"].split("#")[0] in MINI_KEYS for h in got["cites"]),
          "find_citations offers passages of papers only, never a wiki page")
except Exception as exc:  # noqa: BLE001
    def leaves(e):
        return [x for sub in getattr(e, "exceptions", []) for x in leaves(sub)] or [e]

    check(False, "wiki pages through MCP failed: " + "; ".join(f"{type(e).__name__}: {e}" for e in leaves(exc))[:600])

concept = mini / "wiki" / "concepts" / "pupil-linked-arousal.md"
concept.write_text(concept.read_text(encoding="utf-8") + "\n## Added later\nA new section about xylophonemarker.\n", encoding="utf-8")
(mini / "wiki" / "hubs" / "hub-arousal.md").unlink()
before_passages = count(MINI, "passages")
changed = index_wiki("--no-embed")
check("1 of 4 pages indexed (3 unchanged, 1 removed)" in changed.stdout
      and call("/api/wikis/mini/search?q=xylophonemarker&layer=wiki&rerank=0")[1]["hits"][0]["pid"] == "wiki:pupil-linked-arousal#added-later"
      and call("/api/wikis/mini/search?q=narwhalterm&layer=wiki&rerank=0")[1]["hits"] == [] and count(MINI, "wiki_pages") == 4,
      "after an edit and a deletion, only the changed page is indexed again and the deleted page leaves the search")
rebuilt = subprocess.run([sys.executable, "-m", "litwik", "--wiki", str(mini), "build", "--no-embed", MINI_KEYS[0]], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=str(T))
check(rebuilt.returncode == 0 and count(MINI, "passages") == before_passages and count(MINI, "wiki_pages") == 4
      and call("/api/wikis/mini/search?q=xylophonemarker&layer=wiki&rerank=0")[1]["hits"], "rebuilding a paper leaves the wiki layer as it was")
embedded = index_wiki()
status, meaning, _ = call("/api/wikis/mini/search?q=how%20alert%20the%20animal%20is%20and%20hearing%20a%20quiet%20sound&layer=wiki&k=5")
model_row = rows_of("SELECT value FROM meta WHERE key = 'wiki_embed_model'")
check(embedded.returncode == 0 and "4 of 4 pages indexed" in embedded.stdout and "full-text only" not in embedded.stdout and model_row[0][0] == MINI.embed_model
      and count(MINI, "wiki_vec_rowids") == count(MINI, "wiki_sections") and meaning["hits"] and all(h["layer"] == "wiki" for h in meaning["hits"])
      and any(h["page"] in ("pupil-linked-arousal", "overview") for h in meaning["hits"][:3]),
      "with embeddings every entry is indexed again and a search by meaning finds the page" + ("" if embedded.returncode == 0 else f": {embedded.stderr[-300:]}"))

print("\n== 7c. A session's own server passes its searches to the service")
import dataclasses  # noqa: E402

from litwik import server as server_mod  # noqa: E402
from mcp import StdioServerParameters, stdio_client  # noqa: E402

QUESTION = {"query": "pupil arousal tone detection", "k": 3, "layer": "paper"}
status, direct, _ = call("/api/wikis/mini/tools/search_literature", QUESTION)
here = Kb(MINI).search_literature(**QUESTION)
check(status == 200 and [h["pid"] for h in direct["result"]] == [h["pid"] for h in here] and direct["result"] == json.loads(json.dumps(here))
      and call("/api/health")[1]["tools"] is True,
      "the service runs a tool for another server and gives back what the method itself returns")
check(call("/api/wikis/mini/tools/get_paper", {"citekey": MINI_KEYS[0]})[0] == 404 and call("/api/wikis/mini/tools/no_such_tool", {})[0] == 404
      and call("/api/wikis/mini/tools/search_literature", {"nonsense": 1})[0] == 400 and call("/api/wikis/nowiki/tools/search_literature", QUESTION)[0] == 404
      and call("/api/wikis/mini/tools/search_literature", headers=OTHER)[0] == 403,  # (asked without a body: a refusal can cut a body short)
      "only the tools that need the models are run this way; a bad call, an unknown wiki and another site's page are refused")
link = server_mod.Service(MINI, BASE)
elsewhere = server_mod.Service(dataclasses.replace(MINI, root=T / "another-folder"), BASE)
check(link.serves() and not elsewhere.serves() and not server_mod.Service(MINI, "off").serves()
      and not server_mod.Service(MINI, "http://127.0.0.1:9").serves() and server_mod.Service(MINI, "off").call("search_literature", QUESTION) == (False, None),
      "a server finds the service when it serves this very wiki: not one of the same name in another folder, not when told off, not a dead address")
done, through = link.call("search_literature", QUESTION)
gone = server_mod.Service(MINI, BASE)
gone.found, gone.looked, gone.address = True, time.monotonic(), "http://127.0.0.1:9"  # (the service has stopped since the last look)
check(done and through == direct["result"] and link.passed == 1 and gone.call("search_literature", QUESTION) == (False, None) and gone.found is False,
      "a call it passes comes back as the service gave it; when the service has gone, the call is not passed and the server does it itself")
bridged = StdioServerParameters(command=sys.executable, args=["-m", "litwik", "--wiki", str(MINI.config_path), "server"],
                                env=env | {"HF_HUB_OFFLINE": "1", "LITWIK_SERVICE": BASE}, cwd=str(T))


async def through_the_service() -> dict:
    before = call("/api/health")[1]["tool_calls"]
    async with stdio_client(bridged) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            names = [t.name for t in (await session.list_tools()).tools]
            await session.call_tool("corpus_stats", {})
            await session.call_tool("get_paper", {"citekey": MINI_KEYS[0]})
            mid = call("/api/health")[1]["tool_calls"]
            hits = await session.call_tool("search_literature", QUESTION)
            cites = await session.call_tool("find_citations", {"statement": "pupil arousal and tone detection", "k": 2})
            return {"names": names, "read_here": mid - before, "passed": call("/api/health")[1]["tool_calls"] - mid,
                    "pids": [json.loads(c.text)["pid"] for c in hits.content], "cites": len(cites.content)}


try:
    got = asyncio.run(through_the_service())
    check(got["names"] == [*Kb.TOOLS, *LibraryTools.TOOLS] and got["read_here"] == 0 and got["passed"] == 2
          and got["pids"] == [h["pid"] for h in direct["result"]] and got["cites"] >= 1,
          f"a session's server started beside the service lists the same tools, reads the database itself and passes its searches on ({got['passed']} passed), "
          "with the answer the service gives")
except Exception as exc:  # noqa: BLE001
    check(False, f"a session's server beside the service failed: {type(exc).__name__}: {exc}")

print("\n== 8. The AC knowledge base was only read")
after = AC.db_path.stat()
check((after.st_size, after.st_mtime_ns) == (ac_db.st_size, ac_db.st_mtime_ns), "the AC database file is unchanged")

print("\n== 9. The stdio server answers a search sent right after it starts")
from mcp import StdioServerParameters, stdio_client  # noqa: E402

# (told that there is no service: this is the server doing its own searching, with models of its own)
stdio = StdioServerParameters(command=sys.executable, args=["-m", "litwik", "--wiki", str(AC.config_path), "server"],
                              env=env | {"HF_HUB_OFFLINE": "1", "LITWIK_SERVICE": "off"}, cwd=str(T))


async def fresh_start() -> bool:
    async with stdio_client(stdio) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            await session.call_tool("corpus_stats", {})  # opens the database while the models are still loading
            hits = await session.call_tool("search_literature", {"query": "locomotion suppresses tone responses", "k": 3})
            return len(hits.content) == 3 and hits.content[0].text.lstrip().startswith("{")

# Before 2026-11-21 this failed in most starts: the database import and the model import both pulled in numpy from
# two threads at once (see the note on the imports in search.py).
starts = [asyncio.run(fresh_start()) for _ in range(3)]
check(all(starts), f"3 fresh starts, each searched at once: {sum(starts)} of 3 succeeded")

QUERIES = ["locomotion suppresses tone responses in layer 2/3", "pupil diameter and membrane potential", "motor cortex input to auditory cortex",
           "task engagement changes tuning", "self-generated sounds are suppressed", "noradrenergic modulation of cortical state",
           "whisking and barrel cortex activity", "facial movements explain neural variance", "inverted-U arousal and performance",
           "thalamic responses during movement"]


def timed(extra: str) -> tuple[float, float]:
    wall, inner = [], []
    for q in QUERIES:
        t0 = time.perf_counter()
        _, r, _ = call(f"/api/wikis/ac/search?q={urllib.request.quote(q)}&k=8{extra}")
        wall.append((time.perf_counter() - t0) * 1000)
        inner.append(r["ms"])
    return statistics.median(wall), statistics.median(inner)


first, first_inner = timed("&rerank=0")
full, full_inner = timed("")
passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
print(f"timing over {len(QUERIES)} warm queries on ac, median: first-stage {first:.0f} ms ({first_inner:.0f} ms in search), "
      f"reranked {full:.0f} ms ({full_inner:.0f} ms in search)")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

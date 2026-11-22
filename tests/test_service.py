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
from litwik import config, service  # noqa: E402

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
(mini / "wiki.toml").write_text(f'name = "mini"\ntitle = "Mini wiki"\n[kb]\ndir = "{(mini / "kb").as_posix()}"\n',
                                encoding="utf-8")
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
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"} | (headers or {}))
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
check(s_ac["passages"] == count(AC, "passages") and s_mini["passages"] == count(MINI, "passages") and s_mini["embed_model"] == "none",
      "stats come from each wiki's own database")
check(s_mini["claims"] == 1 and s_mini["claims_flagged"] == 2,
      f"stats count only claims that passed both checks, and the rest as flagged ({s_mini['claims']} and {s_mini['claims_flagged']})")
PASSED = "verified_span = 1 AND verified_support = 1"
check(s_ac["claims"] == count(AC, "claims", PASSED) and s_ac["claims"] + s_ac["claims_flagged"] == count(AC, "claims"),
      f"the same on the AC knowledge base ({s_ac['claims']} verified, {s_ac['claims_flagged']} flagged)")
Q = "pupil-linked%20arousal%20and%20tone%20detection"
status, r_ac, _ = call(f"/api/wikis/ac/search?q={Q}&k=8")
status, r_mini, _ = call(f"/api/wikis/mini/search?q={Q}&k=8")
check(len(r_ac["hits"]) == 8 and r_ac["reranked"], "search on ac returns 8 reranked hits")
check(r_mini["hits"] and {h["pid"].split("#")[0] for h in r_mini["hits"]} <= set(MINI_KEYS),
      "search on mini returns only mini's two papers (text search, no embeddings)")
from litwik.kb import Kb  # noqa: E402

direct = [h["pid"] for h in Kb(AC).search_literature("pupil-linked arousal and tone detection", k=8)]
check([h["pid"] for h in r_ac["hits"]] == direct, "the service's hits and order equal a direct search")
status, fast, _ = call(f"/api/wikis/ac/search?q={Q}&k=8&rerank=0")
check(status == 200 and not fast["reranked"] and len(fast["hits"]) == 8 and "relevance" not in fast["hits"][0],
      "rerank=0 returns first-stage hits")
status, only, _ = call(f"/api/wikis/ac/search?q={Q}&k=5&paper={MINI_KEYS[0]}&kind=figure")
check(status == 200 and only["hits"] and all(h["pid"].startswith(MINI_KEYS[0]) and h["kind"] == "figure" for h in only["hits"]),
      "paper and kind filters apply")
check(call("/api/wikis/ac/search")[0] == 400, "a search without q is refused (400)")
check(call("/api/wikis/nope/stats")[0] == 404, "an unknown wiki is 404")

print("\n== 4. Papers, passages, figures, pages")
status, papers, _ = call("/api/wikis/ac/papers")
check(len(papers) == count(AC, "papers"), "papers lists the corpus")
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
ingested = c.execute("SELECT count(*) FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL AND citekey IS NOT NULL").fetchone()[0]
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
check(ing["total"] == ingested and all(w["citekey"] for w in ing["items"]), f"the full-text filter gives the {ingested} ingested works")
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

print("\n== 7. MCP over HTTP, one server per wiki")
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402


async def mcp_probe(name: str) -> dict:
    async with streamable_http_client(f"{BASE}/mcp/{name}/") as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            init = await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            stats = json.loads((await session.call_tool("corpus_stats", {})).content[0].text)
            hits = await session.call_tool("search_literature", {"query": "tone-evoked responses during locomotion", "k": 3})
            return {"server": init.server_info.name, "tools": tools, "papers": stats["papers"],
                    "hit_papers": {json.loads(c.text)["pid"].split("#")[0] for c in hits.content}}

for name, wiki in (("ac", AC), ("mini", MINI)):
    try:
        got = asyncio.run(mcp_probe(name))
        check(got["server"] == f"{name}-kb" and got["tools"] == list(Kb.TOOLS) and got["papers"] == count(wiki, "papers"),
              f"/mcp/{name}/ is {name}-kb with the nine tools and {got['papers']} papers")
        if name == "mini":
            check(got["hit_papers"] <= set(MINI_KEYS), "its search answers from mini only")
    except Exception as exc:  # noqa: BLE001
        check(False, f"/mcp/{name}/ failed: {type(exc).__name__}: {exc}")

print("\n== 8. The AC knowledge base was only read")
after = AC.db_path.stat()
check((after.st_size, after.st_mtime_ns) == (ac_db.st_size, ac_db.st_mtime_ns), "the AC database file is unchanged")

print("\n== 9. The stdio server answers a search sent right after it starts")
from mcp import StdioServerParameters, stdio_client  # noqa: E402

stdio = StdioServerParameters(command=sys.executable, args=["-m", "litwik", "--wiki", str(AC.config_path), "server"],
                              env=env | {"HF_HUB_OFFLINE": "1"}, cwd=str(T))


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

# Layers, and the status of each work

Part of litwik's documentation; the short introduction is the [README](../README.md).

A wiki's knowledge is built in layers. A work can be in some and not in others, and each layer has its own cost:

| Layer | What it holds | Where it lives | What shows it |
|---|---|---|---|
| Scope | every work screened in, by title, abstract and tags | the `candidates` table | the Library |
| Full text | the paper's text and figures | `raw/papers/`, `raw/assets/`; fetched ahead of the wiki: `<kb dir>/fulltext/` | the reader |
| Search | passages and figure legends, with embeddings | the `papers` and `passages` tables | Search, the citation tools, the chat's "The papers" |
| Wiki | a source page per paper, and the topic pages built on them | `wiki/` | Wiki pages, the chat's "The wiki" |

`status.py` says where every work in scope stands: its **stage** is the furthest of these it has reached (`scope`,
`fulltext`, `search`, `wiki`), and beside it how many passages are indexed, how many verified findings and claims
were extracted, and whether its PDF is filed, waiting or missing.

- `litwik status` prints the count of works at each stage, and what is out of step (a page of a work that is not
  kept, a citekey on another record than the one its page names, an index entry of no kept work), each with the
  tool that settles it.
- The status is always read from where each layer lives, so the app is right without anything being run.
- `litwik status sync` writes it down in the database, as the table `work_status` with one row per work, so that a
  query, an agent or another tool can use it. It replaces the whole table each time and can be run as often as
  wanted. `--dry-run` says what it would write. `litwik build` ends by writing the table too when it has parsed
  papers (not with `--index-only`), so the table follows the index; it records no citekey (next point).
- `sync` also records on its `candidates` row the citekey of each work that has a source page and none in the table.
  Several tools read that column, and `discover seed` alone used to fill it. It only fills what is missing: it never
  moves or clears a citekey. What it recorded is listed in `<kb dir>/status/sync-<time>.json`.

**Which tool works on which layer.** Each tool builds, checks or serves one layer; a few span them.

| Layer | Builds it | Checks it |
|---|---|---|
| Scope | `discover` (find, prefilter, import decisions), `snowball` (citations), `facets` (verdict and tags), `dedupe` (one record per work) | `tag_audit`, `discover report` |
| Full text | `fetch_paper`, `pdfs` (the PDFs still to get, and filing the ones that arrive), `figures`; `ahead fetch` (ahead of the wiki) | `jats_text` and `parse` show what was read |
| Search | `build` (passages, legends, embeddings), `ahead index` (ahead of the wiki), `calibrate` (the cutoff for "nothing close in the corpus") | `eval` (the gold set), `search` |
| Wiki | `batch`, `claims`, `findings`, `topics` (source pages, findings, topic pages, hubs), `wikiindex` (the pages in the search), `removal` | `lint` |
| All of them | `status` (where each work stands), `runs` (the weekly run), `service` and `server` (the app and agents) | |

Build shows the same split: the five lines of an update each build one layer (finding and screening the scope, making
searchable the search, reading the wiki).

**Taking a paper out again.** A second reader can exclude, on its full text, a paper that is already in the wiki.
The paper leaves the wiki first, and its record is excluded last, so that a run which stops half way leaves a paper
that is still included and visibly incomplete, never an excluded one whose claims are still in the tables:

1. `litwik removal` (`plan`, `check`, `apply`, `undo`, `status`) replaces the topic pages that cite it with edited
   ones, drops its topic memberships and finding links and recompiles, drops its claims, findings and index rows,
   and archives its source page. It is run on the human's word; the weekly run only plans a removal and lists it;
2. `litwik discover import` then records the exclusion. For a work that carries a citekey it applies only a decision
   made on the full text (`screened_by: fulltext`), and an exclusion only once `wiki/sources/<citekey>.md` is gone.
   Until then it names the paper as still in the wiki and changes nothing. A decision from title and abstract, and a
   "borderline", never change a work of the corpus. What was held back or skipped is counted and named apart, not as
   imported; a field a decision leaves out (themes, species, areas, paper_kind) keeps the value it had;
3. the record keeps its citekey, because the files under `raw/` keep their names. `litwik status` lists the paper as
   **removed** (a `work_status` row with the stage `removed`): no longer a work in scope, but known, with its files.
   While anything of it is left (its page, its index entry, claims, findings, links, memberships) it is out of step
   instead, with what is left;
4. `discover seed` reads the source pages that exist, so it leaves a removed paper alone.

A removed paper comes back by an inclusion decided on its full text: the record is included again under the same
citekey, with its full text on disk, and `litwik batch select` and `batch keys` take it up under its own name.

**What a wiki builds.** Every wiki has the scope and the search. The wiki layer on top is a choice, made when the
wiki is created or later on Build ("Database" or "Database + wiki"), and kept in
`wiki.toml`:

```toml
[layers]
wiki = true    # false: search only. Papers are found, screened and indexed; no pages are written about them
```

- A `wiki.toml` that does not say is read from the folder: a wiki that has pages builds them, one without is search
  only.
- For a search-only wiki the app leaves out what belongs to the wiki layer: Wiki in the navigation, the count of
  pages on Build, the "in the wiki" status in the Library, the chat's choice between the wiki and the papers,
  and in an update the pages' stretch of the bar and the check of the pages. `/api/wikis` says so as `has_wiki`.
- Turning the layer off deletes nothing. Pages already written stay in `wiki/` and come back when it is turned on.

**Full text ahead of the wiki** (`litwik ahead`, `ahead.py`). The search layer does not wait for the wiki layer. For
every work in scope that has a PMC id and no source page, `litwik ahead` fetches the article's JATS XML from PMC's
open dataset and indexes it. A search-only wiki is filled this way; a wiki that builds pages has the rest of its
literature searchable long before an agent reads it.

```
litwik ahead                    what could be fetched, is fetched, is indexed
litwik ahead plan               the works a fetch would take next (the most cited for their age first); fetches nothing
litwik ahead fetch --limit 300  the XML of each, into the full-text store, under a citekey reserved for the work
litwik ahead fetch --pdf        for the works PMC gives no XML for: the open PDF their record names
litwik ahead add FILE.pdf ...   a PDF you have, for the work in scope whose DOI it names (--work ID when it names none)
litwik ahead index              parse and index what was fetched (about 100 passages a paper, on the graphics card)
litwik ahead index KEY ...      these papers again, after a change to the parser
litwik ahead tidy               drop what no longer belongs: a work that left scope, a paper the wiki has since read
litwik ahead drop KEY ... | --all
```

- **Where the text goes.** `<kb dir>/fulltext/<citekey>.xml`, beside the database and outside the wiki's folder: it is
  the publisher's XML, which can be fetched again, and thousands of files of it do not belong in a synced folder. No
  figure images are fetched, and a PDF only where there is no XML (below). `raw/` stays what it was: the files of the
  papers the wiki has read.
- **Which record a file is.** A PMC record is the article its own XML names. The file is kept only when the XML names
  a DOI of the work (the kept record's, or one of the records dedupe grouped under it) or, with no DOI to compare,
  when the titles agree; else the work is marked `mismatch` and nothing is kept. The XML's own word decides whether
  it is a preprint.
- **What marks such a paper.** Its row in `papers` has an empty `source_page`. It has passages and vectors like any
  paper, and no claims, no findings and no place in the wiki's pages. Its title, authors, year and journal are the
  XML's own; its species, areas and tags are the work's provisional tags from screening, which a source page
  replaces when one is written.
- **The name.** A citekey is reserved for the work in the table `ahead`, made as `litwik batch keys` makes them
  (first author, year, two title words). `candidates.citekey` is not written: several tools read a citekey there as
  "ingested". `batch keys` gives the work its reserved name when it is ingested, so its passage IDs, and what a
  document cites, stay the same.
- **When the paper is ingested**, nothing here has to run first: `fetch_paper` files the full set under `raw/`, the
  page is written, and `litwik build <citekey>` replaces the paper's rows from `raw/`. `ahead tidy` then drops the
  store's copy. A full `litwik build` neither rebuilds nor removes the papers indexed ahead.
- **What agents and the app are told.** A search hit from such a paper carries `"in_wiki": false`, and the app shows
  "not in the wiki yet". `filters={"in_wiki": true}` (the app: "Only papers in the wiki") keeps a search to the papers
  that have a source page, which is what an agent writing a wiki page wants, since a page may cite only those; the
  wiki's own pages stay in such a search. `corpus_stats` counts `papers` (of the wiki) and `papers_ahead` apart,
  `list_papers` lists the wiki's papers unless asked for the others, `find_citations` takes `in_wiki=true`, and
  `get_paper` says `in_wiki`. The status and the Library show these works as searchable, not in the wiki. A
  search-only wiki has no such split, since none of its papers has a page: every indexed paper is listed and
  counted, and hits carry no `in_wiki`.
- **Running it on a large corpus.** Fetch and index in steps (a few hundred, a thousand, the rest), and after each
  run `litwik calibrate` and `litwik eval`: more papers bring the closest wrong passage nearer, so the cutoff and
  the accuracy move. One job on the graphics card at a time. PMC's open dataset holds the open-access subset only; a
  work it does not have is marked `no-xml` and stays known by title and abstract.
- **PDFs, where there is no XML.** PMC's open dataset holds the open-access subset only. On the AC wiki about a
  quarter of the works with a PMC id are not in it, most of them J Neurosci and PNAS articles, whose publishers do
  not allow the XML to be downloaded; and half of the works in scope have no PMC copy at all. For those the full
  text is a PDF, and it reaches the store in three ways:
  - `litwik ahead fetch --pdf` asks the open-access address the work's record names, once, for the works whose XML
    was tried and not had, or that have no PMC id. What comes back is kept only if it is a PDF: a site that answers
    a program with a web page or a refusal is left alone, and the work is marked `no-pdf` with the site's name.
    After three refusals in a row the rest of that site's addresses are not asked in that run. On the AC wiki most
    publishers' sites, and PMC's own pages, refuse a program; bioRxiv does not.
  - `litwik ahead add FILE.pdf` takes a PDF you downloaded yourself, for the work in scope whose DOI it names. The
    file is copied; a PDF of a paper that is already in the wiki is sent to `raw/inbox` instead.
  - The browser extension, with one click on the paper's page: for the works a program cannot fetch, which is most
    of them. Its button sends the PDF, fetched with your own browser session, to the running service. When the page's
    DOI is no source page's but is a work in scope, the service keeps the PDF in `<kb dir>/fulltext/inbox/` (never in
    `raw/`), and some minutes after the last one arrived it starts `litwik ahead index`, which takes the waiting PDFs
    into the store and indexes them. `LITWIK_AHEAD_QUIET` gives the minutes (3); 0 leaves the indexing to the Build
    page and the weekly run. A preprint's page is taken too, as the work's preprint, and the answer says where the
    published paper is; a conference abstract's or a correction's page is not the work's text and is refused. So is a
    supplement, and a paper whose text the search already has.

  Either way the file is kept only when it names a DOI of the work as its own or, naming none, shows the work's
  title on its first page. A PDF states nothing of itself the way XML does, so the paper's title, authors and year
  are its record's, and its version is the kept record's (`<citekey>-preprint.pdf` for a preprint).
- **Reading a PDF** (`pdftext.py`). XML says what a paragraph, a legend and a reference are; a PDF only places words
  on pages. Poppler gives the words in blocks with their positions, and the reader decides what each block is:
  running heads, page numbers and download stamps go (short blocks that recur from page to page); so does print
  inside figures; a block that opens with "Figure 2." is that legend; the reference list is found by its heading, by
  a run of numbered entries, or by its density of authors' names, and kept as references; a short line before a
  paragraph is a heading; a paragraph broken by a column or a page is put together again, and a word broken by a
  hyphen is joined the way the paper writes it elsewhere. Only Poppler's `pdftotext` is used: Git for Windows
  brings Xpdf's program of the same name, which lays text out differently.
  - Measured on 168 papers of the AC wiki that have both a PDF and XML (2026-11-24): 93% of the XML's paragraphs are
    found in a passage read from the PDF, 90% of its figure legends are found as legends, 0.1% of its references
    turn up among the passages, and 105 of the 116 gold-set answers on those papers lie inside one passage (10 of
    the other 11 are not in the PDF at all: supplements and other versions).
  - The reading is kept beside the PDF as `<file>.json`, and `ahead index` uses it while it is there. Passage
    numbers depend on the file, on Poppler's version and on the reader's rules, so a paper's passage IDs stay what
    they were until its reading is deleted on purpose.
  - Its limits: nothing is known of bold or italic, so a heading set in the paragraph's own line is missed;
    equations and tables come through as fragments; a scanned PDF has no text and is refused (`no-text`).
- **Reviews in the file.** Some publishers put the peer-review file in the article's XML (a `sub-article`, or sections
  named "Synthesis" and "Author Response"), or print it with the PDF. It is not searched, and the run says so (above, "What
  is searched").

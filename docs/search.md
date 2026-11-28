# Search

Part of litwik's documentation; the short introduction is the [README](../README.md).

## Two layers in the search: papers and the wiki's own pages

A wiki outgrows its index: at a few thousand papers no agent can read `index.md` to find the page on a topic.
So the wiki's pages are searchable too, in a layer of their own beside the papers' passages.

```
litwik wikiindex [PAGE ...] [--all] [--no-embed]      (python -m litwik.wikiindex where it is not registered)
```

- Every page under `wiki/` is split at its headings; each section is one entry, long ones cut into pieces of a
  passage's size. IDs are `wiki:<page>#<section-slug>` (`#top` for the text before the first sub-heading,
  `#<slug>.2` for a later piece). Each entry carries the page's frontmatter `type` and `title` and its heading
  path. Text between `<!-- litwik:generated start -->` (which may name its block, as in
  `<!-- litwik:generated start: findings -->`) and `<!-- litwik:generated end -->` is left out, so a table a tool
  compiles does not drown the prose. `index.md` is not indexed.
- Only pages that changed are indexed again (a hash of the page without its generated blocks), and pages that
  are gone leave the search. `wikiindex.index(pages=None, force=False)` does the same from code.
- The entries live in tables of their own (`wiki_pages`, `wiki_sections`, `wiki_fts`, `wiki_vec`): rebuilding
  papers never touches them, and `list_papers`, `get_paper`, `related_papers` never see them. `corpus_stats`
  counts them apart (`wiki_pages`, `wiki_sections`).
- `search_literature` takes `layer`: "both" (its default), "paper" or "wiki", and `page_types` to ask for some
  kinds of page. Each layer is retrieved on its own (full text and embeddings), and the candidates are reranked
  together. Every hit says its `layer`; a wiki hit gives its page, type, title and section. `get_passage` takes
  a wiki ID and returns the section with its neighbours on the page.
- The paper layer is ground truth and the only layer anything is cited from: `find_citations`, `check_draft`,
  the writer's citation finder and the retrieval score on the gold set search papers only. A wiki hit is the
  wiki's synthesis: the way to the page, whose own citations are what to follow.
- A knowledge base with no wiki pages indexed answers exactly as before.

## What is searched: a paper's own text, about its work

A search returns passages as the paper's own words, and claims rest on them. A paper's files hold other text too, and text
about the paper rather than its work. The parser marks both by their kind (`owntext.py`, `parse.py`, `pdftext.py`), and the
search leaves them out:

| kind | what it is |
|---|---|
| `review` | peer-review files, replies to the reviewers, reporting forms; the review sections of an article's XML, and the figures and tables of its sub-articles; what a journal prints of the review with a PDF |
| `back` | back matter: acknowledgements, funding, contributions, competing interests, where the data and code are, whom to ask for materials, publishers' notes, statements on AI; and the stamp a preprint server prints on every page |

A marked passage keeps its row, its ID, its text and its place in the document. It is read by its ID (`get_passage`,
`get_figure`, the app's reader), and its kind says what it is. It has no full-text entry and no vector, so no search, citation
suggestion or check of a draft can return it, and claim extraction is not given it. A claim that rests on one keeps its passage.

- **Undo.** `[search] leave_out` in `wiki.toml` names the kinds (both, when it says nothing). `[]` searches everything, `["review"]`
  puts back matter back; `litwik build --index-only` then makes the entries and vectors that are missing, and no others.
- **An index made before this** (2026-11-24): `litwik build --mark [KEY ...]` gives the passages there are their kinds. It builds
  and embeds nothing and touches no claim; a passage that the parser would read otherwise now keeps its text and is named.
  2,975 papers take 2.6 minutes.
- **What is marked is said.** `litwik build`, `litwik build --mark` and `litwik ahead index` name the files and sections they took
  for reviews, replies or forms, paper by paper (back matter is only counted); `litwik parse <citekey>` says it without indexing:

  ```
    zhang-2019-...: not searched, not the paper's own text: zhang-2019-...-supp-2.pdf (peer review, 207 passages)
    lai-2021-...: not searched, ...: section 'Synthesis' (review, 33 passages); section 'Author Response' (reply to the reviewers, 368 passages)
  ```

How it is known, by what a file or a section says and never by a file's name, since publishers number supplements as they like:

- **Supplements.** A peer-review file or a reply to the reviewers opens as one ("Peer Review File", "Reviewer #1
  (Remarks to the Author)", "Dear Dr. Smith, dear reviewers") and speaks of reviewers at least once in a thousand words;
  without such an opening it takes four in a thousand. A reporting form (Nature's reporting summary, eLife's form, MDAR
  and ARRIVE checklists, and the page a viewer shows for a form it cannot open) is known by a form's own sentences near
  its top. A supplement that repeats the abstract is a copy of the article, and has no passages.
- **XML.** Sub-articles (decision letters, reviews, replies) were never read; their figures and tables are marked ("Author
  response table 1" stood in the index as the paper's Table 1), and their references are not the paper's. Sections of the back
  matter that hold reviews or the reply to them (eNeuro's "Synthesis" and "Author Response") are marked when their title and
  their text both say so; a paper's own section called "Synthesis" stays.
- **PDFs.** What a journal prints of the review with the paper (eLife's reviewed preprints: the assessment, the public
  reviews, the reply) is known by its headings.
- **Back matter** goes by a section's whole title ("Data availability", "Funding and competing interests"; not "Data availability
  and quality"), and by its own title, not that of the section around it. "Additional information" and "Notes" go by their
  text. Significance statements, highlights, ethics statements and supplementary information are the paper's own. In a PDF,
  where a reference list or a legend may follow such a heading without one of its own, each paragraph has to read like it.
- **Markup** is taken out of the text. A formula is read once: its LaTeX source goes where MathML says the same, and is read
  as characters where it stands alone. The instructions of Word's fields go; a reference manager's data holds other papers'
  abstracts, word for word. Letters and numbers stay as they are.
- **A supplement's legend ends** at the next figure's label, the label of a table or a note, or a heading, and at the latest
  after 6,000 characters (what is embedded of a passage). What follows is text, and a label opens the next legend. A
  figure labelled more than once (a contents list, a page's foot) has the legend with the most running text.
- **Numbers stay.** Claims and documents cite `#p12` and `#s7`, so nothing is renumbered: a file that turns out to be the paper's
  own only changes its kind. Text that stood in another passage is numbered after everything else, and its row says where it
  stood (`passages.was`). The span check looks there too, and the claim is given the passage its words are in now. A paragraph
  with fewer words has fewer windows (`#p12.3` may be gone; `#p12` is what is cited).

Measured 2026-11-24 on the AC wiki. All 288 supplement files of its papers were read and labelled by hand: 44 are reviews or
replies, 45 are forms, and the recogniser takes exactly those; it takes none of the 2,899 articles' own texts for one. The
rule for back matter was put to all 75,623 sections of the XML files; every title it takes, and every title of an article's back
part that it leaves, was read. On the index of that day (2,975 papers):

| | before | after |
|---|---|---|
| passages that are searched | 192,333 | 176,383 |
| marked `review` / `back` | | 10,067 / 5,885 (1,882 of them stamps) |
| passages with LaTeX sources of formulas | 1,668 | 1 |
| longest legend of a supplement | 139,305 characters | 5,900 |
| gold questions, all papers: hit@1 / hit@5 / hit@10 / paper@10 | 0.584 / 0.837 / 0.886 / 0.964 | 0.590 / 0.837 / 0.886 / 0.964 |
| gold questions, the wiki's papers only: the same | 0.584 / 0.898 / 0.934 / 0.976 | 0.596 / 0.898 / 0.940 / 0.982 |
| passages of supplements among the first ten hits of the 166 questions | 71 | 38 |

No claim's verdict changed; 22 claims were given the passage their words are in now, and the eight that rest on a review, a reply
or a form keep theirs. Seventeen of 166 questions changed rank, eight up and nine down: one came into the first ten (99 to 7) and
one left it (10 to 11).

## Search at scale

A wiki's corpus grows from a few hundred papers to a few thousand. A search that only compares a question with every
passage then loses the right passage among ever more that look like it. The paper layer is searched like this:

- **A passage carries its paper** (`passagetext.py`). Each passage is embedded, matched by words and reranked with a
  line in front: the paper's title, short citation, species and areas. A paragraph rarely repeats what its paper is
  about; with the line, a question that says which study it means finds that study, and inside it the paragraphs
  compete on the detail asked for. What is stored and returned is the passage alone, verbatim.
- **Two stages**. The whole corpus is searched by words and by meaning; the first 300 passages of each list say which
  papers the question is about (each paper by its best passage), and the search is made again within the first 30 of
  them. Every paper counts alike, whether the wiki has read it or it was indexed ahead.
- **Candidates.** Four lists of 50 (words and meaning, over the whole corpus and within those papers) are fused by
  reciprocal rank, and the first 50 are reranked. The reranker's place counts four times the first stage's. Each
  further passage of one paper counts a little less (`REPEAT`), so that a broad question draws on many papers.
- **Vectors** (`vectors.py`). A vector is kept as its signs (128 bytes) and in half precision (2 KB). The signs are
  compared in memory and the nearest 2,000 scored exactly from disk: about 40 ms at 400,000 passages, where
  sqlite-vec's scan takes 1.1 s. There is no approximate index to build or keep in step.
- **Long passages and questions.** The reranker reads a passage longer than 2,200 characters in up to four pieces and
  takes the best. Nothing longer than 6,000 characters is embedded. (A 139,000-character legend once filled the
  graphics card, and left its paper without vectors.) A question of more than 16 words is matched by its 16 rarest.

**Filters and boosts** go by the tags of the papers' source pages (`species`, `area`, `state`, `cell`, `mod`,
`method`, or whatever prefixes a wiki uses) and by year. Nothing is filtered unless it is asked for.

```
litwik search "tone responses during running" --prefer area/a1                   puts such papers a little forward
litwik search "tone responses during running" --tag species/mouse --from 2015    leaves every other paper out
```

`search_literature` takes `boost` and `filters` (`{"species": ["mouse"], "area": ["a1"], "year_from": 2015}`: any value
in a field, every field). `/api/wikis/<wiki>/search` takes `prefer=`, `tag=`, `year_from=` and `year_to=`, and
`/search/filters` lists what there is. The app's search page has them under **Filters**. An unknown tag is an error
that lists the tags, never an empty answer. Papers' tags can be incomplete, so a boost is the safe choice: it leaves
nothing out. On the synthetic corpus below (hit@10): 0.910 without, 0.922 with a boost for the paper's species and area,
0.910 with one for another species and area (hit@1 0.578 and 0.560), 0.940 with a filter on its species and area.

**Keeping it up to date.** `litwik build` makes what a paper needs, finishes vectors that an earlier run left out, and
updates the paper index; `litwik claims publish` adds the new findings and tags to it; `litwik paperindex` does it by
hand. A knowledge base made before 2026-11-23 is brought over by `litwik build --index-only`, which parses nothing (12
minutes for 28,000 passages). Until then it is searched with its old vectors. The old vector table (`passages_vec`) is
left in place for processes started before the change; once none is running it can be dropped. `corpus_stats` counts
passages without a vector. A run with `--no-embed` makes no vectors and leaves those there are in use; the next run with
embeddings makes what is missing.

**Measuring it.** `litwik eval` asks the gold questions (`config/gold.jsonl`) and reports, for all of them and for each
set and kind: the answering passage among the first 1, 5 and 10 (`hit@k`), it or a passage beside it among the first 10
(`near@10`), the right paper among the first 1, 5 and 10 (`paper@k`), and how long a query takes. `--md` prints a table
for a digest with the change since the run before, `--misses` the questions that fail. The scores of every run are kept
in `<kb dir>/eval-history.jsonl`. A gold question is self-contained (it says which study it means), and its answer is
in the body or a legend, never in the abstract. Questions on a paper that has left the wiki are left out, with a note.
One passage is known to answer each question, so the scores are hit rates: how many of the other results would also
help, precision, is not measured.

**Whether the corpus covers a statement** is another question than which passage comes first. `check_draft`, and the
cutoff it reads its scores against (`litwik calibrate`), score a statement against a passage's own text
(`search.coverage`). The paper's line is left out of that: it makes any passage of a paper on the topic look close. The
cutoff has to follow the corpus, because the closest passage to a statement the corpus does not cover gets closer as it
grows: on the AC wiki's statements their 90th percentile was 0.07 at 11 papers and 0.62 at 281, and the first cutoff,
0.475, would have let three of the twelve pass. At 281 papers it is 0.729: none of them passes, and 7 of 176 covered
statements and questions fall below it.

Measured 2026-11-23 on the AC wiki's 166 questions. The synthetic corpus has 3,846 papers: the 281, and for each other
work in scope with a PMC record its real title and abstract, with passages made by interleaving the sentences of
related papers' passages (none from a paper a question is about, numbers changed). The model made the vectors of 43% of
these passages (27% for the search before); the others are predicted from the passages they were made of, and adjusted
to be found as often as the real ones.

| search | corpus | hit@1 | hit@5 | hit@10 | paper@5 | paper@10 | median | 95% |
|---|---|---|---|---|---|---|---|---|
| before | 281 papers, 28,319 passages | 0.428 | 0.783 | 0.880 | 0.970 | 0.976 | 763 ms | 987 ms |
| now | 281 papers, 28,319 passages | 0.596 | 0.898 | 0.934 | 0.970 | 0.976 | 692 ms | 872 ms |
| before | 3,846 papers, 400,674 passages | 0.392 | 0.675 | 0.747 | 0.892 | 0.928 | 2,758 ms | 4,883 ms |
| now | 3,846 papers, 400,674 passages | 0.578 | 0.867 | 0.910 | 0.952 | 0.970 | 1,093 ms | 1,333 ms |

"Before" is the code of the day before with the reranker's input cut at 1,024 tokens; uncut, it did not get through the
questions. The settings were chosen on the same questions. Of them, 50 are older (set v1) and several do not say which
study they mean: theirs fall as the corpus grows whatever the search does (hit@10 0.82 to 0.74, before 0.82 to 0.64),
and fewer of them are found in first place than before (0.30 against 0.40 at 281 papers). The 116 of set v2 stay (hit@10
0.983 at both sizes; before 0.905 and 0.793). Set v1 has 50 questions on 11 papers, and ten of its answer strings have at
most eight characters; v2 has one question on each of 116 papers, and no answer string shorter than nine.

What each part does (hit@10; the halves at 400,674 passages with the reranker's place counting three times):

| | before | neither | two stages | paper's line | both |
|---|---|---|---|---|---|
| 281 papers | 0.880 | 0.904 | 0.916 | 0.934 | 0.934 |
| 400,674 passages | 0.747 | | 0.880 | 0.861 | 0.910 |

"Neither" is the new order alone: the reranker's greater weight, and long passages in pieces. At 281 papers the first stage
adds nothing to the paper's line. The right paper is among the first ten for 98% of the questions in any case (paper@10
0.976 before and now, 0.988 without the line), and what used to be lost is the place of the passage inside it. The first
stage earns its keep on the larger corpus. Of the 16 questions still missed among the first five at 281 papers, four lack
the paper, six have a passage next to the answer, three have the right paper further off, and three are answered in a legend
or a supplement; the passages beside a hit bring two more answers within the first ten (`near@10` 0.946).

The first stage in these numbers ranked papers by their abstract and verified findings. Since the evening of 2026-11-23 it
ranks them by their best passages, because only papers the wiki has read have findings, and the search should not care
which those are. Among the 281 papers and the abstracts of 3,686 works in scope, the right paper was among the first 30 for
98.8% of the questions with its findings and for 76% without them (82% when no paper had any). By its best passage it is for
99.4% (3,659 abstracts as rivals), and that is the same for every paper. On the live index the scores stayed as they were
(hit@5 0.904, hit@10 0.934, paper@10 0.976, 669 ms).

**On real papers** (2026-11-24, 2,612 papers indexed ahead beside the wiki's 281: 180,757 passages; 166 gold questions, all on
papers of the wiki, and 423 pairs from sentences that cite a paper of the corpus, the names taken out):

| first stage | hit@5 | hit@10 | paper@10 | cited paper in the first 10: of the wiki (88) / ahead (335) | median |
|---|---|---|---|---|---|
| best passages (as it is) | 0.831 | 0.898 | 0.964 | 0.534 / 0.570 | 669 ms |
| abstract and findings | 0.861 | 0.904 | 0.970 | 0.568 / 0.546 | 655 ms |
| abstracts alone | 0.843 | 0.898 | 0.970 | | 850 ms |
| none | 0.831 | 0.892 | 0.964 | 0.545 / 0.564 | 586 ms |

No first stage is better than another beyond chance here; the one that ranks papers by findings favours the wiki's, as it did
before, and the one in use does not. Against 281 papers the growth costs hit@10 0.934 to 0.898: set v2 0.983 to 0.966 (its
papers are all found, paper@10 1.000), set v1 0.82 to 0.74. Eleven questions dropped out of the first five, mostly behind
passages of other papers that answer them too. A larger pool adds nothing (100 candidates: hit@10 0.904 at 992 ms); for set v2
the answer is among the 50 candidates every time. The scripts are in `<kb dir>/archive/retrieval-scale-2026-11-23`.

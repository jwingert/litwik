# Workflows

Workflow scripts for screening (first used for round-1 screening on 2026-11-18), duplicate checks, claim extraction, ingest, linking, integration, re-reads, removals and splits. They hold the prompts and the order of each step, so keep them under version control with the rest of the code.

**Run them with litwik, never with the Workflow tool** (since 2026-11-26): `litwik flows run <name> <args.json>` from inside the wiki (or `litwik --wiki <name> flows run ...`). Each script runs under Node (`host.mjs`, Node.js 20 or later) with the Workflow tool's API, and every `agent()` it asks for is one piece of work of the wiki builder (`harness.py`): Claude Code on the user's own sign-in (or the keyed or local model the wiki's builder seat names), with no shell, no web, no helper scripts, and no settings of the folder or the user.
- **Limits, per agent, held in code** (`worktools.py`): each `agent()` call names what it may read (`read`), the only files it may write (`write`), the litwik commands it may run with the litwik tool (`commands`, such as `claims check` or `figures --list`) and on which names (`names`: its own citekey), and its turn cap (`maxTurns`). A paper agent reads and writes only that paper's files. Never written by any agent: a CLAUDE.md or CLAUDE.local.md at any depth, a program file (.py, .bat, .ps1, .sh and the like), `raw/`, the wiki's settings and anything named with a leading dot. Claude Code's own Glob and Grep are not offered (a search of a folder would read the key files in it); litwik's own listing and search skip every file the agent may not read.
- **Why:** the agents read papers' full text, which nobody controls, while the weekly run goes on unattended. Before 2026-11-26 they held Bash and wrote and ran their own helper scripts (litwik audit of 2026-11-26, wf-1).
- **What a run leaves:** `<kb dir>/flows/<stamp>-<name>/` with the log, every agent's outcome (tokens, the dollars at list prices, refused calls, why it stopped) and what the script returned (also at `--out`). Exit 4: the harness paused at a rate-limit warning (what was still to do came back as null); exit 5: no agent finished; exit 6: the dollar cap of `--max-usd` was reached (what was still to do came back as null).
- **Before spending:** `litwik flows run <name> <args.json> --dry-run` asks no model, answers every agent with a result of its shape, and lists what each would be given. `litwik flows check` checks every script: no shell wording, no backslash joins or machine paths, a turn cap, compiles. Tests: `tests/test_flows.py` (every workflow dry, with args as litwik's steps write them).
- **Paths:** the Python steps write every path in full, in the system's own form; a script joins paths with `/`, which every system takes. The host gives a script `wiki.root` and `wiki.kb` for what its args leave out.
- **The weekly run** adds `--weekly --allowance-now <the week's total use, from get_usage>` (exit 2 without the number): the run is then refused (exit 3) while the scheduled run is paused, while litwik itself reads papers into the wiki, and when the week's cap or the ceiling leaves no room (`litwik runs gate`); the harness pauses at a warning about a window used at or past the wiki's ceiling.

The screening workflows (`screen.js`, `dual-screen.js`, `adjudicate.js`, `screen-adjudicate.js`, `rescope.js`, `tag-audit.js`, `dedupe-verify.js`) take an optional `args.topic` and `args.scopeNote` for wikis on other subjects. Without either, as for the AC wiki, their prompts are word for word the AC wiki's.

- `screen.js`: first pass. One agent per batch of about 100 candidates decides include, exclude or borderline, with a one-sentence reason. The model comes from `args.model`; round 1 used Sonnet.
- `adjudicate.js`: second pass on candidates the first pass didn't settle, using the default model. That covers borderlines and, since 2026-11-18, disagreements between two screeners. Every candidate ends as include or exclude. `args.tag` sets `screened_by`; it defaults to `screen-2`.
- `screen-adjudicate.js`: the screening run used since 2026-11-20. It screens each batch with the round-1 prompt, then hands that batch's borderline cases to a second-pass adjudicator. Batches move through independently, so none waits for the others.
  - Output: `<batch>.jsonl` and `<batch>-adjudicated.jsonl`, both read by `discover.py import`.
  - Arguments: a list of batches; or `batchDir`, `prefix`, `count`, `size` and `lastN`; or `loop` (**Screening from the likeliest down**, below).
  - First run: the 25,514 papers shortlisted by `facets.py shortlist --cut 0.25`, in 256 batches named `snow3-NNN`, using the default model at effort `high`. It took 505 agents, 64.7M tokens and 70 minutes, about 2,500 tokens per paper. The digest is `discovery/digest-2026-11-20-snow3.md`.
- `tag-audit.js`: two blind readers per batch answer the facet questions behind the state, species, olfactory and brainwide tags, from title and abstract, with the wording Jev saw. It writes `<batch>-a.jsonl` and `<batch>-b.jsonl` to `args.outDir`.
  - Before it: `litwik tag_audit prepare` draws the sample and writes the batches and `questions.json`.
  - After it: `litwik tag_audit compare` writes `discovery/facets-tag-audit-<date>.md`.
  - First run 2026-11-20: 120 of the new includes, in 4 batches of 30.
  - **To test a draft wording:**
    1. `tag_audit.py prepare --name <run> --qset <draft.json> --targeted K --exclude <earlier runs>` adds K papers per failure mode of the live wording.
    2. Ask Jev for the draft: `facets.py ask --qset <draft.json> --set facets --sample included --ids <kb dir>/tagaudit/<run>-ids.txt`.
    3. Run this workflow with `defsFile` = `<run>-questions.json`.
    4. `tag_audit.py compare --name <run> --qset <draft.json>` reports random papers alone and the targeted checks against the live wording.
  - Second run 2026-11-20, `v4draft`: 60 random includes plus 12 targeted per failure mode, testing `facets-v4-draft.json`.
  - Then `arousal2` (the arousal question alone, on the 240 earlier papers) and `v4confirm` (120 fresh random papers, live v4).
  - Attention runs: `attention2` (v5 draft on the earlier 300 random papers, plus 60 earlier-targeted and 60 attention-targeted) and `attention3` (300 fresh random papers, live v5).
  - **Reliability shown in the tag summary:** `tag_audit.py pool --runs tagaudit v4draft arousal2 v4confirm attention2 attention3` pools, per tag, the random papers of every run whose readers saw the current wording. It writes `discovery/facets-tag-audit.json`, which `facets.py tags` shows as a column. Rerun `pool` after every new audit.
  - Run it with `litwik flows run tag-audit <args.json>`.
- `dedupe-verify.js`: for `dedupe.py`, which merges duplicate records of one work so that each work is ingested once.
  - Pairs: two blind checkers per batch of uncertain pairs. They answer same work or not, and how the records relate: preprint, correction, conference abstract, repository copy, translation, and so on. They write `pairs-NNN-a.jsonl` and `pairs-NNN-b.jsonl`.
  - Conflicts: one adjudicator per batch of works whose records got different screening decisions. It decides include or exclude once per work and writes `conflicts-NNN-adjudicated.jsonl`.
  - Sequence: see **Sequence after a discovery round** below.
  - First run 2026-11-20: 113 pairs and 104 conflicts. 706 records were marked duplicate, leaving 8,027 unique included works.
  - Since 2026-11-21, a decision ingest reached on the full text (`screened_by: fulltext`) settles its work. Such a work skips the adjudicator, and `apply` gives its other records the same decision. `apply` also flags a work kept as an ingested preprint whose published version has turned up, and a work ingested twice. Ingest takes only kept records (CLAUDE.md, Ingest step 1).
  - Also since 2026-11-21, for the preprint upgrade (CLAUDE.md, Upgrade a preprint page):
    - `links` asks again, on every run, about each included preprint that has no published version yet. Only a found link is final, so a version published since the last run is found even when its title changed. The re-check costs about 570 Crossref calls, a few batched Europe PMC queries and about 245 OpenAlex lookups (one per kept preprint without an OpenAlex link), a few minutes in all.
    - `discover.py seed` keeps a page's citekey on one record. When a page moves to the published DOI, seed writes a `page-upgrade` row to `preprint_links` from the old preprint record, so `apply` groups the two records whatever their titles. A record seed can't link keeps the citekey and is reported.
    - `apply` flags three more cases: a citekey sitting on several records, a corpus record that lost its citekey but is still kept (it would look like a work not yet ingested), and a citekey on records it doesn't group.
    - Tests: `litwik test_versions` (temp data, faked network).
  - Second run, 2026-11-21: `links` re-asked 592 preprints of Crossref and 304 of Europe PMC, and 26 more preprints were linked (560 in all), all of them already grouped by title. The last unchecked pair was a repository copy, now merged; 8,027 works.
  - Order matters. After new pair verdicts, run `plan` again before `apply`: a confirmed pair can join records screened include and exclude, and only the second `plan` batches that conflict for the adjudicator. `apply` now prints a WARNING when the include default would settle such a conflict.
  - **OpenAlex and Jev, since 2026-11-21.**
    - `links` also asks OpenAlex about every kept preprint. OpenAlex merges a preprint with its published version, so the preprint's DOI then resolves to the published one.
    - `score` has Jev (`the wiki's pairs file`) rate each candidate pair's probability of being one work. The candidates are pairs with close title-and-abstract embeddings, title matches and OpenAlex links. Answers are cached, so a rerun asks only new pairs.
    - Cuts calibrated on 162 checker-judged pairs: at 0.95 and above, a pair with a preprint merges; below 0.5 it is dropped. The band between, and any two published records, go to the checkers.
    - Checker verdicts and overrides win over Jev, over OpenAlex links and over the identical-title rule. Crossref and Europe PMC links stay certain. A pair a title rule found stays with the checkers even when Jev scores it below 0.5. An OpenAlex link merges on its own only at Jev 0.95 or above (or before Jev has scored it); below that it goes to the checkers, since OpenAlex merges are sometimes wrong.
    - Grouping is constrained (since the 2026-11-21 review): edges join strongest first, and a union that would put two records the checkers both called different (or an override separated) into one work is refused. A refused title, OpenAlex or Jev edge goes to the checkers; a refused publisher or shared-ID edge goes to a human in `discovery/dedupe-report.md`.
    - OpenAlex rows: `openalex` (published version, DOI only, because the PMID of a merged work can be the preprint's own PubMed record), `openalex-copy` (another server's copy, asked again next run), `openalex-upgrade` (an ingested preprint that OpenAlex merged in place: `apply` flags the page for an upgrade).
    - When a record leaves its group, `apply` gives back the screening it had before it was aligned (`dedupe_prior`); a record dedupe added goes back to unscreened.
    - The kept record of an eLife work is the eLife record (article-typed first, then the unversioned DOI), never the bioRxiv preprint.
    - Recalibrate with `calib --sample N` only after the question or the model changes.
  - **Sequence after a discovery round:**
    1. `links`
    2. `score`
    3. `plan`
    4. this workflow (pairs and conflicts)
    5. `plan` again, plus this workflow again if it batches new conflicts
    6. `apply --dry-run`, then `apply`. When published versions were added, run `apply` again until a dry run changes nothing.
    7. If `score --dry-run` now shows pairs to ask (a changed set of kept works brings new candidate pairs), repeat from step 2.
    8. `facets.py ask --set all --sample included` (only works still missing answers), `facets.py tags`, `discover.py report` and `map`.
  - First OpenAlex and Jev run, 2026-11-21:
    - OpenAlex linked 61 kept preprints, two of them split from their published versions. Jev scored 4,068 pairs ($0.21), and the checkers judged 236 pairs.
    - 7,929 unique works (from 8,027), 827 duplicates, 251 kept preprints.
  - Second OpenAlex and Jev run, after an adversarial review of the code, 2026-11-21:
    - The review's fixes: constrained grouping, DOI-only OpenAlex links, copy and upgrade rows, eLife kept records, decisions restored from `dedupe_prior`, and a `score` that stops cleanly. 131 aligned records got their own earlier screening saved from the snapshots.
    - Jev scored 22 new pairs; the checkers judged 8 (`pairs-011`, `pairs-012`) and one override settled a contradiction (Koay 2019, below). Under a cent of Jev in all.
    - OpenAlex links now merge on their own only at Jev 0.95 or above. The 5 OpenAlex-linked pairs Jev had put at 0.89 to 0.94 went to the checkers, who confirmed all 5 (`pairs-012`); bioRxiv and Crossref record none of them.
    - 4 published versions the first run had missed were added (eLife, IEEE BIBE, AMPPS, NeurIPS Datasets and Benchmarks), and 6 eLife works now keep their eLife record.
    - Contradictory verdicts: both checkers called the Koay 2019 bioRxiv preprint the same work as the eLife 2020 article, after an earlier pair of checkers called it a different work from that article's own 2020 preprint. bioRxiv and Crossref show it is the precursor of two papers, each with its own later preprint, so an override keeps it apart. `apply` reports any such clash for a human instead of merging.
    - 7,930 unique works, 830 duplicates, 249 kept preprints; a second `apply` changes nothing and `score` has no pair left to ask.
    - The same day the human confirmed the Koay split and included the Neuron 2022 paper as a third work (`decisions/human-2026-11-21.jsonl`, overrides for each pair): 7,931 unique works.
- `dual-screen.js`: two independent screeners per batch, A and B, writing `<batch>-a.jsonl` and `<batch>-b.jsonl` to `args.outDir`. It is used for calibration samples of the snowball pool and to measure agreement between models.
- `rescope.js`: after a change to the rules in `scope.json`, re-decides the earlier includes the change may affect. It runs three stages per batch:
  1. **Rescope** writes `<decisionsDir>/<batch>.jsonl`. `args.change` is a paragraph describing what changed; a batch's own `change` overrides it. Each batch line carries the earlier decision in `first_screener_reason`.
  2. **Verify** has a second agent look for wrongful exclusions. Each flag must quote the title or abstract verbatim.
  3. **Adjudicate** settles the flagged papers in `<batch>-adjudicated.jsonl`.

  `discover.py import` reads both files, with the `-adjudicated` file winning. A batch marked `decided: true` skips the first stage. First used on 2026-11-19, when human expectation- or attention-only studies went out of scope. That run used the default model at effort `high`, and its batches came from a theme and species filter on the includes.
- `extract-claims.js`: claim extraction at ingest (a wiki's CLAUDE.md, Ingest step 6 and section 9). Each paper's claims (findings, methods, interpretations) are stated so they stand alone, each with the exact span it rests on, its passage ID, the passages that establish its study-wide context (`context_pids`) and its figure panel.
  - **Extract:** one agent per paper writes `<kb dir>/claims/out/<citekey>.claims.jsonl`. It runs `litwik claims check` on its own file and fixes every claim whose span is not verbatim in its passage, whose figure or context passage does not exist, whose id repeats, or whose fields are invalid.
  - **Verify:** then a second, blind agent judges each claim: supported, partly or unsupported. It writes `<citekey>.verdicts.jsonl`, each line naming the claim it judged by its first words (`claim_start`).
  - **Where a claim's content may come from** (the same text in both prompts): the result itself (effect, direction, every number, conditions, population measured) must be in the span; study-wide context (species, preparation, recording method, area studied, task, what state labels mean) may come from other passages of the paper, listed in `context_pids`.
  - **What counts as verified:** the span check passes, and the paper's one verdict for that claim id names the claim, says `supported` and lists no problems. A repeated id, a verdict naming another claim, or a verdicts file older than its claims file (for lines without `claim_start`) leaves the claim unverified.
  - **What `import` refuses** (exit 1, stored claims untouched, `--force` overrides): a claims or verdicts file with bad lines or no claims; a paper `prepare` never recorded; a paper whose knowledge-base version differs from the one the extractors read. It skips a paper whose files and overrides are unchanged since its last import, so row ids and provenance survive a default `import`.
  - **Numbers** (2026-11-22; how they are read, 2026-11-24): every number of a claim must be in its span, in the legend of a panel it cites, or in a context passage. Numbers are compared as a reader reads them: with a unit glued on (900ms), as half of a fraction (174/329) or a pair (24,26), 0.80 as 0.8, 8.9e-5 as 8.9×10−5, five as 5. Before, these were reported as missing: 67 of the 117 older claims that seemed to lack a number had it in what they quote. On 8,717 claims with one number replaced by another of the same paper, the check notices 86.9% (87.4% before). `litwik claims stale` lists verified claims that the check of today would not pass, and changes nothing; `litwik batch repair --stale` hands them to a repair round.
  - **Overrides:** a human's or an audit's decision on one claim's support goes in `<kb dir>/claims/overrides.jsonl`, one line per claim: `{"citekey", "cid", "claim_start", "verdict", "problems", "note", "by"}`. `import` applies it while `claim_start` still names that claim, re-imports a paper whose overrides changed, and never lets an override change the span check. `litwik claims override <citekey>` applies it to the stored claims, with the statements changed in `<citekey>.findings.jsonl`, and checks or imports nothing else (an import would also apply every rule added since the paper's import).
  - **Sequence:**
    1. `litwik build <citekey> ...`
    2. `litwik claims prepare <citekey> ...` writes each paper's text to `<kb dir>/claims/input/` and the workflow's arguments to `<kb dir>/claims/args.json`. It moves earlier output to `archive/`.
    3. This workflow: `litwik flows run extract-claims <kb dir>/claims/args.json`.
    4. `litwik claims import --model <extractor model> --verifier <reader model>` checks every span again and stores both results.
    5. `litwik claims report` lists the flagged claims; `litwik claims show <citekey>` prints a paper's verified claims for writing its page.
  - Only claims that pass both checks are in the `verified_claims` view and in `show`. The rest stay in the table with the reason, so a rerun can repair them. `litwik build` re-runs the span check whenever it re-indexes a paper, and drops a paper's claims when its version changes.
  - The wiki's controlled values (kinds, directions, state variables, span length) and the domain guidance both agents read are in its claims file (`[files] claims`, default `config/claims.json`).
  - Superseded for ingest on 2026-11-22 by `lean-ingest.js` (next). Kept for re-extracting a paper in the flat format.
- `lean-ingest.js`: the lean ingest, adopted 2026-11-22 after a pilot on five papers (a wiki's CLAUDE.md, Ingest steps 6 and 7). Per paper, four agents in sequence, each in a fresh context:
  - **Write:** one agent reads the paper and its key figure images, then writes three files in `<kb dir>/claims/out/`:
    - `<citekey>.findings.jsonl`: the general findings, at the level of a Results heading or an abstract sentence. Each gives its scope, where it holds and fails, what the paper did about the other state variables (`other_states`), and its evidence ids.
    - `<citekey>.claims.jsonl`: the evidence items, each with `gid` and `role` (main, supporting or control), plus methods and interpretations, all with verbatim spans.
    - `<citekey>.page.md`: the source page.
    It runs `litwik claims check`, which also checks the general findings' structure, until all pass.
  - **Review:** a blind agent judges each claim against its span (the extract-claims rules), each general finding against its evidence (overreach, missing qualifiers, other states), and the page. It writes `<citekey>.verdicts.jsonl`, `<citekey>.gverdicts.jsonl` and `<citekey>.page-review.json`, the last listing page problems and the results and controls it found missing.
  - **Repair:** when anything was flagged, an agent fixes the flagged claims, general findings and page sentences. It adds missing results that qualify a finding, above all where an effect fails, and lists what it changed in `<citekey>.repair.json`.
  - **Recheck:** a blind agent judges what the repair changed. It writes `<citekey>.recheck-verdicts.jsonl`, `<citekey>.recheck-gverdicts.jsonl` and `<citekey>.recheck-page.json`. `import` lets these replace the reviewer's verdicts for the ids they judge.
  - **Retries:** an agent that returns nothing or an empty result (a safety-classifier stop, or a fallback model that answered something else) is retried once in a fresh agent. Work that stays unjudged stays flagged.
  - **Models:** all four stages run on Sonnet at effort medium since 2026-11-22. Sonnet never tripped the biology safeguard in the pilot, which sent about a fifth of Opus 5.5 calls to the fallback model.
  - **Limits:** the writer reads its paper's text, the claims file, its draft page, its figures and the index, writes its claims, findings and page, and runs `claims check` and `figures --list` on its own citekey; the reviewer and the recheck write only their verdict files and run nothing; the repair writes the paper's files and its repair list. Turn caps: write 150, review 100, repair 150, recheck 80 (`maxTurns` in the args changes them; `maxUsd` adds a dollar cap). There are no helper scripts any more: on 2026-11-22 two repair agents had shared `/tmp/fix.py`, and one ran the other's.
  - **Measured under litwik's harness,** 2026-11-26, three papers on a copy of the AC wiki (Sonnet, effort medium): see the log of that day.
  - **Arguments:** those of `litwik claims prepare`, plus optional `effort` and `model` per stage (`write`, `review`, `repair`, `recheck`). Calibration options: `extraReview` (`{effort, model, suffix}`: a second blind reviewer whose files take the suffix) and, per paper, `reference` (`{ref, defaultClaims, match}`: a comparison with reference groupings).
  - **Sequence:**
    1. `litwik claims prepare <citekey> ...`
    2. This workflow: `litwik flows run lean-ingest <kb dir>/claims/args.json`.
    3. `litwik claims import <citekey> ... --model <writer model> --verifier <reviewer model>`. It stores the claims (with `gid` and `role`) and the general findings (`general_findings`). A general finding is verified (`verified_findings`) when its structure checks, one of its evidence items is verified, and the reviewer or the recheck judged it supported.
    4. `litwik claims report` lists what stays flagged; `litwik claims show <citekey>` lists each general finding with its evidence.
    5. `litwik claims publish <citekey> ...` installs each page as `wiki/sources/<citekey>.md`. It refuses a page not imported since it was written, a page naming another citekey, and a source page a human has reviewed (`--force` replaces it). The old page is archived.
  - **Pilot, 2026-11-22** (five papers, writer and reviewer at effort high, before the repair step existed):
    - Cost: about $3.70 per paper (API list prices) for writing and review, against $15.40 for the extract-claims pipeline without pages.
    - Recall: every general finding of the reference groupings was found.
    - Claims: 94% accepted by the reviewer on the four papers written by Opus 5.5, 72% on the one written mostly by the fallback model.
    - Pages: 2 to 8 problems each before repair, mostly missing qualifiers.

- `link-findings.js`: links between general findings across papers (a wiki's CLAUDE.md, Ingest step 8), added 2026-11-22. Its agents run on Opus unless `model` in the args says otherwise; the script names it since 2026-11-28 (before, they took the model of the session that ran them).
  - **Input:** `litwik findings candidates <citekey> ...` pairs each verified general finding with up to `--k` (default 6) verified general findings of other papers. Candidates must share a state variable when both name one. They are ranked by how similar the statements are (the knowledge base's embedding model), with small bonuses for a shared area family and a shared state variable. A pair already linked in either direction is skipped, so each pair is judged once, from the newer paper's side.
  - **Judging:** one agent per paper, at effort medium, judges each pair from the statements, scopes, other states and quoted evidence: replicates, extends, qualifies, conflicts or unrelated. It gives a confidence and a note, and may read the cited passages. It writes `<kb dir>/findings/out/<citekey>.links.jsonl`.
  - **Arguments:** `findings candidates` writes them to `<kb dir>/findings/args.json`; a paper may give only `{citekey, pairs}`, and its input and output paths follow from `findingsRoot`.
  - **Storing:** `litwik findings import` stores the links (`finding_links`) and refuses lines naming unverified findings or invalid relations. `litwik findings show <citekey>` lists a paper's links.
- `integrate-topics.js`: integration of new papers into topic pages, added 2026-11-22. Its writer, reviewer and fixer run on Opus unless `model` in the args (`{ rewrite, review, fix }`) says otherwise; the script names it since 2026-11-28. Each topic page names the tags whose papers it covers (`topic_tags`).
  - **Routing:** `litwik topics route <citekey> ...` sends each paper's verified general findings to the pages its tags name, keeping those whose state variable, area family or text fits a page tag. It writes one input per affected page: its members so far (statement and scope only), the new candidates with up to two verbatim evidence spans each, and the links that involve a new candidate. The slim format dates from 2026-11-22. Before it, the largest page's input reached 584 KB, while 410 KB had already filled an agent's context to about 199k tokens.
  - **Arguments:** `topics route` writes them to `<kb dir>/topics/args.json`; a page may give only `{page, wikiPage, members, candidates}`, and its work files follow from `topicsRoot`.
  - **New topic pages:** `litwik topics route <every citekey> --pages <new pages>` fills new pages from papers already in the wiki, without offering the other pages the candidates they rejected before.
  - **Agents, per page, at effort medium:**
    1. Rewrite: decides which candidates belong (`<page>.members.jsonl`) and rewrites the prose from the members (`<page>.md`), keeping older claims or marking them with a Contradiction callout. It proposes new topic pages instead of creating them.
    2. Review: a blind check of each empirical sentence against the findings and their quotes, and of claims dropped from the old page.
    3. Fix: corrects whatever the review flagged.
  - **Afterwards:**
    - `litwik topics import` stores membership (`topic_members`).
    - `litwik topics publish <page> ...` installs the rewritten pages (archiving the old ones) and compiles their evidence tables.
    - `litwik topics index` regenerates the hubs' topic lists and paper tables and the root `index.md`, keeping the summaries already written there.
    - `litwik topics compile` regenerates the evidence tables alone; run it after any change to the findings.
  - Generated text sits only between `<!-- litwik:generated start: <name> -->` and `<!-- litwik:generated end -->`; nothing else on a page is touched.
  - Limits: the rewrite reads its page, its input and the papers' text, and writes the page's two work files; the review writes its review; the fix rewrites the page's work file only.
  - Tests: `tests/test_topics.py` (temp data; findings, topics and splits, 85 checks).
- `split-plan.js`: page splits (a wiki's CLAUDE.md section 6, "Decisions agents make"), added 2026-11-22. A topic page past about 10,000 words of prose or 150 evidence-table rows is split along its own sections into child pages, and the parent keeps a summary of each and a link.
  - **Blocks:** `litwik topics blocks <page>` lists what a plan may move: the exact text to quote, words and cited papers. A heading block runs to the next heading of its level or higher; a bold-lead block (a paragraph that starts with `**`) runs to the next bold lead or heading. Never moved: the page's head (title, Summary or Current verdict), Definition / scope, Evidence table, Contradictions and open questions, Related, the evidence section as a whole, and generated regions.
  - **Plan:** `{"page", "date", "children": [{"name", "type", "title", "topic_tags", "tags", "blocks", "summary", "scope", "parent_summary"}]}`. `blocks` holds exact heading lines, or the first words of bold-lead paragraphs.
  - **Agents, per page, at effort medium on the default model:** a planner reads the page, writes the plan (2 to 5 children; the parent keeps an overview) and runs `litwik topics split <plan> --dry-run` until it passes. A blind checker judges the grouping, names, tags and summaries. On problems the planner revises once and a fresh checker judges again; only approved plans are applied.
  - **Arguments:** `{pages: [{page, wikiPage, out}], date}`, plus optional `topicsRoot` and `vault` (by default the wiki litwik runs it on), and `effort`, `model` and `maxTurns` per stage (`plan`, `check`, `revise`). `out` defaults to `<kb dir>/topics/split/<page>.plan.json`. The agents read the wiki's pages, write only the plan, and run `topics blocks` and `topics split --dry-run` on their page with the litwik tool.
  - **`litwik topics split <plan> [--dry-run]`** carries out a plan, all or nothing:
    - Refuses: a block not found or found twice; a protected block; a block claimed twice or lying inside another; a child name used anywhere in the vault, or with topic members already; a tag outside the controlled vocabulary (the facets file's tag map, the status tags, and tags already on pages); a summary, scope or parent_summary citing a paper the child's blocks don't cite.
    - Each child is a new page in its type's folder: frontmatter (`sources` from its blocks, `parent: <page>`), Summary (Current verdict for a debate), scope, its blocks verbatim under the headings they had (blocks from Evidence under `## Evidence`, others under their own section, before or after the evidence table as on the parent), an empty evidence table, a pointer to the parent's Contradictions and open questions, and links to the parent and its siblings.
    - The parent loses each child's blocks. Where a child's first block was, a heading of that block's level (a bold-lead paragraph, for bold-lead blocks) gives the child's title, `parent_summary` and a link. Headings the split leaves empty are dropped; `updated` and `sources` are recomputed.
    - Members: a parent member joins a child when the child's moved text cites its paper and its finding fits the child's `topic_tags`, as routing judges it (`offered()`, with the paper's tags). It may join several children, and keeps its note. Once it has joined any child it leaves the parent; a member that fits no child stays there. So a child's `topic_tags` decide which of the page's findings it takes, as well as which new findings are routed to it.
      - Why by finding: moving members by paper alone left `primary-auditory-cortex` with 364 of its 375 evidence-table rows (its Contradictions section cites most papers) and one child at 185 rows, in a read-only trial of a four-child plan on 2026-11-22.
    - Counts: Contradiction callouts, open questions and distinct cited papers, over the parent before and over the parent and children after. If one falls, nothing is written.
    - On success: the old parent, the plan and the parent's membership (in `import` format) go to `<kb dir>/topics/archive/<stamp>/`, together with the parent's earlier integration output from `out/`, which would undo the split if imported or published. Then the pages, the membership, `compile` and the search index. Afterwards run `litwik topics index`, then `litwik lint`.
    - Routing: a child's `parent:` field keeps `topics route` from offering the parent what the child is offered or holds.
  - **Undo:** restore the archived page and delete the child pages; copy the archived members file to `out/<page>.members.jsonl`, write an empty `out/<child>.members.jsonl` for each child, and run `litwik topics import` on those pages.
  - Tests: `tests/test_topics.py`, sections 6 and 7.
- `read-scope.js`: the full-text read before the lean ingest (a wiki's CLAUDE.md, Ingest steps 4 and 5), added 2026-11-22 from the pilot's read step.
  - **Input:** per paper, the text from `litwik jats_text <citekey> --out <dir>`, its supplement file names and their text (`suppText`: `litwik batch read-args` makes it with pdftotext, antiword or the XML of a .docx, since the reader runs no program), the screeners' inclusion reason and Jev's provisional tags. Arguments: `vault`, `papers`, and optional `model` (default Sonnet), `effort` (default medium) and `maxTurns`.
  - **Agent, per paper:** reads the abstract, Methods, and enough of the Results and legends. It checks the screening decision against the full text under the wiki's scope rules, quoting the sentence that settles it. For an in-scope paper it returns the source page's full-text fields: tags, species, preparation, methods, areas, state variables, source kind and notes for the writer. It writes no files.
  - **Afterwards:** source pages for the in-scope papers get frontmatter from these fields plus bibliographic lookups (OpenAlex, PubMed); out-of-scope papers are recorded with `screened_by: fulltext`. Then `litwik build`, `claims prepare` and `lean-ingest.js`.
- `rejudge-scope.js`: the second, blind reading of papers the first full-text reader called borderline (a wiki's CLAUDE.md section 6, Borderline papers), added 2026-11-23.
  - **Input:** `vault`, `textDir` (readable text made with `litwik jats_text <citekey> --out <textDir>`) and `papers`, a list of citekeys; optional `model` (default Opus) and `effort`.
  - **Agents:** one judge per paper, which sees neither the first decision nor that it was borderline. A paper put out of scope goes to a second, independent judge: `out` when both say so, `split` when they differ. `out` excludes the paper; `in` and `split` keep it, since with the first reader's `in` the majority of three readings is in (since 2026-11-30; nothing waits for a person).
  - First run, 2026-11-23: 41 papers, 31 in and 10 out by both, $16.74.
- `reread-figures.js`: a paper read from its text alone is checked against its figures once its PDF is filed (a wiki's CLAUDE.md, Process inbox, step 2), added 2026-11-23. Around it, in this order:
  1. `litwik batch reread <name> [--keys ...]` prepares the papers that wait (`--pending` lists them): the published page as the page to correct, what is still flagged, the figure images with their PDF pages, and the spans whose wording or numbers the PDF does not have. A human-reviewed page is left out.
  2. The workflow, with `<kb>/ingest/<name>/reread-args.json`. Per paper: a reviewer (Opus) checks every item, general finding and page statement against every figure, zooming with `litwik batch zoom`; an agent corrects the record; a blind Opus check judges every change; a last agent fixes the page problems it found.
  3. `litwik batch reread-again <name>`, the workflow again with `reread2-args.json`, then `litwik batch reread-join <name>`: a further round on what the check refused. A finding verified before must not leave the topic pages because of wording added here.
  4. `litwik batch reread-check <name>` refuses a page that lost a link, a heading or text, or a change nobody rechecked. Then `litwik batch merge <name> --round fig`, `claims import` and `claims publish`.
  5. `litwik batch reread-changes <name>`, `litwik batch reread-cites <name>`, `propagate-corrections.js` with `cites-args.json` (per paper, an editor proposes the smallest edit to each topic-page line that no longer holds, and a blind checker accepts or refuses it), and `litwik batch reread-apply <name>` (`--dry-run` first).
  6. Findings verified for the first time: `litwik topics route <citekeys> --findings <file>` offers them to pages, an agent decides, and `litwik topics add <file>` stores it; `litwik findings candidates` and `link-findings.js` pair them. Append the new links to the paper's file in `<kb>/findings/out/` before `findings import`, which replaces the paper's links.
  7. `litwik topics compile`, `topics index`, `lint`, `status sync`, `litwik batch reread-done <name>`.
  - **The statement rule:** a general finding says only what its evidence's text says. What only a plot shows stays on the source page, marked "(read from Fig. 3B)" with approximate values.
  - **First run,** 2026-11-23, six papers and 36 figures: 342 of 354 claims and 61 of 71 findings verified before, all of them after; 127 edits on 30 topic pages. Opus caught every correction Sonnet's review led to and 12 more, for $1.26 a paper against $0.67. Expect $7 to $9 a paper in all.
- `remove-paper.js`, with the tool `python -m litwik.removal`: taking a paper out of the wiki when a second reader rules it out of scope (a wiki's CLAUDE.md section 6, "Decisions agents make"), added 2026-11-23. Everything that rests on the paper leaves first, and its record is excluded last, so that a removal which stops half way leaves a work that is still included and visibly incomplete. The candidates table and `raw/` are never touched. Run the tool from inside the vault, or with `--wiki <name or path>` before the command.
  - **Plan:** `plan <citekey> --reason "<why>"` reads the wiki and the database, and writes only under `<kb dir>/removal/`:
    - `<citekey>/plan.json`: the pages to edit (topic pages that cite or name it, and every other page that links to it: source pages, the overview, the reading queue), each with the sentences, table rows and callouts concerned, outside generated regions; the pages that list it in `sources` alone, and the evidence tables and lists that hold it, which need no edit; the rows that rest on it, its PDF-checklist row, and its questions in the retrieval gold set;
    - `<citekey>/in/<page>.md` and `.json`: each page as it is, and what on it concerns the paper, including what cites nobody beside a citation of it;
    - `<citekey>/args.json`, the workflow's arguments, which it prints too.
  - **Agents, per page, at effort medium on the default model:**
    1. Edit: copies the page to `out/<page>.md`, takes the paper out of the copy, and runs `check` until the page passes. Sentences and rows that rest only on the paper go; a sentence that other papers support keeps them, narrowed to what they show; the Summary, verdict, counts and `sources` follow; a Contradiction callout or an open question goes only when nothing is left of it without the paper.
    2. Check: a blind agent reads the list of changes and the page after, and judges that nothing else changed and no unsupported claim is left. It writes `review/<page>.json`.
    3. Revise: on problems the editor revises once, and a fresh checker judges again.
  - **Arguments:** those of `plan`, plus optional `effort` and `model` per stage (`edit`, `check`, `revise`). Pages a checker has approved are left out, and a page edited earlier is only checked, so the workflow can be run again after `plan`. litwik copies the page to `out/<page>.md` before the editor starts (`copyFirst`), so the editor edits it without retyping it; the editor and the checker run `removal check` on their page with the litwik tool, and write nothing else.
  - **`check <citekey> [--pages <page> ...]`** compares each edited page with the page it was made from. It fails on:
    - a link to the paper, or on a topic page, the overview or a synthesis its name, its citekey or a figure of it;
    - any frontmatter change but `sources` without the paper, `updated` and `status/` tags;
    - another paper no longer cited, or newly cited; a Contradiction callout or open question that does not name the paper lost, changed or added; a generated region changed; a heading lost or emptied; callouts run together;
    - a page that changed since the plan.

    It writes what changed, sentence by sentence, to `diff/<page>.txt`, and notes what a checker should look at: sentences changed or added beyond the paper's own, uncited sentences left beside a citation of it, its author's surname without a year. Run on the whole plan, it ends with a line on the blind checks: how many of the edited pages are approved as they stand, and which `apply` would refuse.
  - **`apply <citekey> --reason "<why>" [--dry-run]`**, with the human's OK. It refuses, and changes nothing:
    - when the check fails;
    - when the plan is stale: a page, the source page or a row changed, or another page cites the paper now. `plan` again keeps the edits whose pages did not change;
    - unless `--force`: when a page concerned is human-reviewed, a checker did not approve a page, no checker's verdict covers a page as it stands (`review/<page>.json` is missing, can't be read, or is older than the edited page; until 2026-11-28 `apply` only noted this), an integration of one of the pages has not been published, or no candidates row carries the citekey (`litwik status sync` first). A forced run names the pages it let through without an approval, in what it prints and in the archive's manifest (`unapproved`).

    Then it archives every file it will change and every row it will delete (as JSON) to `<kb dir>/removal/<citekey>/<stamp>/`, and takes five steps, each recorded in `progress.json`:
    1. pages: the edited pages replace the wiki's, with the current generated regions and the pages' own line endings;
    2. links: its topic memberships and its finding links on either side are dropped, the evidence tables compiled, and the pages' earlier integration output set aside, since publishing it again would bring the paper back;
    3. rows: its claims, general findings and index rows (`build.remove_paper`), and the citation edges to it;
    4. source: its source page (archived), and its row and the count in `wiki/pdf-checklist.md`;
    5. finish: the hubs, `index.md` (a line that was a page's own summary follows the page) and the wiki's search index. It ends by looking for anything left of the paper, in pages, tables, citation edges, embeddings and the search index, and prints what it found (exit code 1 when something is left).

    What remains is printed: `litwik discover import <stamp>/decision-exclude.jsonl`, which records the exclusion, then `litwik status sync`, `litwik lint`, the log entry and the digest.
  - **A run that stopped** goes on where it stopped when `apply` is run again, unless something it rests on has changed since. `status [<citekey> ...]` lists what is planned, half done, removed or undone (exit code 1 while anything is half done). `litwik status` alone can't tell a half-done removal from a work that is not in the wiki yet.
  - **`undo <citekey> [--dry-run]`** puts the pages, the checklist row and the rows back from the latest archive, byte for byte, makes the index rows again with `litwik build <citekey>` (`--no-build` leaves that for later), and compiles. The claims and general findings come back with the verdicts they had, also where the build's span check, which may be stricter than when they were imported, would flag them. When the exclusion was recorded it writes the decision that includes the work again. It refuses when the paper has come back another way, and when an edited page has changed since: `--keep-changed` leaves such pages as they are, `--force` puts the archived ones over them and keeps the present ones in the archive.
  - **One paper at a time:** an applied removal changes pages that another planned paper shares, which then has to be planned, and edited there, again. And not while an integration is between `litwik topics route` and `litwik topics publish`: its pages are written from the pages with the paper.
  - **Trials, 2026-11-23,** on a copy of the AC wiki and its database:
    - Agents: an editor took a paper out of a 20 KB page with nothing left to fix (210,000 tokens), and a blind checker found both errors planted in the result (174,000 tokens). No larger page has been tried.
    - The tool, with a script in place of the editors, on 99 papers picked at random, some of them twice (on up to 27 pages each): the check passed the script's pages in 85 of 112 removals. These were applied and undone, 31 of them after the run had been stopped or broken off at a random step, and no file and no row was different afterwards. A plan takes 1 to 4 seconds, an apply 3 to 7 (embedding the changed pages for the search index aside).
    - With no model to be had (the graphics card in use), the paper's own page still leaves the search at once, and the pages whose sections wait for `litwik wikiindex` are named.
  - Tests: `tests/test_removal_tool.py` (the tool, and fetching a paper that comes back over its own files; temp data) and `tests/test_removal.py` (what `discover import`, `status` and `batch` make of a removed paper).
- `remove-papers-by-page.js`, with the tool `python -m litwik.removal_set`: taking a set of papers out of the wiki together, each page edited once for all of them, added 2026-11-26. `remove-paper.js` edits every page that cites its one paper, so a set that shares pages (the AC wiki's 75 papers out of focus, on 37 topic pages, 31 of them on one page) would have the same pages edited up to 31 times over. The order and the functions are `removal.py`'s: everything that rests on the papers leaves first and their records are excluded last, and the candidates table and `raw/` are never touched. Run the tool from inside the vault, or with `--wiki <name or path>` before the command.
  - **Plan:** `plan <name> (--out-of-focus | --keys <file>) --reason "<why>"` reads the wiki and the database, and writes only under `<kb dir>/removal/sets/<name>/`. It always covers the whole set.
    - The set: with `--out-of-focus`, the wiki's papers that `ties.judge` puts out of focus (the papers under `focus.keep` in the scope file stay), and with `--within <file>` as well, only those of them that the file lists (the human's approval): one out of focus that the file does not list is named and waits, and one it lists that is in focus again stays; with `--keys`, the citekeys a file lists, one to a line or as JSON. A paper with no source page is left out and named, so a plan made again after some of the papers have left by `litwik.removal` covers the rest.
    - `plan.json`: each paper with its rows, its record and its citation ties; each page that cites or names any of them, with the places (sentences, table rows, callout sentences), the leaving papers on it and its evidence rows that go, out of how many; the pages that list them in `sources` alone, and the evidence tables and lists that hold them, which need no edit.
    - The pages that lose half or more of their evidence rows are printed apart (`--nearly 0.5`). Whether such a page is retired is the human's to say: the tool only edits it.
    - `in/<page>.md` and `.json`: each page as it is, and what on it concerns the leaving papers: the papers with their findings on the page, the places, the callouts, and what cites nobody beside a citation of one of them.
    - `args.json`, the workflow's arguments: short, with forward slashes only, so that it can be pasted into a tool call. The pages' paths are derived in the script.
  - **Agents, per page:** an editor (Sonnet, effort medium), a blind checker (Opus) and, on problems, one revision with a fresh check, as in `remove-paper.js`. The editor takes out what rests only on leaving papers, narrows a sentence that staying papers support too to what they show, and keeps every citation of a staying paper and every callout and open question that does not rest on a leaving paper alone. Generated regions are never edited. Pages are read by sections (`reading: 'whole'` reads all the prose).
  - **Arguments:** the contents of `args.json`, plus, as wanted: `only: ['<page>', ...]` to run it on some pages of the set and no others (for measuring one page), `model` and `effort` per stage (`edit`, `check`, `revise`), `reading`. A workflow script has no file access: the agents read `in/` and write `out/<page>.md` and `review/<page>.json`. Pages a checker has approved are left out of `args.json` by the next `plan`, and a page edited earlier is only checked.
  - **`check <name> [--pages <page> ...]`** compares each edited page with the page it was made from, with `removal.py`'s checks for all the leaving papers at once. It fails on:
    - a link to a leaving paper, or on a topic page, the overview or a synthesis its name, its citekey or a figure of it;
    - a citation of a staying paper lost from a sentence that names no leaving paper and still stands; a staying paper no longer cited at all, or one newly cited. Such a sentence that went whole with its citations is only noted, for the checker to judge whether it rested on a leaving paper (a comparison with one, a *Wiki note:* on one, a "This ..." that goes on with its result: the editor is told to take those out). On pupillometry, 2026-11-26, five such deletions failed the check while it counted them as errors;
    - any frontmatter change but `sources` without the leaving papers, `updated` and `status/` tags; a Contradiction callout or open question that names none of them lost, changed or added; a generated region changed; a heading lost or emptied; callouts run together;
    - a page that changed since the plan.

    It writes what changed, sentence by sentence, to `diff/<page>.txt`, and notes what a checker should look at: sentences changed or added beyond the leaving papers' own, staying papers cited less often where a leaving paper was named, uncited sentences left beside a citation of one. Run on the whole plan, it ends with a line on the blind checks: how many of the edited pages are approved as they stand, and which `apply` would refuse.
  - **`apply <name> [--dry-run]`**, with the human's OK. It refuses, and changes nothing, when the check fails; when the plan is stale (a page, a source page or a row changed; another page cites one of the papers now; a paper of an `--out-of-focus` set is in focus again; one of the papers is half way through a removal of its own); and, unless `--force`, when a page concerned is human-reviewed, a checker did not approve a page, no checker's verdict covers a page as it stands (as for `removal.py`: `review/<page>.json` missing, unreadable, or older than the edited page), an integration of one of the pages has not been published, or a paper has no candidates row. Then it archives every file it will change and every row it will delete to `<kb dir>/removal/sets/<name>/<stamp>/`, and takes `removal.py`'s five steps for the whole set: pages; links (memberships and finding links, the tables compiled once); rows (paper by paper, each one recorded); source (the source pages and the checklist rows); finish (hubs, `index.md`, the search index, and a look at every place a trace could be left). It writes ONE decisions file, `<stamp>/decision-exclude.jsonl`, a line per work with the reason and the work's ties. `screened_by` is `fulltext-focus` for a set chosen by focus and `fulltext` otherwise: `litwik discover import` changes a work that carries a citekey only on a decision whose `screened_by` begins with `fulltext`, and only once its source page is gone.
  - **A run that stopped** goes on where it stopped when `apply` is run again, also among the papers of the third step. `status [<name> ...]` says how far it got (exit code 1 while anything is half done).
  - **`undo <name> [--dry-run] [--no-build]`** puts the pages, the source pages, the checklist rows and the rows back from the latest archive: every paper's claims and general findings first, then the finding links, so that a link between two papers of the set finds both ends. The index rows are made again by `litwik build <citekey>` for each paper, which needs the embedding model; `--no-build` leaves that for later and names the papers. `--keep-changed` and `--force` are `removal.py`'s. When the exclusions were recorded it writes `decision-include.jsonl`.
  - **Not while** an integration is between `litwik topics route` and `litwik topics publish`, and not mixed with `litwik.removal` on the same papers: after one of them has left on its own, plan the set again.
  - **Trial, 2026-11-26,** on a copy of the AC wiki and its database (`tests/trial_removal_set.py`; no model loaded, so undo ran with `--no-build`), with a script in place of the editors (`tests/removal_set_script.py`: it drops what cites only leaving papers and unlinks them elsewhere, and does not reword):
    - The plan of the 75 papers out of focus took 40 seconds: 37 topic pages, 1,091 places. Nothing in the wiki or the database changed.
    - The check passed the script's pages on 29 of the 37. On the other eight it left a paper's name, without a link, in a sentence that staying papers support: that takes rewording. The trial went on with the 35 papers that are on none of those eight (22 pages, 399 places).
    - Applied with a stop after every step and one among the papers, and gone on with each time: 72 files and 17,292 rows archived, 440 memberships and 2,117 finding links dropped, 35 papers' index rows (3,108 passages), 218 citation edges and 16 checklist rows gone, nothing left behind, one decisions file of 35 lines, which `litwik discover import` recorded. The search index, which waits for the model, was named as behind.
    - Undone, and then applied up to each of six stopping points and undone from there: each time every file of the wiki was the same byte for byte, and every row of the content tables (the papers' index rows aside, which need the build). A plan takes 20 to 40 seconds, an apply about 90 (40 of them the checks before the archive), an undo 35 to 40.
    - No agent has run it yet: the cost of one page (`pupillometry`) is to be measured before any further page.
  - **Trial again, 2026-11-28,** after `apply` began to refuse a page without an approval. The script approves each of its pages in place of the blind checkers (`approve_all`: it judges nothing). The two papers then out of focus, on 10 topic pages (39 places): a plan took 2 seconds and an apply 3 to 4; after the undo, and after each of six rounds applied up to a stopping point and undone, every file and every content row was as at the start.
  - Tests: `tests/test_removal_set.py` (a temp wiki of eight papers, three of which leave; 102 checks).

## Weekly run (scheduled, since 2026-11-22)

A Claude desktop scheduled task, `ac-wiki-weekly`, runs this every Sunday at 07:00 Pacific, after the weekly allowance resets, in a fresh session working in the vault. The human can also start it by hand ("Run now", or by asking for the weekly run).
- It replaced `ac-wiki-weekly-run` on 2026-11-29, when the vault moved to another folder.
- A desktop task runs in the folder of the session that created it, and no tool changes that folder. Moving the vault therefore means re-creating the task from a session in the new folder.
- A task keeps its creator's permission mode only when it is created in a turn typed in the desktop app. Otherwise the human sets the mode by editing the task in the app. It follows the vault's `CLAUDE.md`, above all section 6:
- Ingest;
- Decisions agents make;
- the spending limit.

Paths: `<kb>` is the wiki's kb dir (its knowledge-base folder; `litwik wiki` shows it); run litwik as `python -X utf8 -m litwik <tool>` with litwik's own Python, from inside the vault (with the downloaded launcher, `litwik <tool>`). The vault's CLAUDE.md (section 1, "Running the tools") gives both for this machine. **Every workflow below is run with `litwik flows run <name> <args.json> --weekly --allowance-now <the week's total use, from get_usage>`, in the background, and waited for; never with the Workflow tool.** A run refused by the gate (exit 3) ends the batch there; a paused one (exit 4) is recorded as stopped at the plan's limit.

**0. Limits and status.**
1. `litwik runs show --json` gives:
   - the limits (`weekly_cap_percent`, `total_ceiling_percent`, `weekly_cost_cap_usd`, `paused`);
   - the wiki's spending so far this week, and measured points and dollars per paper;
   - whether discovery is due, and the last status.
   If the command is missing, read `[runs]` and `[discovery]` in `wiki.toml`, with defaults 50, 90, 0, false and every 4 weeks.
2. If `paused`, record the run as paused and stop.
3. Read the plan's usage (the `get_usage` tool): the week's total percent.
   - **Budget in points** = the smaller of (cap − the wiki's use this week) and (ceiling − the total).
   - Below 5 points, record the run as stopped and stop.
4. Ask the gate first: `litwik runs gate --weekly --allowance-now <total>`. Only when it says yes, record the run as running (`litwik runs record <file>`; fields in `runs.py`). Exit 3:
   - `litwik is reading papers into this wiki`: stop, and record nothing, since a record would take the place of that run's status;
   - else the week's cap or the ceiling leaves no room: record the run as stopped and stop.
   - **litwik now reads papers by itself** (`litwik pages run`), each week while `litwik service` runs, for every wiki that builds pages, under its own cap (`[schedule] pages_cap_usd`). It leaves a wiki alone for 14 days after a run recorded here, so a wiki needs only one of the two. `paused` stops both.
   - **Billed calls** (the decision model) have their own limit, a month's dollars for every wiki on this computer: `python -m litwik.spend --json`. `litwik facets ask` and `litwik dedupe score` keep to it by themselves: at the limit they do what fits, exit 0 and print a last line `spend: {"done", "left", "left_usd", "limit_reached", ...}`. Read that line after each, and put what was left, and what it would cost, in the digest. Never raise the limit: it is the human's.
5. Read `get_usage` again after every workflow, and record it as that step's `allowance_after`, with the step's `cost_usd` (`litwik batch cost` on the run's folder), through `litwik runs record`: the gate counts the running run by its latest step and its steps' costs. Never start a step whose estimate would cross the budget. Stop and say so in the digest; the human is asked before the wiki goes past its cap. `litwik batch select` and `litwik flows run --weekly` ask the gate themselves.

**1. Discovery, when due.** Not yet automated: until it is, record "discovery due" in the digest and skip it.

**Papers indexed ahead of the wiki**, when the vault's CLAUDE.md describes them and `litwik ahead status` shows the wiki has them (skip this otherwise): after discovery and `litwik dedupe`, or in their place when discovery is not due, `litwik ahead fetch`, `litwik ahead fetch --pdf` (the open PDFs of works PMC gives no XML for; a few minutes), `litwik ahead index`, `litwik ahead tidy`, then `litwik calibrate` and `litwik eval --md` as in step 3.6. No agents and no Drive space: the text goes to `<kb>/fulltext/`. Finish it before the batch's own build (one GPU job at a time). A paper indexed this way has no source page, and `batch select` still picks it.

**2. Backlog**, under "Decisions agents make" (CLAUDE.md section 6), each decision checked by a blind second agent:
- **Page proposals** waiting in `<kb>/topics/proposals.jsonl`:
  - a proposal becomes a page when at least 8 verified findings from at least 3 papers have no adequate home; at most 5 a run;
  - make the page's skeleton (frontmatter with `topic_tags`, Summary, scope), then `litwik topics route <every citekey> --pages <new pages>`, `integrate-topics.js`, import and publish.
- **Focus (AC, 2026-11-24):** the human narrowed the scope to the auditory system and what the auditory literature is tied to (CLAUDE.md section 6, Focus). On 2026-11-26 they approved taking the wiki's papers that are out of focus out of it, and with them the works out of focus out of the in-scope list and the search (the approved set removal, below). Until that is applied: make no new page and no split for other senses (`primary-visual-cortex` among them), re-read no paper out of focus, and record no exclusions for works out of focus but through the steps below.
- **Splits:** pages past about 10,000 words or 150 evidence rows. Use the split tooling if present (`litwik topics split`); otherwise list them in the digest.
- **Approved removals, first:** `<kb>/removal/approved-*.json` lists papers the human has decided to take out, with the human's words and a reason for each. Only these, one paper at a time, before this run's batch is integrated:
  1. `litwik removal plan <citekey> --reason "<its reason>"`;
  2. `remove-paper.js` with the plan's `args.json` plus `reading: 'sections'` and `model: { edit: 'sonnet', check: 'opus', revise: 'sonnet' }`, when the plan has pages to edit;
  3. `litwik removal check <citekey>`, then `litwik removal apply <citekey> --reason "<its reason>"`. Stop at that paper, and say so, if the check fails, a checker disapproves, or `apply` refuses a page that no checker's verdict covers: never `--force`;
  4. `litwik discover import <stamp>/decision-exclude.jsonl`, as `apply` prints. Where the paper's entry has `afterwards`, import that decisions file next (a review stays listed and searchable).

  After the last one: `litwik dedupe apply`, `litwik status sync`, `litwik lint`, a log entry with the archives, and the file moved to `<kb>/removal/done/`.
- **Approved set removal, after the approved removals above and before the batch is integrated:** `<kb>/removal/approved-sets/*.json` holds the human's words, a reason and the citekeys they approved (the first, of 2026-11-26: the 69 papers out of focus). Each page is edited once for all of them (`removal_set.py`, above):
  1. `python -m litwik.ties collect`, then `python -m litwik.removal_set plan out-of-focus-<run date> --out-of-focus --within <the file> --reason "<its reason>"`. Only the papers the file lists that are still out of focus are in the set: one out of focus that it does not list waits for the human, and one it lists that is in focus again stays. Put both lists in the digest, with the pages the plan names as nearly emptied. None of them is retired: the human kept `olfactory-sniffing-and-state`, which loses all its rows, on 2026-11-26, and it is edited like any page.
  2. `litwik flows run remove-papers-by-page <the plan's args.json>` (its defaults: Sonnet editor, Opus checker, effort medium, read by sections). Measured on 2026-11-26: $2.13 for pupillometry, about $40-65 for the 37 pages. Read `get_usage` before and after.
  3. `python -m litwik.removal_set check <name>`. Pages the checker did not approve: `plan` again with the same arguments, then the workflow once more (approved pages are left out, and an edited page is only checked). If a page is still not approved or the check fails, stop here: no `apply`, and the question goes to the human. Never `--force`.
  4. `python -m litwik.removal_set apply <name>`, then `litwik discover import <stamp>/decision-exclude.jsonl`, as `apply` prints.
  5. The works out of focus that are not in the wiki: `python -m litwik.ties exclusions`, then `litwik discover import <the file it writes>`. Then `litwik ahead tidy`: they leave the search.
  6. Gold questions on papers that left both the wiki and the search can only miss. Move them from `config/gold.jsonl` to `config/gold-retired.jsonl` (keep each file's line endings) before `litwik calibrate` and `litwik eval --md`, and give their number in the digest.
  7. `litwik dedupe apply`, `litwik status sync`, `litwik lint`, a log entry (papers, pages, the archive, the cost), and the file moved to `<kb>/removal/done/`.
- **Approved claim repairs, before any re-read, build or import of those papers** (each of these flags what has not been repaired): `<kb>/claims/approved-repair-*.json` lists verified claims the human has decided to have repaired, with the human's words. The claims were accepted before a rule of the span check that they would not pass today.
  1. `litwik claims stale <its papers>` must list the file's claims or fewer. Any other is left out, and named in the digest.
  2. `litwik batch repair <its batch> --round <its round> --stale --keys <its papers>` writes the round's files and the workflow's args, after archiving what the round will change (`<kb>/claims/archive/repair-<round>-<stamp>/`).
  3. `lean-ingest.js` with `<kb>/ingest/<batch>/repair-<round>-args.json`: it starts at its repair step, and a blind agent rechecks what changed. A paper the workflow returns as incomplete is run again, and not imported until it is complete.
  4. `litwik batch merge <batch> --round <round>`, then `litwik claims import <papers> --model claude-sonnet-5-5 --verifier claude-sonnet-5-5` and `litwik claims publish <papers>`.
  5. `litwik claims stale <papers>` must then list none. What the recheck did not accept is flagged by the import and stands on its paper's page.
  6. Where a claim's text or a number changed (compare with the archive), or a general finding is no longer verified, check the topic pages that cite the paper. Then `litwik topics compile`, `litwik status sync`, `litwik lint`, a log entry (repaired, flagged, changed numbers), and the file moved to `<kb>/claims/done/`.
- **Re-reads:** `litwik batch reread <name> --pending` lists the papers whose PDF has been filed since they were read. Re-read them with `reread-figures.js` (above), the ones cited on most topic pages first, at most 10 a run unless the human says otherwise ($7 to $9 a paper).
- **Conflict links:** `litwik findings conflicts` lists those nobody has checked. Read both papers' quoted evidence and record each with `litwik findings check <link> confirmed` or the relation it should have had; only confirmed ones go to debate pages. 13 of the first 21 held.
- **Borderline papers:** since 2026-11-29 they get their second reading before they are ingested (step 3.5). Nothing is held for a person (since 2026-11-30): the majority of the three readings decides, and the digest lists the borderline papers with the way they went. The exclusion of a paper that is already in the wiki is planned here, and never applied by the run: `python -X utf8 -m litwik.removal plan <citekey> --reason "<why it is out of scope>"` (litwik's Python, from inside the vault), which changes nothing in the wiki or the database. List the paper in the digest for the human, with the reason and what the plan prints (the pages that cite it and the rows that rest on it). Leave the `remove-paper.js` workflow and `apply` (above) for after the human's yes: the batch's integration rewrites most topic pages, so pages edited now would be stale by the end of the run.
Anything without tooling yet is listed in the digest, not improvised.

**3. The batch**, sized to the budget left (about 0.37 points a paper with linking and integration; `runs show` gives the measured figure). The batch name is the next number after the folders in `<kb>/ingest/`.
1. When the wiki has a focus (`focus` in its scope file): `python -m litwik.ties collect` (the reference lists of the works in scope, from OpenAlex, 100 a request), then `python -m litwik.ties report` for the digest. Then `litwik batch select <n> --n <papers> --weekly --allowance-now <total>`: the user's queue, new papers, then the rest by priority, passing over works out of focus. It hands out no batch past the cap (or while the scheduled run is paused), and no more papers than the caps leave.
2. `litwik batch meta <n>`, then check the lines it flags; an eLife version DOI is expected.
3. `litwik batch keys <n>`, then `litwik batch fetch <n>`. Exit code 2 means the vault's drive has no room for the batch: end the batch there, do the rest of the run, and tell the human.
4. `litwik batch read-args <n>`, then `read-scope.js` with `<kb>/ingest/<n>/read-args.json`. Save its results list as `<kb>/ingest/<n>/read-results.json`.
5. `litwik batch drafts <n> <kb>/ingest/<n>/read-results.json`. It writes frontmatter, records exclusions and writes `keys-in.txt`. A paper whose full text is a review or commentary (`source_kind`) stays in scope, with that kind, and is not read into the wiki (the human's rule of 2026-11-25), unless the human queued it. Papers the reader calls borderline wait: run `litwik flows run rejudge-scope <kb>/ingest/<n>/rejudge-args.json --weekly --allowance-now <total> --out <kb>/ingest/<n>/rejudge-results.json`, and run `drafts` again. Two judges against a paper exclude it; otherwise the majority of the three readings keeps it, whatever the confidence (the human, 2026-11-30: nothing waits for a person); a paper the human queued is not judged again.
6. `litwik batch build <n>`, then `litwik calibrate`, then `litwik eval --md`, its output saved as `<kb>/ingest/<n>/eval.md`.
   - The build's "not searched, not the paper's own text" lines name the supplements and sections it took for reviews, replies or forms (litwik README, "What is searched"). One that looks like the paper's own goes in the digest: what is marked is read by its ID, and no search or claim extraction sees it.
   - `calibrate` moves the cutoff below which a statement counts as not covered, which rises as the corpus grows (about two minutes). It prints the statements of `config/calibration.json` that are listed as not covered and lie close to a passage by now: read the passage, and replace the statement when the corpus covers it. When its line says `"separated": false`, the digest says so (the cutoff then follows the covered statements alone); the old cutoff and the new one go in the digest either way.
   - The gold set measures whether the search still finds what it found before the batch. `--md` prints the scores as a table with the change since the last run.
   - The table goes in the digest. When hit@10 or paper@10 over all questions has fallen by more than 0.03, or the median query takes more than 2,000 ms, the digest opens with that, and with what `litwik eval --misses` lists.
   - A `note:` line says that part of the corpus is not indexed (passages without vectors, papers missing from the paper index): run the command it names and measure again before reporting. Or it names questions left out because their paper has left the wiki: nothing to do.
7. The lean ingest:
   - `litwik claims prepare <keys-in>`;
   - `lean-ingest.js` with `<kb>/claims/args.json`;
   - `litwik claims import <keys-in> --model claude-sonnet-5-5 --verifier claude-sonnet-5-5`;
   - `litwik claims publish <keys-in>`;
   - `litwik status sync`, which writes where every work stands to the database and fills in missing citekeys (it never moves or clears one);
   - `litwik ahead tidy`, when the wiki indexes papers ahead: it drops the stored text of the papers this batch has taken in.
8. The repair round:
   - `litwik batch repair <n> --round r2`;
   - `lean-ingest.js` with `<kb>/ingest/<n>/repair-r2-args.json`, which the first command writes (it starts the workflow at its repair step);
   - `litwik batch merge <n> --round r2`, then `claims import` and `claims publish` for those papers, and `litwik status sync` again.
9. Linking: `litwik findings candidates <keys-in>`, then `link-findings.js`, then `litwik findings import <keys-in>`.
10. Integration:
    - `litwik topics route <keys-in>`, then `integrate-topics.js`.
    - Check each rewritten page against the current one: no fewer words, Contradiction callouts or open questions, no lost heading, same `type`. Fix or leave out a page that fails, and say so.
    - `litwik topics import <pages>`, `litwik topics publish <pages>`, then `litwik topics compile`, `litwik topics index` and `litwik lint`.
    - Append the integration's page proposals to `<kb>/topics/proposals.jsonl`.
11. `litwik batch checklist <n>` adds the text-only papers to the PDF checklist. If `raw/inbox/` holds PDFs, run `litwik pdfs file`.
12. `litwik batch cost <workflow transcript folders>` gives the list-price cost of each workflow run.

**4. Wrap up.**
- Write the digest, `discovery/digest-<date>-batch<n>.md`, using batch 2's as the model. It covers outcome, exclusions, links and conflicts, integration, the search scores (`eval.md`, step 6), decisions made, cost and allowance, and anything stopped or skipped.
- Add one `log.md` entry.
- `litwik runs record <file> --final`.
- Send a one-line PushNotification with what changed and anything needing the human.

**Failures.** A step that fails twice stops the run: record `failed` with the step and its error, write what was done in the digest, and notify. Unverified claims never reach topic pages, whatever fails.

**Screening** (`litwik.screen`, since 2026-11-24; no prefilter, no cut to choose, no calibration sample: the user's decision of that day). The wiki's decision model settles it: `litwik facets ask --set screen --sample pool` (billed), then `python -m litwik.screen accept`, which takes in what it gives 0.5 or more and parks the rest. A wiki's papers are judged again when they are read in full. AC was screened with agents, and stays so until the human says otherwise.

After the in-scope question is reworded, the decision model is changed or the cut is raised (an update in the app does this by itself): `litwik facets ask --set screen --sample model` (billed), then `python -m litwik.screen rejudge`. A work in scope on the model's word alone goes by the best of its records' new answers, and below the cut it is parked with all its records. What agents, a person or the full text decided stays. `ties apply` parks by work in the same way: a record left in scope would bring the others back when duplicates are next merged.

**The optional re-read, from the likeliest down:**
1. Every undecided candidate has its probability, as above.
2. `litwik flows run screen-adjudicate` with `loop: { maxPapers? }` in place of batches, and the other arguments as below (decisions go to `<kb>/decisions`). The script itself runs `litwik screen next --json --go-on` (a command litwik lets a script run, never an agent), which imports what was decided and names the next batch files; screening agents read them; and so on until it says `done`. It can stop anywhere: the next run goes on from what the database holds. A paper an agent leaves out is handed out again, three times at most.
3. `python -m litwik.screen status` gives the digest's numbers: the blocks read and their share in scope, what was found, what the check says was missed.

- **The rule.** The new candidates are read from the highest probability down, in blocks of 1% of them (at least 200). After two blocks in a row with under 5% in scope, reading stops; a random 2% of the rest (at least 300) is read; if that says more than a tenth of the in-scope papers would be missed, reading goes on until it does not. Where it stopped is the wiki's floor, and later rounds read no further down, but for a 2% sample. A reworded in-scope question or another decision model starts over.
- **On AC's decisions of 2026-11-20** (83,123 candidates, run through the module itself): 23,268 read and 1,198 checked, 91.6% of the in-scope papers found; the calibrated 0.25 cut read 24,263 and 1,251 and found 91.9%. On random pools of 6,785 of them: 91 to 94%, with 2,100 to 2,500 read. With a model that ranks at random, 103 of 122 found where the dry rule alone stopped at 6, at the price of reading most of the pool.
- **AC, once, before its next discovery round:** `python -m litwik.screen adopt` takes its 0.25 cut as the floor and the sample below it as the check.
- Tests: `tests/test_screen.py`.

**Calibration sequence** (snowball rounds; for measuring the screening, not part of a build since 2026-11-24):
1. `snowball.py rank`
2. `snowball.py sample --prefix calib`, which writes the batches `calib-NNN`.
3. `dual-screen.js`, with `outDir` set to `<kb dir>/calib`.
4. `snowball.py merge --prefix calib`. Agreements go to `decisions/calib-NNN.jsonl`; conflicts go to the batches `calibx-NNN`.
5. `adjudicate.js` on the `calibx-NNN` batches.
6. `discover.py import` with both sets of files.
7. `snowball.py calib --prefix calib`, which writes `discovery/calib-report.md`.
8. `snowball.py rank` again. The cut must now also keep the target share of the sample's in-scope papers.

**`args` shape:**
`{ scopeFile, decisionsDir, model, themes: [...], batches: [{ name, file, n }] }`

**How batches go in and out:**
- Batches are written by `litwik discover batches [--size 100] [--prefix r1] [--borderline]`.
- Decisions are read back by `litwik discover import`, which reads first-pass files, then `-adjudicated` files.

**Theme labels used in round 1:**
- reward-learning
- expectation-prediction
- attention
- neuromodulation
- movement-locomotion
- arousal-pupil
- sleep-anesthesia
- subcortical-auditory
- self-generated-sound
- somatosensory-active
- visual-active
- context-rules
- engagement
- interneurons-circuits
- olfactory-active
- brainwide-movement
- methods-state-measurement

`litwik flows` runs these scripts on whichever route the wiki's builder seat names: Claude Code on the user's own sign-in, a model reached with a key (billed by use, held to the month's limit; a model whose price is not known is not asked), or a model on this computer.

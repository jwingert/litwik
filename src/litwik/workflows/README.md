# Screening workflows (Claude Code path)

Claude Code `Workflow` scripts used for round-1 screening on 2026-11-18. Run them with the Workflow tool and `scriptPath` pointing at this folder. They hold the screening prompts, so keep them under version control with the rest of the code.

- `screen.js`: first pass. One agent per batch of about 100 candidates decides include, exclude or borderline, with a one-sentence reason. The model comes from `args.model`; round 1 used Sonnet.
- `adjudicate.js`: second pass on candidates the first pass didn't settle, using the default model. That covers borderlines and, since 2026-11-18, disagreements between two screeners. Every candidate ends as include or exclude. `args.tag` sets `screened_by`; it defaults to `screen-2`.
- `screen-adjudicate.js`: the screening run used since 2026-11-20. It screens each batch with the round-1 prompt, then hands that batch's borderline cases to a second-pass adjudicator. Batches move through independently, so none waits for the others.
  - Output: `<batch>.jsonl` and `<batch>-adjudicated.jsonl`, both read by `discover.py import`.
  - Arguments: either a list of batches, or `batchDir`, `prefix`, `count`, `size` and `lastN`.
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
  - The Workflow tool accepts only script paths it issued, so launch this file by passing it inline as `script`, or by the session copy's path.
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

**Calibration sequence** (snowball rounds):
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

This is the Claude Code route. A provider-neutral runner is planned that calls the Anthropic API, OpenRouter or a local model directly. When it lands, these prompts and their output schema move into its task specs, and this folder becomes one way among several to run them.

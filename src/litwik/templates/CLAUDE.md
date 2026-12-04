# {{title}}: schema and operating manual

This folder is an **LLM-maintained research wiki** (after Karpathy's "LLM Wiki" pattern) on:

> **{{topic}}**

You (the LLM agent) write and maintain everything under `wiki/`, plus `index.md` and `log.md`. The human curates
sources, asks questions, decides emphasis, and reviews. This file is the contract. Re-read it at the start of every
session. When a convention here stops working, propose a change to the human, then edit this file and log it.

This manual was written by `litwik` when the wiki was created ({{date}}). It is a starting point: sections 4 and 6
in particular should be made specific to this topic as the wiki grows.

---

## 1. Layout

```
{{folder}}/
├── CLAUDE.md          # this schema (human + LLM co-own it)
├── index.md           # catalog of every wiki page; read this FIRST for any query
├── log.md             # append-only timeline of ingests, queries, lints, schema changes
├── raw/               # IMMUTABLE source material; read, never edit
│   ├── inbox/         # the human drops new PDFs here (unprocessed)
│   ├── papers/        # processed papers, named <citekey>.pdf / .xml
│   ├── notes/         # the human's own notes
│   └── assets/        # figure images: assets/<citekey>/<citekey>-fig<N>.jpg
├── wiki/              # LLM-owned compiled knowledge
│   ├── overview.md        # the evolving big-picture synthesis
│   ├── reading-queue.md   # candidate sources not yet ingested
│   ├── pdf-checklist.md   # ingested sources still missing a local PDF or figures
│   ├── sources/       # one page per ingested source
│   ├── concepts/      # phenomena and ideas
│   ├── methods/       # measurement and analysis approaches
│   ├── debates/       # contested claims with evidence for / against and a current verdict
│   └── syntheses/     # filed answers to questions, comparison tables, timelines
├── discovery/         # audit record of every candidate, decision and reason
├── wiki.toml          # this wiki's settings for the litwik tools
└── config/            # topic content the tools read, named in wiki.toml
    ├── scope.json     # scope rules and discovery queries
    ├── facets.json    # decision-model questions, sets and tag map
    ├── gold.jsonl     # retrieval gold set
    ├── pairs.json     # decision-model question for duplicate pairs
    └── calibration.json  # statements the corpus covers and does not cover
```

The knowledge base (search index, candidates, embeddings) is derived data. It lives outside this folder, in
`{{kb_dir}}`, and can be rebuilt from this folder with `litwik build`.

**Running the tools.** Every tool is `litwik <tool> [arguments]`, run from inside this folder; from anywhere else,
`litwik --wiki {{name}} <tool>`. `litwik` alone lists the tools. The app (`litwik service --open`) shows the wiki,
the library and the Build screens, where scope, questions, tags and models are edited.

Rules:
- `raw/` is the source of truth. Never edit the content of raw files or overwrite them. Files are added by moving
  them from `raw/inbox/` to `raw/papers/<citekey>.<ext>` or by `litwik fetch_paper`.
- Every file under `wiki/` has YAML frontmatter (section 3).
- Filenames are lowercase kebab-case and unique across the whole folder, so `[[wikilinks]]` resolve without paths.

## 2. Linking and citation

- Link pages with wikilinks: `[[citekey]]` or `[[citekey|Author et al. 2020]]`.
- **Every empirical claim on a concept, method, debate, synthesis or overview page cites at least one source
  page**, inline at the end of the sentence.
- Claims without a source page get the marker `(uncited)` and an entry in the reading queue, never an invented
  citation.
- When a claim rests on a specific figure, cite the panel after the link: `([[citekey|Author 2020]], Fig. 2c)`.
- Bibliographic data (authors, year, journal, DOI, PMID) comes from a lookup tool or the PDF itself, **never from
  memory**. If a lookup fails, say so.
- Keep **finding** and **interpretation** separate: "X observed Y" for data, "the authors propose Z" for
  interpretation, "*Wiki note:*" for your own synthesis.
- Always carry the context a finding depends on (population or species, preparation, method, sample).
- Quote sparingly: short phrases only, in quotation marks.

## 3. Frontmatter

All wiki pages:

```yaml
---
type: source | concept | method | debate | synthesis | overview | meta
title: Human-readable title
created: YYYY-MM-DD
updated: YYYY-MM-DD
tags: [group/name, ...]        # controlled vocabulary, section 4
sources: [citekey, citekey]    # source pages this page draws on (not for type: source)
---
```

Additional fields for `type: source`: `citekey`, `authors`, `year`, `journal`, `doi`, `pmid`, `pmcid`, `openalex`,
`source_kind` (primary | review | preprint | commentary | talk | notes), `raw` (the file you read),
`evidence_basis` (full-text | abstract-only | partial), `figures` (images | pdf-only | none), and
`human_reviewed: false` (only the human sets it to true).

`evidence_basis` is honesty about what you read. A page written from an abstract must say `abstract-only`.

## 4. Controlled vocabulary (tags)

Tags have the form `group/name`. The vocabulary is the tag map in `config/facets.json` (edited in the app, under
Build, Tags and questions): each tag is assigned from the decision model's answers at screening, and corrected from
the full text at ingest. Add a tag only if nothing fits, and record it there.

## 5. Page templates

**Source page** (`wiki/sources/<citekey>.md`): one-line takeaway; Question; Approach; Key findings (numbered, with
numbers and figure panels); Authors' interpretation; Controls and confounds; Caveats and limits; Figures;
Connections; Follow-up reading.

**Concept / method page**: Summary (2-4 sentences); Definition / scope; Evidence (by sub-claim, each cited);
Mechanisms; Contradictions and open questions; Related.

**Debate page**: the claim as a testable proposition; Current verdict; Evidence for (table); Evidence against
(table); Reconciliation hypotheses; What would settle it.

## 6. Workflows

**Scope.** Papers enter by the scope rules in `config/scope.json`, not by per-paper approval. Every inclusion and
exclusion is recorded with a one-line reason. Screening has three stages: the decision model's in-scope verdict
on title and abstract, an LLM check of the shortlist against the rules, and the full text at ingest, which
settles the decision and the tags.

**How files are fetched.** Scripts identify themselves honestly. No impersonating a browser, solving CAPTCHAs,
rotating proxies, or using shadow libraries. When a site blocks the script, the paper is read from its XML or its
open full text, and its PDF goes on `wiki/pdf-checklist.md`.

**Ingest.** Identify the work and verify its metadata by lookup; assign `citekey` =
`<firstauthor>-<year>-<1-3 keywords>`; fetch the files (`litwik fetch_paper <citekey> --doi <doi>`); read the full
text and the figures; check the screening decision and tags against the full text; rebuild the knowledge base for
the paper (`litwik build`); write the source page; update every affected concept, method and debate page; update
`wiki/overview.md` and `index.md`; log one entry.

**Query.** Read `index.md`, then the relevant pages. Answer with citations to wiki pages. Say when the wiki is thin
or a claim rests on `abstract-only` sources. Offer to file substantial answers to `wiki/syntheses/`.

**Lint.** `litwik lint` checks structure (broken links, orphans, frontmatter, index coverage, `(uncited)`
markers). Then a content pass: contradictions not yet surfaced, superseded claims, concepts that need their own
page.

## 7. index.md and log.md formats

`index.md`: one line per page under its category heading: `- [[citekey-or-slug]]: one-line summary`.

`log.md`: append-only, newest at the bottom, each entry starting with a parseable header:

```
## [YYYY-MM-DD] ingest | Author et al. 2020, Journal
- Created: [[...]]; Updated: [[...]]
- Notes: ...
```

Operation types: `setup`, `ingest`, `query`, `lint`, `discover`, `schema`.

## 8. Style

- Be technical, compact and quantitative. No hype, no filler.
- Prefer specific nouns over vague ones.
- Use tables for cross-study comparisons.
- Dates are absolute (YYYY-MM-DD).
- When unsure, say so on the page. Mark speculation as *Wiki note:*.

## 9. Knowledge base

The wiki is the readable synthesis layer. Underneath it sits a knowledge base that agents and humans query:
passages and figure legends with stable IDs (`<citekey>#p<N>`, `<citekey>#fig<label>`), full-text and embedding
search, citation edges, and the candidates found by discovery. Ground truth is `raw/` plus bibliographic data from
lookups; everything in the knowledge base is derived from it.

- Search returns verbatim passages with their IDs, never a paraphrase alone.
- Agents reach it through the `{{name}}-kb` MCP server (`litwik server`, registered in `.mcp.json`).
- Full text and figures stay local. The one exception is the lab server this wiki is published to (`litwik release`,
  `litwik serve`), which gives them to the lab's members. Only bibliographic data (titles, abstracts, journal names,
  publication types) goes to the services named in `wiki.toml`.

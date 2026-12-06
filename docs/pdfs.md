# PDFs the scripts cannot fetch

Part of litwik's documentation; the short introduction is the [README](../README.md).

Many publishers refuse scripts. A paper from one of them is ingested from its PMC text, with figure legends but no
figure images (`figures: none`). `pdfs.py` lists the papers whose source page has no `raw/papers/<citekey>.pdf`, ranked
by how often the topic pages cite them outside their generated regions. You see the list with `litwik pdfs`, or in the
app's Library with **Missing PDFs** on.

When PMC gives no PDF, batch ingest copies `fulltext/<stem>.pdf` before trying open-access and publisher links; the version checks still run first.

The PDF itself comes through your own browser, one paper at a time, when you click:

- The litwik browser extension is a Chrome extension (Manifest V3, loaded unpacked) in a repository of its own,
  <https://github.com/jwingert/litwik-extension>; its README says how to install it, and litwik carries no copy of it.
  On a paper's page it reads the DOI and PDF link the page declares, fetches the PDF with your session, and posts it to the service.
- `POST /api/pdfs/inbox` checks the file:
  - it must be a whole PDF that Poppler opens;
  - its DOI must match a source page's `doi`;
  - when no DOI comes with the file, the DOI the PDF gives as its own is used.

  It then saves the PDF as `raw/inbox/<citekey>.pdf` in each wiki that needs it, and never overwrites a file. The
  citekey always comes from the match, never from the request. A preprint of a paper whose published version the wiki
  wants is refused, with the DOI it does want. So is a file that gives another of the wiki's papers as its own.
- `GET /api/pdfs/match?doi=` tells the extension which paper a page is, and whether the wiki still needs it. A DOI
  that is no page's but is a work in scope that the wiki has not read comes back under `scope`, with whether its PDF
  is wanted for the search (above, "PDFs, where there is no XML"); `POST /api/pdfs/inbox` then answers with kind
  `ahead`.
- The service lets the extension's exact origin (`chrome-extension://njhaofimhealchhomadlbilkmijmgcfg`, fixed by the
  `key` in its manifest) through on those two routes only. Every other route still refuses any origin that is not
  local.
- Saves are logged in `<kb dir>/pdf-inbox.jsonl`, with the host the PDF came from (never its full address).

A PDF dropped in `raw/inbox/` by hand, under any name (a browser's download), counts too. The DOI it gives as its own
says which paper it is, or, when it gives none, a paper's title on its first page. One that is for no paper of the wiki
stays in the inbox, and the Library says why.

**Filing happens by itself.** Whoever puts a PDF in `raw/inbox/` means it for the wiki, so nobody has to ask:

- `litwik service` looks at each served wiki's inbox every ten seconds (`pdfs.Watcher`), and at once when the
  extension has just saved a file. `litwik service --no-filing` leaves the inbox alone.
- A PDF is filed once two looks in a row find the inbox unchanged, so a file still being copied in is not touched.
- A PDF the wiki cannot place stays where it is and is tried again only when the inbox changes.
- Only one process files a wiki's inbox: a second service on the same wiki stands by (`<kb dir>/pdfs/watch.lock`).
- The PDFs filed this way on one day share one `ingest` entry in the wiki's `log.md`, a line each with its report;
  once anything else has been logged, the next filing starts a new entry.
- An app made by a test or by another program (`service.create_app`) files nothing unless it asks to.

Filing is the mechanical half of the wiki's "process inbox" step, and `litwik pdfs file` does the same on demand:

- it checks each PDF again and moves it to `raw/papers/`, never over a file;
- it makes an image for each figure the paper's XML labels whose legend it finds in the PDF's text, under the name the
  parser looks for: the PDF page that holds the legend, or the image-only page after a text-only legend, rendered at
  150 dpi. An image already there is kept;
- it raises the page's `figures:` to `images` when every main figure has one, else to `pdf-only`, and changes nothing else
  on the page;
- it moves the paper on `wiki/pdf-checklist.md` from the needed rows to "Filed from the inbox";
- it files a supplement as `<citekey>-supp-<N>.pdf` and changes nothing else. The extension's saves get that name too,
  and a supplement is never filed under the paper's own name: its first words ("Supplementary Materials for", "Supplemental
  Information") say what it is, and a supplement that prints no DOI is matched by the paper's title;
- a preprint of the work beside a page read from the published version becomes `<citekey>-preprint.pdf`, with
  `-preprint` images, and leaves the page and the checklist alone. The service refuses preprints from the extension; this
  covers one dropped in by hand;
- each run writes one JSON report to `<kb dir>/pdfs/file-<time>.json` and appends one `ingest` entry to the wiki's
  `log.md`, for the agent that re-reads each paper against its figures.

`--dry-run` says what it would do. Re-reading the PDF, correcting the page, `raw:` and the rebuild stay with that agent.
On the AC wiki's 95 filed PDFs, the legend search placed 574 of 581 main figures, every one in 94 papers.

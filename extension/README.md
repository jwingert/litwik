# litwik: save PDF to wiki (Chrome extension)

A button in Chrome that saves the PDF of the paper in the current tab into your wiki's `raw/inbox/`. It saves it under the
paper's citekey, through the litwik service on this computer. It is for the papers the app's Library lists with **Missing
PDFs** on: the ones whose publishers refuse scripts, so the wiki has their text but not their figures.

## What it does, and what it never does

- It acts only when you click its button, on the one tab you are looking at, one paper at a time.
- It reads the page's `citation_doi` and `citation_pdf_url` tags (the ones Google Scholar reads), or it takes the tab
  itself when the tab shows a PDF.
- It fetches the PDF with your own browser session: first the page fetches its own link, then the extension does. You need
  the same access you would need to click the PDF link yourself.
- If the publisher sends a web page instead (a paywall, a sign-in page or a browser check), it says so and saves nothing.
- It never crawls, never runs in the background, never fetches anything you did not click for, and never solves a CAPTCHA.
  Publishers' terms and library licences forbid systematic downloading.
- It talks to `http://127.0.0.1:8765` (the litwik service) and to the paper's own PDF link, nothing else. It sends the
  service the PDF, the DOI, and the host the PDF came from. It never sends the full address, which can carry a session
  token.
- The service checks the file and decides where it goes:
  - the file must be a whole PDF;
  - its DOI must match a source page;
  - a file that gives another paper's DOI as its own, or a preprint of a paper whose published version the wiki wants, is
    refused;
  - an existing file is never overwritten.

## Install (once)

The app shows these steps too, with this folder's path to copy and the folder as a .zip: Library, **Missing PDFs**,
**Browser extension**.

1. Open `chrome://extensions` in Chrome (or `edge://extensions` in Edge).
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose this folder: `C:\Users\jerem\Code\litwik\extension`.
4. Check that the card shows the ID **`njhaofimhealchhomadlbilkmijmgcfg`**. The service accepts requests from this ID
   only. The ID comes from the `key` in `manifest.json`, so it is the same wherever the folder is loaded from.
5. Pin it: click the puzzle-piece icon in the toolbar and pin **litwik: save PDF to wiki**.

After a `git pull` that changes this folder, click the reload arrow on the extension's card.

The service must be running, and be new enough to have the PDF routes: `litwik service`, or the app's launcher. If it
started before the update that added them, restart it.

## Use

1. In the app, open the **Library** and turn on **Missing PDFs**. The papers the wiki's topic pages cite most come first.
   Click **Open source** (the publisher's page, through doi.org), **Open access** or **PMC**.
2. On the paper's page, click the extension's button. The popup names the paper and says whether the wiki still needs its
   PDF.
3. Click **Save PDF to wiki**. The file lands in `raw/inbox/<citekey>.pdf` and the toolbar button shows a green ✓. The
   service files it at once: the PDF moves to `raw/papers/`, its figure images are made, and the paper leaves the
   Missing PDFs list.
4. When the popup says no PDF is accessible, open the PDF yourself with the publisher's PDF button, in that tab. Then click
   the extension again on the tab that shows the PDF: the wiki reads the paper's DOI from the file.
5. **Supplements.** Open the supplement's PDF in a tab and click Save. It is saved as `raw/inbox/<citekey>-supp-<N>.pdf`,
   also when the paper's own PDF is already filed. The wiki recognises a supplement from its first words, and from the
   paper's title when the supplement prints no DOI.
6. Nothing has to be filed by hand: the service does it as each PDF lands, and the wiki's `log.md` gets a line for it.
   (`litwik pdfs file` does the same on demand, for a service started with `--no-filing`.) Then say **"process inbox"**
   in the wiki's Claude session, which re-reads each paper against its figures.

Some sites make a PDF link download the file instead of showing it. On Science and Wiley the extension tries the
download address itself. Otherwise, drop the downloaded file in `raw/inbox/` under any name. The service works out which
paper it is from the DOI or title it prints and files it. A file it cannot place stays in the inbox, and the Library says
why.

## When something goes wrong

| The popup says | What to do |
|---|---|
| The litwik service did not answer | Start the service (`litwik service`). Under **Settings** in the popup, check the address (default `http://127.0.0.1:8765`). |
| this service answers local requests only | The extension's ID is not `njhaofimhealchhomadlbilkmijmgcfg`, or the service predates the PDF routes. Reload the extension from this folder, and restart the service. |
| No PDF is accessible: … refused it (HTTP 403) | You have no access from here: sign in through your library, or connect to the campus network. Or the site wants you to open the PDF yourself, so open it and click Save on the PDF's tab. |
| … sent a web page instead of the file | A paywall, a sign-in page or a "checking your browser" page. Pass it yourself in the tab, then try again, from the PDF's tab if need be. |
| could not be fetched … another site | The PDF lives on another host (ScienceDirect's PDFs do). Open the PDF in the tab, then click Save there. |
| is the preprint of … | The wiki wants the published version. Use the link in the popup. |
| already waiting / already filed | Nothing to do. Delete the inbox file by hand if it is the wrong one. |

Chrome may ask once whether the extension may reach devices on your local network (`127.0.0.1`). Allow it.

## Files

- `manifest.json`: Manifest V3, with the `activeTab`, `scripting` and `storage` permissions. Host access is only to
  `127.0.0.1` and `localhost`.
- `popup.html`, `popup.js`, `popup.css`: what the button shows, and the page reader.
- `background.js`: fetches the PDF and hands it to the service, so a save finishes even if the popup closes.
- `icons/`.

The service side, with its tests, is `src/litwik/pdfs.py` and `tests/test_pdfs.py`.

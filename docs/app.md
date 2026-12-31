# The app

Part of litwik's documentation; the short introduction is the [README](../README.md).

`web/` is the app: React, Vite and TypeScript. The service serves the built app at its root address, so
`litwik service --open` starts everything and opens it in the browser; on Linux, `litwik desktop` puts a launcher
in the menu that does the same with one click. A browser that has not been given the
service's token is turned away: `litwik open` gives it ([The local service](service.md#only-its-owner)). If the
token changes while the app is open, the app shows one line saying to open it again with `litwik open`.

`npm run dev` passes the browser's own cookie on to the service and adds no token of its own, since anyone logged in
to the same computer can reach port 5173: run `litwik open` once in that browser first. On a computer others log in
to, run the dev server on your own computer instead (with the service reached through an SSH tunnel): the browser
sends the litwik cookie to any `127.0.0.1` port, and while your Vite is stopped another account could be serving 5173.

```
cd web
npm ci
npm run build        # type-checks, then writes the app into the package: src/litwik/web (git leaves it out)
npm test             # unit tests (Vitest)
npm run dev          # development: the app on port 5173, with /api passed to the service on 8765
```

What it has so far:

- A wiki's own address opens its **Library**, or **Build** while nothing is built yet. The navigation shows
  **Manage** once a build has started, and **Wiki** too for a wiki that builds pages.
- **Library**: every work in scope, filtered by tag, year and kind, or ranked by closeness to a description. A work
  not read in full yet has **Ingest first**, here, in Search's closest works and on its own page: it goes to
  the head of the reading queue (Manage lists it). A line on top says when the library was last updated and links to Manage. Each work shows how far it has come, and the status filter keeps
  one stage: in the wiki, searchable but not in the wiki, full text on disk, or known by its abstract only
  ([Layers](layers.md)). **Missing PDFs** keeps the papers read in full text whose PDF the wiki does not have
  yet, the ones the topic pages cite most first, each with links to its publisher's page (Open source, through
  doi.org), an open-access copy and PMC. A PDF that arrives is filed by the service, and its paper leaves the list;
  a line under the filters says what was filed lately and what lies in `raw/inbox/` that could not be. **Extension**
  there leads to the browser extension's own page, <https://github.com/jwingert/litwik-extension>, where getting and
  installing it is described. **Missing full text** keeps the works known by abstract only, each with the same links
  plus Europe PMC's PDF and how many times the lab server asked for it; its order is the rule in the `listing` docstring
  (`works.py`): most requested, then most cited, unless a description ranks by closeness.
- **Search** (the bar at the top; it has no item of its own in the navigation): verbatim passages and figure legends; first-stage hits show at once and the reranked order follows.
  **Filters** limits the search to papers with some tags or years, or (Prefer) puts them a little forward. They
  are kept in the address, and a new question typed into the search bar on that page keeps them.
  A paper you already know is found by its identifier, typed or pasted into the search bar or the Library's box: a
  PMID ("36967108", "PMID 36967108", "PubMed 36967108"), a DOI, a PMC id, an OpenAlex id, or a link to PubMed,
  PubMed Central, Europe PMC, doi.org or OpenAlex (`lookup.py`). It shows first, with where it stands: in the wiki,
  in scope but not read yet (with Ingest first), screened out and why, not screened, or not among the candidates. A
  number counts as a PMID only when it is the whole query and longer than a year.
- **Reader**: a paper's parsed text with passage IDs, its figures, its PDF and its wiki page, beside the related
  works: similar by content, cited by, cites, and the reference list.
  What the search leaves out of a paper's file (its peer-review file and the replies, its back matter) is shown
  after the paper's own text, under headings that are closed and say it is not searched; a link by passage ID
  that leads into one opens it.
- **Manage**: how far the wiki has come, its two schedules with Run now, what needs you, the papers read next, the
  spending limits, and what was done ([Build, Manage and Wiki](build.md)).
- **Wiki**: the wiki's own pages, with links, callouts and embedded figures, under a line that says how many
  papers are read and when the next are, and links to Manage.
- **Write**: documents that cite the corpus, written on a page as in Word. A toolbar sets paragraph styles, fonts,
  sizes, colours, alignment, indents, spacing and lists; dialogs set a paragraph's indents and spacing and the
  page's paper, margins, body text, header, footer and page numbers; there is no markup to type. The sheet shows
  the header at its top and the footer at its foot, and in the margin at each page end the footer of the page that
  ends and the header of the next; pages end where litwik estimates, so a number on screen can be one off, and
  Word counts them in the export. A footnote (toolbar, or Ctrl+Alt+F) puts its number at the cursor and its text
  in a row at the foot of the sheet, written in place; a click on a number goes to its note, a click on the note's
  number goes back, and Enter leaves the note. A panel finds passages for a claim and puts the
  citation in, a check scores each sentence against the corpus, and the document exports to Word and PDF as it
  looks. There is one documents folder for every wiki: any wiki opens any document. The wiki picked in the switcher
  is the one new citations come from, and each cited paper is checked and opened in the wiki it came from. Picking
  another wiki in the switcher keeps the document open, with its text as it is, and keeps the chat. Citations and the reference list show as the citation style chosen in the document's header sets them
  (the switch beside it, As in the style, shows short labels instead). Selected text gets a small bubble beside it with four actions, each also on a key held with Alt:
  **Find citations** (Alt+C) shows what could be cited for that claim and how well each passage fits, and a pick
  goes in at the end of the claim; **Verify** (Alt+V) scores the selected sentences against what they cite and
  finds a passage for one that cites nothing (with nothing selected, the paragraph the cursor is in), and can
  hand the same sentences to the agent for a reasoned answer; **Reword** (Alt+R) sends the selection to the chat
  agent, whose answer takes its place with a click or Alt+Enter; **Ask** (Alt+A) moves to the chat. The first two
  need no agent: they are retrieval and scoring by the search models. Pictures come from cited
  papers, from a file, or pasted or dropped in; a picture is resized by its corner, moved by dragging, placed left,
  centre or right, and text can wrap around it, with the same result in Word. Tables are inserted by size, their
  columns dragged to width, their cells merged. The draft saves itself a second after you stop typing, and earlier
  versions are kept. The **Chat** tab of the side panel is the app's chat, in the writer: the agent is told
  which document is open, what you have selected and in which blocks (the ids its outline of the document gives),
  and the selection stays marked on the page while you type to it. The message box names the usual requests (improve,
  shorten, expand or check the selection; continue, review or outline the document); an answer goes into the page
  at the cursor or in place of the selection with one click, or the agent makes the change itself: in Manual each
  one is put to you in words first, in Auto Claude Code's safety check decides. In a narrow window the side panel slides over the page
  from the Chat button. When the chat floats or is minimized (**Chat** below), the side panel closes and the page has
  its room; the button at the page's right edge opens the panel, × in its row of tabs closes it, and its Chat tab
  docks the chat again. The **Share & review** button of the document's toolbar opens in the side panel's place:
  it makes a Word copy (a round) for you to send to co-authors and takes in the copies that come back. A copy you
  upload there, or click in the list of its round, is drawn over the draft: words taken out are struck, words put in
  stand beside them, commented words are yellow, and a change made without tracking is amber with a dashed line. None
  of this is in the draft, a save or an export; you can go on writing meanwhile. Each edit and comment has a card
  beside its place in the text, with buttons to accept or reject an edit and to resolve a comment; a click on a card or
  on its mark opens the card. A card marked "No place" says why its change cannot be placed. The bar above the page
  steps through the open ones and has **Accept all … tracked**, which asks once more and leaves comments and the changes
  that were not tracked for you to decide. **Decided** shows the cards of what you have decided too: **Undo** on an
  accepted edit or new paragraph takes it back out of the draft, **Reopen** on a rejected or resolved one opens it
  again (an accepted removal of a paragraph, or an accepted equation, comes back through Versions; an edit that went in
  only in part has neither button, also after **Done by hand**). **Repeats** lists
  the paragraph endings that came back twice in the file; they are left out and need no decision. While a copy is
  reviewed and the page, its cards and the side panel do not fit beside each other (under 1605 px of room, the left menu
  not counted), the side panel slides over the page as in a narrow window.
  Each round sent from now on is also written once to the document's `share/` folder as `<doc>-round-N.docx`, for a
  co-author to edit in place (in Word Online through a synced folder); "Check shared copy" takes in a changed copy
  that a sync tool brought back, each changed snapshot once, never the same bytes twice.
  The editor is built on Tiptap and ProseMirror (MIT); the document format and the Word reading and writing are
  litwik's own.
  The **Keep .docx** switch beside the Word button keeps `exports/<doc>.docx` rebuilt by itself once the draft has
  not changed for at least 30 s, paused while an owner file (`~$…`, `.~lock.…#`) sits beside the copy, and only while
  `litwik service` runs; it also follows changes to the citation style and page settings. A badge beside it says
  whether the copy is current, waiting, open in Word or failed; "copy has warnings" lists, when pointed at, what the
  rebuild left out.
- A paper's reader shows where to get its PDF when it has none ([PDFs the scripts cannot fetch](pdfs.md)).
- **Chat**: a chat pane beside every view, opened with the Chat button; while a document is open it is a tab of
  the writer's side panel instead. Docked there, it has two buttons to leave its side. **Float** makes it a window over
  the page, dragged by its title bar and sized by its edges and corners; with the grip in the title bar focused, the
  arrow keys move it and Shift with them sizes it. It stays whole inside litwik's window. **Minimize** leaves a tab at
  the bottom right with the chat's name, a dot while a chat works, and "Waits for you" when one needs an answer; a
  click on it brings the chat back to where it was, with the cursor in the message box. **Dock** in the floating
  window puts the chat back at its side. × on the window, or on the pane beside a page, closes the chat and leaves no
  tab; the Chat button opens it again where it stood. An answer goes on through all of this, and what is typed or
  picked and not sent yet stays. The browser keeps whether the chat is open, docked, floating or minimized, and the
  window's place and size. Chats are tabs in a row above the conversation: **New** opens one, × on a tab ends it, and
  a click shows it; a tab marks a chat that is working and one that waits for an answer from you. A
  Build view's setup run shows in its own "Build setup" tab. Each tab goes on as you move between views, and closing
  the pane keeps them; reloading the page closes them. **Past chats** lists the chats begun on this wiki and reopens
  one with its messages, also after its tab was closed or litwik restarted; a lab server wiki's chat reopens on the
  pages the server publishes now. Chats with agents other than Claude are listed from this version on, for 30 days
  after their last message. Answers stream in, tool use is shown, and passage IDs
  and page names in an answer are links into the reader and the wiki. Paste or drop up to 5 screenshots into the
  message box (png, jpeg, gif or webp, 5 MB each) and they go to the agent with the message; a lab server wiki's chat
  does not take them. In a Claude Code chat a message starting `/name`, with no images, runs that skill or command
  when Claude Code lists it and it is not one of Claude Code's built-in commands (`/config`, `/model` and the like
  stay plain text). Another wiki picked in the switcher keeps the chat: the open document, the document list
  and Agents stay open in that wiki, any other view goes to its home, and the next message moves the chat to that
  wiki first (during an answer, the chat says it moves after that answer). The chat's agent can switch wiki too; the
  chat then says "Now on" and the wiki's name, and the app goes to that wiki with it. Earlier answers keep their
  links into the wiki they were given in; in a reopened chat they link into the wiki it began on.
- **Work from another device**: in a Claude Code chat, the **Remote** switch in the pane's header puts the tab's
  chat in the Claude apps (the phone app, claude.ai) under the name `litwik · <wiki title> · <tab title>`. It can be
  used once the tab has sent a message or reopened a past chat, and not while it answers. While it is on,
  **Open in Claude** beside it opens the chat there. A message sent from another device runs in the same chat: the tab shows it live, marked "from
  another device", with its answer. Who can use it and what such turns may do: [Remote
  Control](service.md#remote-control).
- **The frame**: the top bar holds, at its left, the switch that puts the rail (the logo, the wiki and the
  navigation) away and brings it back, so a page can have the whole width; and at its right the lamp, the logo's
  flame. Lit, the app is on its light ground; a click puts the flame out and the lights with it (the dark ground).
  Until the lamp is clicked the app follows the system's setting. The line between two panes can be dragged: the
  chat beside a page, the writer's side panel, the reader's, and the list of wiki pages; the first two show a grip on
  it. The writer's side panel can be dragged where it slides over the page too, up to nearly the whole width, and has a
  width of its own there. Beside a page, a pane grows only as far
  as the one beside it keeps a width that can be read; the arrow keys move a line that has the focus, and a double
  click gives the pane its own width back. The rail's state, the lamp and each width are kept in the browser. The
  same flame burns at the head of a running progress bar and wherever the app waits. With the lights out the
  writer's page is dark too: its colours are turned over and their hue kept (a red word stays red), a highlight
  stays bright, and pictures keep their colours exactly. This is on screen only: the saved document, its exports
  and a page printed from the browser are as on white paper.
- **Following**: in the writer a plain click puts the cursor, as in Word. With Ctrl held (the command key on a
  Mac) a click on a link opens its address in a new tab, and a click on a citation opens the cited paper in the
  reader, at the cited passage; in a citation of several works, the one the click fell on. A link shows where it
  leads while the pointer is on it. Followed are web and mail addresses, pages of the app, and "#name" places in the
  document; a file on the computer and a script are not.
- **Pictures in the writer**: while a picture is dragged, a line across the text shows the exact break it will be
  put at, and the drop lands there; a picture file dropped in from outside goes to that break too. A right click on a
  picture opens its own menu: how the text wraps (top and bottom, or square with the picture on the left or on the
  right), Crop, moving it up or down, deleting it. Crop shows the whole picture with a frame to drag; what is kept
  stays the size it was on the page. The file is never cut: the document keeps the crop (`data-crop`), the Word
  export writes it as Word's own crop, and a Word file's crop is read back, so it can be changed or taken back in
  either. One wrapping is Word's alone: "Square: text on both sides (in Word only)". A browser cannot flow text on
  both sides of a picture, so on the page such a picture stands in the middle with text above and below; the Word
  file frames it in the middle, and Word carries each line on beyond the picture (seen in Word's own PDF at 30, 50
  and 70 percent of the text width). With this wrapping the page's lines and page ends are not Word's.
  A picture kept on another site is not the document's: the Word file would leave it out, and the app loads no
  pictures from other sites. Pasted in with text, it becomes a note where it stood ("[picture on example.org not
  brought in]"); one already in a draft is drawn as a box that names the site. To have it, save the picture and drop
  the file on the page.
- **Agents**: the models and agents this computer can reach, connected once for every wiki. Claude in its two
  ways: on your own sign-in (how the Claude Code on this computer stands, and the command that signs it in, to run
  yourself), and with an API key (a field to paste the key into and a Check); OpenRouter and TypeSafe with a field to paste a key
  into and a Check; Ollama and llama-server with whether they answer, how to start them, and their address; and
  any other OpenAI-compatible endpoint, added, changed and removed here. Each connection shows which seats it can
  fill, where what a model reads is sent, and its models with prices.
- **Build**: what the wiki is about, Database or Database + wiki, the two models, one button, and the build's
  progress as a bar ([Build, Manage and Wiki](build.md)).

The app reads the wiki's pages and the knowledge base. It writes your documents and, from Build and Manage, a
few of the wiki's settings; a Claude Code chat that you let make changes can change files after asking.
Node.js is needed to build it, not to run it.

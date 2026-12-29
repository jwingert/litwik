# Build, Manage and Wiki: making a wiki and keeping it up to date

Part of litwik's documentation; the short introduction is the [README](../README.md).

Three pages (since 2026-11-25; Manage took the place of Database on 2026-12-28).
The app shows state and leaves the explaining out: numbers, a bar, and words only for what needs you right then
(a missing key, a limit reached, a failure with Try again). What stays hidden is the pipeline, not the scope:
what goes into the wiki is all on Build, where it can be read and changed (since 2026-11-25, after the first
three pages proved too lean there). What is yours to decide:

| What | Where |
|---|---|
| the scope: the purpose, what is in and out, the searches of each source, the questions and the tags their answers assign, how sure the screening must be and, on a wiki that has one, the citation filter | Build |
| Database, or Database + wiki | Build |
| which model screens and tags, and which agent (the wiki builder) drafts and reads | Build |
| when litwik looks for new papers and when it reads papers into the pages, and whether it does | Manage |
| what may be spent: on page reading a week, through API keys a month | Manage |
| which papers are read first, and which are passed over | Manage; **Ingest first** on a work |

Everything else runs by itself: litwik keeps a wiki up to date on its two **schedules** (below), **Run now** on Manage
starts either at once, and **Rebuild from scratch** (Manage, More settings) asks first. Behind the pages are
`builder.py`, `tomlfile.py`, `jobs.py`, `updates.py`, `schedule.py`, `pages.py`, `spend.py`, `runs.py` and
`sources.py`, served under `/api/builder/...`, `/api/wikis/<wiki>/builder`, `/updates`, `/runs`, `/pipeline`, `/jobs`
and `/api/spend`.

- **Build.** The scope, then Database or Database + wiki, the decision model ("Screens and tags") and the wiki
  builder (for a database only it drafts the setup and is shown, as "Drafts the setup", until the build begins),
  a line for each thing that is missing, **Build**, and the bar. A change of the choice or of a model is saved as
  it is made. ("Starting a new wiki", above, says what the first press does.)
  - *The scope* (`ScopeEditor.tsx`, `lib/scope.ts`). Two things are always in view: the **purpose**, in one box
    (its first sentence is the topic, the whole of it the brief the agents read), and the **tags** the wiki will
    put on its papers, drawn as the Library draws its filters, a row for each group. Under them four parts that
    open, each closed to a few words that say what it holds:
    - **In and out**: the rules the screening applies, as text.
    - **Sources**: each source with its searches, one a row. **Try** runs a search and says how many records it
      finds; a row can be removed and one added, for any source of the wiki.
    - **Tags and questions**: the questions the decision model answers for each abstract, "In scope?" first. A
      question opens to its name, its wording, what counts as yes and as no (or its options) and the tags an
      answer assigns; "+ Yes or no" and "+ Choice" add one. A question that papers have answers to says how many
      it would ask again once its wording has changed.
    - **Filters**: *Screening*, the probability at which the decision model's word takes a paper in (0.1 to 0.9,
      0.5 to start with; moved down, it says how many of the parked papers the new number would take in, counted
      by `litwik.screen accept --dry-run`; moved up, how many of the works the model took in itself it would park
      again, once `GET /updates/cut` gives that count for each cut as `taken_in.at`; it says nothing while the
      service does not). Only on a wiki whose scope file holds one (`focus`, on or turned off), also the
      *Citation filter* ("A wiki with a focus", below): the number of
      core works any other work must be tied to by citation, 0 for off, the tags that make a work core, chosen
      from the wiki's own, and how many works in scope the number keeps (`python -m litwik.ties report --json`,
      for the saved core). No new wiki is given one, and the app has no way to add one: a wiki is narrowed by
      what its scope says, which the decision model can judge from a title and an abstract. The citation filter
      serves a scope that takes in work around a main topic "where that topic's literature builds on it", which
      an abstract does not say (the user, 2026-11-26: "drop it for future builds and just use a better focus").
      A sign beside a name says on hover what the thing is.
  - *Changing it.* Nothing is saved as it is typed: **Save** and **Undo** appear once something differs, and
    **Build** saves first. The questions are saved as a new version (`PUT /builder/facets`), the citation filter
    under `focus` in the scope file (`PUT /builder/focus`, which leaves the questions and the title pattern that
    also make a work core, and the papers kept by hand, as they are), the rest with `PUT /builder/scope`
    (`reword: true`, so that the in-scope question the rules are made into is worded again from the changed
    rules, also when papers have answers to it; a question someone worded themselves is never reworded).
  - *Rebuilding from the current version.* On a wiki that is built, Build starts an update, and the update starts
    where the change is. The searches run again when a search or the purpose changed, and when nothing was
    edited (Build then brings the wiki up to date, as a library update does). A changed rule, question, tag, cut or
    citation filter does not search again: the chain's own checks (`due`) find what the change made due, the
    papers a reworded question must be asked again, the tags, the cut, the ties. Papers the decision model has
    already taken in are judged again too, after a rule or the question is reworded and after the cut is raised:
    they are asked under the new wording and stay or are parked by the answer, and one that is not asked yet
    keeps its verdict ("The model's word follows the scope as it is now", below). The undecided candidates are
    asked under a new wording as well, which on a large pool is the larger bill; the month's limit is what
    holds it.
  - Before the build has begun, a scope someone wrote by hand (rules, a search or a question changed) is built
    as it is; a changed purpose alone goes to the wiki builder to draft the rest from.
- **Manage** (once a build has started). From top to bottom:
  - *Progress*: **Found** (records the searches returned), **In scope** (kept by the screening), **Searchable** (full
    text indexed) and, for a wiki that builds pages, **In the wiki** (read into its pages), with one bar as long as what
    is in scope. A lab server wiki shows this part only.
  - *Schedules*: **Library updates**, and **Wiki pages** for a wiki that builds pages. Each has its switch, when it
    starts (a click opens the interval, the day and the time), its next start, its last result, and **Run now**, which
    is **Stop** while it runs. After a library update that failed it is **Try again**.
  - *Needs you*, only while something does: a missing key or sign-in, a limit reached, PDFs only you can get, a
    question the last run asked, the papers set aside before 2026-11-30 as able to go either way (each with
    **Take it in**), and the topic pages worth starting (**Ask** puts the request into the chat).
  - *Reading queue*: the papers read next, each marked Requested, New or Backlog, and how many wait. **×** takes a
    requested paper off the queue, and passes any other one over ("Schedules", below).
  - *Spending*: the one place where the limits are set, each with what is used of it.
  - *Activity*: every library update and every run that read papers, newest first, each as one line that opens to what
    it did, what it stopped on, its cost and its digest.
  - *More settings*: how many of the papers lab members requested most are read first, and from which served wiki; how
    often the outside run searches; and **Rebuild from scratch**, which asks, then starts an update that first parses
    and indexes every paper again (`litwik build` for the papers with a source page, `litwik ahead index --all` for the
    ones fetched ahead of the wiki) and goes on with the chain. It deletes no candidate and no decision. The route
    refuses it without the yes (`POST /updates {"rebuild": true, "confirmed": true}`).
- **Wiki** (for a wiki that builds pages, once a build has started). The pages, under one line: the papers read of
  those in scope, then `Reading`, `Paused`, the next start, or the day of the outside run that holds litwik back, and a
  link to Manage. The Library has such a line too: the day of the latest library update that ended well and how many
  works it brought into scope.
- **What needs you** is a line there only while it applies: a key (pasted in on the line), a sign-in (a link to
  Agents), a piece missing on this computer (the line opens to what to do), the month's limit reached (one click raises
  it), PDFs only you can get (a link to the Library). Manage shows them all, Build all but the PDFs.
- **What left the app** (2026-11-25), and where it is now:
  - *The list of wikis.* `~/.litwik/wikis.toml`. A new wiki is made on its own page ("New wiki…"), where a
    folder that is already a wiki is added too; to forget one, take its line out of that file (its folder and
    its knowledge base are not touched). A new wiki's folder gets its operating manual (CLAUDE.md, written for
    its topic), empty pages, `raw/`, and a starting `config/` whose scope rules and first screening question are
    worded from the topic. A wiki made or added while the service runs is served at once; agents get its
    knowledge-base tools (MCP) after a restart (the first wiki of a machine has them from the start, because the
    service is built around it when it is made). A wiki with no knowledge base yet answers empty, not with an
    error.
  - *Keys.* A key goes from its field to its file on this computer (the shared
    `~/.litwik/keys/<service>_key.txt`, or the wiki's own file) and is never sent back, shown or logged. Keys and
    sign-ins for models and agents are also under Agents, with a Check that bills nothing. Only OpenAlex and the
    decision model need a key for an update; the other literature sources need none. A search model that is not in
    the cache is downloaded when the service starts, with its progress at the foot of the app's rail.
  - *Scope rules and searches* (their own tab left; they are parts of the scope on Build). `config/scope.json`,
    changed on Build, through the chat (`save_scope`, which shows the change first) or in the file. The sources: OpenAlex, PubMed, Europe PMC, Crossref, arXiv, and bioRxiv and medRxiv
    (searched through Europe PMC's preprint index, because bioRxiv's own API has no keyword search). A source
    other than OpenAlex only says which works match (DOIs and PMIDs); `litwik discover query [--source NAME]`
    then asks OpenAlex for each record, so a candidate looks the same whatever found it and is found once.
    Requests to the sources name the tool and carry no key and no contact details. A save keeps the file it
    replaces in `config/history/`. The in-scope question a new wiki starts with is worded from its topic and
    rules: while nobody has reworded it and no paper has an answer to it, a change of topic or rules words it
    again. Build's save words it again also when papers have answers to it (`reword`), because there the change
    is the person's own and the page has said how many papers it asks again. OpenAlex gives a search's first page only (up to 200 records, most relevant first) to a request
    without a key; the step then says how many records it left behind. With a key, a search is read in full.
  - *Tags and questions.* `config/facets.json`: the questions a decision model answers about each candidate
    (yes/no with a probability, or one of several named options), the sets a run asks, and the tags the answers
    assign; changed on Build (the part "Tags and questions"), through the chat (`save_questions`) or in the
    file. Answers are stored per name and wording, so a
    reworded question is asked again. A save keeps the earlier version beside the file, as
    `facets-<version>.json`.
  - *Seats.* A seat is a job a model does for the wiki, set in `wiki.toml` (`[models]` and `[seats.*]`):
    embeddings, reranker, the decision model, the wiki builder (`[seats.reading]`: the model that drafts the
    setup, reads papers in full and writes the wiki's pages; see "The wiki builder", below), the chat agent.
    Build has the pickers for the decision model and the wiki builder (a connection from the Agents view, then
    one of its models, listed with its price); the chat's is chosen in the chat pane; the two search models are
    named in `wiki.toml`. The wiki builder and the chat take any connection: Claude Code, a keyed endpoint, a
    model on this computer. The
    decision seat can be reached three ways (`provider`): TypeSafe's own service (`typesafe`, the default); a
    decision model through an agent's decisions route (`decisions`: OpenRouter lists Jev and other makers'
    decision models and takes the same typed questions; OpenRouter marks that route as alpha); or any language
    model behind an OpenAI-compatible endpoint (`openai-compatible`), which is asked for a JSON object of
    probabilities that `litwik facets` checks. Answers are stored under the model's name, so answers from another
    model are never mixed in. A wiki with no key file of its own uses the shared one. A new wiki points at a
    model cache already on the machine, so the embedding and reranking models are not downloaded again.
  - *Single steps.* Every step of `jobs.py` is one litwik tool, run from a terminal as its command says
    (`GET /pipeline` lists them; `POST /jobs` starts one, with its output kept under `<kb dir>/jobs/`). Two kinds
    want a yes first from any program that calls the route: a step that is billed, and a step that rewrites a
    lot, which says what it would rewrite: `litwik build`, `litwik ahead index --all`, `litwik snowball rank`,
    `litwik facets shortlist --apply`, `litwik dedupe apply`, `python -m litwik.screen accept` and `rejudge`,
    and `python -m litwik.ties apply` (not when they only count, with `--dry-run`). An update gives that yes
    itself for the four that are part of its chain (the model's word, the first time and again; parking what is
    out of focus; and the merge of duplicate records). The optional extras are started the same way: a re-read
    of titles and abstracts by agents, from the likeliest down, whose decisions replace the model's
    (`python -m litwik.screen next`), and sending unsure duplicate pairs to checkers.
- **Schedules** (`schedule.py`). While `litwik service` runs, litwik keeps each of its wikis up to date by itself;
  nothing has to be set up on the computer for it. `litwik service --no-schedule` starts nothing by the clock.
  - *Two schedules a wiki.* **Library updates** look for new papers and take them into the library (an update, below,
    always with its search). **Wiki pages** reads papers into the pages (`litwik pages run`, `pages.py`), on a wiki that
    builds them. Both are on to begin with, for wikis made earlier too.
  - *Settings.* Manage writes them into the wiki's `wiki.toml`:
    ```
    [schedule]
    library = true               # false: a library update only when a person asks
    library_weeks = 1            # from one library update to the next
    library_day = "sunday"
    library_time = "07:00"       # local time
    pages_weeks = 1
    pages_day = "sunday"
    pages_time = "07:00"
    pages_cap_usd = 100          # the most page reading may cost a week, in list-price dollars
    [runs]
    paused = false               # true: no scheduled reading into the pages, by litwik or by the outside run
    ```
  - *Times.* A schedule starts on its day at its time, by the local clock. One thing runs at a time over all the wikis
    served, and a wiki's library comes before its pages. The first start is the next set day, never the moment litwik
    is installed or a schedule is switched on.
  - *Catch-up.* A start missed while litwik was not running is made once, when it runs again.
  - *Second tries.* A start that failed, or was cut off when litwik stopped, is tried again an hour or more after it, at
    most three starts at one set time. One you stopped is not tried again.
  - *What is read.* Requested papers first, then newly found ones, then the backlog by importance (`litwik pages ahead`
    lists them). A batch is as large as the week's limit has room for, 25 papers at most, counted at about $4 a paper
    and $4 a topic page. Each paper gets its source page, and the topic pages it bears on are rewritten; a page is
    archived before it is replaced.
  - *Skipping.* **×** on a paper that nobody requested passes it over: litwik does not pick it again, it stays in
    scope, and **Ingest first** brings it back. The requests of lab members do not.
  - *What is left out.* Papers with no full text in PubMed Central are not read: they stay in the Library, under
    **Missing full text** while only their abstract is known. A paper the reader finds out of scope is not taken in. One it
    calls borderline gets a second, blind reading in the same run: two judges against it leave it out, otherwise it is
    read. A rewritten topic page that lost something the old one had, or kept a problem its review found, is not
    published; it is tried once more, then named in the digest. New topic pages are suggested on Manage, not made.
    Reviews and commentaries stay in scope and searchable, and are read only when requested.
  - *Two limits*, both set under Spending on Manage:
    - **Wiki pages**, a week, for each wiki ($100 to begin with): what every agent litwik ran on that wiki has cost since the
      week's set time, at list prices, also when your Claude plan covers it and nothing is billed. Agents at work when
      it is reached finish, so a week can pass it by what up to four agents cost. What is left is read the next time.
    - **API keys**, a month, for all wikis on this computer ($10 to begin with): what litwik sends to services billed
      by use, such as the decision model in a library update and a chat through a key ("The spending limit", below).
      Page reading counts here too when the wiki builder works through a key.
    - litwik works both out from tokens and list prices. A provider's own limit on a key is the firm one: set it there too.
  - *The outside run* is the other way to have papers read ("The outside run", below). litwik reads no papers into the
    pages of a wiki where one was recorded in the last 14 days, since both would write the same pages: Manage shows its
    day in place of the next start. Library updates go on. This and `paused` hold only scheduled starts: **Run now** reads at once.
  - *The record.* `<kb dir>/schedule.json` holds the set time last dealt with, the starts made at it and why one failed
    or was passed over; `<kb dir>/pages/state.json` how far the latest reading has come. A reading that was cut off is
    gone on with by the next one.
- **An update.** What Build (after the draft), a library update and its **Run now** run (2026-11-24: "the person using
  it doesn't have to spend time deliberating between options we already found were nice").
  - It is one chain on the wiki, in a fixed order (`updates.py`). Before each step it asks, from
    what the knowledge base holds, whether the step has anything to do; one that has not is skipped, and the
    record says why. The chain:
    1. *Find new papers*: `discover seed`; `discover query` when a search is due (every `[discovery]
       every_weeks`, counted from `last_run`, which an update writes like a scheduled run does) or asked for
       (Build, and every library update); `snowball links` and `fetch` for included papers whose citations were not
       followed, or whose citing works were last looked up 28 days ago or more;
       `discover abstracts`, `discover authors`.
    2. *Screen them*: `facets ask --set screen --sample pool` for every undecided candidate without a
       probability; `python -m litwik.screen accept --json`, which takes the decision model's word: a paper
       it gives the wiki's cut or more is in scope, the rest are parked (workflows README, "Screening"). No
       agent reads titles and abstracts. For a wiki with a focus (below): `python -m litwik.ties collect`,
       the tag questions and the tags (the two steps named at the end of this line, run here first), then
       `python -m litwik.ties apply --json`. Then `discover embed`; duplicates (`dedupe links`, `score`,
       `plan`, `apply`) when the works in scope have changed, merging what the rules and the model are sure of
       and leaving the unsure pairs apart; tags (`facets ask --set tags --sample included`, `facets tags`).
    3. *Make them searchable*: `ahead fetch`, `ahead fetch --pdf`, `ahead index`, `ahead tidy`; `calibrate`
       (the search's cutoff) when the wiki has calibration statements and papers have come in; `status sync`.
    4. *Read them into the wiki* (a wiki that builds pages): `python -m litwik.wikiindex`.
    5. *Check the result*: `discover report`; `eval` when there is a gold set; `lint` when the wiki has pages.
  - Previews and estimates are not steps: a billed tool estimates for itself. `litwik snowball rank` is never
    part of an update, and a full `litwik build` only in a rebuild that was asked for.
  - **A wiki with a focus.** A wiki's scope file can name a core topic and let other work in only where the
    core literature is tied to it (`focus`, `ties.py`: a work is core by its tags, its answers or its title,
    and any other work needs so many core works in scope that cite it or are cited by it). Its update applies
    that after the model's word, in this order:
    - `ties collect` reads the reference lists of the works in scope from OpenAlex, a hundred works a
      request, when the works in scope have changed since it last did.
    - The tag questions are asked of the works in scope that lack an answer, and the tags are assigned
      (`facets ask --set tags --sample included`, `facets tags`), before anything is parked: a work's tags say
      whether it is core, a new paper has none until it is asked, and the words of a title are too thin to
      park a paper on. Works that are then parked have been asked too, at the decision model's price and
      within the month's limit (`litwik facets dry --set tags --sample included` estimates it); the answers
      are kept, so a work that comes back is not asked again.
    - `ties apply` parks again what the decision model took in that is out of focus, with its ties as the
      reason ("out of focus: 1 ties to the auditory system, of 8"). Works an agent or a person decided, and
      the wiki's own papers, are left alone. Only what is left is compared, freed of duplicates and fetched.
      The two tag steps come round once more after the duplicates, for what those changed, and write the
      tags again without the parked works.
    - While a work the model took in still lacks its tag answers (the decision model has no key, or the
      month's limit is reached), nothing is parked: the step is skipped and says how many works wait. The
      works stay in scope until the answers are there.
    - The parked works are looked at again, never dropped: the model's word takes them in whenever it runs,
      and it runs for them alone when the focus has been changed or the works in scope have changed. So a work
      comes back once enough core works are tied to it, and all of them come back at the next update when the
      focus is taken off.
    - The line says how many were left out as out of focus, and its record lists them apart from the papers
      the model itself parked. A wiki without a focus skips these steps and tags its works once, after the
      duplicates.
  - **The model's word follows the scope as it is now.** `accept` judges only the undecided, so a change of the
    scope would leave what the model already took in as it was. An update therefore judges those works once
    more (`python -m litwik.screen rejudge`) in two cases:
    - *The in-scope question was reworded* (a changed rule, a changed wording, another decision model). The
      works in scope that the model took in itself are asked the question as now worded (`facets ask --set
      screen --sample model`), as many as the month's limit has room for, and each one that has its new answer
      stays, with the new probability as its reason, or is parked again. A work that is not asked yet keeps
      its verdict, so nothing leaves scope, or the search, for want of an answer; the next update goes on.
      The undecided candidates, the parked ones among them, are asked under the new wording as well, as they
      always were: on a large pool that is the larger bill, and `litwik facets dry --set screen --sample pool`
      estimates it.
    - *The cut was raised.* What the model took in below the new cut is parked; nothing is asked. A lower cut
      brings such works back, as it takes in any parked work at or above it.
    - What agents or a person decided, and the wiki's own papers, are left alone. The update compares the
      question (its name, the hash of its wording, the model) and the cut with what it last recorded
      (`accept_under` and `rejudge_cut` in `<kb dir>/updates/marks.json`); the first update that knows of this
      only records them, so a wiki screened earlier is not asked again by surprise.
  - **It does not ask.** Every judgement is made by rule and recorded with its reason. What only you can supply
    (a missing key or sign-in, a piece missing on this computer, PDFs only you can get, money past the limit)
    never stops an update: the steps that need it are skipped or do part, and the rest goes on. No paper
    is held for your decision ("What is left out", above). The ones set aside before 2026-11-30
    (`<kb dir>/ingest/held.jsonl`) are still listed on Manage, each with **Take it in**, which queues the paper
    for the next run as your own choice.
  - **A failure** stops the update. The page names the stretch and the reason in words ("the knowledge
    base was busy: another program was writing to it"), and **Try again** goes on from that step; what was done
    before it is not done again. An update cut off by a restart of the service is picked up the same way.
  - **The record.** Each ended update is one line on Manage, under Activity. The detail stays on file and behind the route
    (`GET /updates/record/<line>`): what came in and from where; what the model took in and what it parked,
    each with its probability; the papers a reader left out, with the reason; the record pairs left apart; the
    works with no full text and what was tried; each step with its output. It is kept in `<kb dir>/updates/` (`state.json`, `history.jsonl`, `lines.json`,
    `marks.json`); the steps' output stays in `<kb dir>/jobs/`.
  - **For an agent.** A library update needs no agent. Reading papers into the wiki is an agent's work, and has a
    schedule of its own ("Schedules", above); a re-read of titles and abstracts, where someone began one, is asked for
    in the chat or done by the outside run.
  - While an update runs, nothing else can be started on that wiki.
- **The spending limit** (`spend.py`). One limit a month for everything billed by use on this computer: the
  decision model, and any model reached with a key (the chat's metered models). Default $10; Manage
  shows it with the month's running total and changes it; `python -m litwik.spend [--json]` shows it and
  `python -m litwik.spend limit DOLLARS` sets it. It is kept in `~/.litwik/spend.toml`, and every billed call is
  logged in `~/.litwik/spend.sqlite` with its wiki, tool, model, tokens and price.
  - It is enforced in the tools themselves (`litwik facets ask`, `litwik dedupe score`, the chat), so a terminal,
    an update and an agent are all held to it. A tool estimates first, does what the month has room for, and says
    what is left and what it would cost; its last line (`spend: {...}`) says the same as data. At the limit the
    free parts of an update go on, the page says what the rest would cost, and one click raises the limit.
  - Prices: TypeSafe's from its list; OpenRouter's from its public list of models (kept for a day), or the cost
    its response states; `price_in_per_m` and `price_out_per_m` on an agent in `~/.litwik/agents.toml` for any
    other endpoint; a model on this computer, or one on your own network (a private address, or a local name)
    that takes no key, is free (a proxy on this computer to a paid service needs its price set). A model billed by use whose price is not known could not be held to the limit, so neither the decision
    tools nor the chat use it until its price is set in `~/.litwik/agents.toml` (0 and 0 for one that costs
    nothing).
  - litwik counts tokens times a list price and cannot see the bill. Keep a limit at the provider too: only
    that one holds if a key leaks, or for what another program spends with it.
  - Work that is not billed is logged apart, in a table of its own, and never counts against the limit: the
    estimate at list prices of what the wiki builder did on your Claude plan, and the tokens of a model on this
    computer ("The wiki builder", below). `python -m litwik.spend` shows it on lines that start "not billed".
- **What became of the prefilter and the calibration** (2026-11-24). Both left the app and the chain.
  - *Prefilter.* The decision model is asked about every undecided candidate, the parked ones included, so a
    local score against scope probes changed nothing once a decision model was there. Probes are no longer part
    of the scope the app edits, of the setup the chat reads and fills in, or of a new wiki's scope file; a scope
    file that has them keeps them. `litwik discover prefilter` still runs from a terminal (with no probes it
    scores against the topic sentence).
  - *Calibration.* A sample screened twice to choose a cut on the probability is gone: the decision model's
    word settles the screening at one number, 0.5 unless the wiki sets its own (`litwik.screen accept`), and a
    wiki's papers are judged again on the full text when they are read. `litwik snowball sample | merge | calib` and `litwik facets eval` still run from a
    terminal, to measure a screening. `litwik calibrate` is another thing (the search's cutoff for "nothing
    close in the corpus") and stays in the chain.
  - A wiki screened with a cut before goes over with `python -m litwik.screen adopt`.

  The screening workflows (`src/litwik/workflows/`) take the wiki's topic as `args.topic`; without it their
  prompts are the AC wiki's, for which they were first written.
- **The outside run.** The other way to have papers read, from before litwik had schedules of its own: a scheduled run
  outside litwik, as a Claude desktop scheduled task
  (on Linux, or without Claude desktop: a systemd timer or a cron line, under [Install](install.md)), Sundays at 07:00
  local time (Claude desktop starts it a few minutes late on purpose), after the plan's weekly allowance resets. It works
  through the backlog, ingests the next batch and, every few weeks, searches for new sources. It also does what litwik's
  own reading does not: it splits pages and carries out approved removals. The app never starts it; Manage sets two of
  the limits it keeps to and shows what it did (`runs.py`).
  - The limits live in `wiki.toml`. Manage writes `weekly_cap_percent`, `paused` and `every_weeks`, every other
    line of the file keeping its bytes; the other keys are set in the file:
    ```
    [runs]
    weekly_cap_percent = 50      # share of each week's plan allowance the wiki's runs may use; past it the run stops and asks the user
    total_ceiling_percent = 90   # a run step is not started if it would take the week's total use past this
    weekly_cost_cap_usd = 0      # optional weekly cap in list-price dollars; 0 = none; whichever limit is reached first applies
    paused = false               # true: the outside run does nothing, and litwik reads no papers into the pages
    [discovery]
    every_weeks = 4              # how often the weekly run also searches for new sources
    last_run = ""                # written by the run: the day it last searched (YYYY-MM-DD)
    ```
    A wiki.toml without the tables runs on these defaults; the first save writes both, a comment on each key.
  - What a share of the plan comes to in papers is worked out from what recent runs recorded, or from a starting
    estimate (0.35% of the allowance and $5 a paper, with linking and integration) until there are any
    (`litwik runs show`). The values are checked by the service.
  - Claude sessions can read the plan's usage and the app cannot, so the run records what it measured in
    `<kb dir>/runs/`: `status.json` for the latest run (written when it starts and when it ends) and
    `history.jsonl`, one line per finished run, with the weekly use before and after, the list-price cost, the
    papers ingested and excluded, the pages made and split, the items flagged, whether it searched, what it
    stopped on, its digest, and any question it has for you. Manage shows that question and each run as one line.
    litwik's own readings are recorded there too, marked `"by": "litwik"`.
  - The run's side: `litwik runs show --json` gives the limits as the run applies them, what the wiki's runs have
    used this week (since the last scheduled start) and what the caps leave, the points and dollars a paper,
    whether a search for new sources is due today (three days early counts, so a late run does not push it back a
    week), the last run and the next one; `litwik runs record FILE [--final]` writes `status.json`, adds a finished
    run to the history, and sets `last_run` when the run searched.
  - **The ingest queue**: papers you want read first, whatever their priority. The batch selection of either run
    (`litwik batch select`) takes them before the papers it chooses itself, in queue order; a paper screened out of
    scope is read too, and the full-text reader decides. **Ingest first** on a work queues it, and Manage's Reading queue shows the papers that wait
    at its top. From a terminal: `litwik runs queue add <OpenAlex id | DOI> [--note TEXT]`, `queue remove <id>`,
    `queue list [--json]`. The id is looked up among the wiki's candidates, and the record kept for the work is
    queued; a paper already in the wiki is refused. The queue is `<kb dir>/runs/queue.jsonl`, one event per line
    (`add`, `remove` or `skip`), and the run writes each paper's state to `queue-state.json`.

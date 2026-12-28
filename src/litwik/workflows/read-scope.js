export const meta = {
  name: 'read-scope',
  description: 'Ingest steps 4-5: read each paper, check its screening decision against the full text, and return its source-page fields',
  whenToUse: 'CLAUDE.md Ingest steps 4-5, after fetch_paper and jats_text and before the source page is written; then build, claims prepare and lean-ingest',
  phases: [{ title: 'Read', detail: 'one agent per paper: abstract, Methods, Results and legends; scope verdict and page fields' }],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run read-scope <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('read-scope runs under litwik: litwik flows run read-scope <args.json>')

// args: { vault, metaFile?, textDir?, model?, effort?, maxTurns?, topic?, tags?: [],
//         papers: [{ citekey, title, year, journal, first_author, text, supp: [], suppText: [], reason, jev }] }
//   text: the paper's text from `litwik jats_text <citekey> --out <dir>`; supp: supplement file names in raw/papers/;
//   suppText: those supplements as text, made by `litwik batch read-args` (pdftotext, antiword, the XML of a .docx), since
//   the reader runs no program; reason: the screeners' one-line inclusion reason; jev: Jev's provisional tags with
//   probabilities, or "none". With metaFile (a paper giving only its citekey), textDir names the folder of the texts.
const MODEL = args.model || 'sonnet'
const EFFORT = args.effort || 'medium'
const TURNS = args.maxTurns || 60
const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only.`

const FIELDS = {
  type: 'object',
  properties: {
    citekey: { type: 'string' },
    in_scope: { type: 'boolean' },
    borderline: { type: 'boolean' },
    scope_reason: { type: 'string' },
    scope_quote: { type: 'string' },
    source_kind: { type: 'string', enum: ['primary', 'review', 'preprint', 'commentary', 'talk', 'notes'] },
    tags: { type: 'array', items: { type: 'string' } },
    species: { type: 'array', items: { type: 'string' } },
    preparation: { type: 'array', items: { type: 'string' } },
    methods: { type: 'array', items: { type: 'string' } },
    areas: { type: 'array', items: { type: 'string' } },
    state_variables: { type: 'array', items: { type: 'string' } },
    supplement_read: { type: 'string' },
    notes: { type: 'string' },
  },
  required: ['citekey', 'in_scope', 'borderline', 'scope_reason', 'scope_quote', 'source_kind', 'tags', 'species', 'preparation',
    'methods', 'areas', 'state_variables', 'supplement_read', 'notes'],
}

// A paper may give only { citekey }: its details are then read from args.metaFile, a JSON object whose "papers"
// list holds the full entries (title, year, journal, first_author, text, supp, reason, jev), which keeps large
// batches' arguments short.
function paperBlock(p) {
  const suppText = p.suppText || []
  const supp = suppText.length
    ? `The supplements as text: ${suppText.join(', ')}. Read one only if the Methods send you there for something the fields below need.`
    : 'No text of them was made, so they are not read: say so in "supplement_read" if the Methods send you there.'
  if (!p.title) {
    return `Paper: ${p.citekey}. Its details are in ${args.metaFile}: find the entry with "citekey": "${p.citekey}" in its "papers" list. It gives the title, year, journal and first author; "text", the full text with every figure legend (made from the JATS XML by \`litwik jats_text\`; read it in parts if a read stops early); "supp", the supplement files in raw/papers/, if any; "suppText", those supplements as text (read one only if the Methods send you there for something the fields below need); "reason", the screeners' one-line inclusion reason from the title and abstract; and "jev", Jev's provisional tags from the abstract, with probabilities.`
  }
  return `Paper: ${p.citekey}: "${p.title}" (${p.first_author} et al., ${p.year}, ${p.journal}).
Full text with every figure legend: ${p.text}. It was made from the JATS XML by \`litwik jats_text\`; read it in parts if a read stops early.
${p.supp.length ? `Supplement files in raw/papers/: ${p.supp.join(', ')}. ${supp}` : 'No supplement files were fetched.'}
The screeners included it from its title and abstract, with this reason: "${p.reason}".
Jev's provisional tags from the abstract (probabilities): ${p.jev}.`
}

// Step 3's fields. A wiki whose scope file has a topic (args.topic) gives its own tags; the AC wiki has none, and keeps its text.
const FILL = args.topic ? `3. If in scope, fill the source page's fields (CLAUDE.md section 3) from the full text, mainly the Methods: short items, not sentences.
   - "tags": only tags from this list, for what the paper actually studied or used: ${(args.tags || []).join(', ') || '(the wiki has none: give an empty list)'}. Add status/stub never.
   - "species" (e.g. mouse, with strain or Cre lines in "methods" or "preparation" if relevant), "preparation" (awake or anesthetized and the agent, head-fixed or freely moving, task), "methods" (recording and manipulation methods, specific), "areas" (with layers where the paper restricts to them), "state_variables" (the conditions the paper compares, or an empty list).
` : `3. If in scope, fill the source page's fields (CLAUDE.md section 3) from the full text, mainly the Methods. Look at the frontmatter of ${args.vault}/wiki/sources/zhou-2014-scaling-down.md for the level of detail: short items, not sentences.
   - "tags": only tags from the CLAUDE.md section 4 vocabulary (state/, area/, cell/, mod/, species/, method/), for what the paper actually studied or used. Follow the state-tag definitions in CLAUDE.md and ${args.vault}/wiki/concepts/behavioral-state-variables.md: state/arousal needs arousal directly monitored (pupil, cortical state) or manipulated; state/engagement needs a task contrasted with passive listening; state/context needs task rules, sets or environments, not every comparison of conditions. Add status/stub never.
   - "species" (e.g. mouse, with strain or Cre lines in "methods" or "preparation" if relevant), "preparation" (awake or anesthetized and the agent, head-fixed or freely moving, treadmill or wheel, task), "methods" (recording and manipulation methods, specific), "areas" (with layers where the paper restricts to them), "state_variables" (the state variables the study manipulated or measured, in the wiki's words: arousal, locomotion, movement, engagement, attention, expectation, reward, learning, context, sleep-anesthesia).
`

function prompt(p) {
  return `You are doing Ingest steps 4 and 5 (CLAUDE.md section 6) for one paper of the wiki in ${args.vault}: read the paper and check its screening decision against the full text. ${ONE_STEP} Write no files; return the fields.

${paperBlock(p)}
The scope rules are the "rules" string in ${args.vault}/config/scope.json; read them.

1. Read the abstract, the whole Methods, and enough of the Results and figure legends to know what was recorded, manipulated and measured, in which species, preparation, areas, layers and cell types.
2. Scope: decide whether the full text is in scope under the rules. "borderline" is true when a reasonable reader could differ on whether a condition of the rules is met (say which in "notes"), and false when the rules settle it. In "scope_reason" give one line naming the in-scope variable and area (or why it is out), and in "scope_quote" copy the full-text sentence that settles it (verbatim, at most 40 words).
${FILL}   - No commas inside a list item (the frontmatter is YAML flow lists); use parentheses or semicolons instead. Keep each item under about 12 words.
   - "source_kind": primary (a meta-analysis that pools data itself is primary) unless the full text is a review, commentary or other. Reviews and commentaries are listed and searchable, and are not read into the wiki, so decide it on whether the paper reports data of its own.
4. "supplement_read": which supplement you read and what it held, or "none".
5. "notes": anything the page writer must know: a conflict between the full text and the abstract, Methods that are only in a supplement, an author-manuscript title that differs, figures cited but missing from the text, or tags that differ from Jev's and why (one line each). Empty if nothing.
If the paper is out of scope, give empty lists for the fields and say why in scope_reason.`
}

async function once(text, o) {
  const first = await agent(text, o)
  if (first && first.citekey) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(text, { ...o, label: `${o.label}:retry` })
  return second && second.citekey ? second : null
}

log(`${args.papers.length} papers: read, scope check and page fields (${MODEL}, effort ${EFFORT})`)
// What a reader may read: its paper's text and supplements, the scope rules and, in the AC wiki, the two pages the prompt names. It writes nothing.
function reads(p) {
  const own = p.title ? [p.text, ...(p.suppText || [])]
    : args.textDir ? [`${args.textDir}/${p.citekey}.txt`, `${args.textDir}/${p.citekey}-supp-*.txt`] : []
  return [...own, ...(args.metaFile ? [args.metaFile] : []), `${args.vault}/config/scope.json`,
    ...(args.topic ? [] : [`${args.vault}/wiki/sources/zhou-2014-scaling-down.md`, `${args.vault}/wiki/concepts/behavioral-state-variables.md`])]
}
const out = await parallel(args.papers.map((p) => () =>
  once(prompt(p), { label: `read:${p.citekey}`, phase: 'Read', schema: FIELDS, model: MODEL, effort: EFFORT, tools: ['read'], read: reads(p),
    maxTurns: TURNS })))
const missing = args.papers.filter((p, i) => !out[i]).map((p) => p.citekey)
if (missing.length) log(`No result for: ${missing.join(', ')}`)
return { results: out.filter(Boolean), missing }

export const meta = {
  name: 'propagate-corrections',
  description: 'Check every topic-page line that cites a corrected paper against the corrections, propose edits, and check the edits blind',
  whenToUse: 'CLAUDE.md Process inbox step 2 (a correction changes a claim cited elsewhere), after litwik batch reread-cites; then litwik batch reread-apply',
  phases: [
    { title: 'Edit', detail: 'one agent per corrected paper: which citing lines no longer hold, and the smallest edit' },
    { title: 'Check', detail: 'a blind check of each edit against the paper' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run propagate-corrections <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('propagate-corrections runs under litwik: litwik flows run propagate-corrections <args.json>')

// args (litwik batch reread-cites writes them to <kb dir>/ingest/<batch>/cites-args.json):
//   { wiki, root, out, input, papers: [{ citekey, lines }], model?, effort? }
const PAPERS = args.papers.map((p) => ({ ...p, input: `${args.root}/${p.citekey}.json`, page: `${args.out}/${p.citekey}.page.md`,
  text: `${args.input}/${p.citekey}.txt`, edits: `${args.root}/${p.citekey}.edits.json`, checked: `${args.root}/${p.citekey}.checked.json` }))
const TURNS = { edit: 80, check: 60, ...(args.maxTurns || {}) }
// The editor reads what changed, the paper, its page and the wiki's pages, and writes its proposed edits; the checker reads
// the same and the edits, and writes its verdicts. Neither edits a page: litwik batch reread-apply does, afterwards.
const LIMITS = {
  edit: (p) => ({ tools: ['read', 'write'], read: [p.input, p.page, p.text, args.wiki], write: [p.edits] }),
  check: (p) => ({ tools: ['read', 'write'], read: [p.input, p.page, p.text, p.edits, args.wiki], write: [p.checked] }),
}
const MODEL = args.model || 'opus'
const EFFORT = args.effort || 'medium'
const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only.`
const EDITED = {
  type: 'object',
  properties: { citekey: { type: 'string' }, lines_read: { type: 'integer' }, edits: { type: 'integer' } },
  required: ['citekey', 'lines_read', 'edits'],
}
const CHECKED = {
  type: 'object',
  properties: { citekey: { type: 'string' }, edits: { type: 'integer' }, accepted: { type: 'integer' } },
  required: ['citekey', 'edits', 'accepted'],
}

const editPrompt = (p) => `A paper's record in a research wiki has been corrected after a check against its figures. Topic pages of the wiki cite the paper; find the lines that the corrections make wrong, and write the smallest edit for each. ${ONE_STEP}

Paper: ${p.citekey}
- what changed, and every line that cites it (${p.lines} lines): ${p.input}. "corrections" are the changes of substance; "findings" and "items" give each changed general finding and evidence item before and after; "lines" gives the page, the line number and the line's full text.
- its corrected source page: ${p.page}; its full text: ${p.text} (each passage starts with "=== <pid> | <kind> | <section>")
- the topic pages are under ${args.wiki} (concepts, circuits, methods, debates, syntheses, overview.md): open one only when a line alone does not settle the question.

1. Read what changed, then the corrected source page.
2. Read every line. For each clause that rests on this paper, ask whether it still holds as written: the result, its direction, the numbers, the panel it cites, the population, the scope, the hedge. Most lines need no edit: a change of wording in the record, or a detail the line never mentions, is no reason to edit. A clause that rests on other papers is not yours to judge.
   Edit a line when it states something the paper or its figures contradict, gives a number or panel that was corrected, claims more than the corrected record allows, or leaves out a qualifier that changes what a reader concludes.
3. For each edit, change as few words as possible: correct, qualify or attribute ("the authors report; the plotted values do not show it"). Keep every other paper's claims and links exactly, the line's markup (bullet, table pipes, callout markers "> [!warning]"), and the link to this paper unless nothing on the line rests on it any more.
   "old" is copied character for character from the line (the whole line, or a stretch of it long enough to be unique on the page); "new" replaces it.
4. Write ${p.edits} as one JSON list, in the order of the lines (an empty list when none is needed):
[{"page": "<page name without .md>", "line": 12, "old": "...", "new": "...", "why": "<at most 30 words: which correction, and what was wrong>"}]
   Re-read it and make sure it parses.

Do not edit any page, and write no other file. Return the citekey, how many lines you read and how many edits you propose.`

const checkPrompt = (p) => `You are checking edits proposed to topic pages of a research wiki, blind: another agent read corrections to one paper's record and proposed changes to lines that cite it. Accept only edits that are right and needed. ${ONE_STEP}

Paper: ${p.citekey}
- what changed in its record, and the lines that cite it: ${p.input}
- its full text: ${p.text} (each passage starts with "=== <pid> | <kind> | <section>"); its corrected source page: ${p.page}
- the proposed edits: ${p.edits} (a JSON list; number them from 0)

For each edit, find the paper's own words (and, for a value marked "read from" a figure, what the corrected source page says), and judge:
- is the new wording supported by the paper, as written: direction, numbers, panel, population, scope and hedge?
- was the old wording really wrong, or claiming more than the paper supports? An edit that only rephrases is not needed: refuse it.
- does it leave everything that rests on other papers as it was (claims, links, table structure, callout markers)?
Write ${p.checked} as one JSON list, one object per edit in order:
[{"n": 0, "ok": true | false, "note": "<at most 30 words; for a refusal, what is wrong>"}]

Do not edit any other file. Return the citekey, the number of edits and how many you accept.`

async function once(prompt, o, usable) {
  const first = await agent(prompt, o)
  if (first && usable(first)) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(prompt, { ...o, label: `${o.label}:retry` })
  return second && usable(second) ? second : null
}

log(`${PAPERS.length} papers; ${MODEL}, effort ${EFFORT}`)
const results = await pipeline(
  PAPERS,
  (p) => once(editPrompt(p), { label: `edit:${p.citekey}`, phase: 'Edit', schema: EDITED, model: MODEL, effort: EFFORT, maxTurns: TURNS.edit,
    ...LIMITS.edit(p) }, (x) => x.lines_read > 0),
  async (edited, p) => {
    if (!edited) return { citekey: p.citekey, edited: null }
    if (!edited.edits) return { citekey: p.citekey, edited, checked: 'no edits' }
    const checked = await once(checkPrompt(p), { label: `check:${p.citekey}`, phase: 'Check', schema: CHECKED, model: MODEL, effort: EFFORT,
      maxTurns: TURNS.check, ...LIMITS.check(p) }, () => true)
    return { citekey: p.citekey, edited, checked }
  },
)
return { results: results.filter(Boolean) }

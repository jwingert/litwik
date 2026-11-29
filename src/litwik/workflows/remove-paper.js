export const meta = {
  name: 'remove-paper',
  description: 'Take one paper out of the wiki pages that cite it: per page, an editor removes it, a blind checker judges that nothing else changed and nothing unsupported is left, and the editor revises once when the checker finds problems',
  whenToUse: 'CLAUDE.md section 6, "Decisions agents make": a paper already in the wiki is ruled out of scope. After python -m litwik.removal plan <citekey>; then check, apply, and litwik discover import',
  phases: [
    { title: 'Edit', detail: 'one agent per page: the page without the paper, until the tool passes it' },
    { title: 'Check', detail: 'blind check of what changed and of what is left' },
    { title: 'Revise', detail: 'the editor fixes what the checker found, and a fresh checker judges again' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run remove-paper <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('remove-paper runs under litwik: litwik flows run remove-paper <args.json>')

// args (python -m litwik.removal plan writes them to <kb dir>/removal/<citekey>/args.json):
//   { citekey, cite, title, reason, root, scratch, sources, texts, command, date, pages: [{ page, type, kind, mentions, edited }],
//     effort?: { edit, check, revise }, model?: { edit, check, revise }, reading?: 'sections' }
//   pages: those no blind check has approved. One that is edited and passes the tool's check is only checked.
//   root: <kb dir>/removal/<citekey>. Each page's work files follow from it: in/<page>.md (the page as it is), in/<page>.json
//   (what on it cites the paper), out/<page>.md (the page without it), diff/<page>.txt (what changed, written by `check`)
//   and review/<page>.json (the checker's verdict, which `apply` reads). A page may give other paths of its own.
// The agents read the wiki and write only those files; `python -m litwik.removal apply` changes the wiki afterwards, when
// every page passes its check and a blind checker has approved it as it stands (review/<page>.json, not older than the page).
const EFFORT = { edit: 'medium', check: 'medium', revise: 'medium', ...(args.effort || {}) }
const MODEL = { ...(args.model || {}) }
// reading: 'sections' (for pages too large to read whole, such as a 150 KB one): the agents read the parts of the page that
// can rest on the paper, and search the rest. The default reads all of its prose.
const SECTIONS = args.reading === 'sections'
const PARTS = (file) => `the title and lead, the Summary (or Current verdict), the scope, every section (to its next heading) that holds a place listed in "cited_at", "uncited_beside_it" or "surname_without_a_year_at", and the sections on contradictions and open questions. Search the rest of ${file} with the Grep tool for the paper's author names and for the two or three most distinctive terms of "its_findings_on_this_page", and read around each hit. Do not read the other sections or the generated regions`
const CHECK = (p) => `the litwik tool with the command ["removal", "check", "${args.citekey}", "--pages", "${p.page}"]`
const PAPER = `${args.cite}, "${args.title}" (citekey ${args.citekey})`
const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.`

const EDITED = {
  type: 'object',
  properties: {
    page: { type: 'string' }, page_written: { type: 'boolean' }, check_passed: { type: 'boolean' },
    deleted: { type: 'integer' }, kept_without_it: { type: 'integer' }, callouts_deleted: { type: 'integer' }, note: { type: 'string' },
  },
  required: ['page', 'page_written', 'check_passed', 'deleted', 'kept_without_it', 'callouts_deleted', 'note'],
}
const CHECKED = {
  type: 'object',
  properties: {
    page: { type: 'string' }, approve: { type: 'boolean' },
    problems: {
      type: 'array',
      items: {
        type: 'object',
        properties: { where: { type: 'string' }, severity: { type: 'string', enum: ['major', 'minor'] }, problem: { type: 'string' } },
        required: ['where', 'severity', 'problem'],
      },
    },
  },
  required: ['page', 'approve', 'problems'],
}

const INPUT = (p) => `${p.input} says what on the page concerns the paper:
   - "cited_at": each sentence, table row, callout sentence, heading and figure that links to it or names it, with its line, its section and the other papers it cites ("others");
   - "uncited_beside_it": sentences that cite no paper and stand in one paragraph, list item or callout with a sentence that cites it. They often go on with its results ("They also ...", "(Fig. 3)"), and then they rest on it too;
   - "surname_without_a_year_at": sentences with its first author's surname alone, about this paper or about another one of that author;
   - "callouts_that_cite_it": those callouts in full;
   - "its_findings_on_this_page": the results of the paper that the page was written from. They show what on the page rests on the paper without citing it;
   - "generated_regions": the lines of the tables and lists that a tool makes. They are made again without the paper; nobody edits them.`

function rules(p) {
  const claims = ['concept', 'circuit', 'method', 'debate', 'overview', 'synthesis'].includes(p.type)
  const more = p.type === 'debate' ? `
   - On this debate page, its rows leave the evidence tables. When the verdict or a reconciliation hypothesis rested on it, give the verdict that the remaining evidence supports, with its one-line reason.`
    : claims ? '' : `
   - This page (type: ${p.type}) is not one of the wiki's pages of claims: what has to go is the links to the paper, and what the wiki says on the strength of it (an item under Connections, a comparison with it). What the page's own paper says of it, or a reading-list entry found through it, stays, with the paper named in plain text ("${args.cite}") where it has to be named.`
  return `What taking it out means:
   - A sentence, list item, table row or figure that rests only on the paper is deleted. Mend what referred back to it ("this", "by contrast", "both studies", "the latter", "the same cells").
   - A sentence that other papers support too is kept: drop the paper's citation with its figure panel, and whatever only this paper shows in it (a number, a species, a condition, a clause). What stays must be what the papers still cited show. Their findings are in the page's evidence table (the generated region; search it for the citekey) and on their source pages in ${args.sources}; a detail neither gives can be looked up in ${args.texts}/<citekey>.txt, the paper's text. Where they show less than the sentence says, narrow the sentence to what they show.
   - Statements that rest on it without citing it: further results of it in the sentences beside a citation ("uncited_beside_it": delete those that are its own, keep those that the other papers of the passage or the page itself say), the Summary (on a debate page the Current verdict), the scope, section leads, "*Wiki note:*" syntheses, counts ("three studies", "all but one"), comparisons with it, and mentions by its author's name alone.
   - A Contradiction callout or an open question is deleted only when nothing is left of it without the paper. Where the conflict or the question stands between other papers, keep it and take the paper out of it. A callout that does not name the paper stays exactly as it is, and none is added.${more}
   - A heading goes when nothing is left under it.
   - Frontmatter: take ${args.citekey} out of "sources", and change nothing else there (the tool sets "updated" when it installs the page; a page left with fewer than three cited papers may gain status/needs-sources in "tags").
   - Nothing is added: no claim, citation, link or callout, and no remark that a paper was taken out.
   - Everything else on the page stays as it is, word for word, and so do the generated regions.`
}

function editPrompt(p) {
  return `You are taking one paper out of one page of a research wiki, because a second reader of its full text ruled it out of the wiki's scope. ${ONE_STEP}

The paper: ${PAPER}. Why it is out of scope: ${args.reason || '(not given)'}. It leaves the whole wiki, with its source page, its findings and its rows in the evidence tables, so nothing on this page may rest on it or point to it any more.

The page: ${p.page} (${p.type}), copied to ${p.before}. Do not edit that copy, or any file of the wiki. ${INPUT(p)}

1. ${p.out} is a copy of the page, made before you started. Work on ${p.out} by editing parts of it. Never retype the page: it is long, and every other word of it must stay as it is.
2. ${SECTIONS ? `Read the parts of ${p.out} that can rest on the paper: ${PARTS(p.out)}. Find` : `Read the prose of ${p.out}, all of it outside the generated regions, and find`} every place where the paper is cited or named, and every statement that rests on it without citing it.
3. Take the paper out. ${rules(p)}
4. Check the page with ${CHECK(p)}. It compares your page with the copy and prints what is still wrong; fix that and run it again until it says "${p.page}: passes". Its notes list what you changed or added beyond the paper's own text: each must be something that the paper's going makes necessary.

Write only ${p.out}.
Return the page, whether it is written, whether the check passes, how many sentences (each one counted), table rows and figures you deleted, how many you kept without the paper, how many callouts you deleted, and a one-line note on anything the checker should look at.`
}

function checkPrompt(p, earlier) {
  return `You are checking, blind, a page of a research wiki from which one paper has been taken out: you see the page before and after, not how it was done. Be strict: a tool puts the page into the wiki as it is, and nobody reads it again. ${ONE_STEP}

The paper taken out: ${PAPER}. Why it is out of scope: ${args.reason || '(not given)'}. Its source page, its findings and its rows in the evidence tables leave the wiki too.
The page before: ${p.before}. The page after: ${p.out}. ${INPUT(p)}
First check the page with ${CHECK(p)}. It counts what can be counted, prints its notes, and writes what changed, sentence by sentence ("-" before, "+" after), to ${p.diff}. Read that file whole: it is the list of changes to judge, and a page that passes the check can still be wrong. Then read the page after${SECTIONS ? `, in these parts: ${PARTS(p.out)}` : ', all its prose outside the generated regions'}.

Judge:
- Nothing else changed. Every change in that file is one that the paper's going makes necessary. No claim, qualifier, hedge, number, citation, figure panel, callout, heading or link that concerns other papers was lost, weakened or reworded without need. Mending a reference to deleted text is fine.
- Nothing unsupported is left. No statement still rests on the paper: in the Summary or verdict, the scope, section leads, "*Wiki note:*" syntheses, tables, counts, comparisons, or under its author's name alone (compare "its_findings_on_this_page", "uncited_beside_it" and "surname_without_a_year_at"; the check's notes name the sentences of the second kind that are left). Every sentence that lost this paper's citation is supported, as it now reads, by the papers it still cites: direction, species, area, layer, cell type, state variable, numbers and figure panels. Their findings are in the page's evidence table (the generated region; search it for the citekey) and on their source pages in ${args.sources}; a detail neither gives can be looked up in ${args.texts}/<citekey>.txt, the paper's text.
- Nothing was deleted that stands without it: each deleted sentence, row, callout and heading rested on the paper alone.
- Nothing was added: no claim, citation, link or callout, and no remark that a paper was taken out.
- It reads as a page: no "this" or "both" that refers to nothing, no empty list item or heading, no broken table.
${earlier ? `An earlier check found the problems below, which the editor has since tried to fix. Say for each whether it is fixed, and report any that is not, and any new problem.\n${JSON.stringify(earlier)}\n` : ''}
Write ${p.review}, as JSON: {"approve": true or false, "problems": [{"where": "<line of the page before, as in the list of changes, or section>", "severity": "major" or "minor", "problem": "<at most 40 words; name the paper concerned>"}]}. "approve" is true only when the page can go into the wiki as it is, with at most wording nits that you list as minor.
Edit no other file, and run no other command (reading and searching files is fine).
Return the page, approve and the problems, the same as in the file.`
}

function revisePrompt(p, problems) {
  return `You are revising a page of a research wiki from which one paper is being taken out, after a blind check found problems. ${ONE_STEP}

The paper: ${PAPER}. Why it is out of scope: ${args.reason || '(not given)'}.
The page before: ${p.before} (do not edit it). The page without the paper, which you revise: ${p.out}. ${INPUT(p)}
The checker's problems:
${JSON.stringify(problems)}

Fix every problem, major and minor, in ${p.out} by editing it, and change nothing else. Text to be restored is copied from the page before, word for word. Where you are sure a problem is mistaken, leave that part as it is and say why in your note. ${rules(p)}

Then check the page with ${CHECK(p)}, and fix what it prints until it says "${p.page}: passes".
Write only ${p.out}.
Return the page, whether it is written, whether the check passes, how many sentences (each one counted), table rows and figures are deleted and how many kept without the paper in all, how many callouts are deleted, and a note naming what you changed and any problem you left, with the reason.`
}

// One retry in a fresh agent when an agent returns nothing or an empty result (a safety-classifier stop; a fallback
// model that answered something else).
async function once(prompt, o, usable) {
  const first = await agent(prompt, o)
  if (first && usable(first)) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(prompt, { ...o, label: `${o.label}:retry` })
  return second && usable(second) ? second : null
}

// What each stage may read, write and run: the page's own work files, the wiki's source pages and the papers' text, and
// the check of this removal on this page.
const TURNS = { edit: 150, check: 100, revise: 120, ...(args.maxTurns || {}) }
function limits(stage, p) {
  const read = [p.before, p.input, p.diff, args.sources, args.texts]
  const run = { commands: ['removal check'], names: [args.citekey, p.page] }
  if (stage === 'check') return { tools: ['read', 'write', 'run'], ...run, read: [...read, p.out], write: [p.review] }
  return { tools: ['read', 'write', 'run'], ...run, read, write: [p.out], ...(stage === 'edit' ? { copyFirst: [[p.before, p.out]] } : {}) }
}

function opts(stage, p, schema, phase, label) {
  const o = { label: `${label || stage}:${p.page}`, phase, schema, effort: EFFORT[stage], maxTurns: TURNS[stage], ...limits(stage, p) }
  if (MODEL[stage]) o.model = MODEL[stage]
  return o
}

const file = (p, folder, ext) => `${args.root}/${folder}/${p.page}.${ext}`
const PAGES = args.pages.map((p) => ({ input: file(p, 'in', 'json'), before: file(p, 'in', 'md'), out: file(p, 'out', 'md'),
  diff: file(p, 'diff', 'txt'), review: file(p, 'review', 'json'), ...p }))
log(`${args.citekey}: ${PAGES.length} pages, ${PAGES.filter((p) => p.edited).length} of them edited already; effort ${JSON.stringify(EFFORT)}`)
const results = await pipeline(
  PAGES,
  (p) => (p.edited ? { page: p.page, page_written: true, check_passed: true, note: 'edited earlier' }
    : once(editPrompt(p), opts('edit', p, EDITED, 'Edit'), (r) => r.page_written)),
  async (edited, p) => {
    if (!edited || !edited.check_passed) {
      return { page: p.page, edited, approved: false, reason: edited ? 'the edited page does not pass the check' : 'no edited page' }
    }
    const checked = await once(checkPrompt(p, null), opts('check', p, CHECKED, 'Check'), () => true)
    return { page: p.page, edited, checked, approved: !!(checked && checked.approve), reason: checked ? '' : 'no check' }
  },
  async (r, p) => {
    if (r.approved || !r.checked) return { ...r, rounds: 1, problems: r.checked ? r.checked.problems : [] }
    const revised = await once(revisePrompt(p, r.checked.problems), opts('revise', p, EDITED, 'Revise'), (x) => x.page_written)
    if (!revised || !revised.check_passed) {
      return { ...r, revised, rounds: 2, problems: r.checked.problems, reason: revised ? 'the revised page does not pass the check' : 'no revision' }
    }
    const rechecked = await once(checkPrompt(p, r.checked.problems), opts('check', p, CHECKED, 'Revise', 'recheck'), () => true)
    return { ...r, revised, rechecked, rounds: 2, approved: !!(rechecked && rechecked.approve),
      problems: rechecked ? rechecked.problems : r.checked.problems, reason: rechecked ? '' : 'no recheck' }
  },
)
const done = results.filter(Boolean)
const approved = done.filter((r) => r.approved).map((r) => r.page)
const notApproved = PAGES.filter((p, i) => !results[i] || !results[i].approved).map((p) => p.page)
if (notApproved.length) log(`Not approved, so the paper is not to be taken out yet: ${notApproved.join(', ')}`)
return { results: done, approved, notApproved,
  next: notApproved.length ? `fix ${notApproved.join(', ')} and have them checked again` : `${args.command} check ${args.citekey}, then apply` }

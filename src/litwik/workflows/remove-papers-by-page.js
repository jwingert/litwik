export const meta = {
  name: 'remove-papers-by-page',
  description: 'Take a set of papers out of the wiki pages that cite them, each page edited once for all of them: per page, an editor removes them, a blind checker judges that nothing else changed and nothing unsupported is left, and the editor revises once when the checker finds problems',
  whenToUse: 'Many papers leave the wiki for one reason (out of focus, CLAUDE.md section 6). After python -m litwik.removal_set plan <name>; then check, and apply once the human has agreed. One paper alone: remove-paper.js',
  phases: [
    { title: 'Edit', detail: 'one agent per page: the page without the leaving papers, until the tool passes it' },
    { title: 'Check', detail: 'blind check of what changed and of what is left' },
    { title: 'Revise', detail: 'the editor fixes what the checker found, and a fresh checker judges again' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run remove-papers-by-page <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('remove-papers-by-page runs under litwik: litwik flows run remove-papers-by-page <args.json>')

// args: the contents of <kb dir>/removal/sets/<name>/args.json, which python -m litwik.removal_set plan writes:
//   { name, reason, papers, root, scratch, sources, texts, command, date, pages: [{ page, type, kind, mentions, papers, edited }] }
// and, added by whoever runs it:
//   only?: ['<page>', ...]     run it on these pages of the set and no others (for measuring one page)
//   model?: { edit, check, revise }   default: edit and revise on Sonnet, check on Opus
//   effort?: { edit, check, revise }  default: medium
//   reading?: 'sections' | 'whole'    default 'sections': the agents read the parts of a page that can rest on the leaving
//                                     papers and search the rest; 'whole' reads all of its prose
// pages: those no blind check has approved. One that is edited and passes the tool's check is only checked.
// root: <kb dir>/removal/sets/<name>. Each page's work files follow from it: in/<page>.md (the page as it is), in/<page>.json
// (the leaving papers on it, and what cites them), out/<page>.md (the page without them), diff/<page>.txt (what changed,
// written by `check`) and review/<page>.json (the checker's verdict, which `apply` reads).
// A workflow script has no file access: the agents read and write these files. They write nothing in the wiki;
// `python -m litwik.removal_set apply` changes the wiki afterwards, with the human's OK.
const EFFORT = { edit: 'medium', check: 'medium', revise: 'medium', ...(args.effort || {}) }
const MODEL = { edit: 'sonnet', check: 'opus', revise: 'sonnet', ...(args.model || {}) }
const SECTIONS = args.reading !== 'whole'
const fwd = (s) => String(s).split(String.fromCharCode(92)).join('/')
const ROOT = fwd(args.root), SOURCES = fwd(args.sources), TEXTS = fwd(args.texts)
const PARTS = (file) => `the title and lead, the Summary (or Current verdict), the scope, every section (to its next heading) that holds a place listed in "cited_at", "uncited_beside_them" or "surname_without_a_year_at", and the sections on contradictions and open questions. Search the rest of ${file} with the Grep tool for the first author's name of each leaving paper ("papers") and for the two or three most distinctive terms of each one's "its_findings_on_this_page", and read around each hit. Do not read the other sections or the generated regions`
const CHECK = (p) => `the litwik tool with the command ["removal_set", "check", "${args.name}", "--pages", "${p.page}"]`
const WHY = `Why they leave: ${args.reason || '(not given)'}`
const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.`

const EDITED = {
  type: 'object',
  properties: {
    page: { type: 'string' }, page_written: { type: 'boolean' }, check_passed: { type: 'boolean' },
    deleted: { type: 'integer' }, kept_without_them: { type: 'integer' }, callouts_deleted: { type: 'integer' }, note: { type: 'string' },
  },
  required: ['page', 'page_written', 'check_passed', 'deleted', 'kept_without_them', 'callouts_deleted', 'note'],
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

const INPUT = (p) => `${p.input} says what on the page concerns them:
   - "papers": the leaving papers this page cites or names (${p.papers} of the ${args.papers} that leave the wiki), each with its citekey, its short citation, how the prose names it ("named_as"), and "its_findings_on_this_page": the results of it that the page was written from. They show what on the page rests on it without citing it;
   - "cited_at": each sentence, table row, callout sentence, heading and figure that links to one of them or names one, with its line, its section, the leaving papers in it ("papers") and the other papers it cites ("others": these stay);
   - "uncited_beside_them": sentences that cite no paper and stand in one paragraph, list item or callout with a sentence that cites a leaving paper. They often go on with its results ("They also ...", "(Fig. 3)"), and then they rest on it too;
   - "surname_without_a_year_at": sentences with the first author's surname of a leaving paper alone, about that paper or about another one of that author;
   - "callouts_that_cite_them": those callouts in full, each with the leaving papers in it;
   - "evidence_table_rows": how many rows of the page's evidence table are theirs, of how many. The table is a generated region: a tool makes it again without them, and nobody edits it. It tells you how much of the page's evidence leaves;
   - "generated_regions": the lines of the tables and lists that a tool makes.`

function rules(p) {
  const claims = ['concept', 'circuit', 'method', 'debate', 'overview', 'synthesis'].includes(p.type)
  const more = p.type === 'debate' ? `
   - On this debate page, their rows leave the evidence tables. When the verdict or a reconciliation hypothesis rested on them, give the verdict that the remaining evidence supports, with its one-line reason.`
    : claims ? '' : `
   - This page (type: ${p.type}) is not one of the wiki's pages of claims: what has to go is the links to the leaving papers, and what the wiki says on the strength of them (an item under Connections, a comparison with one). What the page's own paper says of one of them, or a reading-list entry found through one, stays, with the paper named in plain text (its short citation, as in "papers") where it has to be named.`
  return `What taking them out means:
   - A sentence, list item, table row or figure that rests only on leaving papers is deleted. Mend what referred back to it ("this", "by contrast", "both studies", "the latter", "the same cells").
   - A sentence that staying papers support too is kept: drop each leaving paper's citation with its figure panel, and whatever only the leaving papers show in it (a number, a species, an area, a condition, a clause). What stays must be what the papers still cited show, and every citation of a staying paper stays. Their findings are in the page's evidence table (the generated region; search it for the citekey) and on their source pages in ${SOURCES}; a detail neither gives can be looked up in ${TEXTS}/<citekey>.txt, the paper's text. Where they show less than the sentence says, narrow the sentence to what they show.
   - Statements that rest on leaving papers without citing them: further results of one in the sentences beside a citation ("uncited_beside_them": delete those that are its own, keep those that the staying papers of the passage or the page itself say), the Summary (on a debate page the Current verdict), the scope, section leads, "*Wiki note:*" syntheses, counts ("three studies", "all but one"), generalizations across systems or species that only the leaving papers carried, comparisons with them, and mentions by an author's name alone.
   - A sentence that names no leaving paper and does not rest on one stays exactly as it is, with its citations. When it only referred back to deleted text, mend the reference and keep its claim and its citations.
   - A Contradiction callout or an open question is deleted only when nothing is left of it without the leaving papers. Where the conflict or the question stands between staying papers, keep it and take the leaving papers out of it. A callout that names none of them stays exactly as it is, and none is added.${more}
   - A heading goes when nothing is left under it. A section that keeps some of its content keeps its heading, also when little is left: do not pad it, and do not merge sections.
   - Frontmatter: take the leaving papers out of "sources", and change nothing else there (the tool sets "updated" when it installs the page; a page left with fewer than three cited papers may gain status/needs-sources in "tags").
   - Nothing is added: no claim, citation, link or callout, and no remark that papers were taken out.
   - Everything else on the page stays as it is, word for word, and so do the generated regions.`
}

function editPrompt(p) {
  return `You are taking a set of papers out of one page of a research wiki. ${args.papers} papers leave the whole wiki together, each with its source page, its findings and its rows in the evidence tables; ${p.papers} of them are cited or named on this page, at ${p.mentions} places. Nothing on the page may rest on them or point to them any more. ${ONE_STEP}

${WHY}. The papers are not wrong: they are outside what the wiki is about, so what only they showed leaves the page, and what staying papers show stays.

The page: ${p.page} (${p.type}), copied to ${p.before}. Do not edit that copy, or any file of the wiki. ${INPUT(p)}

1. ${p.out} is a copy of the page, made before you started. Work on ${p.out} by editing parts of it. Never retype the page: it is long, and every other word of it must stay as it is.
2. Read ${p.input}. ${SECTIONS ? `Then read the parts of ${p.out} that can rest on the leaving papers: ${PARTS(p.out)}. Find` : `Then read the prose of ${p.out}, all of it outside the generated regions, and find`} every place where a leaving paper is cited or named, and every statement that rests on one without citing it.
3. Take them out. ${rules(p)}
4. Check the page with ${CHECK(p)}. It compares your page with the copy and prints what is still wrong; fix that and run it again until it says "${p.page}: passes". Its notes list what you changed or added beyond the leaving papers' own text, and the staying papers that are cited less often than before: each must be something that the papers' going makes necessary.

Write only ${p.out}.
Return the page, whether it is written, whether the check passes, how many sentences (each one counted), table rows and figures you deleted, how many you kept without the leaving papers, how many callouts you deleted, and a one-line note on anything the checker should look at.`
}

function checkPrompt(p, earlier) {
  return `You are checking, blind, a page of a research wiki from which a set of papers has been taken out: you see the page before and after, not how it was done. Be strict: a tool puts the page into the wiki as it is, and nobody reads it again. ${ONE_STEP}

${args.papers} papers leave the whole wiki together, with their source pages, their findings and their rows in the evidence tables; ${p.papers} of them were cited or named on this page. ${WHY}.
The page before: ${p.before}. The page after: ${p.out}. ${INPUT(p)}
First check the page with ${CHECK(p)}. It counts what can be counted, prints its notes, and writes what changed, sentence by sentence ("-" before, "+" after), to ${p.diff}. Read that file whole: it is the list of changes to judge, and a page that passes the check can still be wrong. Then read ${p.input} and the page after${SECTIONS ? `, in these parts: ${PARTS(p.out)}` : ', all its prose outside the generated regions'}.

Judge:
- Nothing else changed. Every change in that file is one that the papers' going makes necessary. No claim, qualifier, hedge, number, citation, figure panel, callout, heading or link that concerns staying papers was lost, weakened or reworded without need. Mending a reference to deleted text is fine. Where the check notes a staying paper cited less often, or a sentence that went though it names no leaving paper, find the sentence: it went rightly only if it rested on a leaving paper.
- Nothing unsupported is left. No statement still rests on a leaving paper: in the Summary or verdict, the scope, section leads, "*Wiki note:*" syntheses, tables, counts, generalizations across systems or species, comparisons, or under an author's name alone (compare each paper's "its_findings_on_this_page", "uncited_beside_them" and "surname_without_a_year_at"; the check's notes name the sentences of the second kind that are left). Every sentence that lost a leaving paper's citation is supported, as it now reads, by the papers it still cites: direction, species, area, layer, cell type, state variable, numbers and figure panels. Their findings are in the page's evidence table (the generated region; search it for the citekey) and on their source pages in ${SOURCES}; a detail neither gives can be looked up in ${TEXTS}/<citekey>.txt, the paper's text. Check at least every sentence that lost half or more of its citations this way, and a sample of the others.
- Nothing was deleted that stands without them: each deleted sentence, row, callout and heading rested on leaving papers alone.
- Nothing was added: no claim, citation, link or callout, and no remark that papers were taken out.
- It reads as a page: no "this" or "both" that refers to nothing, no empty list item or heading, no broken table, no section lead that announces what is no longer there.
${earlier ? `An earlier check found the problems below, which the editor has since tried to fix. Say for each whether it is fixed, and report any that is not, and any new problem.\n${JSON.stringify(earlier)}\n` : ''}
Write ${p.review}, as JSON: {"approve": true or false, "problems": [{"where": "<line of the page before, as in the list of changes, or section>", "severity": "major" or "minor", "problem": "<at most 40 words; name the paper concerned>"}]}. "approve" is true only when the page can go into the wiki as it is, with at most wording nits that you list as minor.
Edit no other file, and run no other command (reading and searching files is fine).
Return the page, approve and the problems, the same as in the file.`
}

function revisePrompt(p, problems) {
  return `You are revising a page of a research wiki from which a set of papers is being taken out, after a blind check found problems. ${ONE_STEP}

${args.papers} papers leave the whole wiki together; ${p.papers} of them were cited or named on this page. ${WHY}.
The page before: ${p.before} (do not edit it). The page without them, which you revise: ${p.out}. ${INPUT(p)}
The checker's problems:
${JSON.stringify(problems)}

Fix every problem, major and minor, in ${p.out} by editing it, and change nothing else. Text to be restored is copied from the page before, word for word. Where you are sure a problem is mistaken, leave that part as it is and say why in your note. ${rules(p)}

Then check the page with ${CHECK(p)}, and fix what it prints until it says "${p.page}: passes".
Write only ${p.out}.
Return the page, whether it is written, whether the check passes, how many sentences (each one counted), table rows and figures are deleted and how many kept without the leaving papers in all, how many callouts are deleted, and a note naming what you changed and any problem you left, with the reason.`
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
  const read = [p.before, p.input, p.diff, SOURCES, TEXTS]
  const run = { commands: ['removal_set check'], names: [args.name, p.page] }
  if (stage === 'check') return { tools: ['read', 'write', 'run'], ...run, read: [...read, p.out], write: [p.review] }
  return { tools: ['read', 'write', 'run'], ...run, read, write: [p.out], ...(stage === 'edit' ? { copyFirst: [[p.before, p.out]] } : {}) }
}

function opts(stage, p, schema, phase, label) {
  const o = { label: `${label || stage}:${p.page}`, phase, schema, effort: EFFORT[stage], maxTurns: TURNS[stage], ...limits(stage, p) }
  if (MODEL[stage]) o.model = MODEL[stage]
  return o
}

const file = (p, folder, ext) => `${ROOT}/${folder}/${p.page}.${ext}`
const ONLY = Array.isArray(args.only) && args.only.length ? args.only : null
const unknown = (ONLY || []).filter((name) => !args.pages.some((p) => p.page === name))
if (unknown.length) log(`Not among the set's pages still to do (approved already, or not in the plan): ${unknown.join(', ')}`)
const PAGES = args.pages.filter((p) => !ONLY || ONLY.includes(p.page)).map((p) => ({ input: file(p, 'in', 'json'), before: file(p, 'in', 'md'),
  out: file(p, 'out', 'md'), diff: file(p, 'diff', 'txt'), review: file(p, 'review', 'json'), ...p }))
log(`${args.name}: ${PAGES.length} of ${args.pages.length} pages${ONLY ? ' (only those asked for)' : ''}, ${PAGES.filter((p) => p.edited).length} of them edited already; models ${JSON.stringify(MODEL)}, effort ${JSON.stringify(EFFORT)}, reading ${SECTIONS ? 'by sections' : 'whole pages'}`)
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
if (notApproved.length) log(`Not approved, so the set is not to be taken out yet: ${notApproved.join(', ')}`)
return { results: done, approved, notApproved, pages_left: args.pages.length - PAGES.length,
  next: notApproved.length ? `fix ${notApproved.join(', ')} and have them checked again`
    : `${args.command} check ${args.name}; nothing is published before the human's OK (apply)` }

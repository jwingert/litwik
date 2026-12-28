export const meta = {
  name: 'integrate-topics',
  description: 'Integrate new papers into topic pages: per page, decide which new general findings belong, rewrite the prose from the evidence, then a blind review and a fix',
  whenToUse: 'CLAUDE.md Ingest step 8, after litwik topics route; then litwik topics import, publish and index',
  phases: [
    { title: 'Rewrite', detail: 'one agent per topic page: membership and prose' },
    { title: 'Review', detail: 'blind check of the rewritten page against the findings and their quotes' },
    { title: 'Fix', detail: 'fix what the reviewer flagged' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run integrate-topics <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('integrate-topics runs under litwik: litwik flows run integrate-topics <args.json>')

// args (litwik topics route writes them to <kb dir>/topics/args.json):
//   { pages: [{ page, input, wikiPage, outPage, outMembers, review, members, candidates }], claimsInput, topicsRoot,
//     sources, index, date, topic?, effort?, maxTurns?, model? }
const EFFORT = { rewrite: 'medium', review: 'medium', fix: 'medium', ...(args.effort || {}) }
const TURNS = { rewrite: 120, review: 80, fix: 80, ...(args.maxTurns || {}) }
// Named, so that the writers are the same whoever runs the script. Left out, these agents took the model of the session
// that ran them: Opus for batches 1 to 3 (CLAUDE.md: topic integration runs on Opus).
const MODEL = { rewrite: 'opus', review: 'opus', fix: 'opus', ...(args.model || {}) }
const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.`

const REWRITTEN = {
  type: 'object',
  properties: {
    page: { type: 'string' }, members: { type: 'integer' }, added: { type: 'integer' }, rejected: { type: 'integer' },
    contradictions_added: { type: 'integer' }, page_written: { type: 'boolean' },
    proposals: { type: 'array', items: { type: 'object', properties: { title: { type: 'string' }, tags: { type: 'string' }, why: { type: 'string' } }, required: ['title', 'tags', 'why'] } },
  },
  required: ['page', 'members', 'added', 'rejected', 'contradictions_added', 'page_written', 'proposals'],
}
const REVIEWED = {
  type: 'object',
  properties: { page: { type: 'string' }, problems: { type: 'integer' }, dropped_claims: { type: 'integer' } },
  required: ['page', 'problems', 'dropped_claims'],
}
const FIXED = {
  type: 'object',
  properties: { page: { type: 'string' }, fixed: { type: 'integer' }, not_fixed: { type: 'integer' } },
  required: ['page', 'fixed', 'not_fixed'],
}

// The AC wiki's scope file has no topic: its prompt keeps its words.
const SUBJECT = args.topic ? `a research wiki on ${args.topic}` : 'a research wiki on how behavioural state, movement, task engagement and context shape sensory processing'

function rewritePrompt(p) {
  return `You are integrating newly ingested papers into one topic page of ${SUBJECT}. ${ONE_STEP}

The page: ${p.wikiPage} (read it whole; do not edit it). Its input: ${p.input}, a JSON object with the page's current members (the verified general findings already assigned to it), the new candidates routed to it by their tags (${p.candidates}), and the links that involve a new candidate (replicates, extends, qualifies, conflicts, with a confidence and a note). Every finding gives its paper (citekey), its scope (species, area, layer, cell type, state variable, direction) and what the paper did about the other state variables. New candidates also give up to two evidence items: the exact sentence each quotes (span), with its passage id and figure. Current members give no quotes, because those were checked when they joined the page; if you need a member's exact wording, its paper's text is in ${args.claimsInput}/<citekey>.txt. The wiki's rules are in its CLAUDE.md (sections 2, 3 and 5): follow them.

1. Membership. For each candidate, decide whether it bears on this page's subject as the page defines it (its Summary, Definition / scope, and topic_tags). A finding that only shares a tag does not belong. Write ${p.outMembers}: one JSON object per line for every member, the current ones you keep and the new ones you add:
{"citekey": "...", "gid": "G3", "note": "<at most 20 words: which sub-claim of the page it bears on>"}
   Keep every current member unless it plainly does not bear on the page; never drop one silently: name it in your returned count of rejected.
2. Rewrite the page and write it to ${p.outPage}:
   - Frontmatter: the page's own, with "updated: ${args.date}" and every cited paper's citekey in "sources". Keep "topic_tags" as they are.
   - Write the prose from the members: Summary; Definition / scope; Evidence, organised by sub-claim, each sub-claim stated with the papers that support, extend, qualify or contradict it, every empirical sentence citing its source pages as [[citekey|Author Year]] with the figure panel where the finding gives one, and the species, area, cell type and state-variable measure carried. A sentence or two per sub-claim: the evidence table, which "litwik topics compile" generates between the markers, carries the details.
   - Keep the existing text that is still right. Never silently drop or reverse an older claim: if a new finding contradicts it, keep it and add a "> [!warning] Contradiction" callout naming both papers and the condition that differs, under Contradictions and open questions. For a debate page, update the evidence-for and evidence-against tables and change the verdict only with a sentence saying why.
   - State-variable discipline: when a finding attributes an effect to one state variable, say which others were measured or controlled (its "other_states").
   - Your own synthesis is marked "*Wiki note:*". Nothing from outside the findings, their quotes and the page. A source page's "Flagged by the reviewer" section lists items that failed verification: never use them.
   - Keep the generated region exactly as it is (the lines from "<!-- litwik:generated start: findings -->" to "<!-- litwik:generated end -->"); if the page has none, add an "## Evidence table" heading with those two marker lines, empty between them, after the Evidence section.
3. If findings here need a topic page the wiki does not have, return it as a proposal (title, the tags it would cover, why). Do not create it.
Write only the two files named above.
Return the page name, the number of members, how many you added and rejected, how many Contradiction callouts you added, whether the page was written, and any proposals.`
}

function reviewPrompt(p) {
  return `You are checking a rewritten topic page of a research wiki, blind: you see what another agent wrote, not how. Be strict: a sentence that says more than its sources show is a problem. ${ONE_STEP}

Read the page as it was (${p.wikiPage}), the rewritten page (${p.outPage}), the findings it draws on (${p.input}: members, candidates and the links that involve a candidate; every finding has its statement, scope and other_states, and the new candidates also have up to two quoted evidence sentences), and the membership file (${p.outMembers}). A sentence that rests on a current member is checked against that member's statement and scope.
Check every sentence of the rewritten page that states an empirical result or cites a paper:
- the cited paper's findings (in the input) support it as written: direction, scope (species, area, layer, cell type), the state variable and how it was measured, and the figure panel if one is given;
- quantifiers and hedges are the papers' own; the sentence claims no more generality than the findings;
- a claim of the old page that the new page dropped or reversed without a Contradiction callout or a stated reason;
- statements not marked "*Wiki note:*" that no finding supports;
- the generated region between "<!-- litwik:generated start: findings -->" and "<!-- litwik:generated end -->" is not to be checked.
Write ${p.review} as one JSON object:
{"problems": [{"section": "", "quote": "<at most 20 words copied from the rewritten page>", "problem": "unsupported" | "overstated" | "wrong-citation" | "wrong-figure" | "missing-context" | "dropped-claim" | "unmarked-synthesis", "note": "<at most 25 words>"}]}
Do not edit the files you are checking.
Return the page name, the number of problems, and how many are dropped claims.`
}

function fixPrompt(p) {
  return `You are fixing a rewritten topic page after a blind review. ${ONE_STEP}
Read the review (${p.review}), the rewritten page (${p.outPage}), the page as it was (${p.wikiPage}) and the findings (${p.input}).
For each problem: correct the sentence so the cited findings support it exactly as written, restore a dropped claim (or add the Contradiction callout or the reason it is superseded), mark your own synthesis as "*Wiki note:*", or remove the sentence when nothing supports it. Change nothing else, and keep the generated region exactly as it is.
Rewrite ${p.outPage}. Do not edit other files.
Return the page name and how many problems you fixed and left unfixed.`
}

async function once(prompt, o, usable) {
  const first = await agent(prompt, o)
  if (first && usable(first)) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(prompt, { ...o, label: `${o.label}:retry` })
  return second && usable(second) ? second : null
}

// A page may give only { page, wikiPage, members, candidates }: its work files follow from topicsRoot.
const PAGES = args.pages.map((p) => ({ input: `${args.topicsRoot}/input/${p.page}.json`,
  outPage: `${args.topicsRoot}/out/${p.page}.md`, outMembers: `${args.topicsRoot}/out/${p.page}.members.jsonl`,
  review: `${args.topicsRoot}/out/${p.page}.review.json`, ...p }))
// What each stage may read and write: the wiki's pages (the page, other topic pages, the papers' source pages), the
// page's input, the papers' text, and its own work files.
const READS = [`${wiki.root}/wiki`, `${args.claimsInput}/*.txt`]
const LIMITS = {
  rewrite: (p) => ({ tools: ['read', 'write'], read: [p.wikiPage, p.input, ...READS], write: [p.outPage, p.outMembers] }),
  review: (p) => ({ tools: ['read', 'write'], read: [p.wikiPage, p.outPage, p.input, p.outMembers, ...READS], write: [p.review] }),
  fix: (p) => ({ tools: ['read', 'write'], read: [p.review, p.wikiPage, p.input, ...READS], write: [p.outPage] }),
}
const stage = (name, p, schema, phase) => ({ label: `${name}:${p.page}`, phase, schema, model: MODEL[name], effort: EFFORT[name], maxTurns: TURNS[name], ...LIMITS[name](p) })
log(`${PAGES.length} topic pages; effort ${JSON.stringify(EFFORT)}`)
const results = await pipeline(
  PAGES,
  (p) => once(rewritePrompt(p), stage('rewrite', p, REWRITTEN, 'Rewrite'), (r) => r.page_written),
  (written, p) => (written
    ? once(reviewPrompt(p), stage('review', p, REVIEWED, 'Review'), () => true)
        .then((reviewed) => ({ page: p.page, written, reviewed }))
    : { page: p.page, written: null }),
  async (r, p) => {
    if (!r.written || !r.reviewed || !r.reviewed.problems) return r
    const fixed = await once(fixPrompt(p), stage('fix', p, FIXED, 'Fix'), () => true)
    return { ...r, fixed }
  },
)
const proposals = results.filter(Boolean).flatMap((r) => (r.written && r.written.proposals) || [])
const incomplete = PAGES.filter((p, i) => !results[i] || !results[i].written || !results[i].reviewed).map((p) => p.page)
if (incomplete.length) log(`Incomplete: ${incomplete.join(', ')}`)
return { results: results.filter(Boolean), proposals, incomplete }

export const meta = {
  name: 'split-plan',
  description: 'Plan the split of oversized topic pages into child pages: per page, a planner writes the plan and dry-runs it, a blind checker judges it, and the planner revises once when the checker finds problems',
  whenToUse: 'CLAUDE.md section 6, "Decisions agents make": page splits. Afterwards, for each approved plan: litwik topics split <plan>; then litwik topics index and litwik lint',
  phases: [
    { title: 'Plan', detail: 'one agent per page: the plan JSON, dry-run until it passes' },
    { title: 'Check', detail: 'blind check of the grouping, names, tags and summaries' },
    { title: 'Revise', detail: 'the planner fixes what the checker found, and a fresh checker judges again' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run split-plan <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('split-plan runs under litwik: litwik flows run split-plan <args.json>')

// args: { pages: [{ page, wikiPage, out? }], date, topicsRoot?, vault?, effort?: { plan, check, revise },
//         model?: { plan, check, revise }, maxTurns?: { plan, check, revise } }
//   page: the topic page's name; wikiPage: its file; out: where the plan goes (default <topicsRoot>/split/<page>.plan.json)
//   date: the split's date, YYYY-MM-DD (a workflow can't read the clock)
//   topicsRoot: <kb dir>/topics; vault: the wiki folder. Both default to the wiki litwik runs the workflow on.
// The agents only read the wiki and write the plan; the split itself is `litwik topics split <plan>`, run afterwards for
// each approved plan (it checks the plan against the page again and refuses one that no longer fits).
const ROOT = args.topicsRoot || `${wiki.kb}/topics`
const VAULT = args.vault || wiki.root
const TOPICS = (words) => `the litwik tool with the command ${JSON.stringify(words)}`
const EFFORT = { plan: 'medium', check: 'medium', revise: 'medium', ...(args.effort || {}) }
const MODEL = { ...(args.model || {}) }
const TURNS = { plan: 120, check: 80, revise: 100, ...(args.maxTurns || {}) }
const DATE = args.date || '<today, YYYY-MM-DD>'
const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one page and this step only.`

const PLANNED = {
  type: 'object',
  properties: {
    page: { type: 'string' }, plan_written: { type: 'boolean' }, dry_run_passed: { type: 'boolean' },
    children: { type: 'integer' }, blocks: { type: 'integer' }, parent_words_before: { type: 'integer' },
    parent_words_after: { type: 'integer' }, note: { type: 'string' },
  },
  required: ['page', 'plan_written', 'dry_run_passed', 'children', 'blocks', 'parent_words_before', 'parent_words_after', 'note'],
}
const CHECKED = {
  type: 'object',
  properties: {
    page: { type: 'string' }, approve: { type: 'boolean' },
    problems: {
      type: 'array',
      items: {
        type: 'object',
        properties: { child: { type: 'string' }, field: { type: 'string' }, severity: { type: 'string', enum: ['major', 'minor'] }, problem: { type: 'string' } },
        required: ['child', 'field', 'severity', 'problem'],
      },
    },
  },
  required: ['page', 'approve', 'problems'],
}

const READ = (p) => `Run ${TOPICS(['topics', 'blocks', p.page])}: the page's size and every block a plan may move, with its exact text in quotes, its words and the papers it cites. Read the page's prose: all of it except the generated evidence table between "<!-- litwik:generated start: findings -->" and "<!-- litwik:generated end -->" (often hundreds of rows; skip them). Do not edit the page or any other wiki file.`

function rules(p) {
  return `How a split works. \`litwik topics split\` moves blocks verbatim. A heading block (a "##", "###" or deeper heading line) runs to the next heading of its level or higher, with everything under it; a bold-lead block (a paragraph that starts with **) runs to the next bold-lead paragraph or heading, with the paragraphs, lists and callouts after it. Each child page gets its blocks under the section headings they had, the summary and scope you write, an empty evidence table and links back. On the parent, a child's blocks are removed, and a heading (for bold-lead blocks, a bold-lead paragraph) with the child's title, your parent_summary and a link goes where its first block was. A topic member (a verified finding in the page's evidence table) joins a child when the child's blocks cite its paper and the finding fits the child's topic_tags, as routing judges it; it may join several children, and once it has joined one it leaves the parent. A finding that fits no child stays on the parent. The page's head (title, Summary or Current verdict), Definition / scope, Evidence table, Contradictions and open questions and Related always stay on the parent, as does the evidence section as a whole.

The plan:
- 2 to 5 children, each grouping the blocks of one sub-topic (a state variable, a system or area, a mechanism, a species), following the page's own sections: whole blocks only, and blocks that belong together go to the same child. Use the page's largest units: its ### sections where it has them, otherwise its bold-lead paragraphs. Never claim a block and a block inside it.
- The parent keeps an overview: leave on it the blocks that span the children (a layer-by-layer table, a cross-area comparison, the general framing). On a debate page the verdict, the Evidence for and Evidence against tables, Reconciliation hypotheses and What would settle it stay on the parent too. Move enough that the parent's prose ends well under 10,000 words, and keep each child a coherent page of its own.
- For each child:
  - name: new, lowercase kebab-case, specific (for example a1-movement-suppression). No file <name>.md may exist anywhere in ${VAULT}/wiki: check by listing it, deep, with the pattern <name>.md.
  - type: concept, circuit, method or debate, by what the child is about. A debate child needs status/contested in its tags and a summary that starts with its verdict (supported, partially supported, contradicted, mixed or insufficient evidence).
  - title: short and human-readable, one line, no links.
  - topic_tags: the one to three tags of the controlled vocabulary (CLAUDE.md section 4) whose papers the child covers. They decide which of the page's findings move to it, and which new findings are routed to it later. A child about a state within some areas lists the state tags and the area tags: it then gets only findings that match one of each. Check the dry run's members joining each child, and the members left on the parent: findings of the child's papers that fit none of its topic_tags stay behind.
  - tags: the controlled tags that describe the child: its topic_tags, plus the species, cell types, neuromodulators and methods its blocks carry.
  - blocks: the quoted texts the blocks command prints, exactly (a heading line whole; for a bold lead, the words it prints), in page order.
  - summary: 2 to 4 sentences, the current best understanding from the child's blocks alone, in the page's style. Carry species, area and the state variable, keep the blocks' hedges, and cite papers as [[citekey|Author Year]], only papers its blocks cite. For a debate child, the verdict and a one-line reason.
  - scope: 1 to 3 sentences: what the child covers, and what it leaves to the parent and its siblings.
  - parent_summary: 1 or 2 sentences for the parent, where the child's blocks were: what the child shows, with at most a few citations, again only of papers its blocks cite.
  Nothing from outside the page.
- Write the plan to ${p.out}, as JSON:
{"page": "${p.page}", "date": "${DATE}", "children": [{"name": "", "type": "concept", "title": "", "topic_tags": [], "tags": [], "blocks": [], "summary": "", "scope": "", "parent_summary": ""}]}
- Check it with ${TOPICS(['topics', 'split', p.out, '--dry-run'])}. It refuses a block that is not found or found twice, a protected block, a block claimed twice or lying inside another, a name already in use, a tag outside the vocabulary, and a summary citing a paper its blocks don't. It prints what the split would write: each child's words, papers and members, the parent's words before and after, and the counts of Contradiction callouts, open questions and cited papers before and after (none may fall). Fix the plan and rerun until it passes ("The plan passes"). Never run the split without --dry-run.`
}

function planPrompt(p) {
  return `You are planning how to split one oversized topic page of a research wiki into child pages. ${ONE_STEP}

The page: ${p.wikiPage} (name ${p.page}). The wiki's CLAUDE.md, section 6 ("Decisions agents make": page splits), says a topic page past about 10,000 words of prose or 150 evidence-table rows is split along its own sections into sub-pages, and the parent keeps a summary of each and a link. \`litwik topics split\` carries out a plan exactly; your part is the plan.

${READ(p)}

${rules(p)}

Write only ${p.out}.
Return the page, whether the plan is written, whether the dry run passed, the numbers of children and blocks, the parent's words of prose before and after as the dry run printed them, and a one-line note on the grouping.`
}

function checkPrompt(p, earlier) {
  return `You are checking, blind, a plan that splits an oversized topic page of a research wiki into child pages: you see the plan, not how it was made. Be strict: a tool applies the plan exactly, and the pages it makes stay in the wiki. ${ONE_STEP}

The page: ${p.wikiPage} (name ${p.page}). The plan: ${p.out}. It lists the child pages and, for each, its name, type, title, topic_tags, tags, the blocks it takes from the page (heading lines, or the first words of bold-lead paragraphs), its summary and scope, and the parent_summary that replaces its blocks on the parent. A heading block includes everything under it; a bold-lead block runs to the next bold lead or heading.
${READ(p)} Then run ${TOPICS(['topics', 'split', p.out, '--dry-run'])} to see what the split would write; it writes nothing.

Judge:
- Grouping. Each child's blocks share one sub-topic and follow the page's own sections; no block is pulled away from blocks it belongs with; the parent keeps the overview (the blocks that span the children) and, on a debate page, its verdict, evidence tables, reconciliation hypotheses and what would settle it; 2 to 5 children; the parent's prose ends well under 10,000 words; no child is a fragment.
- Names, titles and types. New, lowercase kebab-case and specific; the title says what the child covers; the type fits (concept, circuit, method, debate).
- Tags. tags and topic_tags are in the controlled vocabulary (CLAUDE.md section 4) and fit the child. Its topic_tags take from the page the findings its blocks are about (the dry run prints the members joining each child and those left on the parent), and would route to it the new findings it is about, and not others: a child about a state within some areas lists the state tags and the area tags.
- Summaries. Every sentence of summary, scope and parent_summary is supported by the child's blocks as written: direction, species, area, layer, cell type, the state variable and how it was measured, and the blocks' hedges. No overreach, nothing from outside the page, and each citation attached to what that paper showed.
${earlier ? `An earlier check found the problems below, which the planner has since tried to fix. Say for each whether it is fixed, and report any that is not, and any new problem.\n${JSON.stringify(earlier)}\n` : ''}Do not edit any file, and run no other command.
Return the page, approve (true only when the plan can be applied as it is, with at most wording nits you list as minor), and the problems: for each, the child's name (or "plan"), the field, major or minor, and what is wrong in at most 30 words.`
}

function revisePrompt(p, problems) {
  return `You are revising a plan that splits an oversized topic page of a research wiki into child pages, after a blind check found problems. ${ONE_STEP}

The page: ${p.wikiPage} (name ${p.page}). The plan: ${p.out}. The checker's problems:
${JSON.stringify(problems)}
${READ(p)} Read the plan. Fix every problem, major and minor, and change nothing else unless a fix needs it (moving a block to another child, say). Where you are sure a problem is mistaken, leave that part as it is and say why in your note.

${rules(p)}

Write only ${p.out}.
Return the page, whether the plan is written, whether the dry run passed, the numbers of children and blocks, the parent's words of prose before and after as the dry run printed them, and a note naming what you changed and any problem you left, with the reason.`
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

// What each stage may read, write and run: the wiki's pages, its plan, and the two topics commands on its page.
function limits(stage, p) {
  const run = { commands: ['topics blocks', 'topics split'], names: [p.page] }
  if (stage === 'check') return { tools: ['read', 'run'], ...run, read: [`${VAULT}/wiki`, p.out] }
  return { tools: ['read', 'write', 'run'], ...run, read: [`${VAULT}/wiki`], write: [p.out] }
}

function opts(stage, p, schema, phase, label) {
  const o = { label: `${label || stage}:${p.page}`, phase, schema, effort: EFFORT[stage], maxTurns: TURNS[stage], ...limits(stage, p) }
  if (MODEL[stage]) o.model = MODEL[stage]
  return o
}

const PAGES = args.pages.map((p) => ({ out: `${ROOT}/split/${p.page}.plan.json`,
  wikiPage: `${p.page}.md under ${VAULT}/wiki (find it by listing that folder, deep)`, ...p }))
log(`${PAGES.length} pages to plan; effort ${JSON.stringify(EFFORT)}`)
const results = await pipeline(
  PAGES,
  (p) => once(planPrompt(p), opts('plan', p, PLANNED, 'Plan'), (r) => r.plan_written),
  async (planned, p) => {
    if (!planned || !planned.dry_run_passed) {
      return { page: p.page, plan: p.out, planned, approved: false, reason: planned ? 'the plan does not pass the dry run' : 'no plan written' }
    }
    const checked = await once(checkPrompt(p, null), opts('check', p, CHECKED, 'Check'), () => true)
    return { page: p.page, plan: p.out, planned, checked, approved: !!(checked && checked.approve), reason: checked ? '' : 'no check' }
  },
  async (r, p) => {
    if (r.approved || !r.checked) return { ...r, rounds: 1, problems: r.checked ? r.checked.problems : [] }
    const revised = await once(revisePrompt(p, r.checked.problems), opts('revise', p, PLANNED, 'Revise'), (x) => x.plan_written)
    if (!revised || !revised.dry_run_passed) {
      return { ...r, revised, rounds: 2, approved: false, problems: r.checked.problems,
        reason: revised ? 'the revised plan does not pass the dry run' : 'no revision' }
    }
    const rechecked = await once(checkPrompt(p, r.checked.problems), opts('check', p, CHECKED, 'Revise', 'recheck'), () => true)
    return { ...r, revised, rechecked, rounds: 2, approved: !!(rechecked && rechecked.approve),
      problems: rechecked ? rechecked.problems : r.checked.problems, reason: rechecked ? '' : 'no recheck' }
  },
)
const done = results.filter(Boolean)
const approved = done.filter((r) => r.approved).map((r) => r.plan)
const notApproved = PAGES.filter((p, i) => !results[i] || !results[i].approved).map((p) => p.page)
if (notApproved.length) log(`Not approved, so not to be applied: ${notApproved.join(', ')}`)
return { results: done, approved, notApproved }

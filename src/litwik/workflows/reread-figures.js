export const meta = {
  name: 'reread-figures',
  description: 'Check papers that were read without their figures against the figures once their PDF is filed, correct the record, and check the corrections blind',
  whenToUse: 'CLAUDE.md Process inbox step 2 (re-read), after litwik batch reread; then litwik batch reread-check, merge, claims import and publish',
  phases: [
    { title: 'Figures', detail: 'per paper: items, general findings and page against every figure' },
    { title: 'Repair', detail: 'correct what the figures contradict and what was still flagged; add what only the figures show' },
    { title: 'Recheck', detail: 'blind check of what changed, against text and figures' },
    { title: 'Fix', detail: 'page problems the recheck found' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run reread-figures <args.json>`. Each agent is then a piece
// of work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('reread-figures runs under litwik: litwik flows run reread-figures <args.json>')

// args (litwik batch reread writes them to <kb dir>/ingest/<batch>/reread-args.json):
//   { configFile, claimsRoot, date, round, dirs: { out, input, assets, papers, batch }, before?,
//     reviewers: [{ name, model }], papers: [{ citekey, words, figures: [[label, image name without the citekey, PDF
//     page, note?]] }], effort?, model?, maxTurns? }
// Each agent reads and writes only its paper's files; it zooms with the litwik tool (`batch zoom`), whose pictures go to
// <claimsRoot>/scratch under names that start with the citekey and the agent's role.
// The round's verdict files (<citekey>.<round>-verdicts.jsonl, -gverdicts.jsonl) already hold what is still flagged.
// from: 'repair' (litwik batch reread-again): a further round on what the last recheck did not accept; no figure review.
// Two reviewers (two models) may read the same paper; the repair takes both reviews.
const EFFORT = { figures: 'medium', repair: 'medium', recheck: 'medium', fix: 'medium', ...(args.effort || {}) }
const MODEL = { repair: 'sonnet', recheck: 'opus', fix: 'sonnet', ...(args.model || {}) }
const TURNS = { figures: 150, repair: 150, recheck: 120, fix: 60, ...(args.maxTurns || {}) }
// The figure check is Opus's since the first six papers (2026-11-23): it caught all that Sonnet did and 12 corrections
// more, for $1.26 a paper against $0.67.
const REVIEWERS = args.reviewers && args.reviewers.length ? args.reviewers : [{ name: 'opus', model: 'opus' }]
const PAPERS = args.papers.map((p) => {
  const d = args.dirs, k = p.citekey
  return { pdf: `${d.papers}/${k}.pdf`, pageBefore: `${d.batch}/${args.before || 'before'}/${k}.page.md`,
    notInPdf: `${d.batch}/${k}.not-in-pdf.json`, claimsBefore: `${d.batch}/before/${k}.claims.jsonl`,
    findingsBefore: `${d.batch}/before/${k}.findings.jsonl`, assets: `${d.assets}/${k}`, ...p,
    figures: p.figures.map(([label, name, page, note]) => ({ label, image: `${d.assets}/${k}/${k}-${name}`, page, note: note || '' })) }
})

const FIGURED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, figures_opened: { type: 'integer' }, zooms: { type: 'integer' },
    items_checked: { type: 'integer' }, items_flagged: { type: 'integer' }, findings_flagged: { type: 'integer' },
    page_problems: { type: 'integer' }, figure_additions: { type: 'integer' }, image_problems: { type: 'integer' },
    old_flags_cleared: { type: 'integer' },
  },
  required: ['citekey', 'figures_opened', 'zooms', 'items_checked', 'items_flagged', 'findings_flagged', 'page_problems',
    'figure_additions', 'image_problems', 'old_flags_cleared'],
}
const REPAIRED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, items_changed: { type: 'integer' }, items_added: { type: 'integer' },
    items_deleted: { type: 'integer' }, items_kept: { type: 'integer' }, findings_changed: { type: 'integer' },
    findings_kept: { type: 'integer' }, findings_deleted: { type: 'integer' }, page_changes: { type: 'integer' },
    figure_additions_made: { type: 'integer' }, not_fixed: { type: 'integer' }, check_failures_left: { type: 'integer' },
    page_written: { type: 'boolean' },
  },
  required: ['citekey', 'items_changed', 'items_added', 'items_deleted', 'items_kept', 'findings_changed', 'findings_kept',
    'findings_deleted', 'page_changes', 'figure_additions_made', 'not_fixed', 'check_failures_left', 'page_written'],
}
const RECHECKED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, items: { type: 'integer' }, supported: { type: 'integer' }, general: { type: 'integer' },
    general_supported: { type: 'integer' }, page_changes: { type: 'integer' }, page_problems: { type: 'integer' },
  },
  required: ['citekey', 'items', 'supported', 'general', 'general_supported', 'page_changes', 'page_problems'],
}
const FIXED = {
  type: 'object',
  properties: { citekey: { type: 'string' }, fixed: { type: 'integer' }, not_fixed: { type: 'integer' } },
  required: ['citekey', 'fixed', 'not_fixed'],
}

const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only.`
const file = (p, name) => `${args.dirs.out}/${p.citekey}.${name}`
const rfile = (p, name) => file(p, `${args.round}-${name}`)
const SCRATCH = `${args.claimsRoot}/scratch`
const zoomed = (p, who) => `${SCRATCH}/${p.citekey}-${who}-*.png`
const FIGURE_LIST = (p) => p.figures.map((f) => `   - ${f.label}: ${f.image} (page ${f.page} of the PDF${f.note ? `; filing note: ${f.note}` : ''})`).join('\n')
const ZOOM = (p, who) => `To zoom into part of a page, use the litwik tool with the command ["batch", "zoom", "${p.citekey}", "<page>", "<left>", "<top>", "<right>", "<bottom>", "${SCRATCH}/${p.citekey}-${who}-<name>.png"],
   where the corners are fractions of the page (0 to 1, from the top left; a whole page is 0 0 1 1). It renders that part of the published PDF at 300 dpi; then read the picture.`
const FIGURES = (p, who) => `Figure images, each a whole page of the published PDF (${p.pdf}) with the figure and its legend:
${FIGURE_LIST(p)}
${ZOOM(p, who)}`

// The rule for where an item's content may come from (as in lean-ingest.js).
const SOURCES_RULE = `Where an item's content may come from:
   - The result itself must be stated in the span: the effect and its direction, the conditions compared, and the population measured (layer, cell type, which cells or trials). Its numbers (n, statistics, values) must be in the span or in the legend of the figure panel the item cites in "figure". When the span refers back ("these cells", "this effect"), the same paragraph may supply what it refers to.
   - Study-wide context may come from elsewhere in the paper, usually the Methods or an earlier paragraph: species and strain, preparation, recording method, the area studied, the task, and what state labels mean. The item lists those passages in "context_pids".
   - Nothing may come from outside the paper. A value read off a plot never goes into an item: the check finds it in no passage.`
// Adopted 2026-11-23: in the first re-read, statements had taken up details read off plots, and the recheck did not
// accept them; a finding that was verified before would have left the topic pages for it.
const STATEMENT_RULE = `A statement says only what the text of its evidence items says. What only a plot shows (a value read off an axis, cells or animals that go the other way, spread, "a subset", "heterogeneous") goes on the page, marked "(read from Fig. 3B)", never into a statement, its fields or other_states. Where a figure contradicts a statement, narrow the statement to what the text and the figure both support, or attribute it ("the authors report"), and describe the disagreement on the page. A statement the figures do not contradict stays as it is, word for word.`
const ITEM_RULES = `   - "supported": the span states the result as the item gives it (effect, direction, conditions, population), every number is in the span or the legend of the cited figure panel (or, if study-wide, a context passage), the study-wide context is established where the rule allows, and the item adds nothing. The kind is right ("finding" is this paper's own result, "method" is how the study was done, "interpretation" is the authors' explanation or proposal and is written as theirs). The figure panel, if given, is the one that shows this result, and the panel agrees with the item. The context fields agree with the paper. "problems" must then be empty.
   - "partly": the gist is right, but something is overstated or lacks a qualifier, a number is wrong or in none of the span, the cited legend and the context passages, the context is not established where the rule allows or is wrong, the figure panel is wrong or shows something else, the kind is wrong, or the direction field is wrong.
   - "unsupported": the span does not state this result, states the opposite, or the item reports another study's result.
   When unsure, do not answer "supported".`
const ITEM_LINE = `{"id": "c001", "claim_start": "<the item's first eight words, copied exactly>", "verdict": "supported" | "partly" | "unsupported", "problems": [zero or more of: "overstated", "missing-qualifier", "wrong-number", "wrong-direction", "wrong-context", "wrong-figure", "wrong-kind", "not-in-span", "other-study"], "note": "<at most 30 words; say what is wrong unless supported>"}`
const FINDING_RULES = `   - "supported": the evidence, as the paper states it, establishes the statement as written: species, area, layer, cell population, condition, state variable and direction match; it claims no more generality than the evidence (no wider area or population, no causal language the evidence does not license); its figures agree with it; its scope fields agree; "other_states" agrees with what the paper says. "problems" must then be empty.
   - "partly": the gist holds, but the statement overgeneralizes or lacks a qualifier, a scope field is wrong, "other_states" is wrong or misses a state variable the paper measured or discusses for this result, or a listed evidence item does not bear on it.
   - "unsupported": its evidence does not establish it, or it is not this paper's result.`
const FINDING_LINE = `{"gid": "G1", "statement_start": "<the statement's first eight words, copied exactly>", "verdict": "supported" | "partly" | "unsupported", "problems": [zero or more of: "overgeneralized", "missing-qualifier", "wrong-scope", "other-states-wrong", "other-states-incomplete", "evidence-insufficient", "evidence-mismatch", "not-this-paper"], "note": "<at most 30 words; say what is wrong unless supported>"}`
const RECORD = (p) => `- the paper text: ${args.dirs.input}/${p.citekey}.txt (about ${p.words} words; each passage starts with "=== <pid> | <kind> | <section>"); controlled values and guidance: ${args.configFile}
- the items: ${file(p, 'claims.jsonl')} (one JSON object per line: id, kind, claim, span, pid, context_pids, figure, species, area, layer, cell_type, state_variable, direction, gid, role); the general findings: ${file(p, 'findings.jsonl')} (gid, statement, scope fields, figure, other_states, other_states_pids, evidence, interpretations)
- the source page: ${file(p, 'page.md')}`
const REVIEW_FORM = `{"items": [<one line per item with a problem, and one per earlier-flagged item, in this form: {"id": "c001", "claim_start": "<first eight words>", "verdict": "supported" | "partly" | "unsupported", "note": "<at most 40 words: what is wrong, the panel, and what the figure or text shows; for an earlier flag that does not hold, why>"}>], "findings": [<the same with "gid" and "statement_start">], "page_problems": [{"section": "", "quote": "<at most 25 words, copied from the page>", "problem": "contradicted-by-figure" | "wrong-figure" | "wrong-number" | "overstated" | "missing-context" | "outdated" | "unsupported", "note": "<at most 40 words, with the panel>"}], "figure_additions": [{"panel": "Fig. 3B", "shows": "<what the panel shows, with approximate values written 'about'>", "bears_on": "<the Key finding number or gid>"}], "version_differences": [{"pid": "", "note": "<what the published PDF says instead>"}], "image_problems": ["<figure: what the image lacks, and the PDF page that shows it>"]}`

function figurePrompt(p, r) {
  return `You are checking one scientific paper's record in a research wiki against the paper's figures. The record was written from the paper's text and legends before its figure images were available, so nobody has compared it with the data as drawn. Report what the figures contradict, what is assigned to the wrong panel, and what a reader needs that only the figures show. Be concrete, and report only what you have looked at. ${ONE_STEP}

Paper: ${p.citekey}
${RECORD(p)}
- what earlier reviews still flag: ${rfile(p, 'verdicts.jsonl')} (items) and ${rfile(p, 'gverdicts.jsonl')} (general findings); either may be empty
- passages whose wording was not found in the published PDF: ${p.notInPdf}
${FIGURES(p, r.name)}

1. Read the paper text to the end, then the record and the earlier flags.
2. Open every figure image. Zoom wherever you read a value, judge a direction, or cannot read an axis, a key or a panel letter. If an image does not show the figure its label names, look for it on the neighbouring pages with the zoom command, and note it under image_problems.
3. Items. For every item whose "figure" names a figure you can see: is this the panel that shows the result, and does the panel agree: the conditions compared (axes, colours, key), the direction, the population and its n where drawn, and each number the panel lets you check within reading error? A plot contradicts an item only when the difference is clearly beyond reading error. Where the paper's own text and figure disagree, flag the item and say so.
   Then every item listed in the earlier flags: does the flag hold against the text and the figure? Give it a line either way ("supported" when it does not hold, with the reason).
4. General findings. The same for each, with its panels and its evidence: the direction, the scope, the population; and whether a panel shows the effect absent or reversed in some cells, animals, areas or conditions that the statement does not mention. Then every finding in the earlier flags.
5. The page. Check every statement that gives a number, names a figure panel or describes what a figure shows, against the text and the figures. The page may hold more than the items do; that is no problem when the paper supports it. A statement about the files ("figure images not in raw/") that is no longer true is "outdated".
6. What only the figures show. At most 8 points that the text and legends do not state, that the page lacks, and that a reader needs to weigh one of its findings: the spread or overlap of the distributions, cells or animals that go the other way, the approximate size of an effect the text gives no number for, the range of speeds, pupil sizes or levels sampled, how small an effect is against the variability. Give the panel and write values as approximate. Skip anything minor.
7. The published version. For each passage in ${p.notInPdf}, find it on the PDF pages (zoom, or read the PDF's pages) and say under version_differences where the published text changes a result, a number or a method; differences of wording, citation style or hyphenation do not count.
8. Write ${rfile(p, `figures-${r.name}.json`)}, as one valid JSON object in this form:
${REVIEW_FORM}
   Re-read it and make sure it parses.

Do not edit any other file.
Return the citekey and the counts: figure images opened, zooms made, items checked against a figure, items flagged (partly or unsupported), general findings flagged, page problems, figure additions, image problems, and earlier flags you found not to hold.`
}

function repairPrompt(p, reviews) {
  return `You are correcting one paper's record in a research wiki after it was checked against the paper's figures. The record was written from the text before the figures were available. Fix what is wrong and add what only the figures show; leave everything else as it is. ${ONE_STEP}

Paper: ${p.citekey}
${RECORD(p)}
- what earlier reviews still flag: ${rfile(p, 'verdicts.jsonl')} (items), ${rfile(p, 'gverdicts.jsonl')} (general findings)
- the ${reviews.length > 1 ? 'reviews' : 'review'} against the figures: ${reviews.join(' and ')} (items, findings, page_problems, figure_additions, version_differences, image_problems)
${FIGURES(p, 'fix')}

1. Read the ${reviews.length > 1 ? 'reviews (independent of each other: they may repeat or contradict one another)' : 'review'}, the earlier flags, the items, the general findings, the page, and the passages the flags point to. Before you act on a flag that concerns a figure, open that figure (zoom if needed) and decide for yourself: a reviewer can misread a plot. Act on what you confirm; list what you do not under "not_fixed" with the reason.
2. Items with a confirmed problem, and items still flagged earlier: rewrite each so that the paper supports it exactly as written (claim text, span, pid, figure or fields), or delete it when no span in the paper can carry it. Keep the id of an item you rewrite; never reuse the id of a deleted one; new items take the ids after the highest in the file. When you judge a flagged item right as it stands, leave it and list it under items_kept.
   ${SOURCES_RULE}
   The span must state the effect's direction and the conditions compared, not only numbers; it is copied character for character from one passage. Every number in a claim must be in its span, the cited figure's legend, or a passage listed in its context_pids.
   Where the paper's text and figure disagree, keep the item to what its span says and add the disagreement to the page (Caveats and limits), not to the item.
3. General findings: the same (add the qualifier, narrow the scope, correct the figure or other_states). Keep each gid. Delete one only when the paper does not support it at all. Do not merge or renumber findings. Findings you judge right as they stand go under findings_kept.
   ${STATEMENT_RULE}
4. The page. Edit it in place; keep its sections, its order, its links, its length and every statement that is right.
   - Fix each confirmed page problem, and every place where an item or finding you changed appears.
   - Add the figure additions you confirm, each as one short clause or sub-bullet under the finding it bears on, marked "(read from Fig. 3B)" and with values given as "about". They go on the page only.
   - Figures section: one line per figure (label, short title, file name in backticks), and embed the one or two figures that carry the main result as ![[<file name>]]. Say that the images are whole pages of the published PDF. Remove any statement that the images are missing. Supplementary figures whose images are not in raw/ keep their lines, and say so once.
   - Where the page says which version was read, add that the figures were checked against the published PDF on ${args.date}. Set "updated: ${args.date}" and "figures: images" in the frontmatter; change other frontmatter only where the paper shows it is wrong.
   - A statement the paper does not make is marked "*Wiki note:*".
   - Leave out any "Flagged by the reviewer" section: a tool writes it.
5. Check the items and findings with the litwik tool and the command ["claims", "check", "${file(p, 'claims.jsonl')}"], and fix what it reports, until all pass (at most 5 rounds).
6. Write ${rfile(p, 'repair.json')} as one JSON object:
{"items_changed": ["c004"], "items_added": [], "items_deleted": [], "items_kept": ["c011"], "findings_changed": ["G3"], "findings_kept": [], "findings_deleted": [], "page_changes": ["<one line each: section, what changed, why>"], "figure_additions_made": ["<one line each>"], "corrections": ["<one line for each result, number, direction or scope that was wrong and is now different: old -> new, with the panel or pid>"], "not_fixed": ["<one line each: a flag you did not act on, and why>"]}
   items_changed and findings_changed list every one whose text or fields you changed, even slightly. items_kept and findings_kept list every one that a review or an earlier flag named and that you left unchanged. "corrections" lists only changes of substance, not qualifiers or wording.

Do not edit the review files.
Return the citekey and the counts: items changed, added, deleted and kept; general findings changed, kept and deleted; page changes; figure additions made; flags not fixed; check failures left; and whether the page was written.`
}

function againPrompt(p) {
  return `You are finishing the correction of one paper's record in a research wiki. It was checked against the paper's figures and corrected; a blind checker then judged the corrections and did not accept some items and general findings. Settle those and nothing else. ${ONE_STEP}

Paper: ${p.citekey}
${RECORD(p)}
- what the checker did not accept: ${rfile(p, 'verdicts.jsonl')} (items) and ${rfile(p, 'gverdicts.jsonl')} (general findings), each with its note
- the items and general findings as they were before any correction: ${p.claimsBefore} and ${p.findingsBefore}
${FIGURES(p, 'again')}

1. For each one, read the note, the version before the corrections, the spans and the figure it cites. Then either correct it so that the paper's text supports it exactly as written, or put back the earlier version when that one was right and the correction made it worse. Delete an item only when no span in the paper can carry it, and a general finding only when the paper does not support it at all. Keep every id and gid.
   ${SOURCES_RULE}
   ${STATEMENT_RULE}
   "other_states" says only what the text says about the other state variables (measured, controlled, not separated, not measured), and other_states_pids lists where.
2. The page: where its text rests on something you changed, bring it into line; a detail that leaves a statement because only a plot shows it stays on the page, marked "(read from Fig. 3B)" with approximate values. Change nothing else on the page.
3. Check the items and findings with the litwik tool and the command ["claims", "check", "${file(p, 'claims.jsonl')}"], and fix what it reports, until all pass (at most 5 rounds).
4. Write ${rfile(p, 'repair.json')} as one JSON object:
{"items_changed": [], "items_added": [], "items_deleted": [], "items_kept": [], "findings_changed": [], "findings_kept": [], "findings_deleted": [], "page_changes": ["<one line each>"], "figure_additions_made": [], "corrections": [], "not_fixed": ["<one line each: what you left as it is, and why>"]}
   Every item and finding in the two lists of step 1 appears in exactly one of changed, kept or deleted.

Return the citekey and the counts: items changed, added, deleted and kept; general findings changed, kept and deleted; page changes; figure additions made; flags not fixed; check failures left; and whether the page still exists (page_written).`
}

function recheckPrompt(p) {
  return `You are checking corrections to one paper's record in a research wiki, blind: after a check against the paper's figures, another agent changed some items, general findings and parts of the source page. Judge what changed, strictly: anything that says more than the text and the figures show is not supported. ${ONE_STEP}

Paper: ${p.citekey}
${RECORD(p)}
- the page as it was before: ${p.pageBefore}
- the list of what was changed: ${rfile(p, 'repair.json')} (use it only to see which items, findings and sections to judge; its reasons are not evidence)
${FIGURES(p, 'check')}

1. Read the paper text, the items, the general findings, both versions of the page and the list of changes.
2. Items: judge each id in items_changed, items_added and items_kept, reading its span where it sits in the paper and its context passages, and opening the figure it cites (zoom if needed). ${SOURCES_RULE}
${ITEM_RULES}
   Write ${rfile(p, 'recheck-verdicts.jsonl')}: one JSON object per line, one per item judged (an empty file when there are none):
${ITEM_LINE}
3. General findings: judge each gid in findings_changed and findings_kept, and every general finding that lists an item in items_changed, items_added or items_deleted, against its evidence and its figures:
${FINDING_RULES}
   Write ${rfile(p, 'recheck-gverdicts.jsonl')}: one JSON object per line, one per general finding judged (an empty file when there are none):
${FINDING_LINE}
4. The page: compare the two versions section by section. For each difference: does the paper (text or figure) support the new wording? Open the panel behind every value marked "read from". Was anything right dropped, or a link lost? Does the Figures section name files that exist under ${args.dirs.assets}/${p.citekey} (list them), and do the embeds match them? Is every statement the paper does not make marked "*Wiki note:*"?
   Write ${rfile(p, 'recheck-page.json')} as one JSON object:
{"page_problems": [{"section": "", "quote": "<at most 25 words from the new page, or from the old one when something was dropped>", "problem": "unsupported" | "contradicted-by-figure" | "misread-value" | "overstated" | "wrong-number" | "wrong-figure" | "dropped" | "missing-context" | "template", "note": "<at most 40 words: what it should say>"}]}

Do not edit the files you are checking.
Return the citekey, the number of items judged and how many are supported, the same for general findings, the number of page differences you found, and the number of page problems.`
}

function fixPrompt(p) {
  return `You are fixing the last problems on one paper's source page in a research wiki, after a blind check of corrections made against the paper's figures. ${ONE_STEP}

Paper: ${p.citekey}
- the page: ${file(p, 'page.md')}; the page as it was before the corrections: ${p.pageBefore}
- the problems: ${rfile(p, 'recheck-page.json')} (section, quote, problem, note)
- the paper text: ${args.dirs.input}/${p.citekey}.txt
${FIGURES(p, 'fix2')}

For each problem, check the paper (text, and the figure when it concerns one) and fix the page: correct the wording, restore what was wrongly dropped, or remove a statement the paper does not support. Change nothing else. Leave a problem only when you find it mistaken, and say so in your reply.
Do not edit any other file.
Return the citekey, and how many problems you fixed and did not fix.`
}

// What each stage may read, write and run: its paper's record, text, PDF and figures, its own files and its own zooms.
function limits(stage, p, who) {
  const record = [`${args.dirs.input}/${p.citekey}.txt`, args.configFile, file(p, 'claims.jsonl'), file(p, 'findings.jsonl'), file(p, 'page.md')]
  const seeing = [p.assets, p.pdf, zoomed(p, who)]
  const zoom = { commands: ['batch zoom'], names: [p.citekey] }
  switch (stage) {
    case 'figures':
      return { tools: ['read', 'write', 'run'], ...zoom, read: [...record, rfile(p, 'verdicts.jsonl'), rfile(p, 'gverdicts.jsonl'), p.notInPdf, ...seeing],
        write: [rfile(p, `figures-${who}.json`), zoomed(p, who)] }
    case 'repair':
      return { tools: ['read', 'write', 'run'], commands: ['claims check', 'batch zoom'], names: [p.citekey],
        read: [...record, rfile(p, 'verdicts.jsonl'), rfile(p, 'gverdicts.jsonl'), rfile(p, 'figures-*.json'), p.claimsBefore, p.findingsBefore, ...seeing],
        write: [file(p, 'claims.jsonl'), file(p, 'findings.jsonl'), file(p, 'page.md'), rfile(p, 'repair.json'), zoomed(p, who)] }
    case 'recheck':
      return { tools: ['read', 'write', 'run'], ...zoom, read: [...record, p.pageBefore, rfile(p, 'repair.json'), ...seeing],
        write: [rfile(p, 'recheck-verdicts.jsonl'), rfile(p, 'recheck-gverdicts.jsonl'), rfile(p, 'recheck-page.json'), zoomed(p, who)] }
    case 'fix':
      return { tools: ['read', 'write', 'run'], ...zoom, read: [...record, p.pageBefore, rfile(p, 'recheck-page.json'), ...seeing],
        write: [file(p, 'page.md'), zoomed(p, who)] }
  }
  throw new Error(`no stage ${stage}`)
}
const WHO = { figures: '', repair: 'fix', recheck: 'check', fix: 'fix2' }

function opts(stage, p, schema, phase, extra) {
  const who = stage === 'repair' && args.from === 'repair' ? 'again' : WHO[stage]
  const o = { label: `${stage}:${p.citekey}`, phase, schema, effort: EFFORT[stage], maxTurns: TURNS[stage], ...(who ? limits(stage, p, who) : {}) }
  if (MODEL[stage]) o.model = MODEL[stage]
  return { ...o, ...(extra || {}) }
}

// One retry in a fresh agent when an agent returns nothing or an empty result. Unjudged work stays flagged.
async function once(prompt, o, usable) {
  const first = await agent(prompt, o)
  if (first && usable(first)) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(prompt, { ...o, label: `${o.label}:retry` })
  return second && usable(second) ? second : null
}

const AGAIN = args.from === 'repair'
log(`${PAPERS.length} papers; ${AGAIN ? `a further round (${args.round})` : `reviewers ${REVIEWERS.map((r) => r.name).join(', ')}`}; repair ${MODEL.repair}; recheck ${MODEL.recheck}`)
const results = await pipeline(
  PAPERS,
  (p) => AGAIN ? { citekey: p.citekey, reviews: {} } : parallel(REVIEWERS.map((r) => () => once(figurePrompt(p, r), { ...opts('figures', p, FIGURED, 'Figures'),
    ...limits('figures', p, r.name), label: `figures-${r.name}:${p.citekey}`, model: r.model }, (x) => x.figures_opened > 0 && x.items_checked > 0)))
    .then((out) => ({ citekey: p.citekey, reviews: Object.fromEntries(REVIEWERS.map((r, i) => [r.name, out[i]])) })),
  async (r, p) => {
    if (AGAIN) return { ...r, repaired: await once(againPrompt(p), opts('repair', p, REPAIRED, 'Repair'), (x) => x.page_written) }
    const done = REVIEWERS.filter((x) => r.reviews[x.name])
    if (!done.length) return { ...r, repaired: null }
    const repaired = await once(repairPrompt(p, done.map((x) => rfile(p, `figures-${x.name}.json`))),
      opts('repair', p, REPAIRED, 'Repair'), (x) => x.page_written)
    return { ...r, repaired }
  },
  async (r, p) => {
    if (!r.repaired) return r
    const rechecked = await once(recheckPrompt(p), opts('recheck', p, RECHECKED, 'Recheck'), () => true)
    if (!rechecked || !rechecked.page_problems) return { ...r, rechecked }
    const fixed = await once(fixPrompt(p), opts('fix', p, FIXED, 'Fix'), () => true)
    return { ...r, rechecked, fixed }
  },
)
const incomplete = PAPERS.filter((p, i) => !results[i] || !results[i].repaired || !results[i].rechecked).map((p) => p.citekey)
if (incomplete.length) log(`Incomplete (check by hand or rerun): ${incomplete.join(', ')}`)
return { results: results.filter(Boolean), incomplete }

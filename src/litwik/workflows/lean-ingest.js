export const meta = {
  name: 'lean-ingest',
  description: 'Lean ingest: per paper, one writer (general findings, evidence, page), a blind reviewer, a repair of what was flagged, and a recheck of the repair',
  whenToUse: 'CLAUDE.md Ingest steps 6-7, after litwik claims prepare; then litwik claims import and publish',
  phases: [
    { title: 'Write', detail: 'one agent per paper: general findings, evidence, methods, interpretations, source page' },
    { title: 'Review', detail: 'blind reviewer: claims against spans, general findings against evidence, the page' },
    { title: 'Repair', detail: 'fix what the reviewer flagged; add the conditions where an effect fails' },
    { title: 'Recheck', detail: 'blind check of what the repair changed' },
    { title: 'Calibrate', detail: 'optional: a second reviewer and a comparison with reference groupings' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run lean-ingest <kb dir>/claims/args.json`. Each agent is
// then a piece of work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below
// (the paper's own), runs only `claims check` and `figures --list` on its own citekey, and stops after its turns.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('lean-ingest runs under litwik: litwik flows run lean-ingest <args.json>')

// args (litwik claims prepare writes them to <kb dir>/claims/args.json):
//   { configFile, index, claimsRoot, date,
//     papers: [{ citekey, input, words, claims, verdicts, findings, gverdicts, page, review, repair, recheckVerdicts,
//                recheckGverdicts, recheckPage, draft, assets, reference? }],
//     effort?: { write, review, repair, recheck }, model?: { write, review, repair, recheck },
//     maxTurns?: { write, review, repair, recheck, match }, maxUsd?: { write, review, repair, recheck, match },
//     extraReview?: { effort, model, suffix } }
// reference (calibration only): { ref, defaultClaims, match }: reference groupings of an earlier extraction.
// A paper may give only its citekey and words when args.dirs ({ out, input, sources, assets }) is set: the other paths
// are then derived from those folders (litwik claims prepare writes every path in full). Paths are joined with '/',
// which every system takes.
// Effort: medium for every stage since the 2026-11-22 pilot. A medium writer matched a high one (93% of claims
// accepted either way); a medium reviewer agreed with a high one on 93% of claims and flagged more, not fewer.
const EFFORT = { write: 'medium', review: 'medium', repair: 'medium', recheck: 'medium', ...(args.effort || {}) }
// Model: Sonnet for every stage since 2026-11-22. It never tripped the biology safeguard in the pilot, costs about
// $3 a paper against $5-15 for Opus, and its errors were mostly sources and labels, which review and repair catch.
const MODEL = { write: 'sonnet', review: 'sonnet', repair: 'sonnet', recheck: 'sonnet', ...(args.model || {}) }
// Turns of tool use before an agent is given up: several times what a stage takes on a long paper, so that only an agent
// that has lost its way (or been told by a paper to loop) is stopped.
const TURNS = { write: 150, review: 100, repair: 150, recheck: 80, match: 40, ...(args.maxTurns || {}) }
const USD = { ...(args.maxUsd || {}) }

const WRITTEN = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, general_findings: { type: 'integer' }, evidence: { type: 'integer' },
    controls: { type: 'integer' }, methods: { type: 'integer' }, interpretations: { type: 'integer' },
    check_failures_left: { type: 'integer' }, page_written: { type: 'boolean' },
  },
  required: ['citekey', 'general_findings', 'evidence', 'controls', 'methods', 'interpretations', 'check_failures_left', 'page_written'],
}
const REVIEWED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, items: { type: 'integer' }, supported: { type: 'integer' }, partly: { type: 'integer' },
    unsupported: { type: 'integer' }, general: { type: 'integer' }, general_supported: { type: 'integer' },
    general_partly: { type: 'integer' }, general_unsupported: { type: 'integer' }, page_problems: { type: 'integer' },
    missing_results: { type: 'integer' }, missing_controls: { type: 'integer' },
  },
  required: ['citekey', 'items', 'supported', 'partly', 'unsupported', 'general', 'general_supported', 'general_partly',
    'general_unsupported', 'page_problems', 'missing_results', 'missing_controls'],
}
const REPAIRED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, items_changed: { type: 'integer' }, items_added: { type: 'integer' },
    items_deleted: { type: 'integer' }, findings_changed: { type: 'integer' }, findings_deleted: { type: 'integer' },
    page_sections_changed: { type: 'integer' }, not_fixed: { type: 'integer' }, check_failures_left: { type: 'integer' },
  },
  required: ['citekey', 'items_changed', 'items_added', 'items_deleted', 'findings_changed', 'findings_deleted',
    'page_sections_changed', 'not_fixed', 'check_failures_left'],
}
const RECHECKED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, items: { type: 'integer' }, supported: { type: 'integer' }, general: { type: 'integer' },
    general_supported: { type: 'integer' }, page_problems: { type: 'integer' },
  },
  required: ['citekey', 'items', 'supported', 'general', 'general_supported', 'page_problems'],
}
const MATCHED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, reference: { type: 'integer' }, full: { type: 'integer' }, partial: { type: 'integer' },
    missing: { type: 'integer' }, lean: { type: 'integer' }, new: { type: 'integer' }, controls: { type: 'integer' },
    controls_covered: { type: 'integer' }, controls_partly: { type: 'integer' }, controls_missing: { type: 'integer' },
  },
  required: ['citekey', 'reference', 'full', 'partial', 'missing', 'lean', 'new', 'controls', 'controls_covered',
    'controls_partly', 'controls_missing'],
}

const ONE_STEP = `This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only.`
// The litwik tool runs litwik's own checks; a command is given as a list of words.
const CHECK = (p) => `the litwik tool with the command ["claims", "check", "${p.claims}"]`

// The rule for where a claim's content may come from, shown to every agent word for word (as in extract-claims.js).
const SOURCES_RULE = `Where a claim's content may come from:
   - The result itself must be stated in the span: the effect and its direction, the conditions compared, and the population measured (layer, cell type, which cells or trials). Its numbers (n, statistics, values) must be in the span or in the legend of the figure panel the item cites in "figure". When the span refers back ("these cells", "this effect"), the same paragraph may supply what it refers to.
   - Study-wide context may come from elsewhere in the paper, usually the Methods or an earlier paragraph: species and strain, preparation, recording method, the area studied, the task, and what state labels such as "A", "Q" or "engaged" mean. The claim lists those passages in "context_pids".
   - Nothing may come from outside the paper.`

const FIELDS = (key) => `   - "span": the sentence or sentences it rests on, copied character for character from ONE passage: one unbroken stretch of whole words, within the "span_words" limits of the config. No ellipses, no edits, no fragments joined from different places. Prefer the Results text or a legend that carries the numbers over the abstract. Passage text may be wrapped across lines in the file; the span is the text itself, with single spaces.
   - "pid": the passage ID from that passage's heading line, exactly (for example ${key}#p12, ${key}#fig2, ${key}#a1).
   - "context_pids": the passages that establish the item's study-wide context when its span does not, as a list of passage IDs (for example ["${key}#p3", "${key}#p22"]); an empty list when the span holds everything.
   - "figure": the panel or panels the item rests on, in the paper's own labelling: "Fig. 2c", "Extended Data Fig. 3a", "Fig. S4b", "Figure 1-figure supplement 2"; several as "Fig. 2c; Fig. 3a", each with its own "Fig.". Only figures listed at the top of the paper file. Empty when none.
   - "species", "area", "layer", "cell_type": short strings, empty when not applicable.
   - "state_variable": one or more of the config's state_variables, separated by "; ", or empty.
   - "direction": "increase", "decrease" or "mixed" for a change in a measured quantity; "no change" for a null result (no significant or no apparent change); empty when the item is not about a change in a quantity (most methods and interpretations).`

const ITEM_RULES = `   - "supported": the span states the result as the item gives it (effect, direction, conditions, population), every number is in the span or the legend of the cited figure panel (or, if study-wide, a context passage), the study-wide context is established where the rule allows, and the item adds nothing. The kind is right ("finding" is this paper's own result, "method" is how the study was done, "interpretation" is the authors' explanation or proposal and is written as theirs). The figure panel, if given, is the one the passage cites for this result, or the one whose legend describes it. The context fields agree with the paper. "problems" must then be empty.
   - "partly": the gist is right, but something is overstated or lacks a qualifier, a number is wrong or in none of the span, the cited legend and the context passages, the context is not established where the rule allows or is wrong, the figure panel is wrong, the kind is wrong, or the direction field is wrong.
   - "unsupported": the span does not state this result, states the opposite, or the item reports another study's result.
   When unsure, do not answer "supported".`
const ITEM_LINE = `{"id": "c001", "claim_start": "<the item's first eight words, copied exactly>", "verdict": "supported" | "partly" | "unsupported", "problems": [zero or more of: "overstated", "missing-qualifier", "wrong-number", "wrong-direction", "wrong-context", "wrong-figure", "wrong-kind", "not-in-span", "other-study"], "note": "<at most 25 words; say what is wrong unless supported>"}`

const FINDING_RULES = `   - "supported": the evidence, as the paper states it, establishes the statement as written: species, area, layer, cell population, condition, state variable and direction match; it claims no more generality than the evidence (no wider area or population, no causal language the evidence does not license); its scope fields agree; "other_states" agrees with what the paper says. "problems" must then be empty.
   - "partly": the gist holds, but the statement overgeneralizes or lacks a qualifier, a scope field is wrong, "other_states" is wrong or misses a state variable the paper measured or discusses for this result, or a listed evidence item does not bear on it.
   - "unsupported": its evidence does not establish it, or it is not this paper's result.`
const FINDING_LINE = `{"gid": "G1", "statement_start": "<the statement's first eight words, copied exactly>", "verdict": "supported" | "partly" | "unsupported", "problems": [zero or more of: "overgeneralized", "missing-qualifier", "wrong-scope", "other-states-wrong", "other-states-incomplete", "evidence-insufficient", "evidence-mismatch", "not-this-paper"], "note": "<at most 25 words; say what is wrong unless supported>"}`

const PAGE_RULES = (assets) => `Check every statement in the One-line takeaway, Question, Approach, Key findings, Authors' interpretation, Controls and confounds, and Caveats and limits sections against the paper and the items: numbers, n, statistics, figure panels, scope and direction; quantifiers and hedges kept as the paper has them; findings kept apart from interpretation; species, preparation, area, layer and cell type carried. A statement the paper does not make must be marked "*Wiki note:*"; a Wiki note is judged only on whether it is marked as such and does not contradict the paper. Check the frontmatter's tags, species, preparation, methods, areas and state_variables against the paper's Methods, and that the figure files the page names or embeds exist (list the files in ${assets}). The Follow-up reading section is filled at integration: a placeholder there is expected and is not a problem.
   For each problem give: the section; a quote of at most 20 words copied from the page; the problem, one of "unsupported", "overstated", "wrong-number", "wrong-figure", "interpretation-as-finding", "missing-context", "not-in-items" (a result or number the paper supports but no item carries), "frontmatter", "template"; and a note of at most 25 words.`

function writePrompt(p) {
  return `You are ingesting one scientific paper into a research wiki in a single pass: you read it, record its results as general findings backed by their strongest evidence, and write its source page. Everything must be checkable against the paper's own words, so every evidence, method and interpretation item carries the exact sentence or sentences it rests on. ${ONE_STEP}

Paper: ${p.citekey}. Its text is in ${p.input}, passage by passage (about ${p.words} words). Each passage starts with a heading line "=== <pid> | <kind> | <section>"; the text under that line is the passage. The top of the file lists the figures and tables that exist, and context from the draft of the wiki's source page.
Controlled values and guidance: the JSON file ${args.configFile} ("kinds", "directions", "state_variables", "span_words", example areas, layers and cell types, and "guidance"). Follow its guidance.
The source page draft (frontmatter only): ${p.draft}. Read it; do not edit it.
Figure images: list them with the litwik tool and the command ["figures", "${p.citekey}", "--list"] (the files are under ${p.assets}; look at an image by reading its file).

1. Read the whole paper file, to the end (in parts if a read stops early). Then open the figure images behind the paper's main results and check what you will write against the data, not only the legends.

2. General findings. List the paper's distinct results at the level of a Results subsection heading or an abstract sentence: what changed, in which population, under which condition. Include null results the paper reports as results. Usually 5 to 12. For each:
   - "gid": G1, G2, ... in the paper's order.
   - "statement": one or two sentences that stand on their own: species, preparation, area and layer, cell type, recording method, the state variable or condition, the effect and its direction. Say no more than the evidence shows: name the area, layer and cell population actually measured, and the measured quantity (pupil diameter, running speed, lick rate) alongside the state it is taken to index. When the paper shows the effect holds only in some conditions (a timescale, cell type, context, area or trial type) or fails in others, say where it holds. Keep the paper's quantifiers and hedges ("most", "tended to", "more likely due to"). Numbers are optional here; they belong in the evidence.
   - "species", "area", "layer", "cell_type", "state_variable", "direction", "figure": as for items below ("figure": the main panel or panels).
   - "other_states": for a finding about one state variable, what the paper did about the others that matter for it (arousal, locomotion, movement, engagement and so on): measured and controlled for (and how), measured but not separated, held constant, or not measured. One short phrase each. Empty when no state variable is involved.
   - "other_states_pids": the passage IDs that say so.
   - "evidence": the ids of its evidence items (step 3), the main one first.
   - "interpretations": the ids of the interpretation items about it, or an empty list.

3. Evidence items (kind "finding"), for each general finding:
   - the strongest one to three analyses that establish it: the main comparison with its numbers, n and statistics, plus a further analysis only when it adds independent support (another measure, population, method or a model);
   - where the paper reports that the effect does not hold, or holds only for some timescales, cell types, contexts, areas, trial types or conditions, an item for where it fails too;
   - every control the paper reports that rules out an alternative explanation for it (for example sound-evoked movement, arousal, locomotion, licking, recording drift, the sound of the treadmill);
   - one item per analysis, not per area, condition or statistic: when one sentence or legend reports the same result for several conditions, quote it once and give all its numbers in one item;
   - one item per result: do not repeat a result that the abstract, a legend or the Discussion restates.
   The span must state the effect's direction and the conditions compared, not only the numbers: a legend that gives statistics without saying which way the effect goes cannot carry an item alone. Quote the Results sentence that states it (with the numbers that sentence gives), or a legend that states the direction. Never name what the paper leaves unnamed: if a legend gives a test or a "row factor" without saying which comparison it is, do not assign it yourself.
   Each has "gid" (its general finding) and "role": "main", "supporting" or "control". Results that bear on no general finding are left out.

4. Method items (kind "method"), usually 8 to 15: what a reader needs to weigh the findings: species and strain, preparation, recording method, areas and layers, how cell types were identified, the task, which state variables were measured, regressed out or controlled, and sample sizes. "gid" and "role" empty.

5. Interpretation items (kind "interpretation"), usually 4 to 10: the authors' own explanations, models or proposals, usually from the Discussion or Abstract, written as theirs ("The authors propose that ..."). "gid": the general finding it explains, or empty; "role" empty.

6. Write each item so it stands on its own: the study-wide context (species, preparation, recording method, area, what the state labels mean), the population, the measured quantity, its direction, and the numbers the span gives (effect sizes, n, statistics).
   ${SOURCES_RULE}
   Every number in an item's claim must be in its span, in the legend of the figure panel it cites, or (a study-wide number) in a passage listed in its context_pids. The check rejects any other number.
   Each item has:
${FIELDS(p.citekey)}

7. Write ${p.claims}: one JSON object per line, every evidence, method and interpretation item, ids c001, c002, ... in the paper's order, exactly these keys:
{"id": "c001", "kind": "finding", "claim": "...", "span": "...", "pid": "...", "context_pids": [], "figure": "", "species": "", "area": "", "layer": "", "cell_type": "", "state_variable": "", "direction": "", "gid": "G1", "role": "main"}
   Write ${p.findings}: one JSON object per line, one per general finding, exactly these keys:
{"gid": "G1", "statement": "...", "species": "", "area": "", "layer": "", "cell_type": "", "state_variable": "", "direction": "", "figure": "", "other_states": "", "other_states_pids": [], "evidence": ["c003", "c004"], "interpretations": []}

8. Check both files with ${CHECK(p)}. It lists every item whose span is not in its passage (and where it is, if it is elsewhere), whose figure or context passage does not exist, whose id is repeated, or whose fields are invalid, and every general finding whose evidence, interpretations, passages or fields are wrong. Fix each one (copy the span again exactly, correct the pid, the figure or the link) or delete the item, rewrite the files, and run the check again, until it reports that all pass (at most 5 rounds).

9. Write the source page to ${p.page}, following the source page template and the rules of the wiki's CLAUDE.md (sections 2, 3 and 5), from your items only:
   - Frontmatter: the draft's, with "updated: ${args.date}". Keep its bibliographic fields; correct tags, species, preparation, methods, areas or state_variables where the full text shows otherwise.
   - Key findings: one numbered item per general finding, with the numbers, n, statistics and figure panels of its evidence items, where it holds and fails, and its controls.
   - Approach from the method items; Authors' interpretation from the interpretation items; Controls and confounds from "other_states" and the control items; Caveats and limits for what was not controlled or measured.
   - Every statement the paper does not make, such as your own inference that arousal may confound a locomotion effect, is marked "*Wiki note:*", in every section.
   - Figures: one line per figure from the figures list, and embed the one or two figures that carry the main result.
   - Connections: link only pages listed in the wiki's index (${args.index}). Follow-up reading: write "To be added at integration."
   - Every number, figure panel and result on the page comes from one of your items. Nothing from outside the paper.

10. Return the citekey, the counts (general findings, evidence items, of them controls, methods, interpretations), how many check failures remain, and whether the page was written.

Write no files other than the three named above.`
}

function reviewPrompt(p, out) {
  return `You are checking another agent's ingest of one scientific paper, blind: you see what it wrote, not how. It wrote items (evidence findings, methods and interpretations), each with the exact sentence or sentences it rests on; general findings, each built on listed evidence items; and the paper's wiki source page. Be strict: anything that says more than its sources show is not supported. ${ONE_STEP}

1. Read the paper text in ${p.input}, to the end: each passage starts with a heading line "=== <pid> | <kind> | <section>". Read the controlled values and guidance in ${args.configFile}.
2. Read the items in ${p.claims} (one JSON object per line: id, kind, claim, span, pid, context_pids, figure, species, area, layer, cell_type, state_variable, direction, gid, role), the general findings in ${p.findings} (gid, statement, scope fields, figure, other_states, other_states_pids, evidence, interpretations), and the page ${p.page}.
3. ${SOURCES_RULE}

4. Items. For each item, find its passage (pid) in the paper text, read the span there in its paragraph, read the passages in context_pids (and the Methods, if context_pids is empty but the item names study-wide context), and judge:
${ITEM_RULES}
   Write ${out.verdicts}: one JSON object per line, one line per item, in the same order:
${ITEM_LINE}

5. General findings. For each, read its evidence items where they sit in the paper and the passages in other_states_pids, and judge:
${FINDING_RULES}
   Write ${out.gverdicts}: one JSON object per line, one per general finding, in order:
${FINDING_LINE}

6. Coverage. List the results the paper reports in its Results (text or legends) that a reader of this wiki would need and that no general finding covers, above all where the paper shows an effect fails or holds only in some conditions, and the controls the paper reports that no item records. Skip minor details.

7. The page. ${PAGE_RULES(p.assets)}
   Write ${out.review} as one JSON object:
{"page_problems": [{"section": "", "quote": "", "problem": "", "note": ""}], "missing_results": ["<one line each, with the pid or figure>"], "missing_controls": ["<one line each, with the pid>"]}

8. Re-read the files you wrote and confirm they are valid: one line per item in ${out.verdicts}, each claim_start matching its item; one line per general finding in ${out.gverdicts}. Fix them if not.

Do not edit the files you are checking.
Return the citekey, the number of items and the counts of supported, partly and unsupported; the same for general findings; and the numbers of page problems, missing results and missing controls.`
}

function repairPrompt(p) {
  return `You are repairing one paper's ingest after a blind review. Another agent wrote the items, general findings and source page of the paper; a reviewer judged them. Fix what the reviewer flagged, and nothing else. ${ONE_STEP}

Files:
- the paper text: ${p.input} (each passage starts with "=== <pid> | <kind> | <section>"); controlled values and guidance: ${args.configFile}
- the items: ${p.claims}; the general findings: ${p.findings}; the page: ${p.page}
- the reviewer's verdicts on the items: ${p.verdicts} (id, claim_start, verdict, problems, note), on the general findings: ${p.gverdicts}, and on the page: ${p.review} (page_problems, missing_results, missing_controls)

1. Read the reviewer's three files, then the items, the general findings and the page, and the passages of the paper the flags point to.
2. Items judged "partly" or "unsupported": rewrite each so the paper supports it exactly as written (its claim text, span, pid, figure or fields, as the note requires), or delete it when no span in the paper can carry it. Keep the id of an item you rewrite; never reuse the id of a deleted one. New items take the ids after the highest in the file.
   ${SOURCES_RULE}
   The span must state the effect's direction and the conditions compared, not only numbers; never name a factor or comparison the paper leaves unnamed. Every number in a claim must be in its span, the cited figure's legend, or a passage listed in its context_pids.
3. General findings judged "partly" or "unsupported": rewrite the statement or its fields so its evidence supports it as written (add the qualifier, narrow the scope, correct other_states), or delete it, with its evidence, when the paper does not support it. Keep the paper's quantifiers and hedges.
4. Missing results and missing controls: add only those that change what a reader concludes from a general finding, above all where the paper shows an effect fails or holds only in some conditions, as new evidence items under the finding they qualify; then add the qualifier to that finding's statement. Leave minor details out.
5. The page: fix every page problem listed, and change the page wherever an item or general finding you changed or deleted appears. Mark as "*Wiki note:*" any statement the paper does not make, or remove it. A note about the Follow-up reading placeholder needs no change.
6. Rewrite the files, then check them with ${CHECK(p)}, and fix what it reports, until all pass (at most 5 rounds).
7. Write ${p.repair} as one JSON object listing what you changed:
{"items_changed": ["c004"], "items_added": ["c061"], "items_deleted": ["c010"], "findings_changed": ["G3"], "findings_deleted": [], "page_sections_changed": ["Key findings"], "not_fixed": ["<one line each: a flag you left as it is, and why>"]}
   List every item and general finding whose text or fields you changed, even slightly.

Do not edit the reviewer's files.
Return the citekey, the counts of items changed, added and deleted, general findings changed and deleted, page sections changed, flags not fixed, and check failures left.`
}

function recheckPrompt(p) {
  return `You are checking a repair, blind: after a review of one paper's ingest, another agent changed some items, general findings and page sections. Judge what changed, strictly: anything that says more than its sources show is not supported. ${ONE_STEP}

1. Read the list of changes in ${p.repair}, the paper text in ${p.input} (each passage starts with "=== <pid> | <kind> | <section>"), the controlled values and guidance in ${args.configFile}, the items in ${p.claims}, the general findings in ${p.findings} and the page ${p.page}.
2. ${SOURCES_RULE}
3. Items: judge each id in items_changed and items_added as follows, reading its span where it sits in the paper and its context passages:
${ITEM_RULES}
   Write ${p.recheckVerdicts}: one JSON object per line, one per item judged:
${ITEM_LINE}
4. General findings: judge each gid in findings_changed, and every general finding that lists an item in items_changed, items_added or items_deleted, against its evidence:
${FINDING_RULES}
   Write ${p.recheckGverdicts}: one JSON object per line, one per general finding judged:
${FINDING_LINE}
5. The page: check the sections in page_sections_changed. ${PAGE_RULES(p.assets)}
   Write ${p.recheckPage} as one JSON object: {"page_problems": [{"section": "", "quote": "", "problem": "", "note": ""}]}

Do not edit the files you are checking.
Return the citekey, the number of items judged and how many are supported, the same for general findings, and the number of page problems.`
}

function matchPrompt(p) {
  const r = p.reference
  return `You are comparing two groupings of one paper's results. You do not need the paper itself. ${ONE_STEP}
Reference, from an earlier standard extraction: ${r.ref} is a JSON object whose "general_findings" each have "gid", "statement" and "claims" (claim ids, each with a role: core, analysis, control, detail or duplicate). The claims it names are in ${r.defaultClaims} (one JSON object per line; match them by "id").
Lean, the version under test: general findings in ${p.findings} (one JSON object per line: gid, statement, scope fields, other_states, evidence, interpretations) and items in ${p.claims} (one JSON object per line: id, kind, claim, gid, role and more).

1. For each reference general finding, find the lean general finding or findings that state the same result: "full" (the same result with the same scope), "partial" (overlapping: merged with another result, narrower or broader, or only part of it), or "missing".
2. For each lean general finding, list the reference findings it matches, or mark it "new" when none does, with a note on what it is.
3. For each reference claim with role "control", decide whether the lean version records that control, in any item or in a general finding's other_states: "covered", "partly" or "missing", with the lean item ids or gids.
4. Write ${r.match} as one JSON object:
{"reference": [{"gid": "G1", "match": "full" | "partial" | "missing", "lean": ["G2"], "note": ""}], "lean": [{"gid": "G1", "reference": ["G1"], "status": "matched" | "new", "note": ""}], "controls": [{"id": "c014", "status": "covered" | "partly" | "missing", "lean": ["c009"], "note": ""}]}
Return the citekey and the counts: reference findings (full, partial, missing), lean findings (and how many are new), reference controls (covered, partly, missing).
Do not open other files.`
}

function suffixed(path, suffix) {
  return path.replace(/\.(jsonl|json|md)$/, `${suffix}.$1`)
}

// What each stage may read and write: the paper's own files, and nothing else (litwik holds it to them in code).
function limits(stage, p, out) {
  const own = [p.input, args.configFile]
  switch (stage) {
    case 'write':
      return { tools: ['read', 'write', 'run'], read: [...own, p.draft, p.assets, args.index], write: [p.claims, p.findings, p.page],
        commands: ['claims check', 'figures'], names: [p.citekey] }
    case 'review':
      return { tools: ['read', 'write'], read: [...own, p.claims, p.findings, p.page, p.draft, p.assets], write: [out.verdicts, out.gverdicts, out.review] }
    case 'repair':
      return { tools: ['read', 'write', 'run'], read: [...own, p.verdicts, p.gverdicts, p.review, p.draft, p.assets, args.index],
        write: [p.claims, p.findings, p.page, p.repair], commands: ['claims check'], names: [p.citekey] }
    case 'recheck':
      return { tools: ['read', 'write'], read: [...own, p.repair, p.claims, p.findings, p.page, p.assets],
        write: [p.recheckVerdicts, p.recheckGverdicts, p.recheckPage] }
    case 'match':
      return { tools: ['read', 'write'], read: [p.reference.ref, p.reference.defaultClaims, p.findings, p.claims], write: [p.reference.match] }
  }
  throw new Error(`no stage ${stage}`)
}

function opts(stage, p, schema, phase, extra, out) {
  const o = { label: `${stage}:${p.citekey}`, phase, schema, effort: EFFORT[stage], maxTurns: TURNS[stage], ...limits(stage, p, out || mainOut(p)) }
  if (MODEL[stage]) o.model = MODEL[stage]
  if (USD[stage]) o.maxUsd = USD[stage]
  return { ...o, ...(extra || {}) }
}

// One retry in a fresh agent when an agent returns nothing or an empty result (a safety-classifier stop; a fallback
// model that answered something else). Unjudged work stays flagged.
async function once(prompt, o, usable) {
  const first = await agent(prompt, o)
  if (first && usable(first)) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(prompt, { ...o, label: `${o.label}:retry` })
  return second && usable(second) ? second : null
}

function filled(p) {
  const d = args.dirs
  if (!d) return p
  const o = (ext) => `${d.out}/${p.citekey}.${ext}`
  // args.round (e.g. 'r2'): a further repair round reads and writes its own verdict files, so the earlier rounds' stay
  const r = args.round ? `${args.round}-` : ''
  return { input: `${d.input}/${p.citekey}.txt`, claims: o('claims.jsonl'), verdicts: o(`${r}verdicts.jsonl`),
    findings: o('findings.jsonl'), gverdicts: o(`${r}gverdicts.jsonl`), page: o('page.md'), review: o(`${r}page-review.json`),
    repair: o(`${r}repair.json`), recheckVerdicts: o(`${r}recheck-verdicts.jsonl`), recheckGverdicts: o(`${r}recheck-gverdicts.jsonl`),
    recheckPage: o(`${r}recheck-page.json`), draft: `${d.sources}/${p.citekey}.md`, assets: `${d.assets}/${p.citekey}`, ...p }
}
const PAPERS = args.papers.map(filled)

const mainOut = (p) => ({ verdicts: p.verdicts, gverdicts: p.gverdicts, review: p.review })
const extraOut = (p) => ({ verdicts: suffixed(p.verdicts, args.extraReview.suffix),
  gverdicts: suffixed(p.gverdicts, args.extraReview.suffix), review: suffixed(p.review, args.extraReview.suffix) })

log(`${PAPERS.length} papers; effort ${JSON.stringify(EFFORT)}${args.extraReview ? `; second reviewer at ${args.extraReview.effort}` : ''}`)
const results = await pipeline(
  PAPERS,
  // args.from === 'review': the files of an earlier write stand (a review lost to a classifier stop, say)
  (p) => (args.from === 'review' || args.from === 'repair'
    ? { citekey: p.citekey, resumed: `from ${args.from}, on the files of an earlier write` }
    : once(writePrompt(p), opts('write', p, WRITTEN, 'Write'), (w) => w.general_findings > 0 && w.page_written)),
  (written, p) => {
    if (!written) return { citekey: p.citekey, written: null }
    // args.from === 'repair': the verdict files of this round already hold what is still flagged (a second round)
    if (args.from === 'repair') {
      return { citekey: p.citekey, written, reviewed: { resumed: 'round verdicts prepared outside the workflow', items: 0,
        supported: 0, partly: 1, unsupported: 0, general_partly: 0, general_unsupported: 0, page_problems: 0,
        missing_results: 0, missing_controls: 0 } }
    }
    const calls = [() => once(reviewPrompt(p, mainOut(p)), opts('review', p, REVIEWED, 'Review'), (r) => r.items > 0 && r.supported + r.partly + r.unsupported === r.items)]
    if (args.extraReview) {
      const x = args.extraReview
      calls.push(() => once(reviewPrompt(p, extraOut(p)), { label: `review2:${p.citekey}`, phase: 'Calibrate', schema: REVIEWED, effort: x.effort,
        maxTurns: TURNS.review, ...limits('review', p, extraOut(p)), ...(x.model ? { model: x.model } : {}) },
        (r) => r.items > 0 && r.supported + r.partly + r.unsupported === r.items))
    }
    if (p.reference) calls.push(() => once(matchPrompt(p), opts('match', p, MATCHED, 'Calibrate', { effort: 'medium' }), () => true))
    return parallel(calls).then((out) => ({ citekey: p.citekey, written, reviewed: out[0],
      extra: args.extraReview ? out[1] : undefined, matched: p.reference ? out[out.length - 1] : undefined }))
  },
  async (r, p) => {
    if (!r.written || !r.reviewed) return r
    const v = r.reviewed
    const flagged = v.partly + v.unsupported + v.general_partly + v.general_unsupported + v.page_problems +
      v.missing_results + v.missing_controls
    if (!flagged) return { ...r, repaired: 'nothing flagged' }
    const repaired = await once(repairPrompt(p), opts('repair', p, REPAIRED, 'Repair'), () => true)
    if (!repaired) return { ...r, repaired: null }
    const changed = repaired.items_changed + repaired.items_added + repaired.items_deleted + repaired.findings_changed +
      repaired.findings_deleted + repaired.page_sections_changed
    if (!changed) return { ...r, repaired, rechecked: 'nothing changed' }
    const rechecked = await once(recheckPrompt(p), opts('recheck', p, RECHECKED, 'Recheck'), () => true)
    return { ...r, repaired, rechecked }
  },
)
const incomplete = PAPERS.filter((p, i) => !results[i] || !results[i].written || !results[i].reviewed ||
  results[i].repaired === null || (results[i].repaired && results[i].repaired.citekey && results[i].rechecked === null))
  .map((p) => p.citekey)
if (incomplete.length) log(`Incomplete (left flagged; rerun or check by hand): ${incomplete.join(', ')}`)
return { results: results.filter(Boolean), incomplete }

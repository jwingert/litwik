export const meta = {
  name: 'extract-claims',
  description: "Extract each paper's claims with verbatim span anchors, then have a blind reader judge whether each span supports its claim",
  whenToUse: 'After litwik claims prepare (args are in <kb dir>/claims/args.json); then litwik claims import and litwik claims report',
  phases: [
    { title: 'Extract', detail: 'one agent per paper: claims with spans, passage IDs and figure panels, fixed until litwik claims check passes' },
    { title: 'Verify', detail: 'one blind reader per paper: supported, partly or unsupported for every claim' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run extract-claims <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('extract-claims runs under litwik: litwik flows run extract-claims <args.json>')

// args: { configFile, checker, papers: [{ citekey, version, input, claims, verdicts, words }] }  (litwik claims prepare)
const EXTRACTED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' },
    findings: { type: 'integer' }, methods: { type: 'integer' }, interpretations: { type: 'integer' },
    check_failures_left: { type: 'integer' },
  },
  required: ['citekey', 'file_written', 'n', 'findings', 'methods', 'interpretations', 'check_failures_left'],
}
const VERIFIED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' },
    supported: { type: 'integer' }, partly: { type: 'integer' }, unsupported: { type: 'integer' },
  },
  required: ['citekey', 'file_written', 'n', 'supported', 'partly', 'unsupported'],
}

// One rule for where a claim's content may come from, shown to both agents word for word.
const SOURCES_RULE = `Where a claim's content may come from:
   - The result itself must be stated in the span: the effect and its direction, every number, the conditions compared, and the population measured (layer, cell type, which cells or trials). When the span refers back ("these cells", "this effect"), the same paragraph may supply what it refers to.
   - Study-wide context may come from elsewhere in the paper, usually the Methods or an earlier paragraph: species and strain, preparation, recording method, the area studied, the task, and what state labels such as "A", "Q" or "engaged" mean. The claim lists those passages in "context_pids".
   - Nothing may come from outside the paper.`

function extractPrompt(p) {
  return `You are extracting the claims of one scientific paper for a research knowledge base. Every claim must be checkable against the paper's own words, so each one carries the exact sentence or sentences it rests on.

Paper: ${p.citekey}. Its text is in ${p.input}, passage by passage (about ${p.words} words). Each passage starts with a heading line "=== <pid> | <kind> | <section>"; the text under that line is the passage. The top of the file lists the figures and tables that exist.
Controlled values and guidance: the JSON file ${args.configFile} ("kinds", "directions", "state_variables", "span_words", example areas, layers and cell types, and "guidance"). Follow its guidance.

1. Read the whole paper file, to the end (read it in parts if a read stops early).
2. List the paper's claims, one per distinct statement:
   - "finding": a result of this paper, from the Results text, figure legends or supplement. Cover every distinct result in the Results, including null results and controls that rule an explanation out. Usually 30 to 70 for a full article, fewer for a short report.
   - "method": a fact about how the study was done that a reader needs to weigh the findings: species and strain, preparation, recording method, areas and layers, how cell types were identified, the task, which state variables were measured, regressed out or controlled, and sample sizes. Usually 8 to 20.
   - "interpretation": the authors' own explanation, model or proposal, usually from the Discussion or Abstract, written as theirs ("The authors propose that ..."). Usually 5 to 12.
   Skip background, results the paper attributes to other studies, and anything the paper does not itself assert.
3. Write each claim so it stands on its own: the study-wide context (species, preparation, recording method, area, what the state labels mean), the population, the measured quantity, its direction, and the numbers the span gives (effect sizes, n, statistics). One result per claim: split a sentence that reports two results into two claims (they may share a span).
   ${SOURCES_RULE}
4. For each claim give:
   - "span": the sentence or sentences it rests on, copied character for character from ONE passage: one unbroken stretch of whole words, within the "span_words" limits of the config. No ellipses, no edits, no fragments joined from different places. Prefer the Results text or a legend that carries the numbers over the abstract. Passage text may be wrapped across lines in the file; the span is the text itself, with single spaces.
   - "pid": the passage ID from that passage's heading line, exactly (for example ${p.citekey}#p12, ${p.citekey}#fig2, ${p.citekey}#a1).
   - "context_pids": the passages that establish the claim's study-wide context when its span does not, as a list of passage IDs (for example ["${p.citekey}#p3", "${p.citekey}#p22"]); an empty list when the span holds everything.
   - "figure": the panel or panels the claim rests on, in the paper's own labelling: "Fig. 2c", "Extended Data Fig. 3a", "Fig. S4b", "Figure 1-figure supplement 2"; several as "Fig. 2c; Fig. 3a", each with its own "Fig.". Only figures listed at the top of the paper file. Empty when none.
   - "species", "area", "layer", "cell_type": short strings, empty when not applicable.
   - "state_variable": one or more of the config's state_variables, separated by "; ", or empty.
   - "direction": "increase", "decrease" or "mixed" for a change in a measured quantity; "no change" for a null result (no significant or no apparent change); empty when the claim is not about a change in a quantity (most methods and interpretations).
5. Write ${p.claims}: one JSON object per line, ids c001, c002, ... in the paper's order, exactly these keys:
{"id": "c001", "kind": "finding", "claim": "...", "span": "...", "pid": "...", "context_pids": [], "figure": "", "species": "", "area": "", "layer": "", "cell_type": "", "state_variable": "", "direction": ""}
6. Check the file with the litwik tool and the command ["claims", "check", "${p.claims}"].
   It lists every claim whose span is not in its passage (and where it is, if it is elsewhere), whose figure or context passage does not exist, whose id is repeated, or whose fields are invalid. Fix each one (copy the span again exactly, correct the pid or the figure) or delete the claim, rewrite the file, and run the check again, until it reports that all pass (at most 5 rounds).
7. Return the citekey, the path written, the number of claims, the counts by kind, and how many check failures remain.

Do not open other files in the claims folder.`
}

function verifyPrompt(p) {
  return `You are checking claims that another reader extracted from one scientific paper. For each claim, judge whether the paper supports the claim exactly as written, under the rule below. Be strict: a claim that says more than its sources show is not supported.

1. Read the paper text in ${p.input}: each passage starts with a heading line "=== <pid> | <kind> | <section>". Read the controlled values and guidance in ${args.configFile}.
2. Read the claims in ${p.claims}: one JSON object per line, with id, kind, claim, span, pid, context_pids, figure, species, area, layer, cell_type, state_variable and direction.
3. ${SOURCES_RULE}
4. For each claim, find its passage (pid) in the paper text, read the span there in its paragraph, read the passages in context_pids (and the Methods, if context_pids is empty but the claim names study-wide context), and judge:
   - "supported": the span states the result as the claim gives it (effect, direction, every number, conditions, population), the study-wide context is established where the rule allows, and the claim adds nothing. The kind is right ("finding" is this paper's own result, "method" is how the study was done, "interpretation" is the authors' explanation or proposal and is written as theirs). The figure panel, if given, is the one the passage cites for this result, or the one whose legend describes it. The context fields agree with the paper. "problems" must then be empty.
   - "partly": the gist is right, but something is overstated or lacks a qualifier, a number is wrong or not in the span, the context is not established where the rule allows or is wrong, the figure panel is wrong, the kind is wrong, or the direction field is wrong.
   - "unsupported": the span does not state this result, states the opposite, or the claim reports another study's result.
   When unsure, do not answer "supported".
5. Write ${p.verdicts}: one JSON object per line, one line per claim, in the same order:
{"id": "c001", "claim_start": "<the claim's first eight words, copied exactly>", "verdict": "supported" | "partly" | "unsupported", "problems": [zero or more of: "overstated", "missing-qualifier", "wrong-number", "wrong-direction", "wrong-context", "wrong-figure", "wrong-kind", "not-in-span", "other-study"], "note": "<at most 25 words; say what is wrong unless supported>"}
6. Re-read the file you wrote and confirm it has one valid line per claim, each "claim_start" matching its claim. Fix it if not.

Do not edit the claims file, and do not run commands.
Return the citekey, the path written, the number of claims, and the counts of supported, partly and unsupported.`
}

log(`${args.papers.length} papers: one extractor, then one blind support reader each`)
const results = await pipeline(
  args.papers,
  (p) => agent(extractPrompt(p), { label: `extract:${p.citekey}`, phase: 'Extract', schema: EXTRACTED, maxTurns: (args.maxTurns || {}).extract || 150,
    tools: ['read', 'write', 'run'], read: [p.input, args.configFile], write: [p.claims], commands: ['claims check'], names: [p.citekey] }),
  (extracted, p) => (extracted
    ? agent(verifyPrompt(p), { label: `verify:${p.citekey}`, phase: 'Verify', schema: VERIFIED, maxTurns: (args.maxTurns || {}).verify || 100,
        tools: ['read', 'write'], read: [p.input, args.configFile, p.claims], write: [p.verdicts] })
        .then((verified) => ({ extracted, verified }))
    : { extracted: null, verified: null }),
)
const missing = args.papers.filter((p, i) => !results[i] || !results[i].extracted || !results[i].verified).map((p) => p.citekey)
if (missing.length) log(`No complete result for: ${missing.join(', ')} (rerun these)`)
return { results: results.filter(Boolean), missing }

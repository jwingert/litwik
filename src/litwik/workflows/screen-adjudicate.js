export const meta = {
  name: 'screen-adjudicate',
  description: 'Title/abstract screening of literature candidate batches, with borderline cases adjudicated per batch',
  whenToUse: 'After discover.py batches (or facets.py shortlist + batches); then discover.py import the output files',
  phases: [
    { title: 'Screen', detail: 'one agent per batch: include / exclude / borderline with a reason' },
    { title: 'Adjudicate', detail: 'a second agent settles that batch\'s borderline cases' },
  ],
}

// args: { scopeFile, decisionsDir, themes: [...], tag, adjTag, model?, effort?, batches: [{ name, file, n }] }
//   or, instead of batches: { batchDir, prefix, count, size, lastN } for files <prefix>-001.jsonl ... in batchDir
// Outputs per batch: <decisionsDir>/<name>.jsonl (first pass) and <name>-adjudicated.jsonl (borderlines settled);
// discover.py import reads both, the -adjudicated file last. The first-pass prompt is the round-1 prompt
// (screen.js, also used by dual-screen.js for the calibration sample), so the measured screener accuracy applies.

const SCREEN = {
  type: 'object',
  properties: {
    batch: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' },
    include: { type: 'integer' }, exclude: { type: 'integer' }, borderline: { type: 'integer' },
  },
  required: ['batch', 'file_written', 'n', 'include', 'exclude', 'borderline'],
}
const ADJ = {
  type: 'object',
  properties: {
    batch: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' },
    include: { type: 'integer' }, exclude: { type: 'integer' },
  },
  required: ['batch', 'file_written', 'n', 'include', 'exclude'],
}
const opts = (label, phase, schema) => ({
  label, phase, schema,
  ...(args.model ? { model: args.model } : {}),
  ...(args.effort ? { effort: args.effort } : {}),
})

// args.topic: what the knowledge base is about, completing "a research knowledge base on ..." (the wiki's "topic" in its
// scope file). args.scopeNote: an optional reminder of the scope rule screeners most often miss. With neither, the
// prompts are the AC wiki's, for which these workflows were first written.
const TOPIC = args.topic || 'how behavioral state, movement, task engagement and context shape auditory cortex, and on active or moving behavior in other sensory areas'
const GENERAL = Boolean(args.topic || args.scopeNote)
const NOTE = args.scopeNote ? ` ${args.scopeNote}` : ''
const EXACT = GENERAL ? `Apply them exactly.${NOTE}` : 'Apply them exactly. Note the restriction for non-auditory areas: attention, reward, learning or task context alone does not qualify there.'
const STRICT = GENERAL ? `Apply them strictly.${NOTE}` : 'Apply them strictly, including the restriction that for non-auditory areas attention, reward, learning or task context alone does not qualify.'

function screenPrompt(b) {
  return `You are screening scientific papers for an exhaustive research knowledge base on ${TOPIC}.

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${EXACT}
2. Read the batch file ${b.file} (JSONL; fields openalex, title, year, venue, type, abstract). It holds ${b.n} candidates. Judge every candidate from its title and abstract only. Reviews and methods papers that fall in scope are included. With no abstract, judge from the title; mark "borderline" if the title alone cannot decide. When unsure between include and exclude, choose "borderline".
3. Write ${args.decisionsDir}\\${b.name}.jsonl with the Write tool: one JSON object per line, one line per candidate (all ${b.n} of them), exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude" | "borderline", "reason": "<one sentence, at most 25 words, naming the scope criterion met or missed>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<e.g. mouse, rat, ferret, gerbil, marmoset, macaque, human, songbird, cat, other>], "areas": [<e.g. A1, auditory cortex, MGB, IC, V1, S1, barrel cortex, olfactory bulb, piriform, M2, brainwide>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${args.tag}"}
4. Re-read the file you wrote and confirm it has one valid line per candidate in the batch. Fix it if not.

Return the summary: batch name, the path written, and the counts.`
}

function adjudicatePrompt(b, k) {
  return `You are the second-pass adjudicator for unsettled candidates in an exhaustive research knowledge base on ${TOPIC}.

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${STRICT}
2. Read the first-pass decisions in ${args.decisionsDir}\\${b.name}.jsonl and take the ${k} candidates whose decision is "borderline", with the first screener's reason. Read their titles and abstracts in ${b.file}. Weigh the screener's reason, but decide from the scope rules, title and abstract.
3. Decide include or exclude for every one of them (no borderline). The knowledge base aims to be exhaustive: include when the paper plausibly studies an in-scope variable together with an in-scope area or system; exclude when the connection is only incidental, when it is outside the listed systems, or when a title without an abstract gives no evidence of an in-scope manipulation.
4. Write ${args.decisionsDir}\\${b.name}-adjudicated.jsonl with the Write tool, one JSON object per line, one line per borderline candidate (${k} lines), exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude", "reason": "<one sentence, at most 25 words>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<species>], "areas": [<areas>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${args.adjTag}"}
5. Re-read the file and confirm it has one valid line per borderline candidate.

Return the summary: batch name, path written, counts.`
}

const batches = args.batches || Array.from({ length: args.count }, (_, i) => {
  const name = `${args.prefix}-${String(i + 1).padStart(3, '0')}`
  return { name, file: `${args.batchDir}\\${name}.jsonl`, n: i === args.count - 1 ? args.lastN : args.size }
})
log(`${batches.length} batches, ${batches.reduce((t, b) => t + b.n, 0)} candidates`)
const results = await pipeline(batches,
  (b) => agent(screenPrompt(b), opts(`screen:${b.name}`, 'Screen', SCREEN)),
  (s, b) => {
    if (!s) return { batch: b.name, screen: null }
    if (!s.borderline) return { batch: b.name, screen: s, adjudication: null }
    return agent(adjudicatePrompt(b, s.borderline), opts(`adjudicate:${b.name}`, 'Adjudicate', ADJ))
      .then((a) => ({ batch: b.name, screen: s, adjudication: a }))
  })
const incomplete = batches.filter((b, i) => {
  const r = results[i]
  return !r || !r.screen || (r.screen.borderline > 0 && !r.adjudication)
}).map((b) => b.name)
if (incomplete.length) log(`Incomplete: ${incomplete.join(', ')} (rerun these)`)
const tot = results.filter(Boolean).reduce((t, r) => ({
  include: t.include + (r.screen ? r.screen.include : 0) + (r.adjudication ? r.adjudication.include : 0),
  exclude: t.exclude + (r.screen ? r.screen.exclude : 0) + (r.adjudication ? r.adjudication.exclude : 0),
  borderline: t.borderline + (r.screen ? r.screen.borderline : 0),
}), { include: 0, exclude: 0, borderline: 0 })
return { totals: tot, incomplete, batches: results.length }

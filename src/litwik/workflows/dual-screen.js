export const meta = {
  name: 'dual-screen',
  description: 'Two independent screenings of each literature candidate batch, for calibration samples and model-agreement checks',
  whenToUse: 'After litwik snowball sample; then snowball.py merge, adjudicate.js on the conflict batches, discover.py import, snowball.py calib',
  phases: [
    { title: 'Screen', detail: 'screeners A and B judge every batch independently; neither sees the other' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run dual-screen <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('dual-screen runs under litwik: litwik flows run dual-screen <args.json>')

// args: { scopeFile, outDir, themes: [...], batches: [{ name, file, n }],
//         screeners: [{ key: 'a', tag: 'dual-a-sonnet', model: 'sonnet', effort: 'high' },
//                     { key: 'b', tag: 'dual-b-default', effort: 'high' }] }   (model, effort optional)
// The prompt matches workflows/screen.js (the round-1 first pass), so screener agreement here
// also measures how reliable that first pass is.

const SUMMARY = {
  type: 'object',
  properties: {
    batch: { type: 'string' },
    screener: { type: 'string' },
    file_written: { type: 'string' },
    n: { type: 'integer' },
    include: { type: 'integer' },
    exclude: { type: 'integer' },
    borderline: { type: 'integer' },
  },
  required: ['batch', 'screener', 'file_written', 'n', 'include', 'exclude', 'borderline'],
}

// args.topic: what the knowledge base is about, completing "a research knowledge base on ..." (the wiki's "topic" in its
// scope file). args.scopeNote: an optional reminder of the scope rule screeners most often miss. With neither, the
// prompts are the AC wiki's, for which these workflows were first written.
const TOPIC = args.topic || 'how behavioral state, movement, task engagement and context shape auditory cortex, and on active or moving behavior in other sensory areas'
const GENERAL = Boolean(args.topic || args.scopeNote)
const NOTE = args.scopeNote ? ` ${args.scopeNote}` : ''
const TURNS = args.maxTurns || 60
const outOf = (b, s) => `${args.outDir}/${b.name}-${s.key}.jsonl`
const EXACT = GENERAL ? `Apply them exactly.${NOTE}` : 'Apply them exactly. Note the restriction for non-auditory areas: attention, reward, learning or task context alone does not qualify there.'
const STRICT = GENERAL ? `Apply them strictly.${NOTE}` : 'Apply them strictly, including the restriction that for non-auditory areas attention, reward, learning or task context alone does not qualify.'

function prompt(b, s) {
  const out = outOf(b, s)
  return `You are screening scientific papers for an exhaustive research knowledge base on ${TOPIC}.

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${EXACT}
2. Read the batch file ${b.file} (JSONL; fields openalex, title, year, venue, type, abstract). It holds ${b.n} candidates. Judge every candidate from its title and abstract only. Reviews and methods papers that fall in scope are included. With no abstract, judge from the title; mark "borderline" if the title alone cannot decide. When unsure between include and exclude, choose "borderline".
3. Write ${out}: one JSON object per line, one line per candidate (all ${b.n} of them), exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude" | "borderline", "reason": "<one sentence, at most 25 words, naming the scope criterion met or missed>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<e.g. mouse, rat, ferret, gerbil, marmoset, macaque, human, songbird, cat, other>], "areas": [<e.g. A1, auditory cortex, MGB, IC, V1, S1, barrel cortex, olfactory bulb, piriform, M2, brainwide>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${s.tag}"}
4. Re-read the file you wrote and confirm it has one valid line per candidate in the batch. Fix it if not.

Work only from the scope rules and the batch file. Do not open other files in ${args.outDir}: another screener is judging the same batch independently.

Return the summary: batch name, screener "${s.key}", the path written, and the counts.`
}

const jobs = args.batches.flatMap((b) => args.screeners.map((s) => ({ b, s })))
const results = await parallel(jobs.map(({ b, s }) => () =>
  agent(prompt(b, s), {
    label: `screen-${s.key}:${b.name}`,
    phase: 'Screen',
    schema: SUMMARY,
    tools: ['read', 'write'], read: [args.scopeFile, b.file], write: [outOf(b, s)], maxTurns: TURNS,
    ...(s.model ? { model: s.model } : {}),
    ...(s.effort ? { effort: s.effort } : {}),
  })))
const missing = jobs.filter((j, i) => !results[i]).map((j) => `${j.b.name}-${j.s.key}`)
if (missing.length) log(`No result for: ${missing.join(', ')} (rerun these)`)
return { results: results.filter(Boolean), missing }

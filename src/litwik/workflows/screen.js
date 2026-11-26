export const meta = {
  name: 'screen-batches',
  description: 'First-pass screening of literature candidate batches against a wiki\'s scope rules',
  whenToUse: 'After litwik discover batches; adjudicate borderline cases separately afterwards',
  phases: [
    { title: 'Screen', detail: 'one agent per 100-candidate batch: include / exclude / borderline with a reason' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run screen <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('screen runs under litwik: litwik flows run screen <args.json>')

const SUMMARY = {
  type: 'object',
  properties: {
    batch: { type: 'string' },
    file_written: { type: 'string' },
    n: { type: 'integer' },
    include: { type: 'integer' },
    exclude: { type: 'integer' },
    borderline: { type: 'integer' },
  },
  required: ['batch', 'file_written', 'n', 'include', 'exclude', 'borderline'],
}

// args.topic: what the knowledge base is about, completing "a research knowledge base on ..." (the wiki's "topic" in its
// scope file). args.scopeNote: an optional reminder of the scope rule screeners most often miss. With neither, the
// prompts are the AC wiki's, for which these workflows were first written.
const TOPIC = args.topic || 'how behavioral state, movement, task engagement and context shape auditory cortex, and on active or moving behavior in other sensory areas'
const GENERAL = Boolean(args.topic || args.scopeNote)
const NOTE = args.scopeNote ? ` ${args.scopeNote}` : ''
const TURNS = args.maxTurns || 60
const EXACT = GENERAL ? `Apply them exactly.${NOTE}` : 'Apply them exactly. Note the restriction for non-auditory areas: attention, reward, learning or task context alone does not qualify there.'
const STRICT = GENERAL ? `Apply them strictly.${NOTE}` : 'Apply them strictly, including the restriction that for non-auditory areas attention, reward, learning or task context alone does not qualify.'

function prompt(b) {
  return `You are screening scientific papers for an exhaustive research knowledge base on ${TOPIC}.

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${EXACT}
2. Read the batch file ${b.file} (JSONL; fields openalex, title, year, venue, type, abstract). Judge every candidate from its title and abstract only. Reviews and methods papers that fall in scope are included. With no abstract, judge from the title; mark "borderline" if the title alone cannot decide. When unsure between include and exclude, choose "borderline".
3. Write ${args.decisionsDir}/${b.name}.jsonl: one JSON object per line, one line per candidate (all ${'$'}{n} of them), exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude" | "borderline", "reason": "<one sentence, at most 25 words, naming the scope criterion met or missed>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<e.g. mouse, rat, ferret, gerbil, marmoset, macaque, human, songbird, cat, other>], "areas": [<e.g. A1, auditory cortex, MGB, IC, V1, S1, barrel cortex, olfactory bulb, piriform, M2, brainwide>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "screen-1"}
4. Re-read the file you wrote and confirm it has one valid line per candidate in the batch. Fix it if not.

Return the summary: batch name, the path written, and the counts.`
}

const results = await pipeline(args.batches, (b) =>
  agent(prompt(b), { label: `screen:${b.name}`, phase: 'Screen', schema: SUMMARY, model: args.model, maxTurns: TURNS,
    tools: ['read', 'write'], read: [args.scopeFile, b.file], write: [`${args.decisionsDir}/${b.name}.jsonl`] }))
const missing = args.batches.filter((b, i) => !results[i]).map((b) => b.name)
if (missing.length) log(`No result for: ${missing.join(', ')} (rerun these)`)
return { results: results.filter(Boolean), missing }

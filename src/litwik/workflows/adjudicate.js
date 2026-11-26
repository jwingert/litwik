export const meta = {
  name: 'adjudicate-borderline',
  description: 'Second-pass decisions on borderline or disputed literature candidates for a wiki',
  whenToUse: 'After first-pass screening (batches from discover.py batches --borderline) or dual screening (conflict batches from snowball.py merge)',
  phases: [
    { title: 'Adjudicate', detail: 'one agent per batch decides include or exclude for each borderline candidate' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run adjudicate <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('adjudicate runs under litwik: litwik flows run adjudicate <args.json>')

const SUMMARY = {
  type: 'object',
  properties: {
    batch: { type: 'string' },
    file_written: { type: 'string' },
    n: { type: 'integer' },
    include: { type: 'integer' },
    exclude: { type: 'integer' },
  },
  required: ['batch', 'file_written', 'n', 'include', 'exclude'],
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
  return `You are the second-pass adjudicator for unsettled candidates in an exhaustive research knowledge base on ${TOPIC}.

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${STRICT}
2. Read ${b.file} (JSONL). Each line is a candidate that first-pass screening did not settle: a screener marked it borderline, or two independent screeners disagreed. It has its title, abstract and the earlier decision(s) with reasons ("first_screener_reason"). Weigh those reasons, but decide from the scope rules, title and abstract.
3. Decide include or exclude for every candidate (no borderline). The knowledge base aims to be exhaustive: include when the paper plausibly studies an in-scope variable together with an in-scope area or system; exclude when the connection is only incidental, when it is outside the listed systems, or when a title without an abstract gives no evidence of an in-scope manipulation.
4. Write ${args.decisionsDir}/${b.name}-adjudicated.jsonl, one JSON object per line, one line per candidate, exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude", "reason": "<one sentence, at most 25 words>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<species>], "areas": [<areas>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${args.tag || 'screen-2'}"}
5. Re-read the file and confirm one valid line per candidate.

Return the summary: batch name, path written, counts.`
}

const results = await pipeline(args.batches, (b) =>
  agent(prompt(b), { label: `adjudicate:${b.name}`, phase: 'Adjudicate', schema: SUMMARY, maxTurns: TURNS,
    tools: ['read', 'write'], read: [args.scopeFile, b.file], write: [`${args.decisionsDir}/${b.name}-adjudicated.jsonl`] }))
const missing = args.batches.filter((b, i) => !results[i]).map((b) => b.name)
if (missing.length) log(`No result for: ${missing.join(', ')} (rerun these)`)
return { results: results.filter(Boolean), missing }

export const meta = {
  name: 'link-findings',
  description: 'Link each paper\'s general findings to candidate findings of other papers: replicates, extends, qualifies, conflicts or unrelated',
  whenToUse: 'CLAUDE.md Ingest step 8, after litwik findings candidates; then litwik findings import',
  phases: [{ title: 'Link', detail: 'one agent per paper judges its candidate pairs' }],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run link-findings <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('link-findings runs under litwik: litwik flows run link-findings <args.json>')

// args (litwik findings candidates writes them to <kb dir>/findings/args.json):
//   { claimsInput, findingsRoot, papers: [{ citekey, input, out, pairs }], topic?, effort?, maxTurns?, model? }
const LINKED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' }, pairs: { type: 'integer' }, replicates: { type: 'integer' }, extends: { type: 'integer' },
    qualifies: { type: 'integer' }, conflicts: { type: 'integer' }, unrelated: { type: 'integer' },
  },
  required: ['citekey', 'pairs', 'replicates', 'extends', 'qualifies', 'conflicts', 'unrelated'],
}
const EFFORT = args.effort || 'medium'
const TURNS = args.maxTurns || 60
// Named, so that the judge is the same whoever runs the script. Left out, these agents took the model of the session
// that ran them: Opus for batches 1 to 3 (CLAUDE.md: linking runs on Opus), and whatever a later session happened to be.
const MODEL = args.model || 'opus'

// The AC wiki's scope file has no topic: its prompt keeps its words.
const SUBJECT = args.topic ? `a research wiki on ${args.topic}` : 'a research wiki on how behavioural state, movement, task engagement and context shape sensory processing'

function linkPrompt(p) {
  return `You are linking one paper's results to results of other papers, for ${SUBJECT}. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only.

The JSON file ${p.input} holds this paper's general findings (citekey ${p.citekey}). Each has its scope (species, area, layer, cell type, state variable, direction), what the paper did about the other state variables ("other_states"), its main evidence (claims, each with the exact sentence it quotes), and candidate findings of other papers in the same form. There are ${p.pairs} pairs.

For each general finding and each of its candidates, judge how the two results relate:
- "replicates": the same effect in the same direction, in comparable conditions (species, area, cell population, the state variable and how it was measured). Different labs and methods are fine.
- "extends": the same direction in a new condition (another area, layer, cell type, species, task or measure), or one result supplies a mechanism or cause for the other.
- "qualifies": one result limits the other: the effect holds only in some conditions, is smaller or absent in a related condition, or one paper separates a variable the other left confounded (for example pupil-linked arousal versus locomotion).
- "conflicts": opposite directions, or an effect against a clear null, in conditions comparable enough that both cannot hold as stated. When species, area, cell type, task or the measure of the state variable differ, prefer "qualifies", unless the papers themselves claim the generality that would make them clash.
- "unrelated": the results answer different questions.
Judge from the statements, scopes and quoted evidence. When they leave the relation unclear, read the passages they cite in the papers' text files under ${args.claimsInput} (<citekey>.txt; each passage starts with "=== <pid> |"). Nothing from outside the papers.

Write ${p.out}: one JSON object per line, one per pair, exactly these keys:
{"gid": "G2", "other": "<the other paper's citekey>", "other_gid": "G4", "relation": "replicates" | "extends" | "qualifies" | "conflicts" | "unrelated", "confidence": 0.0, "note": "<at most 30 words: what differs between the two results, and why this relation>", "evidence": ["c012"], "other_evidence": ["c031"]}
"evidence" and "other_evidence": the ids of the evidence claims your judgment rests on, from the file.
Confidence: 0.9 or more only when the scopes clearly match (or clearly differ) and the quotes state both directions; 0.5 to 0.8 when one of them leaves room; below 0.5 when it is close to a guess.
Re-read the file you wrote and confirm it has one valid line per pair.

Return the citekey, the number of pairs judged, and the counts by relation.`
}

async function once(prompt, o, usable) {
  const first = await agent(prompt, o)
  if (first && usable(first)) return first
  log(`${o.label}: ${first ? 'empty result' : 'no result'}; retrying once in a fresh agent`)
  const second = await agent(prompt, { ...o, label: `${o.label}:retry` })
  return second && usable(second) ? second : null
}

// A paper may give only { citekey, pairs }: its input and output paths follow from findingsRoot.
const withPaths = (p) => ({ input: `${args.findingsRoot}/input/${p.citekey}.json`,
  out: `${args.findingsRoot}/out/${p.citekey}.links.jsonl`, ...p })
const todo = args.papers.map(withPaths).filter((p) => p.pairs > 0)
log(`${todo.length} papers with candidate pairs (${args.papers.length - todo.length} without)`)
const results = await parallel(todo.map((p) => () =>
  once(linkPrompt(p), { label: `link:${p.citekey}`, phase: 'Link', schema: LINKED, model: MODEL, effort: EFFORT, maxTurns: TURNS,
    // its pairs, the papers' text (to read the passages a pair cites), the wiki's pages, and its own links file
    tools: ['read', 'write'], read: [p.input, `${args.claimsInput}/*.txt`, `${wiki.root}/wiki`], write: [p.out] },
    (r) => r.pairs > 0 && r.replicates + r.extends + r.qualifies + r.conflicts + r.unrelated === r.pairs)))
const missing = todo.filter((p, i) => !results[i]).map((p) => p.citekey)
if (missing.length) log(`No result for: ${missing.join(', ')}`)
return { results: results.filter(Boolean), missing }

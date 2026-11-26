export const meta = {
  name: 'rescope-includes',
  description: 'Re-decide earlier includes after the scope rules changed, then double-check every exclusion',
  whenToUse: 'After a rule change in the wiki\'s scope file: batch the included candidates the change may affect, run this, then discover.py import the output files (the -adjudicated files override)',
  phases: [
    { title: 'Rescope', detail: 'one agent per batch re-decides include or exclude under the current rules' },
    { title: 'Verify', detail: 'a second agent per batch looks for wrongful exclusions, quoting the abstract' },
    { title: 'Adjudicate', detail: 'flagged exclusions get a final decision' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run rescope <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('rescope runs under litwik: litwik flows run rescope <args.json>')

// args: { scopeFile, decisionsDir, change, themes: [...], tag, model?, effort?,
//         batches: [{ name, file, n, decided?, change? }] }
// change: one paragraph saying what changed in the rules and how to tell affected papers from unaffected ones;
//   a batch's own `change` overrides it. decided: <decisionsDir>/<name>.jsonl already exists, so only Verify and
//   Adjudicate run. Outputs: <name>.jsonl (rescope decisions) and <name>-adjudicated.jsonl (overrides for flagged
//   exclusions). Batch lines carry the earlier include in "first_screener_reason" (discover.py batch format).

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

const FLAGS = {
  type: 'object',
  properties: {
    batch: { type: 'string' },
    excludes_checked: { type: 'integer' },
    flagged: {
      type: 'array',
      items: {
        type: 'object',
        properties: { openalex: { type: 'string' }, variable: { type: 'string' }, quote: { type: 'string' } },
        required: ['openalex', 'variable', 'quote'],
      },
    },
  },
  required: ['batch', 'excludes_checked', 'flagged'],
}

// args.topic: what the knowledge base is about (the wiki's "topic" in its scope file); without it, the AC wiki's.
const KB = 'an exhaustive research knowledge base on ' + (args.topic || 'how behavioral state, movement, task engagement and context shape auditory cortex, and on active or moving behavior in other sensory areas')
const change = (b) => b.change || args.change
const record = (tag) => `{"openalex": "<id>", "decision": "include" | "exclude", "reason": "<one sentence, at most 25 words, naming the variable that keeps it in scope, or stating that its only link is one the change removed>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<species>], "areas": [<areas>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${tag}"}`
// What each stage may read and write: the scope rules, its batch, the screener's decisions and its own output.
const decisions = (b, suffix) => `${args.decisionsDir}/${b.name}${suffix}.jsonl`
const LIMITS = {
  rescope: (b) => ({ tools: ['read', 'write'], read: [args.scopeFile, b.file], write: [decisions(b, '')] }),
  verify: (b) => ({ tools: ['read'], read: [args.scopeFile, b.file, decisions(b, '')] }),
  adjudicate: (b) => ({ tools: ['read', 'write'], read: [args.scopeFile, b.file, decisions(b, '')], write: [decisions(b, '-adjudicated')] }),
}
const opts = (label, phase, schema, b) => ({
  label, phase, schema, maxTurns: args.maxTurns || 60, ...LIMITS[label.split(':')[0]](b),
  ...(args.model ? { model: args.model } : {}),
  ...(args.effort ? { effort: args.effort } : {}),
})

function rescopePrompt(b) {
  return `You are re-checking papers that were included in ${KB}. Since they were included, the scope rules changed:

${change(b)}

1. Read the current scope rules: the "rules" field of ${args.scopeFile}. They already contain this change; apply them exactly.
2. Read ${b.file} (JSONL; ${b.n} candidates). Each line has the title, abstract and, in "first_screener_reason", the earlier include decision with its species, themes and reason. That decision was made under the old rules, so do not defer to it; use it only as a pointer to what the earlier screener saw.
3. Decide include or exclude for every candidate under the current rules, from the title and abstract (no borderline). Keep a paper whenever its abstract shows it manipulates or measures an in-scope variable that the change did not remove, even if the earlier screener did not tag that variable. With no abstract, decide from the title and the earlier reason, and keep the paper if they cannot settle the question.
4. Write ${args.decisionsDir}/${b.name}.jsonl, one JSON object per line, one line per candidate (all ${b.n}), exactly these keys:
${record(args.tag)}
5. Re-read the file and confirm it has one valid line per candidate. Fix it if not.

Return the summary: batch name, path written, counts.`
}

function verifyPrompt(b) {
  return `You are double-checking exclusions in ${KB}. A screener has just re-decided these papers after the scope rules were narrowed:

${change(b)}

1. Read the current scope rules: the "rules" field of ${args.scopeFile}.
2. Read ${b.file} (title and abstract of each candidate) and ${args.decisionsDir}/${b.name}.jsonl (the screener's decisions). Look only at the candidates the screener decided "exclude".
3. Your job is to catch wrongful exclusions. Flag an excluded paper when its title or abstract shows any of: a manipulation or measurement of another variable the rules list (arousal or pupil; sleep or anesthesia; movement; self-generated sound or motor-based prediction; task engagement, meaning a task with the sounds compared with passive exposure and no task; reward or value; behavior-linked learning such as training with feedback or conditioning; task context or rules, not the stimulus sequence; a neuromodulator or a drug acting on one); non-human animals among the subjects; or, for a review, substantial coverage of animal work. Do not flag for selective attention or stimulus-based expectation alone, for clinical groups studied only with such paradigms, or on speculation. Every flag needs a quote of at most 30 words copied exactly from that paper's title or abstract that shows the reason.
4. Do not write any files.

Return: the batch name, how many excludes you checked, and the flagged papers (openalex, the variable or reason, the exact quote). Return an empty list if none qualifies.`
}

function adjudicatePrompt(b, flags) {
  return `You are the final adjudicator for disputed exclusions in ${KB}. The scope rules were narrowed:

${change(b)}

1. Read the current scope rules: the "rules" field of ${args.scopeFile}.
2. Read ${b.file} for titles and abstracts, and ${args.decisionsDir}/${b.name}.jsonl for the screener's records.
3. The screener excluded each paper below; a second reviewer flagged it as possibly still in scope and quoted the evidence:
${flags.map((f) => `- ${f.openalex}: ${f.variable}. Quote: "${f.quote}"`).join('\n')}
For each, first check that the quote really appears in that paper's title or abstract; if it does not, the flag fails and the exclusion stands. Then decide include or exclude under the current rules. Include when the passage shows a real manipulation or measurement of an in-scope variable the change did not remove, or non-human subjects. Exclude when it is incidental: a task merely performed with no passive comparison, "context" meaning the sound sequence, "learning" meaning statistical learning of regularities, or attention to one stream or modality over another.
4. Write ${args.decisionsDir}/${b.name}-adjudicated.jsonl: one line per flagged paper (${flags.length}), exactly these keys:
${record(`${args.tag}-adjudicated`)}
5. Re-read the file and confirm it has one valid line per flagged paper.

Return the summary: batch name, path written, counts.`
}

const results = await pipeline(args.batches,
  (b) => (b.decided ? { batch: b.name, n: b.n, reused: true }
    : agent(rescopePrompt(b), opts(`rescope:${b.name}`, 'Rescope', SUMMARY, b))),
  (prev, b) => (prev ? agent(verifyPrompt(b), opts(`verify:${b.name}`, 'Verify', FLAGS, b)) : null),
  (flags, b) => {
    if (!flags) return { batch: b.name, verified: false }
    const base = { batch: b.name, verified: true, excludes_checked: flags.excludes_checked, flagged: flags.flagged }
    if (!flags.flagged.length) return base
    return agent(adjudicatePrompt(b, flags.flagged), opts(`adjudicate:${b.name}`, 'Adjudicate', SUMMARY, b))
      .then((adjudication) => ({ ...base, adjudication }))
  })
const incomplete = args.batches.filter((b, i) => {
  const r = results[i]
  return !r || !r.verified || (r.flagged.length > 0 && !r.adjudication)
}).map((b) => b.name)
if (incomplete.length) log(`Incomplete: ${incomplete.join(', ')} (rerun these)`)
return { results: results.filter(Boolean), incomplete }

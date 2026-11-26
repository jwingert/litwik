export const meta = {
  name: 'screen-adjudicate',
  description: 'Title/abstract screening of literature candidate batches, with borderline cases adjudicated per batch',
  whenToUse: 'With args.loop: screen what litwik.screen hands out until it runs dry. Or after discover.py batches; then discover.py import the output files',
  phases: [
    { title: 'Next', detail: 'with args.loop: ask litwik.screen which batches come next (it imports the last ones)' },
    { title: 'Screen', detail: 'one agent per batch: include / exclude / borderline with a reason' },
    { title: 'Adjudicate', detail: 'a second agent settles that batch\'s borderline cases' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run screen-adjudicate <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('screen-adjudicate runs under litwik: litwik flows run screen-adjudicate <args.json>')

// args: { scopeFile, decisionsDir, themes: [...], tag, adjTag, model?, effort?, batches: [{ name, file, n }] }
//   or, instead of batches: { batchDir, prefix, count, size, lastN } for files <prefix>-001.jsonl ... in batchDir
//   or, instead of batches: { loop: { maxPapers? } }. The script runs `litwik screen next --json --go-on` on the wiki itself
//   (litwik's host lets a script run that command, never an agent); it imports what was decided, and names the next batch
//   files until it says done (screen.py: from the likeliest paper down, stopping when it runs dry). maxPapers ends the run
//   early; the next run goes on from there.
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
// What each stage may read and write: the scope rules, its batch, the first pass's decisions and its own output.
const decisions = (b, suffix) => `${args.decisionsDir}/${b.name}${suffix}.jsonl`
const LIMITS = {
  screen: (b) => ({ tools: ['read', 'write'], read: [args.scopeFile, b.file], write: [decisions(b, '')] }),
  adjudicate: (b) => ({ tools: ['read', 'write'], read: [args.scopeFile, b.file, decisions(b, '')], write: [decisions(b, '-adjudicated')] }),
}
const opts = (label, phase, schema, b) => ({
  label, phase, schema, maxTurns: args.maxTurns || 60, ...LIMITS[label.split(':')[0]](b),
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
3. Write ${args.decisionsDir}/${b.name}.jsonl: one JSON object per line, one line per candidate (all ${b.n} of them), exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude" | "borderline", "reason": "<one sentence, at most 25 words, naming the scope criterion met or missed>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<e.g. mouse, rat, ferret, gerbil, marmoset, macaque, human, songbird, cat, other>], "areas": [<e.g. A1, auditory cortex, MGB, IC, V1, S1, barrel cortex, olfactory bulb, piriform, M2, brainwide>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${args.tag}"}
4. Re-read the file you wrote and confirm it has one valid line per candidate in the batch. Fix it if not.

Return the summary: batch name, the path written, and the counts.`
}

function adjudicatePrompt(b, k) {
  return `You are the second-pass adjudicator for unsettled candidates in an exhaustive research knowledge base on ${TOPIC}.

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${STRICT}
2. Read the first-pass decisions in ${args.decisionsDir}/${b.name}.jsonl and take the ${k} candidates whose decision is "borderline", with the first screener's reason. Read their titles and abstracts in ${b.file}. Weigh the screener's reason, but decide from the scope rules, title and abstract.
3. Decide include or exclude for every one of them (no borderline). The knowledge base aims to be exhaustive: include when the paper plausibly studies an in-scope variable together with an in-scope area or system; exclude when the connection is only incidental, when it is outside the listed systems, or when a title without an abstract gives no evidence of an in-scope manipulation.
4. Write ${args.decisionsDir}/${b.name}-adjudicated.jsonl, one JSON object per line, one line per borderline candidate (${k} lines), exactly these keys:
{"openalex": "<id>", "decision": "include" | "exclude", "reason": "<one sentence, at most 25 words>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<species>], "areas": [<areas>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other", "screened_by": "${args.adjTag}"}
5. Re-read the file and confirm it has one valid line per borderline candidate.

Return the summary: batch name, path written, counts.`
}

const STEP = {
  type: 'object',
  properties: {
    do: { type: 'string', enum: ['ask', 'read', 'check', 'done', 'error'] }, n: { type: 'integer' }, note: { type: 'string' },
    batches: {
      type: 'array',
      items: {
        type: 'object', required: ['name', 'file', 'n'],
        properties: { name: { type: 'string' }, file: { type: 'string' }, n: { type: 'integer' } },
      },
    },
  },
  required: ['do', 'n', 'note', 'batches'],
}

// What `litwik screen next --json` printed: its JSON object (the last line that is one).
function stepOf(output) {
  const text = String(output || '').trim()
  for (const line of [text, ...text.split('\n').reverse()]) {
    try {
      const value = JSON.parse(line)
      if (value && typeof value === 'object' && value.do) return value
    } catch (error) { /* not this line */ }
  }
  return null
}

async function screenBatches(batches) {
  const results = await pipeline(batches,
    (b) => agent(screenPrompt(b), opts(`screen:${b.name}`, 'Screen', SCREEN, b)),
    (s, b) => {
      if (!s) return { batch: b.name, screen: null }
      if (!s.borderline) return { batch: b.name, screen: s, adjudication: null }
      return agent(adjudicatePrompt(b, s.borderline), opts(`adjudicate:${b.name}`, 'Adjudicate', ADJ, b))
        .then((a) => ({ batch: b.name, screen: s, adjudication: a }))
    })
  const incomplete = batches.filter((b, i) => {
    const r = results[i]
    return !r || !r.screen || (r.screen.borderline > 0 && !r.adjudication)
  }).map((b) => b.name)
  if (incomplete.length) log(`Incomplete: ${incomplete.join(', ')}${args.loop ? ' (handed out again at the next step)' : ' (rerun these)'}`)
  const totals = results.filter(Boolean).reduce((t, r) => ({
    include: t.include + (r.screen ? r.screen.include : 0) + (r.adjudication ? r.adjudication.include : 0),
    exclude: t.exclude + (r.screen ? r.screen.exclude : 0) + (r.adjudication ? r.adjudication.exclude : 0),
    borderline: t.borderline + (r.screen ? r.screen.borderline : 0),
  }), { include: 0, exclude: 0, borderline: 0 })
  return { totals, incomplete }
}

if (args.loop) {
  const trail = []
  let papers = 0, stopped = '', last = '', same = 0
  for (let i = 1; i <= 400 && !stopped; i++) {
    phase('Next')
    const ran = await litwik(['screen', 'next', '--json', '--go-on'])
    const s = ran.exit_code === 0 ? stepOf(ran.output) : null
    if (!s) { stopped = `litwik screen next gave no answer (exit ${ran.exit_code}): ${String(ran.output).slice(-300)}`; break }
    log(s.note)
    trail.push(`${s.do}: ${s.note}`)
    if (s.do !== 'read' && s.do !== 'check') { stopped = s.do; break }
    const key = s.batches.map((b) => b.name).join(' ')
    same = key === last ? same + 1 : 0
    last = key
    if (same >= 2) { stopped = 'the same batches came back three times without an answer'; break }
    if (args.loop.maxPapers && papers + s.n > args.loop.maxPapers) { stopped = 'maxPapers'; break }
    papers += s.n
    await screenBatches(s.batches)
  }
  return { stopped, papers, trail }
}

const batches = args.batches || Array.from({ length: args.count }, (_, i) => {
  const name = `${args.prefix}-${String(i + 1).padStart(3, '0')}`
  return { name, file: `${args.batchDir}/${name}.jsonl`, n: i === args.count - 1 ? args.lastN : args.size }
})
log(`${batches.length} batches, ${batches.reduce((t, b) => t + b.n, 0)} candidates`)
const { totals, incomplete } = await screenBatches(batches)
return { totals, incomplete, batches: batches.length }

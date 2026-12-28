export const meta = {
  name: 'rejudge-scope',
  description: 'Judge blind, from the full text, whether papers the first reader called borderline are in scope; a paper judged out gets a second independent judge',
  whenToUse: 'CLAUDE.md section 6, Borderline papers, after a batch: args { vault, textDir, papers: [citekey, ...], topic?, model?, effort? }',
  phases: [
    { title: 'Judge', detail: 'one blind judge per paper' },
    { title: 'Second judge', detail: 'another blind judge for every paper the first put out of scope' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run rejudge-scope <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('rejudge-scope runs under litwik: litwik flows run rejudge-scope <args.json>')

// textDir: the papers' readable full text (litwik jats_text <citekey> --out <textDir>). The judges see neither the first
// reader's decision nor that it was borderline. A paper is "out" only when both judges say so; one vote out is "split".
const MODEL = args.model || 'opus'
const EFFORT = args.effort || 'medium'
const TURNS = args.maxTurns || 40
const PAPERS = args.papers.map((k) => ({ citekey: k, text: `${args.textDir}/${k}.txt` }))
const RULES = `${args.vault}/config/scope.json`
const JUDGED = {
  type: 'object',
  properties: {
    citekey: { type: 'string' },
    in_scope: { type: 'boolean' },
    confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
    rule: { type: 'string' },
    reason: { type: 'string' },
    quote: { type: 'string' },
  },
  required: ['citekey', 'in_scope', 'confidence', 'rule', 'reason', 'quote'],
}

// The AC wiki's rules (no args.topic) set conditions worth naming; another wiki's rules speak for themselves.
const CONDITIONS = args.topic ? '' : ' (for a non-auditory area: active or moving behavior, or arousal during behavior; for part 3: brainwide state or movement signals that bear on sensory cortex, or a measurement method central to this literature)'

const prompt = (p) => `You are deciding whether one scientific paper belongs in a research wiki, from its full text and the wiki's scope rules. This is one step of a larger run. The main session answers the user's questions; your part is this one paper and this step only. Write no files.

Paper: ${p.citekey}.
Full text with every figure legend: ${p.text} (read it in parts if a read stops early).
The scope rules are the "rules" string in ${RULES}. Read them first, word by word; they are the only standard.

1. Read the abstract, the Methods, and enough of the Results and legends to know what was recorded, manipulated and measured, in which species and areas, and under which behavioral or state conditions.
2. Decide. Judge what the study itself manipulates or measures, not what its topic is near to, and not what its Discussion or Introduction mentions. Ask which numbered part of the rules it falls under and whether each condition that part sets is met${CONDITIONS}. Then ask whether any line of OUT OF SCOPE applies.
   A paper is in scope when a part of the rules covers what it measured, even if that is not the paper's main point. It is out of scope when no part does. When the rules leave it open, decide for the reading you find better supported and say "low" confidence.
3. Return: the citekey; in_scope; confidence (high: the rules settle it; medium: a reasonable reader could differ on one condition; low: the rules leave it open); "rule" (the part of the rules that decides it, in a few words); "reason" (at most 40 words: what the study measured and why that meets or fails the rule); "quote" (the full-text sentence that settles it, verbatim, at most 40 words).

Do not open the wiki's pages or any other file, and do not search the web.`

async function judge(p, phaseTitle, label) {
  const o = { label: `${label}:${p.citekey}`, phase: phaseTitle, schema: JUDGED, model: MODEL, effort: EFFORT, tools: ['read'], read: [p.text, RULES],
    maxTurns: TURNS }
  const first = await agent(prompt(p), o)
  if (first && first.citekey) return first
  log(`${o.label}: no result; retrying once in a fresh agent`)
  const second = await agent(prompt(p), { ...o, label: `${o.label}:retry` })
  return second && second.citekey ? second : null
}

log(`${PAPERS.length} papers; ${MODEL}, effort ${EFFORT}`)
const results = await pipeline(
  PAPERS,
  (p) => judge(p, 'Judge', 'judge'),
  async (first, p) => {
    if (!first) return { citekey: p.citekey, verdict: 'unjudged' }
    if (first.in_scope) return { citekey: p.citekey, verdict: 'in', first }
    const second = await judge(p, 'Second judge', 'judge2')
    return { citekey: p.citekey, verdict: !second ? 'out-once' : second.in_scope ? 'split' : 'out', first, second }
  },
)
const out = results.map((r, i) => r || { citekey: PAPERS[i].citekey, verdict: 'unjudged' })
log(['in', 'out', 'split', 'out-once', 'unjudged'].map((v) => `${v} ${out.filter((r) => r.verdict === v).length}`).join(', '))
return { results: out }

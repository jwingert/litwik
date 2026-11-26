export const meta = {
  name: 'tag-audit',
  description: 'Blind double-labelling of a sample of included papers on the Jev facet questions, to measure tag accuracy',
  whenToUse: 'After Jev tags a batch of includes, or to test a draft wording: measures how often Jev agrees with careful readers of the same abstract',
  phases: [
    { title: 'Label', detail: 'two independent blind readers per batch answer the questions in the definitions file from title and abstract' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run tag-audit <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('tag-audit runs under litwik: litwik flows run tag-audit <args.json>')

// args: { defsFile, outDir, batches: [{ name, file, n }] }. Prepare with litwik tag_audit prepare; score with
// tag_audit.py compare. The definitions file may hold all the facet questions behind the tags, or a subset (--only).
const SCHEMA = {
  type: 'object',
  properties: {
    batch: { type: 'string' }, reader: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' },
    hard_questions: { type: 'array', items: { type: 'string' } },
  },
  required: ['batch', 'reader', 'file_written', 'n'],
}

function prompt(b, reader) {
  return `You are reading scientific abstracts to answer fixed questions about each study, for a research knowledge base on ${args.topic || 'how behavioral state, movement and task context shape sensory processing'}.

1. Read the question definitions in ${args.defsFile}. Yes/no questions (type "noul") have an instruction and criteria saying when the answer is true and when it is false; a choice question (such as "species") lists its options. Apply the criteria exactly as written, including every listed exclusion.
2. Read the batch file ${b.file} (JSONL; fields openalex, title, year, venue, type, abstract). It holds ${b.n} papers. Answer every question in the definitions file for every paper, from the title and abstract only.
   - Answer true only when the title or abstract supports it. When they do not say, answer false.
   - For a review, answer true when the review is about studies that meet the criterion (some criteria spell this out with a "For a review" clause).
   - For a choice question, choose exactly one option key from its criteria.
3. Write ${args.outDir}/${b.name}-${reader}.jsonl: one JSON object per line, one line per paper (${b.n} lines), in this form:
{"openalex": "<id>", "answers": {"<question name>": true or false (or, for a choice question, the option key), ... one entry for every question in the definitions file ...}, "notes": "<optional, at most 20 words, naming any answer you found hard and why>"}
   Use exactly the question names from the definitions file as the keys of "answers".
4. Re-read the file you wrote and confirm it has ${b.n} valid lines, each with an answer for every question. Fix it if not.

Work independently. Do not open any other file in ${args.outDir} except the two named above, and do not consult any database or any other answers to these questions.

Return the summary: batch name, reader ("${reader}"), the path written, n, and the questions you found hardest to apply, with the hard cases.`
}

const jobs = []
for (const b of args.batches) for (const reader of ['a', 'b']) jobs.push({ b, reader })
log(`${args.batches.length} batches x 2 blind readers = ${jobs.length} agents`)
const results = await parallel(jobs.map((j) => () =>
  agent(prompt(j.b, j.reader), { label: `label:${j.b.name}-${j.reader}`, phase: 'Label', schema: SCHEMA, maxTurns: args.maxTurns || 60,
    tools: ['read', 'write'], read: [args.defsFile, j.b.file], write: [`${args.outDir}/${j.b.name}-${j.reader}.jsonl`] })))
const done = results.filter(Boolean)
const missing = jobs.filter((j, i) => !results[i]).map((j) => `${j.b.name}-${j.reader}`)
if (missing.length) log(`Missing: ${missing.join(', ')} (rerun these)`)
return { done: done.length, of: jobs.length, missing, results: done }

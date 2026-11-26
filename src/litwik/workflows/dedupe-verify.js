export const meta = {
  name: 'dedupe-verify',
  description: 'Check uncertain duplicate pairs with two blind checkers, and adjudicate works whose records got different decisions',
  whenToUse: 'After litwik dedupe plan; then dedupe.py plan again (for new conflicts) and dedupe.py apply',
  phases: [
    { title: 'Pairs', detail: 'two independent checkers per batch: same work or not, and how the records relate' },
    { title: 'Conflicts', detail: 'one adjudicator per batch decides include or exclude once per work' },
  ],
}

// Run it with litwik, never with the Workflow tool: `litwik flows run dedupe-verify <args.json>`. Each agent is then a piece of
// work of litwik's harness: no shell, no web, and it reads and writes only the files its call names below.
if (typeof host === 'undefined' || host.name !== 'litwik') throw new Error('dedupe-verify runs under litwik: litwik flows run dedupe-verify <args.json>')

// args: { dir, scopeFile, themes: [...], pairBatches: [{ name, file, n }], conflictBatches: [{ name, file, n }] }
const PAIRS = {
  type: 'object',
  properties: { batch: { type: 'string' }, reader: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' }, same: { type: 'integer' } },
  required: ['batch', 'reader', 'file_written', 'n', 'same'],
}
const CONFLICTS = {
  type: 'object',
  properties: { batch: { type: 'string' }, file_written: { type: 'string' }, n: { type: 'integer' }, include: { type: 'integer' }, exclude: { type: 'integer' } },
  required: ['batch', 'file_written', 'n', 'include', 'exclude'],
}

// args.topic: what the knowledge base is about (the wiki's "topic" in its scope file); args.scopeNote: an optional reminder of the
// scope rule adjudicators most often miss. With neither, the adjudicator's prompt is the AC wiki's.
const KB = args.topic ? `The knowledge base covers ${args.topic}.` : 'The knowledge base covers how behavioral state, movement, task engagement and context shape auditory cortex, and active or moving behavior in other sensory areas.'
const STRICT = args.topic || args.scopeNote ? `Apply them strictly.${args.scopeNote ? ' ' + args.scopeNote : ''}` : 'Apply them strictly. That includes the restriction that, for non-auditory areas, attention, reward, learning or task context alone does not qualify, and the exclusion of human-only studies whose only in-scope variable is stimulus expectation or selective attention.'

function pairPrompt(b, reader) {
  return `You are checking whether two bibliographic records describe the same scientific work, for a literature knowledge base that must ingest each work once.

1. Read the batch file ${b.file} (JSONL). It holds ${b.n} pairs. Each line has "pair" (an ID), "why_paired" (why the two were put together) and two records, "a" and "b", with id, title, first_author, year, venue, type (article, review or preprint), doi, pmid and abstract. Author names come in two formats ("Surname AB" or "Given Surname"), and diacritics may be missing.
2. For each pair, decide from these fields whether a and b are the same work.
   - SAME work: a preprint and its published article (the title and abstract may have changed); two versions or servers of one preprint; the same article indexed twice; a correction, erratum or corrigendum notice for the article; a conference or meeting abstract reporting the same study as the article; an institutional repository copy; the same paper published in two languages.
   - DIFFERENT works: Part I and Part II of a series (consecutive pages or DOIs, different subtitles or first authors); two studies that share a generic title; a commentary, highlight or review about the article; follow-up or companion studies by the same group.
   - When the fields do not settle it, answer false. Merging two different works loses one of them; leaving a duplicate costs little.
3. Write ${args.dir}/${b.name}-${reader}.jsonl, one JSON object per line, one line per pair (${b.n} lines):
{"pair": "<pair id>", "same_work": true or false, "relation": "<one of: same-record, preprint, preprint-version, correction, conference-abstract, repository-copy, translation, other-same-work, different>", "which": "a" or "b" or "neither", "reason": "<one sentence, at most 25 words>"}
   "relation" describes the record that is NOT the version of record, and "which" names that record.
   - Preprint and article: relation "preprint", which = the preprint.
   - Correction notice: relation "correction", which = the notice.
   - Conference abstract: "conference-abstract", which = the abstract.
   - Repository copy: "repository-copy", which = the copy.
   - Translation: "translation", which = the non-English or less complete record.
   - Two preprint versions: "preprint-version", which = the older one.
   - The same article indexed twice: "same-record", which = "neither".
   - When same_work is false: relation "different", which "neither".
4. Re-read the file you wrote and confirm it has ${b.n} valid lines. Fix it if not.

Work independently. Do not open any other file in ${args.dir} except the two named above.

Return: batch name, reader ("${reader}"), the path written, n, and how many pairs you judged the same work.`
}

function conflictPrompt(b) {
  return `You are the adjudicator for works that entered a literature knowledge base as several records (for example a preprint and its published article) and got different screening decisions. ${KB}

1. Read the scope rules: the "rules" field of ${args.scopeFile}. ${STRICT}
2. Read the batch file ${b.file} (JSONL). It holds ${b.n} works. Each line has "group" (an ID) and "records". Each record has id, title, first_author, year, venue, type, abstract, and the earlier screening decision and reason. All records in a group are the same work.
3. Decide include or exclude once for each work as a whole, from all its records' titles and abstracts. Published abstracts are final, but preprint abstracts can describe the same study more fully. The knowledge base aims to be exhaustive: include when the work plausibly studies an in-scope variable together with an in-scope area or system; exclude when the connection is only incidental or outside the listed systems.
4. Write ${args.dir}/${b.name}-adjudicated.jsonl, one JSON object per line, one line per work (${b.n} lines):
{"group": "<group id>", "decision": "include" or "exclude", "reason": "<one sentence, at most 25 words, naming the scope criterion met or missed>", "themes": [<0-3 of: ${args.themes.join(', ')}>], "species": [<species>], "areas": [<areas>], "paper_kind": "primary" | "review" | "methods" | "commentary" | "other"}
5. Re-read the file you wrote and confirm it has ${b.n} valid lines. Fix it if not.

Return: batch name, the path written, n, and the counts of include and exclude.`
}

const jobs = []
for (const b of args.pairBatches) for (const reader of ['a', 'b']) {
  jobs.push(() => agent(pairPrompt(b, reader), { label: `pairs:${b.name}-${reader}`, phase: 'Pairs', schema: PAIRS, maxTurns: args.maxTurns || 60,
    tools: ['read', 'write'], read: [b.file], write: [`${args.dir}/${b.name}-${reader}.jsonl`] }))
}
for (const b of args.conflictBatches) {
  jobs.push(() => agent(conflictPrompt(b), { label: `conflicts:${b.name}`, phase: 'Conflicts', schema: CONFLICTS, maxTurns: args.maxTurns || 60,
    tools: ['read', 'write'], read: [args.scopeFile, b.file], write: [`${args.dir}/${b.name}-adjudicated.jsonl`] }))
}
log(`${args.pairBatches.length} pair batches x 2 checkers + ${args.conflictBatches.length} conflict batches = ${jobs.length} agents`)
const results = await parallel(jobs)
const missing = results.map((r, i) => (r ? null : i)).filter((i) => i !== null)
if (missing.length) log(`Missing results for jobs ${missing.join(', ')} (rerun these)`)
return { done: results.filter(Boolean).length, of: jobs.length, results: results.filter(Boolean) }

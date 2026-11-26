// litwik's host for a workflow script (`litwik flows run`, flows.py).
//
// It gives the script the Workflow tool's API: args, agent(), parallel(), pipeline(), log(), phase() and budget,
// with the same semantics (a failed agent is null; a pipeline stage that throws drops its item to null and skips its
// later stages; parallel() never rejects). Every agent() call is handed to litwik over standard output, one JSON
// object a line, and litwik runs it as a piece of work of its own harness (harness.py: no shell, no web, reads and
// writes held to what the call names) and answers on standard input. The script runs here and nowhere else:
// nothing else is read, written or started from this process.
//
// Besides the Workflow tool's API, a script gets `host` ({name: 'litwik'}, so that it can refuse to run elsewhere),
// `wiki` ({name, root, kb}: paths made by litwik on this computer) and `litwik(words)`, which runs one of the few
// litwik commands that flows.py lets a script itself run (never an agent) and returns {exit_code, output}.
//
//   node host.mjs <script.js> <context.json>      context: {args, wiki}

import { readFileSync } from 'node:fs'
import { createInterface } from 'node:readline'

const [scriptPath, contextPath] = process.argv.slice(2)
const out = process.stdout
const send = (message) => out.write(JSON.stringify(message) + '\n')
for (const name of ['log', 'info', 'warn', 'error', 'debug']) {
  console[name] = (...parts) => process.stderr.write(parts.map(String).join(' ') + '\n') // standard output carries only the protocol
}

let next = 1
const waiting = new Map()
const answers = createInterface({ input: process.stdin, crlfDelay: Infinity })
answers.on('line', (line) => {
  if (!line.trim()) return
  const message = JSON.parse(line)
  const resolve = waiting.get(message.id)
  if (resolve) {
    waiting.delete(message.id)
    resolve(message)
  }
})
answers.on('close', () => {
  for (const resolve of waiting.values()) resolve({ error: 'litwik stopped answering' })
  waiting.clear()
})

function ask(type, body) {
  const id = next++
  return new Promise((resolve) => {
    waiting.set(id, resolve)
    send({ id, type, ...body })
  })
}

function log(message) {
  send({ type: 'log', text: String(message) })
}

function phase(title) {
  send({ type: 'phase', title: String(title) })
}

async function agent(prompt, opts) {
  if (typeof prompt !== 'string' || !prompt.trim()) throw new TypeError('agent(prompt, opts): the prompt is a text')
  const answer = await ask('agent', { prompt, opts: opts || {} })
  if (answer.refused) throw new Error(answer.refused) // a call litwik will not run as asked (its limits): the script's error
  return answer.result === undefined ? null : answer.result
}

async function parallel(thunks) {
  if (!Array.isArray(thunks)) throw new TypeError('parallel(thunks): a list of functions')
  return Promise.all(thunks.map(async (thunk, i) => {
    try {
      return await thunk()
    } catch (error) {
      log(`parallel: task ${i} failed: ${error && error.message ? error.message : error}`)
      return null
    }
  }))
}

async function pipeline(items, ...stages) {
  if (!Array.isArray(items)) throw new TypeError('pipeline(items, ...stages): a list of items')
  return Promise.all(items.map(async (item, i) => {
    let previous = item
    for (const stage of stages) {
      try {
        previous = await stage(previous, item, i)
      } catch (error) {
        log(`pipeline: item ${i} failed: ${error && error.message ? error.message : error}`)
        return null
      }
    }
    return previous
  }))
}

async function litwik(words) {
  const answer = await ask('litwik', { words })
  if (answer.refused) throw new Error(answer.refused)
  return answer.result
}

async function workflow() {
  throw new Error('workflow() is not offered under litwik: run each workflow with litwik flows run')
}

const budget = Object.freeze({ total: null, spent: () => 0, remaining: () => Infinity })
const host = Object.freeze({ name: 'litwik' })

async function main() {
  const context = JSON.parse(readFileSync(contextPath, 'utf8'))
  let source = readFileSync(scriptPath, 'utf8')
  // The Workflow tool reads the script's meta as a module export; here the body is the body of one async function.
  source = source.replace(/^\s*export\s+const\s+meta\s*=/m, 'const meta =')
  if (/^\s*(import|export)\b/m.test(source)) throw new Error('a workflow script imports and exports nothing but its meta')
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
  const body = new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'log', 'phase', 'budget', 'workflow', 'litwik', 'wiki', 'host',
    `"use strict";\n${source}`)
  const result = await body(context.args, agent, parallel, pipeline, log, phase, budget, workflow, litwik, Object.freeze(context.wiki || {}), host)
  send({ type: 'done', result: result === undefined ? null : result })
}

main().catch((error) => {
  send({ type: 'error', message: error && error.message ? error.message : String(error), stack: error && error.stack ? String(error.stack) : '' })
}).finally(() => {
  answers.close()
  process.stdin.destroy()
})

/* The chat pane's state: a list of blocks built from the agent's event stream. Pure, so it can be tested. */

import type { AgentEvent } from '../agentApi';

export type Block =
  | { kind: 'user'; text: string; asked?: 'wiki' | 'papers' }
  | { kind: 'text'; text: string }
  | { kind: 'tool'; id: string; name: string; input: Record<string, unknown>; ok?: boolean; summary?: string }
  | { kind: 'permission'; requestId: string; tool: string; input: Record<string, unknown>; title?: string; description?: string; answer?: 'allow' | 'deny' }
  | { kind: 'error'; message: string }
  | { kind: 'done'; note: string };

/** Fold one event into the blocks. Text deltas extend the last text block; a tool result fills in its tool call. */
export function applyEvent(blocks: Block[], event: AgentEvent): Block[] {
  switch (event.type) {
    case 'text': {
      const last = blocks[blocks.length - 1];
      if (last?.kind === 'text') return [...blocks.slice(0, -1), { kind: 'text', text: last.text + event.delta }];
      return event.delta ? [...blocks, { kind: 'text', text: event.delta }] : blocks;
    }
    case 'tool':
      return [...blocks, { kind: 'tool', id: event.id, name: event.name, input: event.input }];
    case 'tool_result':
      return blocks.map((b) => (b.kind === 'tool' && b.id === event.id ? { ...b, ok: event.ok, summary: event.summary } : b));
    case 'permission':
      return [...blocks, { kind: 'permission', requestId: event.request_id, tool: event.tool, input: event.input, title: event.title ?? '', description: event.description ?? '' }];
    case 'error':
      return [...blocks, { kind: 'error', message: event.message }];
    case 'done':
      return [...blocks, { kind: 'done', note: doneNote(event) }];
    default:
      return blocks;
  }
}

export function answerPermission(blocks: Block[], requestId: string, answer: 'allow' | 'deny'): Block[] {
  return blocks.map((b) => (b.kind === 'permission' && b.requestId === requestId ? { ...b, answer } : b));
}

function doneNote(event: Extract<AgentEvent, { type: 'done' }>): string {
  const parts: string[] = [];
  if (event.stopped) parts.push('stopped');
  if (event.duration_ms !== undefined) parts.push(`${(event.duration_ms / 1000).toFixed(1)} s`);
  const tokens = event.usage ? Object.entries(event.usage).filter(([k, v]) => typeof v === 'number' && /tokens$/.test(k)) : [];
  const total = tokens.reduce((sum, [, v]) => sum + v, 0);
  if (total) parts.push(`${total.toLocaleString('en-US')} tokens`);
  if (typeof event.cost_usd === 'number' && event.cost_usd > 0) parts.push(`$${event.cost_usd.toFixed(3)} at API prices`);
  return parts.join(' · ');
}

/** 'mcp__ac-kb__search_literature' -> 'search_literature'; other names stay as they are. */
export function toolName(name: string): string {
  const parts = name.split('__');
  return name.startsWith('mcp__') && parts.length >= 3 ? parts.slice(2).join('__') : name;
}

/** A one-line reading of a tool's input: the query, the passage, the file, or the first value. */
export function toolSummary(input: Record<string, unknown>): string {
  for (const key of ['query', 'statement', 'pid', 'citekey', 'page', 'work_id', 'figure_id', 'file_path', 'pattern', 'command', 'text']) {
    const value = input[key];
    if (typeof value === 'string' && value) return value.length > 120 ? `${value.slice(0, 117)}…` : value;
  }
  const first = Object.values(input).find((v) => typeof v === 'string' || typeof v === 'number');
  return first === undefined ? '' : String(first).slice(0, 120);
}

/** What the user is looking at, as one sentence for the agent, from the app's address. */
export function viewContext(pathname: string, search: string, documentsDir = ''): string {
  const parts = pathname.split('/').filter(Boolean).map(decodeURIComponent);
  const [, view, name] = parts;
  if (view === 'paper' && name) {
    const passage = new URLSearchParams(search).get('p');
    return `The user has the paper ${name} open in the reader${passage ? `, at passage ${passage}` : ''}.`;
  }
  if (view === 'work' && name) return `The user has the work ${name} open (known by title and abstract only; use get_work).`;
  if (view === 'wiki' && name) return `The user has the wiki page ${name} open.`;
  if (view === 'write' && name) {
    const where = documentsDir ? ` Its folder is ${documentsDir.replace(/[\\/]+$/, '')}/${name}.` : '';
    return `The user is writing the document "${name}" in the app.${where} Read it with read_document or document_outline; in a chat that may edit, `
      + 'change it with edit_document, not by editing its files. In text for it, write citations as [@citekey] or, with the supporting passage, [@citekey#p12].';
  }
  if (view === 'search') {
    const q = new URLSearchParams(search).get('q');
    return q ? `The user is looking at search results for "${q}".` : '';
  }
  return '';
}

/** The three ways to put a message: what each is called in the pane and what it means, in a sentence. */
export const KNOWLEDGE: { id: 'auto' | 'wiki' | 'papers'; label: string; about: string }[] = [
  { id: 'auto', label: 'Auto', about: "The agent chooses: the wiki's pages to get oriented, the papers' own text for findings and citations." },
  { id: 'wiki', label: 'The wiki', about: "Answered from the wiki's own pages only: its synthesis of the papers, with its contradictions and open questions." },
  { id: 'papers', label: 'The papers', about: "Answered from the papers' own text only: passages retrieved from the full text, quoted with their IDs." },
];

/** A stored choice, or 'auto' when it is not one of the three. */
export function knowledgeOf(value: unknown): 'auto' | 'wiki' | 'papers' {
  return value === 'wiki' || value === 'papers' ? value : 'auto';
}

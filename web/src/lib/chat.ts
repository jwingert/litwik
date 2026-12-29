/* The chat pane's state: a list of blocks built from the agent's event stream. Pure, so it can be tested. */

import type { AgentEvent, AgentInfo, Answers, AskedQuestion, PastChat } from '../agentApi';
import { changesDocuments } from './bridge';

/** One block of the chat. `wiki`: the wiki the chat was on when the block was made, so its links keep pointing there. */
export type Block = (
  | { kind: 'user'; text: string; asked?: 'wiki' | 'papers'; /** the pictures sent with it, as data URLs */ images?: string[]; /** sent from another device (Remote Control) */ remote?: boolean }
  | { kind: 'text'; text: string }
  | { kind: 'tool'; id: string; name: string; input: Record<string, unknown>; ok?: boolean; summary?: string }
  | { kind: 'permission'; requestId: string; tool: string; input: Record<string, unknown>; title?: string; description?: string; answer?: 'allow' | 'deny' }
  | { kind: 'question'; requestId: string; questions: AskedQuestion[]; /** given: the answers; null: left unanswered; absent: waiting */ answers?: Answers | null }
  | { kind: 'error'; message: string }
  /** a line from the app about the chat itself, such as the wiki it moved to */
  | { kind: 'line'; text: string }
  | { kind: 'done'; note: string }
) & { wiki?: string };

/** Fold one event into the blocks. Text deltas extend the last text block; a tool result fills in its tool call. */
export function applyEvent(blocks: Block[], event: AgentEvent): Block[] {
  switch (event.type) {
    case 'text': {
      const last = blocks[blocks.length - 1];
      if (last?.kind === 'text') return [...blocks.slice(0, -1), { ...last, text: last.text + event.delta }];
      return event.delta ? [...blocks, { kind: 'text', text: event.delta }] : blocks;
    }
    case 'tool':
      return [...blocks, { kind: 'tool', id: event.id, name: event.name, input: event.input }];
    case 'tool_result':
      return blocks.map((b) => (b.kind === 'tool' && b.id === event.id ? { ...b, ok: event.ok, summary: event.summary } : b));
    case 'permission':
      return [...blocks, { kind: 'permission', requestId: event.request_id, tool: event.tool, input: event.input, title: event.title ?? '', description: event.description ?? '' }];
    case 'question':
      return [...blocks, { kind: 'question', requestId: event.request_id, questions: event.questions }];
    case 'error':
      return [...blocks, { kind: 'error', message: event.message }];
    case 'done':
      return [...blocks, { kind: 'done', note: doneNote(event) }];
    case 'wiki':
      return [...blocks, { kind: 'line', text: `Now on ${event.title}` }];
    case 'note':
      return [...blocks, { kind: 'line', text: event.text }];
    case 'user': // a message sent from another device: the tab's own are added when they are sent
      return [...blocks, { kind: 'user', text: event.text, remote: true }];
    case 'said': // the person's own message in a past chat
      return [...blocks, { kind: 'user', text: event.text, ...(event.images.length ? { images: event.images } : {}) }];
    // (state, remote and closed are about the chat, not its conversation: they leave the blocks as they are)
    default:
      return blocks;
  }
}

/** What a past chat shows: its events as blocks, each with the wiki the chat began on. A tool call with no result was
    cut off with its chat, so it is shown as stopped, not as running. */
export function pastBlocks(events: AgentEvent[], wiki: string): Block[] {
  return events
    .reduce(applyEvent, [])
    .map((b) => ({ ...(b.kind === 'tool' && b.ok === undefined ? { ...b, ok: false, summary: 'Stopped.' } : b), wiki }));
}

/** Where a past chat opens: the tab that has it already is shown; else it goes into the shown tab while that is empty
    (the setup run's tab never takes one), or into a new tab. */
export function placeOf(
  past: PastChat,
  tabs: { id: string; session: string | null; empty: boolean; setup: boolean }[],
  shown: string,
): { show: string } | { into: string } | { fresh: true } {
  const holding = past.session ? tabs.find((t) => t.session === past.session) : undefined;
  if (holding) return { show: holding.id };
  const here = tabs.find((t) => t.id === shown);
  return here?.empty && !here.setup ? { into: here.id } : { fresh: true };
}

/** Whether a tab holds its chat's live view open: the shown tab, and a hidden one with Remote on, which takes turns from
    another device. Each view keeps one connection to the service, and a browser has six for all its windows: with one
    for every open chat, nothing else (the writer's save too) would get through. */
export function watchesChat(kind: AgentInfo['kind'] | undefined, shown: boolean, remote: boolean): boolean {
  return kind === 'claude-code' && (shown || remote);
}

/**
 * The address of the same view in another wiki: an open document, the document list and the agents stay; any other
 * view goes to the wiki's home, since what it shows (a paper, a page, a search) belongs to the wiki it was in.
 * The segments are kept as they are, already encoded.
 */
export function switchPath(pathname: string, to: string): string {
  const [, , ...rest] = pathname.split('/'); // '', the wiki, then the view
  const home = `/${encodeURIComponent(to)}`;
  if (rest.length === 2 && rest[0] === 'write' && rest[1]) return `${home}/write/${rest[1]}`;
  if (rest.length === 1 && (rest[0] === 'write' || rest[0] === 'agents')) return `${home}/${rest[0]}`;
  return home;
}

export function answerPermission(blocks: Block[], requestId: string, answer: 'allow' | 'deny'): Block[] {
  return blocks.map((b) => (b.kind === 'permission' && b.requestId === requestId ? { ...b, answer } : b));
}

export function answerQuestion(blocks: Block[], requestId: string, answers: Answers | null): Block[] {
  return blocks.map((b) => (b.kind === 'question' && b.requestId === requestId ? { ...b, answers } : b));
}

/**
 * What the person has answered so far, from the options picked and the words typed: their own words stand in for
 * an option when one answer is asked for, and beside the options picked when several may be given.
 */
export function questionAnswers(questions: AskedQuestion[], picked: Record<string, string[]>, typed: Record<string, string>): { answers: Answers; ready: boolean } {
  const answers: Answers = {};
  let ready = questions.length > 0;
  for (const q of questions) {
    const own = (typed[q.question] ?? '').trim();
    const chosen = picked[q.question] ?? [];
    if (q.multiSelect) {
      const all = [...chosen, ...(own ? [own] : [])];
      if (all.length) answers[q.question] = all;
      else ready = false;
    } else {
      const one = own || chosen[0] || '';
      if (one) answers[q.question] = one;
      else ready = false;
    }
  }
  return { answers, ready };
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
  for (const key of ['query', 'statement', 'pid', 'citekey', 'page', 'work_id', 'figure_id', 'file_path', 'pattern', 'command', 'text', 'note']) {
    const value = input[key];
    if (typeof value === 'string' && value) return value.length > 120 ? `${value.slice(0, 117)}…` : value;
  }
  const first = Object.values(input).find((v) => typeof v === 'string' || typeof v === 'number');
  return first === undefined ? '' : String(first).slice(0, 120);
}

/** How the wiki's setup is read and changed, as the agent is told on the pages that show it. */
const SETUP_TOOLS =
  'Read the setup with setup_status, read_scope and read_questions, and try a search with try_search. '
  + 'When this chat may make changes, fill the setup in with save_scope, save_questions and save_checks, after showing what you propose; when it may not, give what you propose in your answer.';

/** What the user is looking at, as one sentence for the agent, from the app's address. */
/** A name from the address (a citekey, a work, a document, a passage ID) as the chat is told it: only when it looks
 * like one. The address can come from a link on any page, and what is said here goes into the chat's message. */
function named(text: string | null | undefined): string | null {
  return text && /^[\w.:#+-]{1,160}$/.test(text) ? text : null;
}

/** A wiki page's name as the chat is told it: letters of any script, digits, spaces and a few marks (a page can be
 * named like a title), but no brackets, slashes, quotes, "@", line breaks or invisible characters. */
function pageNamed(text: string | null | undefined): string | null {
  const name = (text ?? '').trim();
  return name && /^[\p{L}\p{N} ._(),&+-]{1,160}$/u.test(name) ? name : null;
}

// viewContext's and placeContext's texts go at the end of a message in brackets, and chatlog.py's VIEW removes that
// paragraph from a past chat by its first words: they stay `The user has `, `The user is ` or `the document "`.
export function viewContext(pathname: string, search: string, documentsDir = ''): string {
  let parts: string[];
  try {
    parts = pathname.split('/').filter(Boolean).map(decodeURIComponent);
  } catch {
    return ''; // an address that does not decode says nothing
  }
  const [, view, given] = parts;
  const name = named(given);
  if (view === 'paper' && name) {
    const passage = named(new URLSearchParams(search).get('p'));
    return `The user has the paper ${name} open in the reader${passage ? `, at passage ${passage}` : ''}.`;
  }
  if (view === 'work' && name) return `The user has the work ${name} open (known by title and abstract only; use get_work).`;
  if (view === 'wiki' && pageNamed(given)) return `The user has the wiki page "${pageNamed(given)}" open.`;
  if (view === 'write' && name) {
    const where = documentsDir ? ` Its folder is ${documentsDir.replace(/[\\/]+$/, '')}/${name}.` : '';
    return `The user is writing the document "${name}" in the app.${where} Read it with read_document or document_outline; when this chat may `
      + 'make changes, change it with edit_document, not by editing its files; when it may not, give the new text in your answer, which the user can '
      + 'put into the page with one click. In text for it, write citations as [@citekey] or, with the supporting passage, [@citekey#p12].';
  }
  // The app shows the setup as a few controls only (what the wiki is about, what it builds, its models; its
  // schedules and spending limits): its scope rules, searches, tags and questions are read and changed through this chat.
  if (view === 'build') return `The user has Build open: what this wiki is about, what it builds and its models. The user starts the build there. ${SETUP_TOOLS}`;
  if (view === 'manage')
    return `The user has Manage open: how far the wiki has come (found, in scope, searchable, in the wiki), the schedules of its library updates and its page reading, each with Run now, what needs the user, the papers read next, the spending limits and what past runs did. ${SETUP_TOOLS}`;
  if (view === 'search') {
    // what was searched, as words only: no quotes, no line breaks, no "@" (Claude Code reads "@path" as a file), and short
    const q = (new URLSearchParams(search).get('q') ?? '').replace(/["@\r\n\t]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 200);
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

const SELECTION_CHARS = 2000;

/**
 * Where the user is in the open document, in words for the agent: the selected text and the blocks it is in, by the
 * ids document_outline gives, or the block the cursor is in.
 * Its first words stay `the document "`: chatlog.py's VIEW goes by them (see viewContext).
 */
export function placeContext(doc: string, place: { selected: string; source?: string; blocks: string[] } | null, folders: string[] = []): string {
  // the folders of the user's own files linked to the document: the agent's list_linked_files and the tools beside it read them
  const linked = folders.length ? ` (folders of the user's own working files are linked to it: ${folders.join(', ')})` : '';
  const head = `the document "${doc}" is open in the editor${linked}`;
  if (!place) return head;
  const ids = place.blocks.filter(Boolean);
  const where = ids.length === 0 ? '' : ids.length === 1 ? `block ${ids[0]}` : ids.length <= 8 ? `blocks ${ids.join(', ')}` : `the ${ids.length} blocks from ${ids[0]} to ${ids[ids.length - 1]}`;
  if (!place.selected) return where ? `${head}; the cursor is in ${where} of its outline` : head;
  const said = place.source ?? place.selected; // with its citations, in the form the agent writes them
  const cut = said.length > SELECTION_CHARS;
  const text = cut ? `${said.slice(0, SELECTION_CHARS)}…` : said;
  return `${head}; the user has selected this text${where ? `, in ${where} of its outline` : ''}${cut ? ` (the first ${SELECTION_CHARS} characters of ${said.length})` : ''}: "${text}"`;
}

/** What is selected, as one line for the pane: how much, and how it starts. */
export function selectionNote(selected: string): string {
  const text = selected.replace(/\s+/g, ' ').trim();
  const words = text ? text.split(' ').length : 0;
  const shown = text.length > 70 ? `${text.slice(0, 68).trimEnd()}…` : text;
  return `${words} ${words === 1 ? 'word' : 'words'} selected: "${shown}"`;
}

/**
 * For each block, whether it belongs to a turn in which the agent changed a document itself. What it says in such a
 * turn reports on the change, so it is not offered as text to put into the page.
 */
export function reportsChange(blocks: Block[]): boolean[] {
  const flags = blocks.map(() => false);
  let start = 0;
  const close = (end: number): void => {
    if (blocks.slice(start, end).some((b) => b.kind === 'tool' && b.ok === true && changesDocuments(b.name))) flags.fill(true, start, end);
  };
  blocks.forEach((block, i) => {
    if (block.kind !== 'user') return;
    close(i);
    start = i;
  });
  close(blocks.length);
  return flags;
}

/** What the selection bubble sends to the chat with one click. The answer is text, to put in place of the selection. */
export const REWORD_REQUEST =
  'Reword the selected text: clearer and tighter, with the same meaning, the same findings and the same citations. Answer with the new text only, with nothing before or after it, and do not change the document yourself.';

/** A reasoned check by the agent, after the quick one the Check panel does by retrieval and scoring. */
export const VERIFY_REQUEST =
  'Check each claim in the selected text (with nothing selected, in the paragraph the cursor is in) against the papers: say which are supported and by which passage, quoted with its ID, and which are not. Do not change the document.';

export type BubbleAction = 'cite' | 'verify' | 'reword' | 'ask';
/** What a key can ask for in the document: one of the bubble's actions, or to put the agent's last answer in. */
export type KeyAction = BubbleAction | 'accept';

/** The bubble's actions and the key that goes with each, held with Alt while the cursor is in the document. */
export const BUBBLE_KEYS: { action: BubbleAction; code: string; key: string }[] = [
  { action: 'cite', code: 'KeyC', key: 'C' },
  { action: 'verify', code: 'KeyV', key: 'V' },
  { action: 'reword', code: 'KeyR', key: 'R' },
  { action: 'ask', code: 'KeyA', key: 'A' },
];

/**
 * The action a key press asks for, or null. Alt alone with the letter: with Ctrl as well it is AltGr on many
 * keyboards, which types a character. The key is read by its place on the keyboard, since Alt changes the letter on a Mac.
 */
export function hotkeyAction(event: { altKey: boolean; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; code: string }): KeyAction | null {
  if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return null;
  if (event.code === 'Enter' || event.code === 'NumpadEnter') return 'accept';
  return BUBBLE_KEYS.find((k) => k.code === event.code)?.action ?? null;
}

/**
 * Which block holds the answer that can go into the page: the last text of the last turn, unless the agent changed
 * the document itself in that turn (then its text reports on the change). -1 when there is none.
 */
export function lastAnswer(blocks: Block[]): number {
  const reports = reportsChange(blocks);
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    const block = blocks[i];
    if (!block || block.kind === 'user') return -1;
    if (block.kind === 'text') return reports[i] || !block.text.trim() ? -1 : i;
  }
  return -1;
}

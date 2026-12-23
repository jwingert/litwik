/* The chat agents' routes (agents.py): list them, open a chat, send a message and read its event stream. */

import { headersFor } from './lib/request';

/** One model a Claude agent's Claude Code lists, as its own model picker shows it. */
export interface ModelChoice {
  /** what is sent ('' for Claude Code's own default) */
  value: string;
  label: string;
  about: string;
  /** the effort levels it takes; [] when it takes none */
  efforts: string[];
  /** whether Claude Code's auto mode is open to it */
  auto: boolean;
  /** listed under more models in Claude Code's picker */
  more: boolean;
}

export interface AgentInfo {
  id: string;
  kind: 'claude-code' | 'openai-compatible';
  label: string;
  model: string;
  models: string[];
  /** Claude only: the models its Claude Code lists (absent or [] when it could not be asked) */
  choices?: ModelChoice[];
  edits: boolean;
  /** whether a chat with it can be given its full tools (Claude only; absent from a service older than the app) */
  full?: boolean;
  /** what a chat that may edit can change: "the wiki and your documents", or "your documents" */
  edit_scope: string;
  available: boolean;
  local: boolean;
  note: string;
  sends_to: string;
}

export interface ChatInfo {
  id: string;
  wiki: string;
  agent: string;
  model: string;
  mode: ChatMode;
  effort?: string;
}

/** A chat begun on a wiki, as its list of past chats has it. */
export interface PastChat {
  id: string;
  title: string;
  agent: string;
  /** the agent's name as the pane shows it */
  label: string;
  /** '' for a Claude chat, whose transcript does not say it */
  model: string;
  /** when it was last used, in milliseconds */
  updated: number;
  /** the service's open chat that has it, or '' */
  session: string;
}

/** What a chat may do: only read; make changes, each put to the person first; draft a new wiki's setup in one run that
    asks nothing; or, with Claude, work with its full tools (commands, code, the web), asking before each, or in Claude
    Code's auto mode, where its safety check decides instead of the person. */
export type ChatMode = 'read' | 'edit' | 'setup' | 'full' | 'auto';

/** Which knowledge system a message is put to: the wiki's pages, the papers' text, or the agent's own choice. */
export type Knowledge = 'auto' | 'wiki' | 'papers';

/** One question the agent puts to the person, with the options it offers; the person may also answer in their own words. */
export interface AskedQuestion {
  question: string;
  header: string;
  multiSelect: boolean;
  options: { label: string; description: string }[];
}

/** The person's answers, by question: the option chosen, several of them, or their own words. */
export type Answers = Record<string, string | string[]>;

export type AgentEvent =
  /** a turn begins; `remote`: it was sent from another device (Remote Control) */
  | { type: 'start'; session: string; agent: string; model: string; mode: string; knowledge?: Knowledge; remote?: boolean }
  | { type: 'text'; delta: string }
  | { type: 'tool'; id: string; name: string; input: Record<string, unknown> }
  | { type: 'tool_result'; id: string; ok: boolean; summary: string }
  | { type: 'permission'; request_id: string; tool: string; input: Record<string, unknown>; title?: string; description?: string }
  | { type: 'question'; request_id: string; questions: AskedQuestion[] }
  | { type: 'done'; duration_ms?: number; cost_usd?: number | null; turns?: number; stopped?: boolean; usage?: Record<string, number> }
  | { type: 'error'; message: string }
  /** the chat moved to another wiki (the person's choice or the agent's switch_wiki) */
  | { type: 'wiki'; wiki: string; title: string }
  /** a line of the chat's own, such as the Claude Code settings it loaded */
  | { type: 'note'; text: string }
  /** a message sent from another device (Remote Control) */
  | { type: 'user'; text: string; remote?: boolean }
  /** a message of the person in a past chat; `images`: the pictures sent with it, as data URLs */
  | { type: 'said'; text: string; images: string[] }
  /** Remote Control's link changed ('' when it is off) */
  | { type: 'remote'; url: string }
  /** the chat's state, first on its events stream */
  | { type: 'state'; busy: boolean; remote_url: string }
  /** the chat ended: its events stream ends with it */
  | { type: 'closed' };

async function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: headersFor(body),
    body: body === undefined ? null : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new AgentError(data.error ?? `${response.status} ${response.statusText}`, response.status); // (the service answered)
  return data;
}

/** Split a buffer of server-sent events into complete `data:` payloads, returning what is left over. */
export function drainEvents(buffer: string): { events: AgentEvent[]; rest: string } {
  const parts = buffer.replace(/\r\n/g, '\n').split('\n\n');
  const rest = parts.pop() ?? '';
  const events: AgentEvent[] = [];
  for (const part of parts) {
    const data = part
      .split('\n')
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trim())
      .join('\n');
    if (!data) continue;
    try {
      events.push(JSON.parse(data) as AgentEvent);
    } catch {
      /* a frame that is not JSON carries nothing for us */
    }
  }
  return { events, rest };
}

export const agentApi = {
  list: () => send<AgentInfo[]>('/api/agents', 'GET'),
  open: (wiki: string, agent: string, model: string, mode: string) =>
    send<ChatInfo>(`/api/wikis/${encodeURIComponent(wiki)}/agent/sessions`, 'POST', { agent, model, mode }),
  /** the past chats begun on the wiki, newest first */
  past: (wiki: string) => send<{ chats: PastChat[] }>(`/api/wikis/${encodeURIComponent(wiki)}/agent/chats`, 'GET'),
  /** go on with a past chat in a new session; `events` are what was said in it so far */
  reopen: (wiki: string, id: string, agent: string, model: string, mode: string) =>
    send<ChatInfo & { events: AgentEvent[] }>(`/api/wikis/${encodeURIComponent(wiki)}/agent/sessions`, 'POST', { agent, model, mode, resume: id }),
  permission: (chat: string, requestId: string, allow: boolean) =>
    send<{ ok: boolean }>(`/api/agent/sessions/${chat}/permission`, 'POST', { request_id: requestId, allow }),
  /** answer the agent's questions, or (null) leave them: it is then told to ask in its reply */
  answer: (chat: string, requestId: string, answers: Answers | null) =>
    send<{ ok: boolean }>(`/api/agent/sessions/${chat}/permission`, 'POST', answers ? { request_id: requestId, answers } : { request_id: requestId, allow: false }),
  /** move the chat to another wiki; `pending`: a turn is running and the move is made when it ends */
  switchWiki: (chat: string, wiki: string) =>
    send<{ wiki: string; title: string; pending: boolean }>(`/api/agent/sessions/${chat}/wiki`, 'POST', { wiki }),
  stop: (chat: string) => send<{ ok: boolean }>(`/api/agent/sessions/${chat}/stop`, 'POST', {}),
  close: (chat: string) => send<{ ok: boolean }>(`/api/agent/sessions/${chat}`, 'DELETE'),
  /** turn Remote Control on under `name`, or off: the chat then shows in the Claude apps; `url` is its link there ('' when off) */
  remote: (chat: string, on: boolean, name: string) => send<{ url: string }>(`/api/agent/sessions/${chat}/remote`, 'POST', { on, name }),

  /** Call `onEvent` for each of the chat's events outside the tab's own turns (its state, Remote Control's link, the
      turns sent from another device) until the stream ends (the chat closed) or `signal` aborts. A turn's events are
      numbered (`n`): those above `after`, the last one the tab showed (0 for none), come first. */
  async watch(chat: string, after: number, onEvent: (event: AgentEvent & { n?: number }) => void, signal: AbortSignal): Promise<void> {
    const response = await fetch(`/api/agent/sessions/${chat}/events?after=${after}`, {
      method: 'GET',
      headers: headersFor(undefined, { Accept: 'text/event-stream' }),
      signal,
    });
    await readEvents(response, onEvent);
  },

  /** Send one message and call `onEvent` for each event of the answer, in order, until the turn ends. */
  async turn(
    chat: string,
    text: string,
    onEvent: (event: AgentEvent) => void,
    signal?: AbortSignal,
    knowledge: Knowledge = 'auto',
    /** what the chat may do, from this message on; left out, it stays as it was opened */
    mode?: ChatMode,
    /** a Claude chat's effort level from this message on ('' the model's default); left out, it stays */
    effort?: string,
    /** pictures sent with the message (pasted or dropped screenshots): base64 data and its media type */
    images?: { media: string; data: string }[],
  ): Promise<void> {
    const response = await fetch(`/api/agent/sessions/${chat}/turn`, {
      method: 'POST',
      headers: headersFor({}, { Accept: 'text/event-stream' }),
      body: JSON.stringify({ text, knowledge, ...(mode ? { mode } : {}), ...(effort !== undefined ? { effort } : {}), ...(images?.length ? { images } : {}) }),
      signal: signal ?? null,
    });
    await readEvents(response, onEvent);
  },
};

/** An error answer from the service: its reason, and its HTTP status (404: the service does not know the chat). */
export class AgentError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

/** Read a server-sent events answer to its end, calling `onEvent` for each event in order; an error answer throws its reason. */
async function readEvents(response: Response, onEvent: (event: AgentEvent) => void): Promise<void> {
  if (!response.ok || !response.body) {
    const data = (await response.json().catch(() => ({}))) as { error?: string };
    throw new AgentError(data.error ?? `${response.status} ${response.statusText}`, response.status);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = drainEvents(buffer);
    buffer = rest;
    events.forEach(onEvent);
  }
  drainEvents(`${buffer}\n\n`).events.forEach(onEvent);
}

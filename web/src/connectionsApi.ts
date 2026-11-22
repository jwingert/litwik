/* The connections' routes (connections.py): the model services and agents this computer can reach, their keys and
   sign-ins, and the models each one offers with their prices. They belong to the computer, not to one wiki; a wiki's
   name goes along only so that a key the wiki keeps for itself is found, and estimates use the wiki's own numbers. */

import type { KeyCheck, KeySlot } from './builderApi';

/** What a seat of a wiki asks of a model: the chat pane's agent, the agent that reads papers, or the decision model. */
export type Use = 'chat' | 'reading' | 'decision';

export interface Connection {
  /** 'claude', 'openrouter', 'typesafe', 'ollama', 'llama-server', or the name of an endpoint added here */
  id: string;
  kind: 'claude-code' | 'openai-compatible' | 'decision-service';
  /** which card of the Agents view it belongs on */
  group: 'claude' | 'hosted' | 'local' | 'custom';
  label: string;
  /** ok: ready to use; missing: set up in part, something is needed; off: not set up */
  state: 'ok' | 'missing' | 'off';
  /** the state in a sentence: "Signed in (claude.ai).", "No key yet.", "3 models answer at http://127.0.0.1:11434/v1." */
  detail: string;
  /** what to do about it; '' when nothing is needed */
  fix: string;
  /** the seats it can fill */
  used_for: Use[];
  /** where what a model reads is sent: "Anthropic, through your Claude Code", "openrouter.ai", "this computer only" */
  sends_to: string;
  local: boolean;
  /** endpoints only: the address, and the model used when a seat names none */
  base_url: string;
  model: string;
  /** where its key goes and whether one is there (the builder's key slot); null when it takes no key */
  key: KeySlot | null;
  /** false for an endpoint added here, which can be changed in full and removed */
  builtin: boolean;
  /** Claude Code only: whether the program is installed, and whether the Sign in button can open its sign-in */
  installed?: boolean;
  can_sign_in?: boolean;
  /** the command that signs in, to copy when the button cannot be used */
  sign_in_command?: string;
  /** how many models the endpoint lists right now (local and added endpoints); null when it does not answer */
  models_listed?: number | null;
  /** setup steps for a local server that is not running, in order */
  steps?: string[];
}

export interface Connections {
  /** litwik's own folder, and the file endpoints added here are written to */
  home: string;
  file: string;
  connections: Connection[];
}

/** One model a connection offers for a use, with what it costs. Prices are US dollars per million tokens. */
export interface ModelOffer {
  /** the name a seat stores: "anthropic/claude-opus-5.5", "typesafe/jev-1.14", "qwen3:14b", "" (Claude Code's default) */
  id: string;
  name: string;
  /** a heading the picker groups by: "Decision models", "Language models, answering as JSON", "" */
  group: string;
  /** how it is called: 'decisions' (a decisions route), 'chat' (chat completions), '' (the connection's own way) */
  route: 'decisions' | 'chat' | '';
  in_per_m: number | null;
  out_per_m: number | null;
  context: number | null;
  /** decision models: the Artificial Analysis Decision Index (0-100) OpenRouter publishes; null when there is none */
  index: number | null;
  /** what `unit` of work would cost with this model, by the catalogue's assumptions; null when it cannot be said */
  estimate_usd: number | null;
  /** costs nothing per token: a free model, one on this computer, or one covered by a plan */
  free: boolean;
  /** what stands in the price's place when there is none: "your Claude plan", "runs on this computer" */
  price_note: string;
}

export interface Catalogue {
  connection: string;
  use: Use;
  /** where the list and prices come from, and how it is ordered */
  source: string;
  /** what one estimate is for ("1,000 candidates", "a paper read in full", "a question with a few searches") */
  unit: string;
  /** the token counts the estimate assumes, in words */
  assumes: string;
  /** anything the picker should say: the list could not be fetched, the route is in alpha */
  note: string;
  models: ModelOffer[];
}

/** An endpoint to add or change. `name` is its id: lowercase letters, digits and hyphens. */
export interface EndpointFields {
  label?: string;
  base_url?: string;
  model?: string;
  needs_key?: boolean;
}

async function send<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? null : JSON.stringify(body),
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new Error(data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

const q = (params: Record<string, string>): string => {
  const kept = Object.entries(params).filter(([, v]) => v !== '');
  return kept.length ? `?${new URLSearchParams(kept).toString()}` : '';
};
const one = (id: string): string => `/api/connections/${encodeURIComponent(id)}`;

export const connectionsApi = {
  list: (wiki: string) => send<Connections>(`/api/connections${q({ wiki })}`),
  /** Add an endpoint, or change one. Built-in local servers take a new address and default model only. */
  save: (id: string, fields: EndpointFields, wiki: string) => send<Connections>(`${one(id)}${q({ wiki })}`, 'PUT', fields),
  /** Remove an endpoint added here; for a built-in one, undo what was changed about it. Its key file is left alone. */
  remove: (id: string, wiki: string) => send<Connections>(`${one(id)}${q({ wiki })}`, 'DELETE'),
  /** Write a pasted key to the connection's key file. The key is never sent back. */
  saveKey: (id: string, key: string, wiki: string, where: 'shared' | 'wiki' = 'shared') =>
    send<{ id: string; saved_to: string; in_use: boolean; note: string }>(`${one(id)}/key${q({ wiki })}`, 'PUT', { key, where }),
  /** Ask the service whether it takes the key, a local server whether it answers, Claude Code whether it is signed in. */
  check: (id: string, wiki: string) => send<KeyCheck>(`${one(id)}/check${q({ wiki })}`, 'POST', {}),
  /** Open a terminal window in which Claude Code runs its own sign-in. litwik takes no part in it. */
  signIn: () => send<{ started: boolean; note: string; command: string }>(`${one('claude')}/sign-in`, 'POST', {}),
  /** The models a connection offers for a use, the most used or best ranked first, with prices and an estimate. */
  models: (id: string, use: Use, wiki: string, search = '') => send<Catalogue>(`${one(id)}/models${q({ use, wiki, q: search })}`),
};

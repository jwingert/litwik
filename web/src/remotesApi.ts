/* The lab server routes (remote.py, /api/remotes): the lab server wikis this computer reads, connected and
   disconnected. They belong to the computer, not to one wiki. A member's token goes to the service once, with a
   connect, and never comes back. */

import { headersFor } from './lib/request';

/** A lab server wiki as listed: its name here, the server's address, its name on the server, the .mcp.json entry for an
    outside MCP client and the shell line that sets that entry's token variable. */
export interface Remote {
  alias: string;
  url: string;
  wiki: string;
  /** the .mcp.json entry: {"mcpServers": {alias: {...}}}; its token is a variable, never the token itself */
  mcp: Record<string, unknown>;
  /** the export line that reads the token from its file into the variable */
  export: string;
}

/** A lab server wiki just connected: as listed, with the wiki's title on the server. */
export interface Connected extends Remote {
  title: string;
}

/** What a connect sends. `wiki` is the server wiki's name; empty or left out, the server's only wiki. */
export interface ConnectFields {
  url: string;
  alias: string;
  token: string;
  wiki?: string;
}

async function send<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: headersFor(body),
    body: body === undefined ? null : JSON.stringify(body),
    signal: signal ?? null,
  });
  const data = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new Error(data.error ?? `${response.status} ${response.statusText}`);
  return data;
}

export const remotesApi = {
  /** The lab server wikis this computer reads. */
  list: (signal?: AbortSignal) => send<{ remotes: Remote[] }>('/api/remotes', 'GET', undefined, signal),
  /** Connect a lab server wiki under `alias` with a member's token. An error response throws its `error` text. */
  connect: ({ url, alias, token, wiki }: ConnectFields) =>
    send<Connected>('/api/remotes', 'POST', { url, alias, token, ...(wiki ? { wiki } : {}) }),
  /** Remove a lab server wiki and its token file. */
  disconnect: (alias: string) => send<{ disconnected: string }>(`/api/remotes/${encodeURIComponent(alias)}`, 'DELETE'),
};

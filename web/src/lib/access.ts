/* The service answers its owner only: every request carries the token, which the browser holds as a cookie set when
   litwik was opened with `litwik open`. Without it (the browser was never opened that way, or the token file was
   deleted, which changes the token) every /api/ and /mcp/ request gets 401. Rather than let each view show its own
   broken state, one watch on fetch notices the first 401 and the app shows a single line saying how to get back in.
   It watches fetch itself, not each *Api.ts helper, so that streams and the writer's keepalive saves are covered too. */

import { useSyncExternalStore } from 'react';

let refused = false;
const listeners = new Set<() => void>();

/** True for a request to this service that the token gate refused. Other origins and app pages are not ours to judge. */
export function isRefusal(url: string, status: number, origin: string): boolean {
  if (status !== 401) return false;
  let path: URL;
  try {
    path = new URL(url, origin);
  } catch {
    return false;
  }
  return path.origin === origin && (path.pathname.startsWith('/api/') || path.pathname.startsWith('/mcp/'));
}

function refuse(): void {
  if (refused) return;
  refused = true;
  for (const listener of listeners) listener();
}

/** Wrap window.fetch once, at start-up, so that any 401 from the service shows the "open litwik" line. */
export function watchAccess(): void {
  const plain = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const response = await plain(input, init);
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (isRefusal(url, response.status, window.location.origin)) refuse();
    return response;
  };
}

/** Whether the service has refused this browser; once refused, the app stays on the one line until reloaded. */
export function useRefused(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => refused,
  );
}

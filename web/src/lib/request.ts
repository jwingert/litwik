/** Sent with every request the app makes to the litwik service. A request that changes something must carry it: a page
    on another site cannot send a header of its own choosing without the service's consent, which the service never gives
    (service.py, `refusal`). */
export const LITWIK_HEADER = { 'X-Litwik': '1' } as const;

/** The headers of a request to the service: the app's own, and the JSON type when there is a body. */
export function headersFor(body?: unknown, extra: Record<string, string> = {}): Record<string, string> {
  return body === undefined ? { ...LITWIK_HEADER, ...extra } : { ...LITWIK_HEADER, 'Content-Type': 'application/json', ...extra };
}

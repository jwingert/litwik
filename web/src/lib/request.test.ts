import { describe, expect, it } from 'vitest';

import { headersFor, LITWIK_HEADER } from './request';

describe('the header every request to the service carries', () => {
  it('is sent with and without a body, beside the JSON type and any other header', () => {
    expect(headersFor()).toEqual({ 'X-Litwik': '1' });
    expect(headersFor({ a: 1 })).toEqual({ 'X-Litwik': '1', 'Content-Type': 'application/json' });
    expect(headersFor({}, { Accept: 'text/event-stream' })).toEqual({ 'X-Litwik': '1', 'Content-Type': 'application/json', Accept: 'text/event-stream' });
    expect(LITWIK_HEADER).toEqual({ 'X-Litwik': '1' });
  });
});

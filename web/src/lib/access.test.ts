import { describe, expect, it } from 'vitest';

import { isRefusal } from './access';

const origin = 'http://127.0.0.1:8765';

describe('isRefusal', () => {
  it('takes a 401 from the service as the token gate refusing', () => {
    expect(isRefusal('/api/wikis', 401, origin)).toBe(true);
    expect(isRefusal('/mcp/ac/', 401, origin)).toBe(true);
    expect(isRefusal(`${origin}/api/agent/sessions/x/turn`, 401, origin)).toBe(true);
  });

  it('leaves other statuses, other sites and app pages alone', () => {
    expect(isRefusal('/api/wikis', 404, origin)).toBe(false);
    expect(isRefusal('/api/wikis', 403, origin)).toBe(false);
    expect(isRefusal('https://api.openalex.org/api/works', 401, origin)).toBe(false);
    expect(isRefusal('/ac/library', 401, origin)).toBe(false);
    expect(isRefusal('/apix/thing', 401, origin)).toBe(false);
  });
});

import { describe, expect, it } from 'vitest';

import { type AgentEvent, drainEvents } from '../agentApi';
import { answerPermission, applyEvent, type Block, toolName, toolSummary, viewContext } from './chat';
import { linkPassageIds } from './markdown';

const fold = (events: AgentEvent[], start: Block[] = []): Block[] => events.reduce(applyEvent, start);

describe('chat state', () => {
  it('joins text deltas into one block and starts a new one after a tool call', () => {
    const blocks = fold([
      { type: 'start', session: 's', agent: 'claude', model: '', mode: 'read' },
      { type: 'text', delta: 'Searching' },
      { type: 'text', delta: '. ' },
      { type: 'tool', id: 't1', name: 'mcp__ac-kb__search_literature', input: { query: 'tone' } },
      { type: 'tool_result', id: 't1', ok: true, summary: '[...]' },
      { type: 'text', delta: 'Found it.' },
      { type: 'done', duration_ms: 1500, usage: { input_tokens: 1200, output_tokens: 34 }, cost_usd: 0 },
    ]);
    expect(blocks.map((b) => b.kind)).toEqual(['text', 'tool', 'text', 'done']);
    expect(blocks[0]).toEqual({ kind: 'text', text: 'Searching. ' });
    expect(blocks[1]).toMatchObject({ kind: 'tool', ok: true, summary: '[...]' });
    expect(blocks[3]).toEqual({ kind: 'done', note: '1.5 s · 1,234 tokens' });
  });

  it('records the answer to a permission request', () => {
    const asked = fold([{ type: 'permission', request_id: 'r1', tool: 'Write', input: { file_path: 'notes.md' } }]);
    expect(answerPermission(asked, 'r1', 'deny')[0]).toMatchObject({ kind: 'permission', answer: 'deny' });
    expect(answerPermission(asked, 'other', 'allow')[0]).not.toHaveProperty('answer');
  });

  it('shows errors and a stopped turn', () => {
    const blocks = fold([
      { type: 'error', message: 'rate limited' },
      { type: 'done', stopped: true, duration_ms: 200, cost_usd: 0.0123 },
    ]);
    expect(blocks[0]).toEqual({ kind: 'error', message: 'rate limited' });
    expect(blocks[1]).toEqual({ kind: 'done', note: 'stopped · 0.2 s · $0.012 at API prices' });
  });

  it('names and summarises tool calls', () => {
    expect(toolName('mcp__ac-kb__search_literature')).toBe('search_literature');
    expect(toolName('Read')).toBe('Read');
    expect(toolSummary({ query: 'locomotion', k: 5 })).toBe('locomotion');
    expect(toolSummary({ file_path: 'wiki/overview.md' })).toBe('wiki/overview.md');
    expect(toolSummary({ k: 3 })).toBe('3');
    expect(toolSummary({})).toBe('');
  });

  it('says what the user has open', () => {
    expect(viewContext('/ac/paper/mcginley-2015-membrane-potential', '?p=mcginley-2015-membrane-potential%23p3')).toBe(
      'The user has the paper mcginley-2015-membrane-potential open in the reader, at passage mcginley-2015-membrane-potential#p3.',
    );
    expect(viewContext('/ac/wiki/overview', '')).toBe('The user has the wiki page overview open.');
    expect(viewContext('/ac/work/PMID%3A123', '')).toContain('the work PMID:123');
    expect(viewContext('/ac/search', '?q=tone')).toBe('The user is looking at search results for "tone".');
    expect(viewContext('/ac/library', '')).toBe('');
  });

  it('reads server-sent events across chunk boundaries', () => {
    const first = drainEvents('data: {"type":"text","delta":"Hel');
    expect(first.events).toEqual([]);
    const second = drainEvents(`${first.rest}lo"}\n\ndata: {"type":"done"}\n\ndata: not json\n\n`);
    expect(second.events).toEqual([{ type: 'text', delta: 'Hello' }, { type: 'done' }]);
    expect(second.rest).toBe('');
  });
});

describe('passage links in answers', () => {
  const link = (citekey: string, pid: string): string => `/ac/paper/${citekey}?p=${pid}`;

  it('links bare passage and figure IDs to the reader', () => {
    expect(linkPassageIds('See schneider-2014-corollary-discharge#p12.', link)).toBe(
      'See [schneider-2014-corollary-discharge#p12](/ac/paper/schneider-2014-corollary-discharge?p=schneider-2014-corollary-discharge%23p12).',
    );
    expect(linkPassageIds('(zhou-2014-scaling-down#fig2; zhou-2014-scaling-down#edfig3)', link)).toContain('%23edfig3)');
    expect(linkPassageIds('**saderi-2021-engagement-arousal#p5.1**', link)).toContain('[saderi-2021-engagement-arousal#p5.1](');
  });

  it('leaves IDs alone in code, in existing links and in ordinary text with a hash', () => {
    expect(linkPassageIds('`schneider-2014-corollary-discharge#p12`', link)).toBe('`schneider-2014-corollary-discharge#p12`');
    const already = '[p12](/ac/paper/x-2014-y?p=x-2014-y%23p12)';
    expect(linkPassageIds(already, link)).toBe(already);
    expect(linkPassageIds('issue #12 and a-b#heading', link)).toBe('issue #12 and a-b#heading');
    expect(linkPassageIds('```\nx-2014-y#p1\n```', link)).toBe('```\nx-2014-y#p1\n```');
  });
});

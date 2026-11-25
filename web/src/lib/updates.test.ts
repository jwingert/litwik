import { describe, expect, it } from 'vitest';

import { cutProblem, dollars, limitProblem, stateBadge } from './updates';

describe('what a state is called', () => {
  it('names each state in plain words', () => {
    expect(stateBadge('skipped')).toEqual({ label: 'nothing to do', tone: '' });
    expect(stateBadge('waiting')).toEqual({ label: 'waits for an agent', tone: 'accent' });
    expect(stateBadge('partial').label).toBe('part done: the limit');
    expect(stateBadge('failed').tone).toBe('bad');
    expect(stateBadge('interrupted').label).toBe('cut off');
    expect(stateBadge('never').label).toBe('not run yet');
  });
});

describe('the limit for a month', () => {
  it('writes money with its cents', () => {
    expect(dollars(1.5)).toBe('$1.50');
    expect(dollars(1234)).toBe('$1,234.00');
  });

  it('checks a limit as it is typed', () => {
    expect(limitProblem('10')).toBe('');
    expect(limitProblem('12.50')).toBe('');
    expect(limitProblem('0')).toBe('');
    expect(limitProblem('ten')).not.toBe('');
    expect(limitProblem('-5')).not.toBe('');
    expect(limitProblem('1.234')).not.toBe('');
    expect(limitProblem('200000')).toBe('At most $100,000.');
  });
});

describe('the cut on the in-scope probability', () => {
  it('checks the number as it is typed', () => {
    expect(cutProblem('0.5')).toBe('');
    expect(cutProblem('0.25')).toBe('');
    expect(cutProblem('')).not.toBe('');
    expect(cutProblem('1')).not.toBe('');
    expect(cutProblem('0')).not.toBe('');
    expect(cutProblem('half')).not.toBe('');
  });
});

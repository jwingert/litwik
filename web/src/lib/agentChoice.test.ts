import { describe, expect, it } from 'vitest';

import type { ModelChoice } from '../agentApi';
import { autoOpen, chosenModel, keptMode, modelChoices, sentEffort, sentMode } from './agentChoice';

const def: ModelChoice = { value: '', label: 'Default (recommended)', about: 'Opus 5.5', efforts: ['low', 'high', 'max'], auto: true, more: false };
const old: ModelChoice = { value: 'claude-haiku-4-5-20251001', label: 'Haiku 4.5', about: '', efforts: [], auto: false, more: true };
const claude = { models: ['', 'claude-haiku-4-5-20251001'], choices: [def, old], edits: true, full: true };

describe('modelChoices', () => {
  it("offers Claude Code's own list when the service read it", () => {
    expect(modelChoices(claude)).toEqual([def, old]);
  });
  it('falls back to the plain names, the empty one as the default model', () => {
    expect(modelChoices({ models: ['', 'opus'] }).map((c) => [c.value, c.label, c.efforts, c.auto])).toEqual([
      ['', 'Default model', [], false],
      ['opus', 'opus', [], false],
    ]);
  });
  it('picks the default when the chosen model is not listed', () => {
    expect(chosenModel(claude, 'gone')).toBe(def);
    expect(chosenModel(claude, old.value)).toBe(old);
  });
});

describe('sentEffort', () => {
  it('sends an effort the model takes, else the default', () => {
    expect(sentEffort(def, 'high')).toBe('high');
    expect(sentEffort(def, 'xhigh')).toBe('');
    expect(sentEffort(old, 'high')).toBe('');
    expect(sentEffort(undefined, 'high')).toBe('');
  });
});

describe('keptMode', () => {
  it('keeps Manual, and makes anything else Auto, the default', () => {
    expect(keptMode('full')).toBe('full');
    for (const before of ['auto', 'read', 'edit', undefined, 3]) expect(keptMode(before)).toBe('auto');
  });
  it('gives another agent changes it asks about, and a lab server wiki edits the open document', () => {
    const other = { edits: true, full: false };
    expect(sentMode(keptMode('auto'), other, undefined, false, false)).toBe('edit');
    expect(sentMode(keptMode('full'), other, undefined, false, false)).toBe('edit');
    expect(sentMode(keptMode('auto'), claude, def, true, false)).toBe('edit');
  });
});

describe('sentMode', () => {
  it('sends auto only on a model Claude Code opens it to, else full tools', () => {
    expect(autoOpen(claude, def)).toBe(true);
    expect(sentMode('auto', claude, def, false, false)).toBe('auto');
    expect(sentMode('auto', claude, old, false, false)).toBe('full');
  });
  it('gives another agent changes and no more, and a lab server wiki or a setup run their own mode', () => {
    const other = { edits: true, full: false };
    expect(sentMode('auto', other, def, false, false)).toBe('edit');
    expect(sentMode('full', other, def, false, false)).toBe('edit');
    expect(sentMode('auto', claude, def, true, false)).toBe('edit');
    expect(sentMode('full', other, def, true, false)).toBe('edit');
    expect(sentMode('read', claude, def, true, false)).toBe('read');
    expect(sentMode('auto', { edits: false, full: false }, def, true, false)).toBe('read');
    expect(sentMode('auto', claude, def, true, true)).toBe('read');
    expect(sentMode('auto', claude, def, false, true)).toBe('setup');
    expect(sentMode('edit', { edits: false, full: false }, def, false, false)).toBe('read');
  });
});

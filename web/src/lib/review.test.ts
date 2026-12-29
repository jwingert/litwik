import { describe, expect, it } from 'vitest';

import type { Decided, ReturnedCopy, ReviewItem } from '../documentsApi';
import { acceptable, isOpen, isUntracked, kindLabel, NOTE_MARK, openCount, stack, type TakeIn, takeIn, unfinished, withNoteMarks } from './review';

const item = (id: string, kind: ReviewItem['kind'], more: Partial<ReviewItem> = {}): ReviewItem => ({ id, kind, author: 'A', date: '2026-11-21', where: '', ...more });

const copy: ReturnedCopy = {
  file: 'returned-1.docx',
  name: 'from A.docx',
  received: '2026-11-21 10:00',
  items: [item('i0', 'edit', { unit: 'lwb1' }), item('i1', 'comment'), item('i2', 'added', { untracked: false }), item('i3', 'removed', { unit: 'lwb3' }), item('i4', 'edit', { unit: null })],
  decisions: {
    i0: { outcome: 'accepted', why: '', at: '' },
    i4: { outcome: 'by hand', why: 'in a table', at: '' },
  },
};

describe('what is open in a returned copy', () => {
  it('counts undecided items and those left to apply by hand', () => {
    expect(isOpen(copy, { id: 'i0' })).toBe(false);
    expect(isOpen(copy, { id: 'i1' })).toBe(true);
    expect(isOpen(copy, { id: 'i4' })).toBe(true);
    expect(openCount(copy)).toBe(4);
  });
  it('keeps an edit that was applied in part open', () => {
    expect(unfinished('in part')).toBe(true);
    expect(unfinished('accepted')).toBe(false);
    expect(isOpen({ decisions: { i0: { outcome: 'in part', why: 'left for you', at: '' } } }, { id: 'i0' })).toBe(true);
  });
  it('offers only undecided changes to "accept all", never comments', () => {
    expect(acceptable(copy).map((i) => i.id)).toEqual(['i2', 'i3']);
  });
  it('test_accept_all_takes_tracked_only', () => {
    const items = [
      item('i0', 'edit'),
      item('i1', 'edit', { untracked: true }),
      item('i2', 'comment'),
      item('i3', 'removed', { tracked: true }),
      item('i4', 'removed', { tracked: false }),
      item('i5', 'edit'),
    ];
    expect(acceptable({ ...copy, items, decisions: { i5: { outcome: 'rejected', why: '', at: '' } } }).map((i) => i.id)).toEqual(['i0', 'i3']);
  });
  it('leaves out what an older copy does not know to be tracked', () => {
    const items = [item('i0', 'equation'), item('i1', 'added'), item('i2', 'added', { untracked: false }), item('i3', 'edit')];
    expect(acceptable({ ...copy, items, decisions: {} }).map((i) => i.id)).toEqual(['i2', 'i3']);
    expect(items.map(isUntracked)).toEqual([true, false, false, false]);
  });
});

describe('labels', () => {
  it('names each kind of item', () => {
    expect(copy.items.map(kindLabel)).toEqual(['Edit', 'Comment', 'New paragraph', 'Paragraph removed', 'Edit in a table, code or the reference list']);
    expect(kindLabel({ kind: 'comment', structural: true })).toBe('Paragraphs joined');
  });
  it('equation item label', () => {
    expect(kindLabel({ kind: 'equation', unit: 'p1' })).toBe('Equation changed in Word');
    expect(kindLabel(item('i5', 'equation', { unit: 'p1', index: 0, sent: 'x^2', revised: 'x^{3}' }))).toBe('Equation changed in Word');
  });
  it('says when an item is about a footnote', () => {
    expect((['edit', 'added', 'removed', 'comment'] as const).map((kind) => kindLabel({ kind, unit: 'n1', note: true }))).toEqual([
      'Edit in a footnote',
      'New footnote',
      'Footnote removed',
      'Comment on a footnote',
    ]);
  });
  it("splits a paragraph's text where a footnote's number stands", () => {
    expect(withNoteMarks(`in cortex${NOTE_MARK} during`)).toEqual(['in cortex', null, ' during']);
    expect(withNoteMarks('no note')).toEqual(['no note']);
    expect(withNoteMarks(NOTE_MARK)).toEqual([null]);
  });
});

describe('cards beside the page', () => {
  it('test_stack_cards', () => {
    const cards = (last: number): { id: string; top: number; height: number }[] => [10, 20, last].map((top, i) => ({ id: `i${i}`, top, height: 50 }));
    expect(stack(cards(30), null, 8)).toEqual({ i0: 10, i1: 68, i2: 126 });
    expect(stack(cards(200), 'i2', 8)).toEqual({ i0: 10, i1: 68, i2: 200 });
    expect(stack(cards(30), 'i2', 8)).toEqual({ i0: 0, i1: 58, i2: 116 });
  });
  it('takes the cards in order of their tops, and moves those before the active one no more than they overlap it', () => {
    const cards = [
      { id: 'late', top: 400, height: 50 },
      { id: 'a', top: 100, height: 50 },
      { id: 'b', top: 200, height: 50 },
      { id: 'c', top: 210, height: 50 },
    ];
    expect(stack(cards, 'c', 8)).toEqual({ a: 94, b: 152, c: 210, late: 400 });
    expect(stack([], null, 8)).toEqual({});
  });
});

describe('taking changes into the draft', () => {
  /** what is done, in order; `fails` is the item whose decision is refused */
  const record = (saved: boolean, fails = ''): { log: string[]; on: TakeIn } => {
    const log: string[] = [];
    const on: TakeIn = {
      hold: (held) => void log.push(`hold ${held}`),
      settle: async () => {
        log.push('settle');
        return saved;
      },
      decide: async (id): Promise<Decided> => {
        log.push(`decide ${id}`);
        await Promise.resolve();
        if (id === fails) throw new Error('refused');
        return { item: id, outcome: 'accepted', why: '', stamp: `stamp ${id}`, html: `text ${id}` };
      },
      adopt: (html, stamp) => void log.push(`adopt ${html}, ${stamp}`),
    };
    return { log, on };
  };

  it('test_take_in_waits_for_the_save', async () => {
    const unsaved = record(false);
    await expect(takeIn(['i0'], unsaved.on)).rejects.toThrow('The draft is not saved');
    expect(unsaved.log).toEqual(['hold true', 'settle', 'hold false']);

    const saved = record(true);
    const done = await takeIn(['i0', 'i1', 'i2'], saved.on);
    expect(done.map((d) => d.item)).toEqual(['i0', 'i1', 'i2']);
    expect(saved.log).toEqual(['hold true', 'settle', 'decide i0', 'decide i1', 'decide i2', 'adopt text i2, stamp i2', 'hold false']);
  });

  it('test_take_in_error_part_way', async () => {
    const { log, on } = record(true, 'i1');
    await expect(takeIn(['i0', 'i1', 'i2'], on)).rejects.toThrow('refused');
    expect(log).toEqual(['hold true', 'settle', 'decide i0', 'decide i1', 'adopt text i0, stamp i0', 'hold false']);
  });
});

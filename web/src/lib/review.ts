/* Small helpers for a review: what is still open in a returned copy, where its cards stand beside the page, and the
   order in which changes are taken into the draft. */

import type { Decided, ReturnedCopy, ReviewItem } from '../documentsApi';

/** Accepted, with all or part of the change left for the author to apply by hand. */
export function unfinished(outcome: string | undefined): boolean {
  return outcome === 'by hand' || outcome === 'in part';
}

/** Still waiting on the author: not decided, or accepted with something left to apply by hand. */
export function isOpen(copy: Pick<ReturnedCopy, 'decisions'>, item: Pick<ReviewItem, 'id'>): boolean {
  const decision = copy.decisions[item.id];
  return !decision || unfinished(decision.outcome);
}

export function openCount(copy: ReturnedCopy): number {
  return copy.items.filter((item) => isOpen(copy, item)).length;
}

/** Made without change tracking, and found by comparing with what was sent. A changed equation always counts as one. */
export function isUntracked(item: Pick<ReviewItem, 'kind' | 'untracked' | 'tracked'>): boolean {
  return item.untracked === true || item.kind === 'equation' || (item.kind === 'removed' && item.tracked === false);
}

/** Changes that "accept all" takes: undecided and tracked in Word (comments are read, not accepted). A copy read by an
    older litwik does not say whether a new paragraph was tracked, so it is left out. */
export function acceptable(copy: ReturnedCopy): ReviewItem[] {
  const unsure = (item: ReviewItem): boolean => item.kind === 'added' && item.untracked === undefined;
  return copy.items.filter((item) => item.kind !== 'comment' && !copy.decisions[item.id] && !isUntracked(item) && !unsure(item));
}

/**
 * Where each card stands in the margin so that none overlaps another: each at its own `top` or as near below it as the
 * cards before it let it. The active card (else the first) stands at its own top, and the ones before it move up for it.
 */
export function stack(cards: { id: string; top: number; height: number }[], active: string | null, gap: number): Record<string, number> {
  const list = [...cards].sort((a, b) => a.top - b.top);
  const at = list.map((card) => card.top);
  const down = (): void => {
    let free = 0; // the first place that is not taken
    list.forEach((card, i) => {
      at[i] = Math.max(at[i] ?? 0, free);
      free = at[i] + card.height + gap;
    });
  };
  down();
  const lead = Math.max(0, list.findIndex((card) => card.id === active));
  for (let i = lead; i < list.length; i += 1) at[i] = list[i]?.top ?? 0;
  for (let i = lead - 1; i >= 0; i -= 1) at[i] = Math.min(at[i] ?? 0, (at[i + 1] ?? 0) - gap - (list[i]?.height ?? 0));
  down();
  return Object.fromEntries(list.map((card, i) => [card.id, at[i] ?? 0]));
}

/** The sign that stands for a footnote's number in a paragraph's text as the service reads it from Word (review.py). */
export const NOTE_MARK = '\u203b';

/** Text of a review item as pieces: the words, and `null` where a footnote's number stands. */
export function withNoteMarks(text: string): (string | null)[] {
  const out: (string | null)[] = [];
  text.split(NOTE_MARK).forEach((piece, i) => {
    if (i > 0) out.push(null);
    if (piece) out.push(piece);
  });
  return out;
}

export function kindLabel(item: Pick<ReviewItem, 'kind' | 'unit' | 'structural' | 'note'>): string {
  if (item.kind === 'equation') return 'Equation changed in Word';
  if (item.note) {
    if (item.kind === 'edit') return 'Edit in a footnote';
    if (item.kind === 'added') return 'New footnote';
    if (item.kind === 'removed') return 'Footnote removed';
    return 'Comment on a footnote';
  }
  if (item.kind === 'edit') return item.unit ? 'Edit' : 'Edit in a table, code or the reference list';
  if (item.kind === 'added') return 'New paragraph';
  if (item.kind === 'removed') return 'Paragraph removed';
  return item.structural ? 'Paragraphs joined' : 'Comment';
}

/** What taking changes into the draft needs of the open document. */
export type TakeIn = {
  /** keep the text from being typed in, or let it go */
  hold: (on: boolean) => void;
  /** save what is not saved yet; false when it could not be saved */
  settle: () => Promise<boolean>;
  decide: (id: string) => Promise<Decided>;
  /** show the draft as it now is on disk */
  adopt: (html: string, stamp: string) => void;
};

/**
 * Decide on items whose change goes into the draft (or comes out of it), one after the other, on the saved text and
 * with typing held. The draft on screen is replaced once, by the text of the last answer, also when a later one fails.
 */
export async function takeIn(ids: string[], on: TakeIn): Promise<Decided[]> {
  const done: Decided[] = [];
  on.hold(true);
  try {
    if (!(await on.settle())) throw new Error('The draft is not saved');
    try {
      for (const id of ids) done.push(await on.decide(id));
    } finally {
      const last = done[done.length - 1];
      if (last) on.adopt(last.html, last.stamp);
    }
    return done;
  } finally {
    on.hold(false);
  }
}

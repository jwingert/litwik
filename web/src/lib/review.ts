/* Small pure helpers for the Review panel: what is still open in a returned copy, and how to find a paragraph. */

import type { ReturnedCopy, ReviewItem } from '../documentsApi';
import { plural } from './text';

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

/** Changes that "accept all" would try: undecided edits, added and removed paragraphs (comments are read, not accepted). */
export function acceptable(copy: ReturnedCopy): ReviewItem[] {
  return copy.items.filter((item) => item.kind !== 'comment' && !copy.decisions[item.id]);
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

/** "2 edits, 1 new paragraph, 1 comment". */
export function summary(copy: Pick<ReturnedCopy, 'items'>): string {
  const count = (kind: ReviewItem['kind']): number => copy.items.filter((i) => i.kind === kind).length;
  const parts = [
    count('edit') ? plural(count('edit'), 'edit') : '',
    count('added') ? plural(count('added'), 'new paragraph') : '',
    count('removed') ? plural(count('removed'), 'removed paragraph') : '',
    count('comment') ? plural(count('comment'), 'comment') : '',
    count('equation') ? plural(count('equation'), 'changed equation') : '',
  ].filter(Boolean);
  return parts.length ? parts.join(', ') : 'no changes or comments';
}

/**
 * Strings to look for in the draft's Markdown to find a paragraph known by its text in Word. The Word text has no
 * markup and shows citations in another form, so short runs of words are tried: the first few, then runs further in.
 */
export function findable(text: string): string[] {
  const words = text.trim().split(/\s+/).filter(Boolean);
  const run = (from: number, to: number): string => words.slice(from, to).join(' ');
  const tries = [run(0, 6), run(0, 4), run(0, 3), run(1, 5), run(2, 6), run(4, 8)];
  return [...new Set(tries.filter((t) => t.length >= 8))];
}

/** The text to look for after a decision: the reviewer's wording once accepted, otherwise the paragraph as sent. */
export function anchorText(item: ReviewItem, accepted: boolean): string {
  if (item.kind === 'added') return accepted ? (item.text ?? '') : item.where;
  if (item.kind === 'edit') return accepted ? (item.revised ?? item.where) : (item.sent ?? item.where);
  if (item.kind === 'comment') return item.quote || item.where;
  if (item.kind === 'equation') return item.where;
  return item.sent ?? item.where;
}

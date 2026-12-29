import { cleanup } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { afterEach, describe, expect, it } from 'vitest';

import type { Mark } from '../documentsApi';
import { BlockId, Citation } from './extensions';
import { Footnote } from './footnote';
import { MathDisplay, MathInline } from './math';
import { type DrawnMark, reviewMarks, ReviewMarks, unitPositions } from './reviewmarks';

const CAT = '<p data-id="p1">The cat sat.</p>';
const TWO = `${CAT}<p data-id="p2">Second one.</p>`;
const NOTED = `${TWO}<p data-id="p3">A claim.<span data-id="n1" data-footnote="true">A small note.</span> More.</p>`;

let open: Editor | null = null;

function make(content: string): Editor {
  const extensions = [StarterKit, BlockId, Citation, MathInline, MathDisplay, Footnote.extend({ content: '(text | citation | mathInline)*' }), ReviewMarks];
  open = new Editor({ element: document.createElement('div'), extensions, content });
  return open;
}

const run = (from: number, to: number, words = ''): Partial<Mark> => ({ runs: [{ from, to, new: words }] });
const mark = (id: string, place: Partial<Mark>, more: Partial<DrawnMark> = {}): DrawnMark => ({
  id,
  kind: 'edit',
  untracked: false,
  text: '',
  mark: { block: 'p1', size: 12, runs: [], whole: false, after: false, why: '', ...place },
  ...more,
});
const CAT_TO_DOG = mark('i0', run(4, 7, 'dog'));

const all = (editor: Editor, selector: string): Element[] => [...editor.view.dom.querySelectorAll(selector)];
const words = (editor: Editor, selector: string): (string | null)[] => all(editor, selector).map((el) => el.textContent);

afterEach(() => {
  cleanup();
  open?.destroy();
  open = null;
});

describe('a review drawn over the draft', () => {
  it('test_marks_draw_one_edit', () => {
    const editor = make(CAT);
    expect(reviewMarks(editor).show([CAT_TO_DOG])).toEqual([]);
    expect(words(editor, '.rv-del')).toEqual(['cat']);
    expect(words(editor, '.rv-ins')).toEqual(['dog']);
    expect(all(editor, '[data-review="i0"]')).toHaveLength(2);
    expect(all(editor, '.rv-ins')[0]?.getAttribute('contenteditable')).toBe('false');
  });

  it('test_marks_stay_out_of_the_html', () => {
    const editor = make(NOTED);
    const before = editor.getHTML();
    const lost = reviewMarks(editor).show([
      CAT_TO_DOG,
      mark('i1', run(0, 3), { kind: 'comment' }),
      mark('i2', { after: true }, { kind: 'added', text: 'New words' }),
      mark('i3', { block: 'p2', whole: true }, { kind: 'removed' }),
    ]);
    expect(lost).toEqual([]);
    expect(new Set(all(editor, '[data-review]').map((el) => el.getAttribute('data-review')))).toEqual(new Set(['i0', 'i1', 'i2', 'i3']));
    expect(editor.getHTML()).toBe(before);
  });

  it('test_units_match_the_service', () => {
    const editor = make('<p data-id="p1">a😀 <span data-cite="k1"></span> b<span data-math="x"></span></p><p data-id="p2">He sat. </p>');
    expect(reviewMarks(editor).show([mark('i0', { size: 7, ...run(5, 6) })])).toEqual([]);
    expect(words(editor, '.rv-del')).toEqual(['b']);
    expect(reviewMarks(editor).show([mark('i1', { block: 'p2', size: 7, ...run(3, 6, 'ran') })])).toEqual([]);
    expect(words(editor, '.rv-del')).toEqual(['sat']);
  });

  it('counts a run of spaces as one unit, and none at the ends or after a line break', () => {
    const { schema } = make(CAT);
    const text = (value: string, strong = false) => schema.text(value, strong ? [schema.marks.bold!.create()] : []);
    const node = schema.nodes.paragraph!.create(null, [text(' a '), text(' b', true), schema.nodes.hardBreak!.create(), text('  c ')]);
    // " a " + " b" + a line break + "  c ": a, space, b, break, c
    expect(unitPositions(node)).toEqual([1, 2, 4, 5, 8, 9]);
    expect(unitPositions(schema.nodes.paragraph!.create())).toEqual([0]);
  });

  it('test_marks_follow_typing', () => {
    const editor = make(CAT);
    reviewMarks(editor).show([CAT_TO_DOG]);
    editor.commands.insertContentAt(1, 'Then ');
    expect(words(editor, '.rv-del')).toEqual(['cat']);
    expect(words(editor, '.rv-ins')).toEqual(['dog']);
    expect(editor.view.dom.textContent).toBe('Then The catdog sat.');
  });

  it('test_wrong_size_is_not_drawn', () => {
    const editor = make(CAT);
    expect(reviewMarks(editor).show([mark('i0', { size: 11, ...run(4, 7, 'dog') })])).toEqual(['i0']);
    expect(all(editor, '[data-review]')).toHaveLength(0);
    expect(reviewMarks(editor).show([mark('i0', { block: 'gone', ...run(4, 7, 'dog') })])).toEqual(['i0']);
    expect(all(editor, '[data-review]')).toHaveLength(0);
  });

  it('test_whole_added_and_footnote', () => {
    const editor = make(NOTED);
    const lost = reviewMarks(editor).show([
      mark('i0', { block: 'p2', size: 0, whole: true }, { kind: 'removed' }),
      mark('i1', { size: 0, after: true }, { kind: 'added', text: 'New words' }),
      mark('i2', { block: 'n1', size: 13, ...run(2, 7, 'long') }),
      mark('i3', { block: 'n1', size: 13, ...run(8, 12, 'remark') }),
    ]);
    expect(lost).toEqual([]);
    expect(words(editor, '.rv-gone')).toEqual(['Second one.']);
    expect(all(editor, '[data-id="p1"]')[0]?.textContent).toBe('The cat sat.¶ New words');
    expect(words(editor, '[data-id="p1"] > .rv-ins.rv-added')).toEqual(['¶ New words']);
    // both edits of the footnote are on its number
    expect(all(editor, '.rv-note').map((el) => [el.getAttribute('data-review'), el.textContent])).toEqual(expect.arrayContaining([['i2', '1'], ['i3', '1']]));
    expect(all(editor, '.rv-note .fnref')).toHaveLength(1);
  });

  it('test_drop_keeps_the_others', () => {
    const editor = make(TWO);
    reviewMarks(editor).show([CAT_TO_DOG, mark('i1', { block: 'p2', size: 11, ...run(7, 10) })]);
    editor.commands.insertContentAt(1, 'Then ');
    reviewMarks(editor).drop(['i0']);
    expect(words(editor, '.rv-del')).toEqual(['one']);
    expect(all(editor, '.rv-ins')).toHaveLength(0);
  });

  it('keeps added paragraphs of one place in item order, before the first block too', () => {
    const editor = make('<p data-id="p1">The cat sat.</p><div data-id="q1" data-math-display="x"></div>');
    const added = (id: string, block: string | null): DrawnMark => mark(id, { block, size: 0, after: true }, { kind: 'added', text: id });
    expect(reviewMarks(editor).show([added('i0', null), added('i1', null), added('i2', 'p1'), added('i3', 'p1'), added('i4', 'q1')])).toEqual([]);
    expect(all(editor, '[data-id="p1"]')[0]?.textContent).toBe('¶ i0¶ i1The cat sat.¶ i2¶ i3');
    expect(all(editor, '.math--display')[0]?.classList.contains('rv-below')).toBe(true); // its words are in the card
  });

  it('keeps each item of one block without text apart', () => {
    const editor = make('<div data-id="q1" data-math-display="x"></div><div data-id="q2" data-math-display="y"></div><p data-id="p1">The cat sat.</p>');
    const picked: string[] = [];
    editor.storage.reviewMarks.onPick = (id) => picked.push(id);
    const marks = reviewMarks(editor);
    const added = (id: string, block: string): DrawnMark => mark(id, { block, size: 0, after: true }, { kind: 'added', text: id });
    const gone = mark('i4', { block: 'q2', size: 0, whole: true }, { kind: 'removed' });
    expect(marks.show([added('i0', 'q1'), added('i1', 'q1'), added('i2', 'q1'), added('i3', 'q2'), gone])).toEqual([]);
    const drawn = (selector = '[data-review]'): (string | null)[] => all(editor, selector).map((el) => el.getAttribute('data-review'));
    expect(drawn()).toEqual(['i0', 'i1', 'i2', 'i4', 'i3']);
    expect(drawn('.rv-below')).toEqual(['i0', 'i1', 'i2', 'i3']);
    expect(drawn('.math--display')).toEqual(['i0', 'i4']);

    for (const el of all(editor, '[data-review]')) el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(picked).toEqual(['i0', 'i1', 'i2', 'i4', 'i3']);
    marks.activate('i0');
    expect(drawn('.rv-active')).toEqual(['i0']);
    marks.activate('i1');
    expect(drawn('.rv-active')).toEqual(['i1']);
    marks.drop(['i0']);
    expect(drawn()).toEqual(['i1', 'i2', 'i4', 'i3']);

    // before the first block, when that has no text, and after it
    expect(marks.show([mark('i5', { block: null, size: 0, after: true }, { kind: 'added' }), added('i6', 'q1')])).toEqual([]);
    expect(drawn()).toEqual(['i5', 'i6']);
  });

  it('draws comments, equations and footnotes that an edit takes out', () => {
    const editor = make('<p data-id="p1">See <span data-math="x"></span> now.<span data-id="n1" data-footnote="true">Note.</span></p>');
    const at = (from: number, to: number, words = ''): Partial<Mark> => ({ size: 11, ...run(from, to, words) });
    const lost = reviewMarks(editor).show([
      mark('i0', at(0, 9), { kind: 'comment' }),
      mark('i1', at(11, 11), { kind: 'comment' }),
      mark('i2', at(4, 5), { kind: 'equation' }),
      mark('i3', at(10, 11, 'so※')),
    ]);
    expect(lost).toEqual([]);
    expect(all(editor, '.rv-comment[data-review="i0"]').length).toBeGreaterThan(0);
    expect(all(editor, '.rv-point[data-review="i1"]')).toHaveLength(1);
    expect(all(editor, '.rv-del[data-review="i2"] .math')).toHaveLength(1);
    expect(all(editor, '.rv-comment[data-review="i0"] .math, .math .rv-comment')).toHaveLength(1);
    expect(all(editor, '.rv-del[data-review="i3"] .fnref')).toHaveLength(1);
    expect(all(editor, '.rv-ins')[0]?.innerHTML).toBe('so<sup>note</sup>');
  });

  it('a click picks the innermost mark, and the active one keeps its place', () => {
    const editor = make(CAT);
    const picked: string[] = [];
    editor.storage.reviewMarks.onPick = (id) => picked.push(id);
    const marks = reviewMarks(editor);
    marks.show([mark('i0', run(0, 11), { kind: 'comment' }), { ...CAT_TO_DOG, id: 'i1', untracked: true }]);
    const click = (el: Element | undefined): void => void el?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    for (const el of all(editor, '[data-review]')) click(el);
    const inner = all(editor, '.rv-del')[0]?.querySelector('[data-review]') ?? all(editor, '.rv-del')[0];
    picked.length = 0;
    click(inner);
    click(all(editor, '.rv-ins')[0]);
    click(all(editor, '.rv-comment')[0]);
    expect(picked).toEqual(['i1', 'i1', 'i0']);

    editor.commands.insertContentAt(1, 'Then ');
    marks.activate('i1');
    expect(words(editor, '.rv-active')).toEqual(['cat', 'dog']);
    expect(all(editor, '.rv-active').every((el) => el.classList.contains('rv-untracked'))).toBe(true);
    marks.activate(null);
    expect(all(editor, '.rv-active')).toHaveLength(0);
    expect(words(editor, '.rv-del')).toEqual(['cat']);
  });

  it('refreshes the pages after show and drop', () => {
    const editor = make(CAT);
    let refreshed = 0;
    (editor.storage as unknown as Record<string, unknown>).pages = { refresh: () => (refreshed += 1) };
    reviewMarks(editor).show([CAT_TO_DOG]);
    reviewMarks(editor).drop(['i0']);
    expect(refreshed).toBe(2);
  });
});

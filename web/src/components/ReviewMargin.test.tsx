import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import type { JSX, ReactNode, RefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { type Decided, documentsApi, type Mark, type ReturnedCopy, type ReviewDecision, type ReviewItem, type RoundRow } from '../documentsApi';
import { BlockId, Citation } from '../editor/extensions';
import { Footnote } from '../editor/footnote';
import { MathDisplay, MathInline } from '../editor/math';
import { ReviewBar } from './ReviewBar';
import { ReviewMargin } from './ReviewMargin';
import { ReviewPanel } from './ReviewPanel';
import type { RichEditorHandle } from './RichEditor';
import { useReview } from './useReview';

const item = (id: string, kind: ReviewItem['kind'], more: Partial<ReviewItem> = {}): ReviewItem => ({ id, kind, author: 'Reviewer', date: '2026-12-22', where: '', ...more });
const EDIT = item('i0', 'edit', { diff: [{ op: 'del', text: 'smaller' }, { op: 'ins', text: 'weaker' }] });
const COMMENT = item('i1', 'comment', { text: 'Which layers?' });
const decided = (outcome: ReviewDecision['outcome'], more: Partial<ReviewDecision> = {}): ReviewDecision => ({ outcome, why: '', at: '', ...more });
const copyOf = (items: ReviewItem[], decisions: ReturnedCopy['decisions'] = {}, repeats: ReturnedCopy['repeats'] = []): ReturnedCopy => ({
  file: 'returned-1.docx',
  name: 'Reviewed copy.docx',
  received: '2026-12-22 10:00',
  items,
  decisions,
  repeats,
});
const mark = (more: Partial<Mark> = {}): Mark => ({ block: 'p1', size: 12, runs: [], whole: false, after: false, why: '', ...more });

const wait = (): void => undefined;
const card = (id: string): HTMLElement => {
  const found = document.querySelector<HTMLElement>(`[data-card="${id}"]`);
  if (!found) throw new Error(`no card ${id}`);
  return found;
};
const labels = (id: string): string[] => within(card(id)).queryAllByRole('button').map((b) => b.getAttribute('aria-label') ?? b.textContent ?? '');

/** what waits for the next frame, and that frame */
let waiting = new Map<number, FrameRequestCallback>();
const frame = (): void => {
  const due = waiting;
  waiting = new Map();
  due.forEach((run) => run(0));
};

beforeEach(() => {
  let asked = 0;
  waiting = new Map();
  vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => (waiting.set(++asked, run), asked));
  vi.stubGlobal('cancelAnimationFrame', (id: number) => void waiting.delete(id));
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe = wait;
      disconnect = wait;
    },
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const base = { lost: new Set<string>(), active: null, showDecided: false, busy: false, onPick: wait, onDecide: wait, onOrder: wait };

describe('cards in the margin', () => {
  it('test_edit_card_decides', () => {
    const onDecide = vi.fn();
    const onPick = vi.fn();
    render(<ReviewMargin {...base} copy={copyOf([EDIT, COMMENT])} marks={{ i0: mark(), i1: mark() }} onDecide={onDecide} onPick={onPick} />);
    expect(labels('i0')).toEqual(['Accept', 'Reject']);
    expect(labels('i1')).toEqual(['Resolve']);
    fireEvent.click(within(card('i0')).getByRole('button', { name: 'Accept' }));
    expect(onDecide.mock.calls).toEqual([['i0', 'accept']]);
    expect(onPick).not.toHaveBeenCalled(); // (decided without opening it)
    expect(screen.queryAllByRole('textbox')).toHaveLength(0);
    fireEvent.click(card('i1'));
    expect(onPick.mock.calls).toEqual([['i1']]);
  });

  it('test_untracked_and_no_place', () => {
    const untracked = item('i0', 'edit', { author: '', untracked: true, diff: [{ op: 'ins', text: 'itself' }] });
    const why = '"2014" to "2015" (this falls inside a citation)';
    render(<ReviewMargin {...base} copy={copyOf([untracked, item('i1', 'edit', { diff: EDIT.diff ?? [] })])} marks={{ i0: mark(), i1: mark({ why }) }} />);
    expect(card('i0').textContent).toContain('Not tracked');
    expect(card('i0').textContent).not.toContain('No place');
    expect(card('i1').textContent).toContain('No place');
    expect(card('i1').textContent).toContain(why);
    expect(card('i1').textContent).not.toContain('Not tracked');
  });

  it('test_decided_cards', () => {
    const copy = copyOf([EDIT, item('i1', 'edit'), item('i2', 'removed', { sent: 'Gone.' })], {
      i0: decided('accepted', { applied: true }),
      i1: decided('rejected'),
      i2: decided('accepted', { applied: true }),
    });
    const { rerender } = render(<ReviewMargin {...base} copy={copy} marks={{}} />);
    expect(document.querySelectorAll('[data-card]')).toHaveLength(0);
    rerender(<ReviewMargin {...base} copy={copy} marks={{}} showDecided />);
    expect([labels('i0'), labels('i1'), labels('i2')]).toEqual([['Undo'], ['Reopen'], []]);
    expect(card('i2').textContent).toContain('accepted');
  });

  it('keeps what is to be applied by hand open, with the reason and its own buttons', () => {
    const copy = copyOf([EDIT, item('i1', 'edit'), item('i2', 'edit')], {
      i0: decided('by hand', { why: 'inside a citation' }),
      i1: decided('in part', { why: 'left for you', applied: true }),
      i2: decided('resolved', { applied: true }),
    });
    render(<ReviewMargin {...base} copy={copy} marks={{ i0: mark(), i1: mark(), i2: mark() }} showDecided />);
    expect([labels('i0'), labels('i1'), labels('i2')]).toEqual([['Done by hand', 'Reject'], ['Done by hand'], []]);
    expect(card('i0').textContent).toContain('inside a citation');
    expect(card('i1').textContent).toContain('left for you');
  });

  it('stands each card at its mark, else at its block, and gives the order in the text', () => {
    const sheet = document.createElement('div');
    sheet.innerHTML = '<div class="desk"><div class="sheet"><p data-id="p1">One <span data-review="i2">two</span></p><p data-id="p2"><span data-review="i0">x</span></p></div><div id="here"></div></div>';
    document.body.append(sheet);
    const tops: Record<string, number> = { p1: 100, i2: 130, p2: 400, i0: 420 };
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return { top: tops[this.dataset.review ?? this.dataset.id ?? ''] ?? 0 } as DOMRect;
    });
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(57);
    const onOrder = vi.fn();
    const copy = copyOf([EDIT, item('i1', 'edit'), item('i2', 'edit'), item('i3', 'edit')], { i1: decided('by hand') });
    render(<ReviewMargin {...base} copy={copy} marks={{ i0: mark({ block: 'p2' }), i1: mark(), i2: mark(), i3: mark({ block: null, why: 'gone' }) }} onOrder={onOrder} />, {
      container: sheet.querySelector<HTMLElement>('#here') ?? sheet,
    });
    frame();
    expect(onOrder.mock.lastCall).toEqual([['i3', 'i1', 'i2', 'i0']]);
    expect(['i3', 'i1', 'i2', 'i0'].map((id) => card(id).style.top)).toEqual(['0px', '100px', '165px', '420px']);
    sheet.remove();
  });

  it('stands the card of a footnote or a display equation that is not drawn at its number or equation', () => {
    const page = document.createElement('div');
    page.innerHTML = '<div class="desk"><div class="sheet"></div><div id="here"></div></div>';
    document.body.append(page);
    const editor = new Editor({
      element: page.querySelector<HTMLElement>('.sheet') ?? page,
      extensions: [StarterKit, BlockId, Citation, MathInline, MathDisplay, Footnote.extend({ content: '(text | citation | mathInline)*' })],
      content: '<p data-id="p1">A claim.<span data-id="n1" data-footnote="true">A note.</span></p><div data-id="q1" data-math-display="x"></div>',
    });
    // (an id given to the block later is followed too)
    editor.state.doc.descendants((node, pos) => void (node.type.name === 'mathDisplay' && editor.view.dispatch(editor.state.tr.setNodeAttribute(pos, 'id', 'q2'))));
    const tops: Record<string, number> = { p1: 100, n1: 110, q2: 400 };
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return { top: tops[this.dataset.id ?? ''] ?? 0 } as DOMRect;
    });
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(57);
    const copy = copyOf([item('i0', 'edit'), item('i1', 'equation')], { i1: decided('rejected') });
    const { unmount } = render(<ReviewMargin {...base} showDecided copy={copy} marks={{ i0: mark({ block: 'n1', why: 'changed since' }), i1: mark({ block: 'q2' }) }} />, {
      container: page.querySelector<HTMLElement>('#here') ?? page,
    });
    frame();
    expect(['i0', 'i1'].map((id) => card(id).style.top)).toEqual(['110px', '400px']);
    unmount();
    editor.destroy();
    page.remove();
  });

  /** a desk 500 x 400 px with the mark of `i0` and its card, each where `at` says */
  const desk = (at: { mark: [left: number, top: number]; card: [left: number, top: number] }) => {
    const page = document.createElement('div');
    page.innerHTML = '<div class="desk"><div class="sheet"><p data-id="p1"><span data-review="i0">x</span></p></div><div id="here"></div></div>';
    document.body.append(page);
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      if (this.className === 'desk') return new DOMRect(0, 0, 500, 400);
      if (this.dataset.review) return new DOMRect(...at.mark, 40, 20);
      return this.dataset.card ? new DOMRect(...at.card, 280, 57) : new DOMRect(0, 0, 0, 0);
    });
    const brought = vi.fn();
    HTMLElement.prototype.scrollIntoView = function (this: HTMLElement, how) {
      brought(this.dataset.card ? 'card' : 'mark', how);
    };
    const onOrder = vi.fn();
    const at0 = { ...base, copy: copyOf([EDIT]), marks: { i0: mark() }, onOrder };
    const { rerender, unmount } = render(<ReviewMargin {...at0} />, { container: page.querySelector<HTMLElement>('#here') ?? page });
    const end = (): void => {
      unmount();
      page.remove();
      Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView');
    };
    return { at0, brought, onOrder, rerender, end };
  };

  it('brings a mark or card into view that is hidden to the side', () => {
    const { at0, brought, rerender, end } = desk({ mark: [-200, 100], card: [600, 100] });
    rerender(<ReviewMargin {...at0} active={{ id: 'i0', from: 'mark', n: 1 }} />);
    frame();
    rerender(<ReviewMargin {...at0} active={{ id: 'i0', from: 'card', n: 2 }} />);
    frame();
    // (up and down it is in view already, and stays where it is)
    expect(brought.mock.calls).toEqual([
      ['card', { block: 'nearest', inline: 'nearest' }],
      ['mark', { block: 'nearest', inline: 'nearest' }],
    ]);
    end();
  });

  it('scrolls up or down to a hidden mark, and not to one in view', () => {
    const { at0, brought, rerender, end } = desk({ mark: [100, 900], card: [210, 100] });
    rerender(<ReviewMargin {...at0} active={{ id: 'i0', from: 'mark', n: 1 }} />);
    frame();
    expect(brought).not.toHaveBeenCalled();
    rerender(<ReviewMargin {...at0} active={{ id: 'i0', from: 'card', n: 2 }} />);
    frame();
    expect(brought.mock.calls).toEqual([['mark', { block: 'center', inline: 'nearest' }]]);
    end();
  });

  it('places the cards once a frame, whatever changed, and scrolls after that', async () => {
    const { at0, brought, onOrder, rerender, end } = desk({ mark: [100, 100], card: [600, 100] });
    rerender(<ReviewMargin {...at0} marks={{ i0: mark({ size: 13 }) }} />);
    rerender(<ReviewMargin {...at0} lost={new Set(['i0'])} />);
    // a new list of cards in the same commit as the pick: what waits is not lost
    rerender(<ReviewMargin {...at0} copy={copyOf([EDIT, COMMENT])} active={{ id: 'i0', from: 'mark', n: 1 }} />);
    document.querySelector('.sheet p')?.append('typed');
    await act(async () => undefined); // (the observer of the text has its say)
    expect(onOrder).not.toHaveBeenCalled();
    expect(brought).not.toHaveBeenCalled();
    expect(waiting.size).toBe(1);
    frame();
    expect(onOrder).toHaveBeenCalledTimes(1);
    expect(brought).toHaveBeenCalledTimes(1);
    expect(onOrder.mock.invocationCallOrder[0]).toBeLessThan(brought.mock.invocationCallOrder[0] ?? 0);
    end();
    expect(waiting.size).toBe(0);
  });
});

describe('the review bar', () => {
  const bar = (copy: ReturnedCopy, onAcceptAll = vi.fn()): JSX.Element => (
    <ReviewBar n={1} copy={copy} busy={false} error={null} said="" showDecided={false} onShowDecided={wait} onStep={wait} onAcceptAll={onAcceptAll} onClose={wait} />
  );
  it('test_bar_lists_repeats', () => {
    const { rerender } = render(bar(copyOf([EDIT], {}, [{ unit: 'p1', text: 'in both states.' }, { unit: 'p2', text: 'of auditory cortex.' }])));
    expect(screen.queryByText(/in both states\./)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Repeats 2' }));
    expect(screen.getByText(/in both states\./)).toBeTruthy();
    expect(screen.getByText(/of auditory cortex\./)).toBeTruthy();
    rerender(bar(copyOf([EDIT])));
    expect(screen.queryByRole('button', { name: /Repeats/ })).toBeNull();
  });
  it('accepts all after a second click', () => {
    const onAcceptAll = vi.fn();
    render(bar(copyOf([EDIT, COMMENT, item('i2', 'edit')]), onAcceptAll));
    fireEvent.click(screen.getByRole('button', { name: 'Accept all 2 tracked' }));
    expect(onAcceptAll).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Yes, accept 2' }));
    expect(onAcceptAll).toHaveBeenCalledTimes(1);
  });
});

const row: RoundRow = { n: 1, sent: '', note: '', file: 'sent.docx', tracked: false, returned: [], open: 0, shared: '' };
const wrapped = ({ children }: { children: ReactNode }): JSX.Element => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
);

describe('opening a returned copy', () => {
  it('test_upload_opens_the_review', async () => {
    vi.spyOn(documentsApi, 'rounds').mockResolvedValue([row]);
    vi.spyOn(documentsApi, 'returned').mockResolvedValue({ n: 1, sent: '', note: '', file: 'sent.docx', tracked: false, returned: [copyOf([EDIT])] });
    const onOpen = vi.fn();
    render(<ReviewPanel wiki="w" doc="d" canSend canTrack beforeAct={() => Promise.resolve()} onOpen={onOpen} />, { wrapper: wrapped });
    const input = screen.getByLabelText<HTMLInputElement>('A reviewed Word file');
    await waitFor(() => expect(input.disabled).toBe(false));
    fireEvent.change(input, { target: { files: [new File(['x'], 'back.docx')] } });
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(onOpen.mock.calls[0]).toEqual([1, 0]);
  });
});

describe('an open review', () => {
  /** the review of a copy with one edit and one comment, opened, and what is done to the draft, in order */
  const start = async (answer: Partial<Decided> = {}) => {
    const log: string[] = [];
    const decisions: ReturnedCopy['decisions'] = {};
    const live = { stamp: 's1', saved: true };
    const editor = {
      current: {
        marks: { show: (drawn) => (log.push(`show ${drawn.map((d) => d.id).join(' ')}`), []), drop: (ids) => void log.push(`drop ${ids.join(' ')}`), activate: wait },
      } as Partial<RichEditorHandle>,
    } as RefObject<RichEditorHandle | null>;
    vi.spyOn(documentsApi, 'round').mockImplementation(async () => ({ n: 1, sent: '', note: '', file: '', tracked: false, returned: [copyOf([EDIT, COMMENT], { ...decisions })] }));
    const marks = vi.spyOn(documentsApi, 'marks').mockImplementation(async () => ({ stamp: live.stamp, marks: { i0: mark(), i1: mark() } }));
    vi.spyOn(documentsApi, 'rounds').mockResolvedValue([row]);
    vi.spyOn(documentsApi, 'decide').mockImplementation(async (_w, _d, _n, _r, id, decision) => {
      log.push(`${decision} ${id}`);
      const outcome = answer.outcome ?? ({ accept: 'accepted', reject: 'rejected', resolve: 'resolved', reopen: '' } as const)[decision];
      if (outcome) decisions[id] = decided(outcome);
      else delete decisions[id];
      return { item: id, outcome, why: '', stamp: 's2', html: 'new', ...answer };
    });
    const hook = renderHook(
      (now: { stamp: string; saved: boolean }) =>
        useReview({
          wiki: 'w',
          doc: 'd',
          editor,
          ...now,
          onDisk: (stamp) => live.saved && live.stamp === stamp,
          draft: { hold: wait, settle: async () => true, adopt: (html, stamp) => void (log.push(`adopt ${html}`), (live.stamp = stamp)) },
        }),
      { wrapper: wrapped, initialProps: { ...live } },
    );
    act(() => hook.result.current.open(1, 0));
    await waitFor(() => expect(log).toContain('show i0 i1'));
    log.length = 0;
    return { log, live, hook, marks };
  };

  it('takes an accepted mark away before the new text comes in', async () => {
    const { log, hook } = await start();
    await act(() => hook.result.current.decide('i0', 'accept'));
    expect(log.slice(0, 3)).toEqual(['accept i0', 'drop i0', 'adopt new']);
    await waitFor(() => expect(hook.result.current.copy?.decisions.i0?.outcome).toBe('accepted'));
    log.length = 0;
    await act(() => hook.result.current.decide('i0', 'reopen'));
    expect(log.slice(0, 2)).toEqual(['reopen i0', 'adopt new']);
  });

  it('leaves the draft alone on reject and resolve', async () => {
    const { log, hook } = await start();
    await act(() => hook.result.current.decide('i1', 'resolve'));
    expect(log.slice(0, 2)).toEqual(['resolve i1', 'drop i1']);
    expect(log.some((line) => line.startsWith('adopt'))).toBe(false);
  });

  it('draws only on the saved text the marks were made for', async () => {
    const { log, live, hook, marks } = await start();
    live.saved = false;
    hook.rerender({ stamp: 's1', saved: false });
    live.stamp = 's2';
    marks.mockClear();
    hook.rerender({ stamp: 's2', saved: false });
    await waitFor(() => expect(marks).toHaveBeenCalledTimes(1));
    await act(async () => undefined);
    expect(log).toEqual([]);
    live.saved = true;
    hook.rerender({ stamp: 's2', saved: true });
    await waitFor(() => expect(log).toEqual(['show i0 i1']));
  });

  it('opens the card of a change that is left to apply by hand', async () => {
    const { hook } = await start({ outcome: 'by hand', why: 'inside a citation' });
    await act(() => hook.result.current.decide('i0', 'accept'));
    expect(hook.result.current.active?.id).toBe('i0');
  });

  it('shows why a decision was refused', async () => {
    const { log, hook } = await start();
    vi.spyOn(documentsApi, 'decide').mockRejectedValue(new Error('already accepted'));
    await act(() => hook.result.current.decide('i0', 'accept'));
    expect(hook.result.current.error).toEqual(new Error('already accepted'));
    expect(hook.result.current.busy).toBe(false);
    expect(log.some((line) => line.startsWith('adopt') || line.startsWith('drop'))).toBe(false);
  });

  it('goes from one open item to the next in the order of the text', async () => {
    const { hook } = await start();
    act(() => hook.result.current.setOrder(['i1', 'i0']));
    const steps: (string | undefined)[] = [];
    for (const by of [1, 1, 1, -1] as const) {
      act(() => hook.result.current.step(by));
      steps.push(hook.result.current.active?.id);
    }
    expect(steps).toEqual(['i1', 'i0', 'i1', 'i0']);
  });
});

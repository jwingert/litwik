import { Check, X } from 'lucide-react';
import { type JSX, useEffect, useLayoutEffect, useRef } from 'react';

import type { Decision, Mark, ReturnedCopy, ReviewItem } from '../documentsApi';
import { isOpen, isUntracked, kindLabel, stack, withNoteMarks } from '../lib/review';
import type { Active } from './useReview';

interface Props {
  copy: ReturnedCopy;
  marks: Record<string, Mark>;
  /** undecided items that could not be drawn */
  lost: ReadonlySet<string>;
  active: Active | null;
  /** the decided items have a card too */
  showDecided: boolean;
  busy: boolean;
  onPick: (id: string) => void;
  onDecide: (id: string, decision: Decision) => void;
  /** every item in the order of the text */
  onOrder: (ids: string[]) => void;
}

/** the space between two cards, in CSS pixels */
const GAP = 8;

/** Scroll to an element when it is not wholly in view. */
function bring(el: Element, desk: Element): void {
  const [is, seen] = [el.getBoundingClientRect(), desk.getBoundingClientRect()];
  if (is.top >= seen.top && is.bottom <= seen.bottom) return;
  el.scrollIntoView({ block: is.height < seen.height ? 'center' : 'start', inline: 'nearest' });
}

/** The cards of a returned copy's edits and comments, each beside its place in the text. */
export function ReviewMargin({ copy, marks, lost, active, showDecided, busy, onPick, onDecide, onOrder }: Props): JSX.Element {
  const column = useRef<HTMLDivElement>(null);
  const shown = copy.items.filter((item) => showDecided || isOpen(copy, item));

  /** Where an item is on the sheet: its first mark, else its block. */
  const places = (): Map<string, Element> => {
    const first = new Map<string, Element>();
    column.current
      ?.closest('.desk')
      ?.querySelectorAll<HTMLElement>('.sheet [data-review], .sheet [data-id]')
      .forEach((el) => {
        for (const key of [el.dataset.review && `mark ${el.dataset.review}`, el.dataset.id && `block ${el.dataset.id}`]) if (key && !first.has(key)) first.set(key, el);
      });
    const out = new Map<string, Element>();
    for (const { id } of copy.items) {
      const el = first.get(`mark ${id}`) ?? first.get(`block ${marks[id]?.block ?? ''}`);
      if (el) out.set(id, el);
    }
    return out;
  };

  /** Put each card where it belongs. (Written on the elements: this runs as often as the text moves.) */
  const layout = (): void => {
    const box = column.current;
    if (!box) return;
    const at = places();
    // in the order of the text, those with no place first; one element's items stay as the copy has them
    const order = copy.items
      .map((item) => item.id)
      .sort((a, b) => {
        const [x, y] = [at.get(a), at.get(b)];
        if (!x || !y || x === y) return Number(Boolean(x)) - Number(Boolean(y));
        return x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1;
      });
    onOrder(order);
    const cards = new Map([...box.querySelectorAll<HTMLElement>('[data-card]')].map((el) => [el.dataset.card ?? '', el]));
    const zero = box.getBoundingClientRect().top;
    const list = order.flatMap((id) => {
      const card = cards.get(id);
      const place = at.get(id);
      return card ? [{ id, top: place ? place.getBoundingClientRect().top - zero : 0, height: card.offsetHeight }] : [];
    });
    const tops = stack(list, active?.id ?? null, GAP);
    for (const { id } of list) cards.get(id)?.style.setProperty('top', `${tops[id] ?? 0}px`);
    box.style.height = `${Math.max(0, ...list.map(({ id, height }) => (tops[id] ?? 0) + height))}px`;
  };
  const latest = useRef(layout);
  latest.current = layout;

  // the cards changed: placed before they are seen
  useLayoutEffect(() => latest.current(), [copy, marks, lost, active, showDecided]);

  // the text, the marks, the zoom, the pages or a card's height changed: placed again at the next frame
  const ids = shown.map((item) => item.id).join(' ');
  useEffect(() => {
    const box = column.current;
    const sheet = box?.closest('.desk')?.querySelector('.sheet');
    let frame = 0;
    const soon = (): void => {
      frame ||= requestAnimationFrame(() => {
        frame = 0;
        latest.current();
      });
    };
    const text = new MutationObserver(soon);
    const sizes = new ResizeObserver(soon);
    if (sheet) {
      text.observe(sheet, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['style', 'class', 'data-review'] });
      for (const el of [sheet, ...sheet.children]) sizes.observe(el);
    }
    for (const card of box?.children ?? []) sizes.observe(card);
    return () => {
      cancelAnimationFrame(frame);
      text.disconnect();
      sizes.disconnect();
    };
  }, [ids]);

  // the item in hand is brought into view: its mark when the card was picked, its card when the mark was
  useLayoutEffect(() => {
    const desk = column.current?.closest('.desk');
    if (!active || !desk) return;
    const card = column.current?.querySelector(`[data-card="${active.id}"]`);
    const el = active.from === 'card' ? (places().get(active.id) ?? card) : card;
    if (el) bring(el, desk);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  return (
    <div className="margin" ref={column} aria-label="Edits and comments">
      {shown.map((item) => (
        <Card key={item.id} item={item} copy={copy} mark={marks[item.id]} lost={lost.has(item.id)} active={active?.id === item.id} busy={busy} onPick={onPick} onDecide={onDecide} />
      ))}
    </div>
  );
}

interface Action {
  label: string;
  decision: Decision;
}

/** What can be done with an item as it stands. */
function actionsOf(item: ReviewItem, copy: ReturnedCopy): Action[] {
  const decision = copy.decisions[item.id];
  const reject: Action = { label: 'Reject', decision: 'reject' };
  switch (decision?.outcome) {
    case undefined:
      return item.kind === 'comment' ? [{ label: 'Resolve', decision: 'resolve' }] : [{ label: 'Accept', decision: 'accept' }, reject];
    case 'by hand':
      return [{ label: 'Done by hand', decision: 'resolve' }, reject];
    case 'in part':
      return [{ label: 'Done by hand', decision: 'resolve' }];
    case 'accepted':
      return item.kind === 'edit' || item.kind === 'added' ? [{ label: 'Undo', decision: 'reopen' }] : [];
    default:
      return decision?.applied ? [] : [{ label: 'Reopen', decision: 'reopen' }];
  }
}

function Card({ item, copy, mark, lost, active, busy, onPick, onDecide }: { item: ReviewItem; copy: ReturnedCopy; mark: Mark | undefined; lost: boolean; active: boolean; busy: boolean; onPick: (id: string) => void; onDecide: (id: string, decision: Decision) => void }): JSX.Element {
  const decision = copy.decisions[item.id];
  const done = !isOpen(copy, item);
  const open = active && !done;
  const untracked = isUntracked(item);
  const noPlace = !decision && (lost || Boolean(mark?.why));
  const why = decision ? decision.why : mark?.why || (lost ? 'not found in the draft' : '');
  const removes = item.kind === 'removed' || (item.kind === 'edit' && Boolean(item.diff?.length) && !item.diff?.some((run) => run.op === 'ins'));
  const tone = untracked || noPlace || decision ? 'warn' : item.kind === 'comment' ? 'comment' : removes ? 'del' : 'ins';
  const actions = actionsOf(item, copy).map(({ label, decision: next }) => (
    <button
      type="button"
      key={label}
      className={open || done ? `btn small${open && next !== 'reject' ? ' primary' : ''}` : `margin__do ${next === 'reject' ? 'no' : 'yes'}`}
      {...(open || done ? {} : { title: label, 'aria-label': label })}
      disabled={busy}
      onMouseDown={(e) => e.preventDefault()} // (the cursor stays in the text)
      onClick={(e) => {
        e.stopPropagation();
        onDecide(item.id, next);
      }}
    >
      {open || done ? label : next === 'reject' ? <X size={14} /> : <Check size={14} />}
    </button>
  ));
  const label = kindLabel(item);
  return (
    <div
      className={`margin__card margin__card--${tone}${open ? ' open' : ''}${done ? ' done' : ''}`}
      data-card={item.id}
      role="group"
      aria-label={label}
      aria-current={active}
      tabIndex={0}
      title={done && why ? why : undefined}
      onClick={() => onPick(item.id)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && e.target === e.currentTarget) onPick(item.id);
      }}
    >
      <div className="margin__head">
        <b title={label}>{label}</b>
        <span className="margin__who">{[item.author, open ? item.date : ''].filter(Boolean).join(' · ')}</span>
        {untracked ? <span className="badge warn">Not tracked</span> : null}
        {noPlace ? <span className="badge warn">No place</span> : null}
        {decision ? <span className={`badge ${done ? (decision.outcome === 'rejected' ? '' : 'ok') : 'warn'}`}>{decision.outcome}</span> : null}
        {open ? null : actions}
      </div>
      {done ? null : (
        <div className="margin__body">
          <Body item={item} />
          {why ? <span className="margin__why">{why}</span> : null}
        </div>
      )}
      {open ? <div className="margin__actions">{actions}</div> : null}
    </div>
  );
}

function Body({ item }: { item: ReviewItem }): JSX.Element {
  if (item.kind === 'comment') return <span className="margin__comment">{item.text}</span>;
  if (item.kind === 'equation' && item.index == null) return <span>Equations added or removed</span>;
  return (
    <span className="diff">
      {item.kind === 'equation' ? (
        <>
          <del>
            <code>{item.sent ?? 'not found'}</code>
          </del>
          <ins>
            <code>{item.revised ?? 'not readable'}</code>
          </ins>
        </>
      ) : item.kind === 'added' ? (
        <ins>
          <Words text={item.text ?? ''} />
        </ins>
      ) : item.kind === 'removed' ? (
        <del>
          <Words text={item.sent ?? ''} />
        </del>
      ) : (
        (item.diff ?? []).map((run, i) =>
          run.op === 'same' ? (
            <span key={i}> … </span>
          ) : run.op === 'del' ? (
            <del key={i}>
              <Words text={run.text} />
            </del>
          ) : (
            <ins key={i}>
              <Words text={run.text} />
            </ins>
          ),
        )
      )}
    </span>
  );
}

/** A review item's text, with a small mark where a footnote's number stands. */
function Words({ text }: { text: string }): JSX.Element {
  return (
    <>
      {withNoteMarks(text).map((piece, i) =>
        piece === null ? (
          <sup key={i} className="notemark" title="A footnote's number">
            note
          </sup>
        ) : (
          piece
        ),
      )}
    </>
  );
}

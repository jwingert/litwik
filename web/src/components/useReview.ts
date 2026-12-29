import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type RefObject, useCallback, useEffect, useRef, useState } from 'react';

import { type Decided, type Decision, documentsApi, type Mark, type ReturnedCopy } from '../documentsApi';
import type { DrawnMark } from '../editor/reviewmarks';
import { acceptable, isOpen, isUntracked, type TakeIn, takeIn, unfinished } from '../lib/review';
import type { RichEditorHandle } from './RichEditor';

/** The item in hand. `from`: where it was picked, so that the other side is brought into view; `n` counts the picks. */
export interface Active {
  id: string;
  from: 'card' | 'mark';
  n: number;
}

interface Options {
  wiki: string;
  doc: string;
  editor: RefObject<RichEditorHandle | null>;
  /** the stamp of the draft as last saved, and whether that is what is on screen */
  stamp: string;
  saved: boolean;
  /** the same, asked at this moment: the text on screen is the saved draft with this stamp */
  onDisk: (stamp: string) => boolean;
  /** the open document's side of taking a change into the draft */
  draft: Omit<TakeIn, 'decide'>;
}

export interface Review {
  /** the returned copy that is open: its round, and its place among the copies of that round */
  at: { n: number; returned: number } | null;
  copy: ReturnedCopy | undefined;
  /** where each item is in the draft; empty until the service has said it */
  marks: Record<string, Mark>;
  /** undecided items that could not be drawn */
  lost: ReadonlySet<string>;
  active: Active | null;
  busy: boolean;
  error: unknown;
  /** what the service said about the last decision that went through */
  said: string;
  showDecided: boolean;
  setShowDecided: (on: boolean) => void;
  open: (n: number, returned: number) => void;
  close: () => void;
  pick: (id: string, from: Active['from']) => void;
  /** go to the next open item in the text, or the one before; round again at the end */
  step: (by: 1 | -1) => void;
  /** every item in the order of the text, as the margin finds it */
  setOrder: (ids: string[]) => void;
  decide: (id: string, decision: Decision) => Promise<void>;
  acceptAll: () => Promise<void>;
}

const NONE: ReadonlySet<string> = new Set();

/** The review of one returned copy over the open draft: what is drawn, the item in hand, and the decisions. */
export function useReview({ wiki, doc, editor, stamp, saved, onDisk, draft }: Options): Review {
  const queryClient = useQueryClient();
  const [at, setAt] = useState<Review['at']>(null);
  const [placed, setPlaced] = useState<{ at: Review['at']; stamp: string; marks: Record<string, Mark> } | null>(null);
  const [lost, setLost] = useState(NONE);
  const [active, setActive] = useState<Active | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [unread, setUnread] = useState<unknown>(null); // why the places could not be read
  const [said, setSaid] = useState('');
  const [showDecided, setShowDecided] = useState(false);
  const order = useRef<string[]>([]);
  const working = useRef(false);
  const now = useRef(at); // the copy open at this moment, for a decision that ends after another was opened
  now.current = at;
  const asDrawn = useRef(onDisk);
  asDrawn.current = onDisk;

  const round = useQuery({ queryKey: ['round', wiki, doc, at?.n], queryFn: () => documentsApi.round(wiki, doc, at?.n ?? 0), enabled: at !== null, staleTime: 0 });
  const copy = at ? round.data?.returned[at.returned] : undefined;

  const show = useCallback((next: Review['at']): void => {
    setAt(next);
    setPlaced(null);
    setLost(NONE);
    setActive(null);
    setError(null);
    setUnread(null);
    setSaid('');
    setShowDecided(false);
    order.current = [];
    editor.current?.marks.show([]);
    editor.current?.marks.activate(null);
  }, [editor]);
  const open = useCallback((n: number, returned: number): void => show({ n, returned }), [show]);
  const close = useCallback((): void => show(null), [show]);

  // where the items are: asked for the draft as saved, and again when an item is decided or opened again (the service
  // gives a decided item no place to draw)
  const settled = copy ? Object.keys(copy.decisions).sort().join(' ') : null;
  useEffect(() => {
    if (!at || settled === null) return undefined;
    let wanted = true;
    documentsApi.marks(wiki, doc, at.n, at.returned).then(
      (got) => {
        if (!wanted) return;
        setPlaced({ at, ...got });
        setUnread(null);
      },
      (e: unknown) => wanted && setUnread(e),
    );
    return () => {
      wanted = false;
    };
  }, [wiki, doc, at, stamp, settled]);

  // They are drawn on the very text they were made for. With anything typed since, what is drawn stays and moves with
  // the typing, until the text is saved and the places are asked for again.
  const activeId = active?.id ?? null;
  useEffect(() => {
    if (!copy || !placed || placed.at !== at || placed.stamp !== stamp || !saved || !asDrawn.current(stamp)) return;
    const drawn: DrawnMark[] = [];
    for (const item of copy.items) {
      const mark = placed.marks[item.id];
      if (mark && !copy.decisions[item.id]) drawn.push({ id: item.id, kind: item.kind, untracked: isUntracked(item), mark, text: item.text ?? '' });
    }
    setLost(new Set(editor.current?.marks.show(drawn)));
  }, [editor, copy, placed, at, stamp, saved]);
  useEffect(() => {
    editor.current?.marks.activate(activeId);
  }, [editor, activeId, lost]); // (`lost`: drawn anew, also an item whose mark was taken away while it was active)

  const pick = useCallback((id: string, from: Active['from']): void => setActive((was) => ({ id, from, n: (was?.n ?? 0) + 1 })), []);
  const setOrder = useCallback((ids: string[]): void => {
    order.current = ids;
  }, []);
  const step = (by: 1 | -1): void => {
    if (!copy) return;
    // (the item in hand may be decided by now: the way goes on from where it was)
    const ids = order.current.filter((id) => id === activeId || isOpen(copy, { id }));
    const from = activeId === null ? -1 : ids.indexOf(activeId);
    const next = ids[from < 0 ? (by > 0 ? 0 : ids.length - 1) : (from + by + ids.length) % ids.length];
    if (next !== undefined) pick(next, 'card');
  };

  const act = async (ids: string[], decision: Decision): Promise<void> => {
    if (!at || !copy || working.current) return;
    working.current = true;
    setBusy(true);
    setError(null);
    setSaid('');
    const done: Decided[] = [];
    const one = async (id: string): Promise<Decided> => {
      const answer = await documentsApi.decide(wiki, doc, at.n, at.returned, id, decision);
      done.push(answer);
      return answer;
    };
    const drop = (): void => {
      if (decision !== 'reopen' && now.current === at) editor.current?.marks.drop(done.map((d) => d.item));
    };
    try {
      if (decision === 'accept' || (decision === 'reopen' && ids.some((id) => copy.decisions[id]?.outcome === 'accepted'))) {
        await takeIn(ids, {
          ...draft,
          decide: one,
          adopt: (html, next) => {
            drop();
            draft.adopt(html, next);
          },
        });
      } else {
        for (const id of ids) await one(id);
        drop();
      }
    } catch (e) {
      setError(e);
    } finally {
      const [first] = done;
      if (ids.length === 1 && first && unfinished(first.outcome) && now.current === at) pick(first.item, 'mark'); // (its card says what is left)
      setSaid([...new Set(done.filter((d) => d.why && !unfinished(d.outcome)).map((d) => d.why))].join('; '));
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['rounds', wiki, doc] }), queryClient.invalidateQueries({ queryKey: ['round', wiki, doc] })]);
      working.current = false;
      setBusy(false);
    }
  };

  return {
    at,
    copy,
    marks: placed && placed.at === at ? placed.marks : {},
    lost,
    active,
    busy,
    error: error ?? round.error ?? unread,
    said,
    showDecided,
    setShowDecided,
    open,
    close,
    pick,
    step,
    setOrder,
    decide: (id, decision) => act([id], decision),
    acceptAll: () => act(copy ? acceptable(copy).map((item) => item.id) : [], 'accept'),
  };
}

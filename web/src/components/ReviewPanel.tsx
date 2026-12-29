import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { type JSX, useEffect, useState } from 'react';

import { type Decided, type Decision, documentsApi, type ReturnedCopy, type ReviewItem, type SentRound, type SharedCheck, type SharedRound } from '../documentsApi';
import { acceptable, anchorText, findable, isOpen, kindLabel, openCount, summary, type TakeIn, takeIn, unfinished, withNoteMarks } from '../lib/review';
import { plural } from '../lib/text';
import { Empty, ErrorNote, Spinner } from './common';

interface Props {
  wiki: string;
  doc: string;
  /** Pandoc is there to write the Word file */
  canSend: boolean;
  /** Word is there to compare two rounds */
  canTrack: boolean;
  /** save what is typed and not saved yet, so the copy to share has the text on screen */
  beforeAct: () => Promise<void>;
  /** the open document's side of taking a change into the draft */
  draft: Omit<TakeIn, 'decide'>;
  /** select this text in the editor; false when it is not found */
  onReveal: (text: string) => boolean;
}

/** Rounds of review in Word: write the file to send, take in the copies that come back, decide on each change. */
export function ReviewPanel({ wiki, doc, canSend, canTrack, beforeAct, draft, onReveal }: Props): JSX.Element {
  const queryClient = useQueryClient();
  const rounds = useQuery({ queryKey: ['rounds', wiki, doc], queryFn: () => documentsApi.rounds(wiki, doc), staleTime: 0 });
  const [note, setNote] = useState('');
  const [tracked, setTracked] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [sent, setSent] = useState<SentRound | null>(null);
  const [picked, setPicked] = useState<{ n: number; k: number } | null>(null);
  const [checked, setChecked] = useState<SharedCheck | null>(null);

  const list = rounds.data ?? [];
  const latest = list.length ? list[list.length - 1] : undefined;
  const anyShared = list.some((r) => r.shared !== '');
  // open on the copy that still has something to decide, the most recent first
  const chosen =
    picked ??
    [...list]
      .reverse()
      .flatMap((r) => r.returned.map((c, k) => ({ n: r.n, k, open: c.open })))
      .sort((a, b) => Number(b.open > 0) - Number(a.open > 0))[0] ??
    null;
  const round = useQuery({
    queryKey: ['round', wiki, doc, chosen?.n],
    queryFn: () => documentsApi.round(wiki, doc, chosen?.n ?? 0),
    enabled: chosen !== null,
    staleTime: 0,
  });
  const copy = chosen ? round.data?.returned[chosen.k] : undefined;

  const reload = async (): Promise<void> => {
    await Promise.all([queryClient.invalidateQueries({ queryKey: ['rounds', wiki, doc] }), queryClient.invalidateQueries({ queryKey: ['round', wiki, doc] })]);
  };

  const run = async (label: string, work: () => Promise<void>): Promise<void> => {
    setBusy(label);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy('');
    }
  };

  const send = (): Promise<void> =>
    run('send', async () => {
      await beforeAct();
      const made = await documentsApi.sendRound(wiki, doc, note.trim(), tracked && list.length > 0);
      setSent(made);
      setNote('');
      const link = document.createElement('a');
      link.href = made.url;
      link.download = '';
      link.click();
      await reload();
    });

  const upload = (file: File | undefined): void => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () =>
      void run('upload', async () => {
        const state = await documentsApi.returned(wiki, doc, file.name, String(reader.result).split(',')[1] ?? '');
        setPicked({ n: state.n, k: state.returned.length - 1 });
        await reload();
      });
    reader.onerror = () => setError(new Error(`${file.name} could not be read.`));
    reader.readAsDataURL(file);
  };

  const checkShared = (): Promise<void> =>
    run('shared', async () => {
      const result = await documentsApi.checkShared(wiki, doc);
      setChecked(result);
      await reload();
      const taken = result.rounds.filter((r) => r.state === 'taken');
      const last = taken[taken.length - 1];
      if (last && last.state === 'taken') setPicked({ n: last.n, k: last.returned });
    });

  const reveal = (text: string): boolean => findable(text).some((t) => onReveal(t));

  /** Decide on items of the chosen copy. Accept and Reopen can change the draft, so they go through takeIn. */
  const decide = async (items: ReviewItem[], decision: Decision): Promise<void> => {
    if (!chosen) return;
    const one = (id: string): Promise<Decided> => documentsApi.decide(wiki, doc, chosen.n, chosen.k, id, decision);
    const ids = items.map((item) => item.id);
    try {
      if (decision === 'accept' || decision === 'reopen') await takeIn(ids, { ...draft, decide: one });
      else for (const id of ids) await one(id);
    } finally {
      await reload(); // (also after an error part way: the items before it are decided)
    }
  };

  const one = (item: ReviewItem, decision: Decision): Promise<void> => run(item.id, () => decide([item], decision));
  const all = (items: ReviewItem[]): Promise<void> => run('all', () => decide(items, 'accept'));

  return (
    <div className="panel">
      <h4>Make a copy to share</h4>
      <div className="review__send">
        <input className="input" placeholder="A note for yourself: who it goes to" value={note} onChange={(e) => setNote(e.target.value)} aria-label="Note for this round" />
        {latest ? (
          <label className="small" title={canTrack ? '' : 'Needs Microsoft Word on this machine'}>
            <input type="checkbox" checked={tracked && canTrack} disabled={!canTrack} onChange={(e) => setTracked(e.target.checked)} /> Show what changed since round{' '}
            {latest.n} as tracked changes
          </label>
        ) : null}
        <button type="button" className="btn primary" disabled={!canSend || busy !== ''} onClick={() => void send()}>
          <Download size={14} /> {busy === 'send' ? 'Writing the copy' : `Make a Word copy (round ${(latest?.n ?? 0) + 1})`}
        </button>
      </div>
      {!canSend ? <p className="flag small">Writing the Word file needs Pandoc, which was not found on this machine.</p> : null}
      {sent ? (
        <div className="review__made small" role="status">
          <b>Copy made · round {sent.n}</b>
          <span>
            Downloaded, and kept at <code>{sent.shared || sent.path}</code>
          </span>
          <span>Not sent yet: email the file, or sync that folder.</span>
          {sent.warnings.length ? (
            <span className="flag">
              {plural(sent.warnings.length, 'warning')}: {sent.warnings.slice(0, 2).join(' ')}
            </span>
          ) : null}
        </div>
      ) : (
        <p className="muted small">
          A Word file to edit with tracked changes and comments.
        </p>
      )}

      <h4>Bring changes back</h4>
      <p style={{ margin: '0 16px 6px' }}>
        <input
          type="file"
          accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          aria-label="A reviewed Word file"
          disabled={list.length === 0 || busy !== ''}
          onChange={(e) => {
            upload(e.target.files?.[0]);
            e.target.value = '';
          }}
        />{' '}
        <button type="button" className="btn small" disabled={busy !== '' || !anyShared} onClick={() => void checkShared()}>
          Check shared copy
        </button>
      </p>
      {list.length === 0 ? <p className="muted small">Make a copy to share first.</p> : null}
      {busy === 'upload' ? <Spinner label="Reading the file" /> : null}
      {busy === 'shared' ? <Spinner label="Checking the shared copy" /> : null}
      {checked && checked.rounds.length ? (
        <div className="small" style={{ margin: '0 16px 6px' }}>
          {checked.rounds.map((r) => (
            <div key={r.n}>
              Round {r.n}: {sharedLine(r)}
            </div>
          ))}
        </div>
      ) : null}
      {error ? <ErrorNote error={error} /> : null}

      {rounds.isLoading ? <Spinner /> : null}
      {list.length ? <h4>Rounds</h4> : null}
      {[...list].reverse().map((r) => (
        <div className="review__round" key={r.n}>
          <div className="review__roundhead">
            <span>
              <b>Round {r.n}</b> <span className="muted">· {r.sent}</span>
              {r.tracked ? <span className="badge accent">tracked</span> : null}
            </span>
            <a className="small" href={documentsApi.roundUrl(wiki, doc, r)} download>
              Download
            </a>
          </div>
          {r.note ? <div className="muted small">{r.note}</div> : null}
          {r.returned.length === 0 ? <div className="muted small">Nothing back yet.</div> : null}
          {r.returned.map((c, k) => (
            <button type="button" className="review__copy" key={k} aria-pressed={chosen?.n === r.n && chosen.k === k} onClick={() => setPicked({ n: r.n, k })}>
              <span className="review__copyname">{c.name}</span>
              <span className={`badge ${c.open ? 'warn' : 'ok'}`}>{c.open ? `${c.open} of ${c.items} open` : c.items ? 'done' : 'no changes'}</span>
            </button>
          ))}
        </div>
      ))}

      {chosen && round.isLoading ? <Spinner /> : null}
      {copy && chosen ? <Copy key={`${chosen.n}-${chosen.k}`} n={chosen.n} copy={copy} busy={busy} onDecide={one} onAll={all} onReveal={reveal} /> : null}
    </div>
  );
}

/** What a check of the shared copy found for one round, in words. */
function sharedLine(r: SharedRound): string {
  switch (r.state) {
    case 'taken':
      return `taken in, ${r.items} items`;
    case 'unchanged':
      return 'no change since it was sent';
    case 'seen':
      return 'already taken in';
    case 'missing':
      return `not found at ${r.file}`;
    case 'unreadable':
      return `could not be read: ${r.why}`;
  }
}

function Copy({ n, copy, busy, onDecide, onAll, onReveal }: { n: number; copy: ReturnedCopy; busy: string; onDecide: (item: ReviewItem, decision: Decision) => Promise<void>; onAll: (items: ReviewItem[]) => Promise<void>; onReveal: (text: string) => boolean }): JSX.Element {
  const [sure, setSure] = useState(false);
  const [openOnly, setOpenOnly] = useState(true);
  const waiting = acceptable(copy);
  const open = openCount(copy);
  useEffect(() => {
    if (!sure) return;
    const timer = window.setTimeout(() => setSure(false), 4000);
    return () => window.clearTimeout(timer);
  }, [sure]);
  const shown = copy.items.filter((item) => !openOnly || isOpen(copy, item));
  return (
    <>
      <h4>
        {copy.name} · round {n}
      </h4>
      <p className="small">
        {summary(copy)}; {open ? `${open} still open` : 'all decided'}. Received {copy.received}.
      </p>
      <div className="review__actions" style={{ margin: '0 16px 8px' }}>
        {waiting.length > 1 ? (
          <button
            type="button"
            className="btn small"
            disabled={busy !== ''}
            onClick={() => {
              if (!sure) return setSure(true);
              setSure(false);
              void onAll(waiting);
            }}
          >
            {busy === 'all' ? 'Accepting' : sure ? `Yes, accept ${waiting.length} changes` : `Accept all ${waiting.length} changes`}
          </button>
        ) : null}
        {copy.items.length > 0 ? (
          <label className="small">
            <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} /> Only what is open
          </label>
        ) : null}
      </div>
      {copy.items.length === 0 ? <Empty>This copy has no tracked changes, edits or comments.</Empty> : null}
      {copy.items.length > 0 && shown.length === 0 ? <Empty>Everything in this copy is decided.</Empty> : null}
      {shown.map((item) => (
        <Item key={item.id} item={item} copy={copy} busy={busy} onDecide={onDecide} onReveal={onReveal} />
      ))}
    </>
  );
}

/** A review item's text, with a small mark where a footnote's number stands. */
function Words({ text }: { text: string }): JSX.Element {
  return (
    <>
      {withNoteMarks(text).map((piece, i) =>
        piece === null ? (
          <sup key={i} className="notemark" title="A footnote's number stands here">
            note
          </sup>
        ) : (
          piece
        ),
      )}
    </>
  );
}

function Item({ item, copy, busy, onDecide, onReveal }: { item: ReviewItem; copy: ReturnedCopy; busy: string; onDecide: (item: ReviewItem, decision: Decision) => Promise<void>; onReveal: (text: string) => boolean }): JSX.Element {
  const decision = copy.decisions[item.id];
  const [missing, setMissing] = useState(false);
  const find = (): void => setMissing(!onReveal(anchorText(item, decision?.outcome === 'accepted')) && !onReveal(item.where));
  const pending = unfinished(decision?.outcome);
  const act = (label: string, what: Decision, primary = false): JSX.Element => (
    <button type="button" className={`btn small${primary ? ' primary' : ''}`} disabled={busy !== ''} onClick={() => void onDecide(item, what)}>
      {busy === item.id ? '…' : label}
    </button>
  );
  return (
    <div className={`ref review__item${decision && !pending ? ' done' : ''}`}>
      <div className="review__itemhead">
        <span>
          <b>{kindLabel(item)}</b>
          <span className="muted">
            {item.author ? ` · ${item.author}` : ''}
            {item.date ? ` · ${item.date}` : ''}
          </span>
        </span>
        {decision ? (
          <span className={`badge ${decision.outcome === 'accepted' || decision.outcome === 'resolved' ? 'ok' : pending ? 'warn' : ''}`}>
            {decision.outcome === 'by hand' ? 'apply by hand' : decision.outcome === 'in part' ? 'applied in part' : decision.outcome}
          </span>
        ) : null}
      </div>
      {item.kind === 'edit' ? (
        <div className="diff">
          {(item.diff ?? []).map((run, i) =>
            run.op === 'same' ? (
              <span key={i}>
                <Words text={run.text} />
              </span>
            ) : run.op === 'del' ? (
              <del key={i}>
                <Words text={run.text} />
              </del>
            ) : (
              <ins key={i}>
                <Words text={run.text} />
              </ins>
            ),
          )}
        </div>
      ) : null}
      {item.kind === 'added' ? (
        <div className="diff">
          <ins>{item.text}</ins>
        </div>
      ) : null}
      {item.kind === 'removed' ? (
        <div className="diff">
          <del>
            <Words text={item.sent ?? ''} />
          </del>
        </div>
      ) : null}
      {item.kind === 'equation' ? (
        <div className="diff">
          {item.index == null ? (
            <span className="muted">Equations were added to or removed from this paragraph in Word.</span>
          ) : (
            <>
              <del>
                <code>{item.sent ?? '(not found in the draft as sent)'}</code>
              </del>{' '}
              <ins>
                <code>{item.revised ?? '(could not be read)'}</code>
              </ins>
            </>
          )}
        </div>
      ) : null}
      {item.kind === 'comment' ? (
        <>
          {item.quote ? <div className="quote">{item.quote.length > 220 ? `${item.quote.slice(0, 220)}…` : item.quote}</div> : null}
          <div className="review__comment">{item.text}</div>
        </>
      ) : null}
      {item.kind === 'added' && item.where ? <div className="muted small">After: {item.where.slice(0, 90)}…</div> : null}
      {item.kind === 'edit' && item.untracked ? <div className="muted small">Not all of this was tracked in Word; it was found by comparing with what was sent.</div> : null}
      {item.kind === 'removed' && item.tracked === false ? <div className="muted small">This paragraph is missing from the copy, without a tracked deletion.</div> : null}
      {decision?.why ? (
        <div className={pending ? 'flag' : 'muted small'}>
          {decision.outcome === 'by hand' ? `Not applied: ${decision.why}.` : decision.outcome === 'in part' ? `Applied, with something ${decision.why}.` : `Note: ${decision.why}.`}
        </div>
      ) : null}
      <div className="review__actions">
        {!decision && item.kind !== 'comment' ? (
          <>
            {act('Accept', 'accept', true)}
            {act('Reject', 'reject')}
          </>
        ) : null}
        {!decision && item.kind === 'comment' ? act('Resolve', 'resolve', true) : null}
        {pending ? (
          <>
            {act('Done by hand', 'resolve', true)}
            {decision?.outcome === 'by hand' ? act('Reject', 'reject') : null}
          </>
        ) : null}
        {decision && (decision.outcome === 'rejected' || decision.outcome === 'resolved') ? act('Reopen', 'reopen') : null}
        {item.where || item.kind === 'added' ? (
          <button type="button" className="btn small" onClick={find}>
            Find in the draft
          </button>
        ) : null}
        {missing ? <span className="muted small">Not found: the paragraph has changed.</span> : null}
      </div>
    </div>
  );
}

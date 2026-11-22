import { type JSX, useState } from 'react';

import type { KeyCheck, KeySlot } from '../builderApi';
import { keyWhere } from '../lib/setup';
import { ErrorNote } from './common';

/**
 * A key, pasted in: the field, where it is kept, Save and Check. The key is written to its file on this computer and
 * never shown again. Used for a literature source's key under Build, Setup and for a model service's key under
 * Agents; `bare` leaves out the card and the heading when the row sits inside a card that has its own.
 */
export function KeyRow({
  slot,
  save,
  check,
  onSaved,
  bare = false,
}: {
  slot: KeySlot;
  save: (key: string, where: 'shared' | 'wiki') => Promise<{ saved_to: string; note: string }>;
  check: () => Promise<KeyCheck>;
  onSaved: () => void;
  bare?: boolean;
}): JSX.Element {
  const [key, setKey] = useState('');
  const [where, setWhere] = useState<'shared' | 'wiki'>(keyWhere(slot));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState('');
  const [answer, setAnswer] = useState<KeyCheck | null>(null);
  const have = slot.present || slot.in_environment;

  const run = async (work: () => Promise<void>): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const keep = (): Promise<void> =>
    run(async () => {
      setAnswer(null);
      const saved = await save(key, where);
      setKey(''); // the field never keeps a saved key
      setNote(saved.note || `Saved to ${saved.saved_to}.`);
      onSaved();
    });
  const test = (): Promise<void> => run(async () => setAnswer(await check()));
  const badge = slot.present ? <span className="badge ok">key on file</span> : slot.in_environment ? <span className="badge ok">in the environment</span> : <span className="badge warn">no key yet</span>;

  return (
    <div className={bare ? 'keyrow keyrow--bare' : 'card keyrow'}>
      {bare ? null : (
        <div className="keyrow__head">
          <h3>{slot.label}</h3>
          {badge}
        </div>
      )}
      <p className="muted small">
        {bare ? <>{badge} </> : null}
        Used for {slot.used_for}.{' '}
        {slot.present ? (
          <>
            Kept in <span className="path">{slot.file}</span>.
          </>
        ) : slot.in_environment ? (
          `Read from the environment variable ${slot.env}.`
        ) : null}
      </p>
      <div className="keyrow__form">
        <input
          className="input"
          type="password"
          autoComplete="off"
          spellCheck={false}
          aria-label={`${slot.label}: key`}
          placeholder={have ? 'Paste a new key to replace the one on file' : 'Paste the key here'}
          value={key}
          onChange={(e) => {
            setKey(e.target.value);
            setNote('');
          }}
        />
        {slot.can_be_shared ? (
          <select className="input select" aria-label={`${slot.label}: which wikis use this key`} value={where} onChange={(e) => setWhere(e.target.value as 'shared' | 'wiki')}>
            <option value="shared">for every wiki on this computer</option>
            <option value="wiki">for this wiki only</option>
          </select>
        ) : null}
        <button type="button" className="btn primary" disabled={busy || !key.trim()} onClick={() => void keep()}>
          Save key
        </button>
        <button type="button" className="btn" disabled={busy || !have} title={slot.check} onClick={() => void test()}>
          Check
        </button>
      </div>
      {slot.can_be_shared && slot.own_file && where === 'shared' ? (
        <div className="small setup__fix">This wiki has a key file of its own, which it reads first. Choose "for this wiki only" to replace that one.</div>
      ) : null}
      {error ? <ErrorNote error={error} /> : null}
      {note ? <div className="small">{note}</div> : null}
      {answer ? <CheckAnswer answer={answer} /> : <div className="muted small">Check: {slot.check}</div>}
    </div>
  );
}

/**
 * What a check found: yes, no, or an answer that says nothing either way. `words` names the three for what was
 * checked (a key is accepted or not; a local server answers or not).
 */
export function CheckAnswer({ answer, words = ['accepted', 'not accepted', 'could not tell'] }: { answer: KeyCheck; words?: [string, string, string] }): JSX.Element {
  return (
    <div className="small">
      <span className={`badge ${answer.ok === true ? 'ok' : answer.ok === false ? 'bad' : 'warn'}`}>{answer.ok === true ? words[0] : answer.ok === false ? words[1] : words[2]}</span>{' '}
      {answer.detail}
    </div>
  );
}

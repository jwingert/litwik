import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type JSX, useState } from 'react';

import { builderApi, type KeyCheck, type KeySlot, type SetupItem } from '../../builderApi';
import { groupItems, keyWhere, STATE_LABEL } from '../../lib/setup';
import { ErrorNote, Spinner } from '../common';

/** Setup: what this computer has of what litwik uses, and the keys, which can be pasted in here. */
export function SetupTab({ wiki }: { wiki: string }): JSX.Element {
  const setup = useQuery({ queryKey: ['setup', wiki], queryFn: () => builderApi.setup(wiki), staleTime: 0 });
  const queryClient = useQueryClient();
  const reload = (): void => {
    void queryClient.invalidateQueries({ queryKey: ['setup', wiki] });
    void queryClient.invalidateQueries({ queryKey: ['builder', wiki] });
    void queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] });
  };

  if (setup.isLoading) return <Spinner />;
  if (setup.isError) return <ErrorNote error={setup.error} />;
  const data = setup.data;
  if (!data) return <Spinner />;
  const missing = data.counts.missing ?? 0;
  const optional = data.counts.optional ?? 0;

  return (
    <div className="build__tab">
      <p className="muted small">
        What litwik uses on this computer, and whether it is there. Nothing on this screen installs or downloads anything.{' '}
        {missing
          ? `${missing} ${missing === 1 ? 'piece is' : 'pieces are'} missing that something needs.`
          : optional
            ? 'Nothing essential is missing. The pieces marked "not set up" each belong to one feature.'
            : 'Everything is in place.'}
      </p>

      <h2>Keys</h2>
      <p className="muted small">
        Paste a key and save it: it is written to a file on this computer and read from there when a request is sent. It is never shown again, here or anywhere else in
        the app. The literature sources other than OpenAlex need no key.
      </p>
      {data.keys.map((slot) => (
        <KeyRow key={slot.id} wiki={wiki} slot={slot} onSaved={reload} />
      ))}

      {groupItems(data.items.filter((item) => item.group !== 'Keys')).map(([group, items]) => (
        <div key={group}>
          <h2>{group}</h2>
          <div className="card">
            <table className="grid setup">
              <tbody>
                {items.map((item) => (
                  <SetupRow key={item.id} item={item} />
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      <p className="muted small">
        litwik's own folder: <span className="path">{data.home}</span>. Python {data.python}.
      </p>
    </div>
  );
}

function SetupRow({ item }: { item: SetupItem }): JSX.Element {
  return (
    <tr>
      <td className="setup__state">
        <span className={`badge ${item.state === 'ok' ? 'ok' : item.state === 'missing' ? 'bad' : 'warn'}`}>{STATE_LABEL[item.state]}</span>
      </td>
      <td>
        <b>{item.label}</b>
        <div className="muted small">Used for {item.used_for}.</div>
      </td>
      <td>
        <div className="setup__detail">{item.detail}</div>
        {item.fix ? <div className="small setup__fix">{item.fix}</div> : null}
      </td>
    </tr>
  );
}

function KeyRow({ wiki, slot, onSaved }: { wiki: string; slot: KeySlot; onSaved: () => void }): JSX.Element {
  const [key, setKey] = useState('');
  const [where, setWhere] = useState<'shared' | 'wiki'>(keyWhere(slot));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState('');
  const [check, setCheck] = useState<KeyCheck | null>(null);
  const have = slot.present || slot.in_environment;

  const save = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    setCheck(null);
    try {
      const saved = await builderApi.saveKey(wiki, slot.id, key, where);
      setKey(''); // the field never keeps a saved key
      setNote(saved.note || `Saved to ${saved.saved_to}.`);
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const test = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      setCheck(await builderApi.checkKey(wiki, slot.id));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card keyrow">
      <div className="keyrow__head">
        <h3>{slot.label}</h3>
        {slot.present ? <span className="badge ok">key on file</span> : slot.in_environment ? <span className="badge ok">in the environment</span> : <span className="badge warn">no key yet</span>}
      </div>
      <p className="muted small">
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
        <button type="button" className="btn primary" disabled={busy || !key.trim()} onClick={() => void save()}>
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
      {check ? (
        <div className="small">
          <span className={`badge ${check.ok === true ? 'ok' : check.ok === false ? 'bad' : 'warn'}`}>{check.ok === true ? 'accepted' : check.ok === false ? 'not accepted' : 'could not tell'}</span>{' '}
          {check.detail}
        </div>
      ) : (
        <div className="muted small">Check: {slot.check}</div>
      )}
    </div>
  );
}

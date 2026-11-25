import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CircleAlert, KeyRound } from 'lucide-react';
import { type FormEvent, type JSX, useState } from 'react';
import { Link } from 'react-router-dom';

import { builderApi, type KeySlot } from '../builderApi';
import { needLink, needText } from '../lib/layout';
import { type Need, updatesApi, updatesKey } from '../updatesApi';

/**
 * What only the person can supply, one line each, shown only while it is missing: a key is pasted in on the line, a
 * limit is raised with one click, a sign-in is a link to Agents, a missing piece says what to install.
 */
export function Needs({ wiki, needs }: { wiki: string; needs: Need[] }): JSX.Element | null {
  const queryClient = useQueryClient();
  const wantsSetup = needs.some((n) => n.kind === 'key' || n.kind === 'setup');
  const setup = useQuery({ queryKey: ['setup', wiki], queryFn: () => builderApi.setup(wiki), staleTime: 30_000, enabled: wantsSetup });
  const builder = useQuery({ queryKey: ['builder', wiki], queryFn: () => builderApi.state(wiki), staleTime: 30_000, enabled: wantsSetup });
  const [error, setError] = useState('');
  if (!needs.length) return null;
  const reload = (): void => {
    for (const key of [updatesKey(wiki), ['setup', wiki], ['start', wiki], ['connections', wiki], ['agents']]) void queryClient.invalidateQueries({ queryKey: key });
  };
  const seat = builder.data?.settings.seats.decision;
  const decisionSlot = seat ? ((seat.provider ?? 'typesafe') === 'typesafe' ? 'typesafe' : `agent:${seat.agent ?? ''}`) : '';
  const slotOf = (need: Need): KeySlot | undefined => {
    if (need.kind !== 'key') return undefined;
    const id = need.id === 'openalex' ? 'openalex' : decisionSlot;
    return setup.data?.keys.find((k) => k.id === id && !k.present && !k.in_environment);
  };
  const raise = async (usd: number): Promise<void> => {
    setError('');
    try {
      await updatesApi.setLimit(usd);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const missing = (setup.data?.items ?? []).filter((item) => item.state === 'missing' && item.group !== 'Keys');

  return (
    <div className="needs">
      {needs.map((need) => {
        const slot = slotOf(need);
        if (slot) return <KeyLine key={need.id} wiki={wiki} slot={slot} optional={need.id === 'openalex'} onSaved={reload} />;
        if (need.kind === 'setup' && missing.length)
          return missing.map((item) => (
            <details className="need need--more" key={item.id}>
              <summary>
                <CircleAlert size={14} />
                <span>{item.label} is missing</span>
              </summary>
              {item.fix ? <p>{item.fix}</p> : null}
            </details>
          ));
        const link = needLink(wiki, need);
        return (
          <div className="need" key={need.id}>
            <CircleAlert size={14} />
            <span>{needText(need)}</span>
            {link ? (
              <Link className="btn small" to={link.to}>
                {link.label}
              </Link>
            ) : need.raise_to ? (
              <button type="button" className="btn small" onClick={() => void raise(need.raise_to as number)}>
                Raise to ${need.raise_to}
              </button>
            ) : null}
          </div>
        );
      })}
      {error ? <div className="flag">{error}</div> : null}
    </div>
  );
}

/** A key that is missing, pasted in where it is asked for. It goes to its file on this computer and is never shown again. */
function KeyLine({ wiki, slot, optional, onSaved }: { wiki: string; slot: KeySlot; optional: boolean; onSaved: () => void }): JSX.Element {
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const save = (event: FormEvent): void => {
    event.preventDefault();
    setBusy(true);
    setError('');
    builderApi
      .saveKey(wiki, slot.id, key, 'shared')
      .then(() => {
        setKey(''); // the field never keeps a saved key
        onSaved();
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  };
  return (
    <form className="need need--key" onSubmit={save}>
      <KeyRound size={14} />
      <span>
        {slot.label} key{optional ? <span className="muted"> · searches stop at 200 hits without it</span> : null}
      </span>
      <input
        className="input"
        type="password"
        autoComplete="off"
        spellCheck={false}
        aria-label={`${slot.label}: key`}
        placeholder="Paste the key"
        value={key}
        onChange={(e) => setKey(e.target.value)}
      />
      <button type="submit" className="btn small primary" disabled={busy || !key.trim()}>
        Save
      </button>
      {error ? <span className="flag">{error}</span> : null}
    </form>
  );
}

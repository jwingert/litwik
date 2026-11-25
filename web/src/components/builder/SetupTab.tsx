import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Link } from 'react-router-dom';

import { builderApi, type KeySlot, type SetupItem } from '../../builderApi';
import { groupItems, STATE_LABEL } from '../../lib/setup';
import { ErrorNote, Spinner } from '../common';
import { KeyRow } from '../KeyRow';

/** A key that belongs to a model service or an agent: those are pasted in under Agents, not here. */
function forModels(slot: KeySlot): boolean {
  return slot.id === 'typesafe' || slot.id.startsWith('agent:');
}

/** Setup: what this computer has of what litwik uses, and the keys of the literature sources, which can be pasted in here. */
export function SetupTab({ wiki }: { wiki: string }): JSX.Element {
  const setup = useQuery({ queryKey: ['setup', wiki], queryFn: () => builderApi.setup(wiki), staleTime: 0 });
  const queryClient = useQueryClient();
  const reload = (): void => {
    void queryClient.invalidateQueries({ queryKey: ['setup', wiki] });
    void queryClient.invalidateQueries({ queryKey: ['builder', wiki] });
    void queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] });
    void queryClient.invalidateQueries({ queryKey: ['updates', wiki] });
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
        the app. The literature sources other than OpenAlex need no key. Keys for models and agents (OpenRouter, the decision model, an endpoint of your own) and Claude
        Code's sign-in are under <Link to={`/${wiki}/agents`}>Agents</Link>.
      </p>
      {data.keys
        .filter((slot) => !forModels(slot))
        .map((slot) => (
          <KeyRow key={slot.id} slot={slot} save={(key, where) => builderApi.saveKey(wiki, slot.id, key, where)} check={() => builderApi.checkKey(wiki, slot.id)} onSaved={reload} />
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

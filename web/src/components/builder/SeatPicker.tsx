import { useQuery } from '@tanstack/react-query';
import { type FormEvent, type JSX, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import type { Seat } from '../../builderApi';
import { type Connection, connectionsApi, type ModelOffer, type Use } from '../../connectionsApi';
import { connectionOption, connectionsFor, contextLabel, estimateLabel, groupOffers, offerOption, priceLabel, seatConnection, seatFor, USE_LABEL } from '../../lib/connections';
import { ErrorNote } from '../common';

/**
 * Who sits in a seat: one of the connections set up under Agents, and one of its models. The models come with their
 * prices and an estimate of what the seat's usual work would cost. A change is only made in the form; whoever shows the
 * picker saves it. `lean` shows the two lists alone (each model with its price): the page that holds it says what a
 * connection is missing.
 */
export function SeatPicker({
  use,
  wiki,
  seat,
  connections,
  onChange,
  lean = false,
}: {
  use: Use;
  wiki: string;
  seat: Seat;
  connections: Connection[];
  onChange: (next: Seat) => void;
  lean?: boolean;
}): JSX.Element {
  const chosen = seatConnection(use, seat);
  const options = connectionsFor(connections, use);
  const connection = connections.find((c) => c.id === chosen);
  const model = seat.model ?? '';
  const [typed, setTyped] = useState('');
  const [search, setSearch] = useState('');
  const [fresh, setFresh] = useState(false); // the connection was just changed here: its first model is taken when the list arrives
  const catalogue = useQuery({
    queryKey: ['catalogue', chosen, use, wiki, search],
    queryFn: () => connectionsApi.models(chosen, use, wiki, search),
    enabled: connection !== undefined,
    staleTime: 5 * 60_000,
  });
  const data = catalogue.data?.connection === chosen ? catalogue.data : undefined;
  const offers = data?.models ?? [];
  const offer = offers.find((o) => o.id === model) ?? null;

  useEffect(() => {
    if (!fresh || !data) return;
    setFresh(false);
    const first = data.models[0];
    if (first && !data.models.some((o) => o.id === model)) onChange(seatFor(use, chosen, first, seat));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fresh, data]);

  const connect = (id: string): void => {
    setTyped('');
    setSearch('');
    setFresh(true);
    onChange(seatFor(use, id, null, seat, ''));
  };
  const pick = (id: string): void => onChange(seatFor(use, chosen, offers.find((o) => o.id === id) ?? null, seat, id));
  const find = (event: FormEvent): void => {
    event.preventDefault();
    setSearch(typed.trim());
  };
  const option = (o: ModelOffer): JSX.Element => (
    <option key={`${o.route}:${o.id}`} value={o.id}>
      {offerOption(o)}
    </option>
  );
  const what = USE_LABEL[use];

  return (
    <div className={lean ? 'seatpick seatpick--lean' : 'seatpick'}>
      <select className="input" aria-label={`${what}: connection`} value={chosen} onChange={(e) => connect(e.target.value)}>
        {chosen === '' ? <option value="">Choose a connection…</option> : null}
        {chosen !== '' && !options.some((c) => c.id === chosen) ? <option value={chosen}>{chosen} (not on this computer)</option> : null}
        {options.map((c) => (
          <option key={c.id} value={c.id}>
            {connectionOption(c)}
          </option>
        ))}
      </select>
      {connection && connection.state !== 'ok' && !lean ? (
        <p className="small setup__fix">
          {connection.label} is not connected yet. {connection.detail} <Link to={`/${wiki}/agents`}>Set it up under Agents</Link>.
        </p>
      ) : null}
      {chosen !== '' && !connection && !lean ? (
        <p className="small setup__fix">
          No connection called "{chosen}" is set up on this computer. Choose another, or <Link to={`/${wiki}/agents`}>add it under Agents</Link>.
        </p>
      ) : null}
      <select className="input" aria-label={`${what}: model`} value={model} disabled={!connection} onChange={(e) => pick(e.target.value)}>
        {offer ? null : <option value={model}>{model ? `${model} (as saved)` : catalogue.isLoading ? 'Loading the models…' : 'Choose a model…'}</option>}
        {groupOffers(offers).map(([group, items]) =>
          group ? (
            <optgroup key={group} label={group}>
              {items.map(option)}
            </optgroup>
          ) : (
            items.map(option)
          ),
        )}
      </select>
      {connection?.kind === 'openai-compatible' && !lean ? (
        <form className="seatpick__search" onSubmit={find}>
          <input className="input" value={typed} placeholder="Find another model by name" aria-label={`${what}: find a model by name`} onChange={(e) => setTyped(e.target.value)} />
          <button type="submit" className="btn small" disabled={typed.trim() === search}>
            Find
          </button>
          {search ? (
            <button
              type="button"
              className="btn small"
              onClick={() => {
                setTyped('');
                setSearch('');
              }}
            >
              Back to the top list
            </button>
          ) : null}
        </form>
      ) : null}
      {catalogue.isError ? <ErrorNote error={catalogue.error} /> : null}
      {data?.note && !lean ? <p className="small setup__fix">{data.note}</p> : null}
      {lean ? null : offer && data ? (
        <p className="small">
          {estimateLabel(offer, data.unit)}{' '}
          {/* a price per token, where there is one: a model on a plan or on this computer has just said so */}
          {offer.in_per_m !== null && !offer.free ? (
            <span className="muted">
              {priceLabel(offer)}
              {offer.context ? `, ${contextLabel(offer.context)} context` : ''}.
            </span>
          ) : null}
        </p>
      ) : model && data ? (
        <p className="muted small">{search ? 'The chosen model is not among these results.' : 'This model is not in the list shown, so its price is not known here.'}</p>
      ) : null}
      {data && !lean ? (
        <p className="muted small">
          {data.assumes ? `The estimate assumes ${data.assumes}. ` : ''}
          {data.source ? `Source: ${data.source}.` : ''}
        </p>
      ) : null}
    </div>
  );
}

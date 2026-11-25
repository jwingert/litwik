/* The Agents view and the seat pickers of Build, Advanced, Models: what is pure in them, so it can be tested.

   A connection is a model service or agent this computer can reach (connectionsApi.ts). A seat is a job a model
   does for one wiki; wiki.toml stores a seat as {provider, agent, model}. These helpers go between the two and put
   prices into words. */

import type { Seat } from '../builderApi';
import type { Connection, ModelOffer, Use } from '../connectionsApi';

/** What an endpoint added by hand may be called: its id in agents.toml. */
export const ENDPOINT_NAME = /^[a-z][a-z0-9-]{1,30}$/;

export const USE_LABEL: Record<Use, string> = {
  chat: 'the chat',
  reading: 'the reading agent',
  decision: 'the decision model',
};

export const STATE_LABEL: Record<Connection['state'], string> = {
  ok: 'connected',
  missing: 'needs something',
  off: 'not set up',
};

/** The badge colour of a state: ready, half set up, or nothing yet. */
export function stateTone(state: Connection['state']): 'ok' | 'warn' | '' {
  return state === 'ok' ? 'ok' : state === 'missing' ? 'warn' : '';
}

/** "the chat, the reading agent and the decision model" */
export function usesInWords(uses: Use[]): string {
  const words = uses.map((u) => USE_LABEL[u]);
  if (words.length <= 1) return words[0] ?? 'nothing yet';
  return `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`;
}

/** The connections that can fill a seat, in the order the service lists them. */
export function connectionsFor(connections: Connection[], use: Use): Connection[] {
  return connections.filter((c) => c.used_for.includes(use));
}

/** How a connection reads in a seat's list: its name, marked when it cannot be used yet. */
export function connectionOption(connection: Pick<Connection, 'label' | 'state'>): string {
  return connection.state === 'ok' ? connection.label : `${connection.label} (not connected)`;
}

/**
 * The connection a seat is given to. The decision seat names TypeSafe by its provider and everything else by the
 * agent; the other seats name their agent.
 */
export function seatConnection(use: Use, seat: Seat): string {
  if (use === 'decision' && (seat.provider ?? 'typesafe') === 'typesafe') return 'typesafe';
  return seat.agent ?? '';
}

/**
 * A seat as wiki.toml stores it, for a connection and a model of it. `offer` is the model as the connection lists
 * it; a model that is not in the list (`model`, kept from before or typed) keeps the way `before` called it.
 */
export function seatFor(use: Use, connection: string, offer: Pick<ModelOffer, 'id' | 'route'> | null, before: Seat = {}, model = ''): Seat {
  const id = offer ? offer.id : model;
  if (use !== 'decision') return { agent: connection, model: id };
  if (connection === 'typesafe') return { provider: 'typesafe', agent: '', model: id };
  const sameConnection = before.agent === connection && before.provider !== 'typesafe';
  const route = offer ? offer.route : sameConnection && before.provider === 'decisions' ? 'decisions' : 'chat';
  return { provider: route === 'decisions' ? 'decisions' : 'openai-compatible', agent: connection, model: id };
}

/** The decision seat in a sentence, for the pipeline's heading. */
export function decisionSeatLabel(seat: Seat): string {
  const model = seat.model || '(no model named)';
  if (seat.provider === 'openai-compatible') return `${model} at ${seat.agent || '(no endpoint chosen)'}`;
  if (seat.provider === 'decisions') return `${model} through ${seat.agent || '(no connection chosen)'}'s decision route`;
  return `TypeSafe ${seat.model ?? ''}`.trim();
}

/** A price per million tokens: "$0", "$0.042", "$0.15", "$4.00". Small prices keep a third decimal when they need it. */
export function perMillion(usd: number): string {
  if (usd === 0) return '$0';
  if (usd < 0.001) return 'under $0.001';
  if (usd >= 1) return `$${usd.toFixed(2)}`;
  const text = usd.toFixed(3);
  return `$${text.endsWith('0') ? text.slice(0, -1) : text}`;
}

/** What a model costs, in a few words: its prices, or what stands in their place. */
export function priceLabel(offer: Pick<ModelOffer, 'in_per_m' | 'out_per_m' | 'free' | 'price_note'>): string {
  const { in_per_m: input, out_per_m: output } = offer;
  if (input === null && output === null) return offer.price_note || (offer.free ? 'free' : 'price not listed');
  if (offer.free || ((input ?? 0) === 0 && (output ?? 0) === 0)) return offer.price_note || 'free';
  return `${perMillion(input ?? 0)} in / ${perMillion(output ?? 0)} out per M`;
}

/** An amount of money for an estimate: "less than $0.01", "$0.04", "$3.50", "$1,240". */
export function money(usd: number): string {
  if (usd > 0 && usd < 0.01) return 'less than $0.01';
  if (usd < 10) return `$${usd.toFixed(2)}`;
  return `$${Math.round(usd).toLocaleString('en-US')}`;
}

/** What `unit` of work would cost with this model, as a sentence. */
export function estimateLabel(offer: Pick<ModelOffer, 'estimate_usd' | 'free' | 'price_note'>, unit: string): string {
  if (offer.estimate_usd === null) return offer.price_note ? `No charge per token: ${offer.price_note}.` : 'No estimate: its price is not listed.';
  if (offer.estimate_usd === 0) return offer.price_note ? `No charge per token: ${offer.price_note}.` : `No charge for ${unit}.`;
  const amount = money(offer.estimate_usd);
  return `${amount.startsWith('less') ? 'Less' + amount.slice(4) : `About ${amount}`} for ${unit}.`;
}

/** The same in a table whose heading already names the unit: "about $0.04", "no charge", or what stands in a price's place. */
export function estimateCell(offer: Pick<ModelOffer, 'estimate_usd' | 'price_note'>): string {
  if (offer.estimate_usd === null) return offer.price_note || 'not known';
  if (offer.estimate_usd === 0) return offer.price_note || 'no charge';
  const amount = money(offer.estimate_usd);
  return amount.startsWith('less') ? amount : `about ${amount}`;
}

/** A model as one line of a list: its name, its price, and its decision index when it has one. */
export function offerOption(offer: Pick<ModelOffer, 'name' | 'id' | 'in_per_m' | 'out_per_m' | 'free' | 'price_note' | 'index'>): string {
  const parts = [offer.name || offer.id || 'Default model', priceLabel(offer)];
  if (offer.index !== null) parts.push(`index ${offer.index}`);
  return parts.join(' · ');
}

/** The offers under their headings, in the order the headings first appear. '' is the heading of offers that have none. */
export function groupOffers<T extends Pick<ModelOffer, 'group'>>(offers: T[]): [string, T[]][] {
  const groups = new Map<string, T[]>();
  for (const offer of offers) groups.set(offer.group, [...(groups.get(offer.group) ?? []), offer]);
  return [...groups.entries()];
}

/** A context length in a few characters: 8192 -> "8k", 65536 -> "66k", 1048576 -> "1M", 1500000 -> "1.5M". */
export function contextLabel(tokens: number | null): string {
  if (tokens === null) return '';
  if (tokens >= 1_000_000) {
    const millions = tokens / 1_000_000;
    return `${Math.abs(millions - Math.round(millions)) < 0.06 ? Math.round(millions) : millions.toFixed(1)}M`;
  }
  return `${Math.round(tokens / 1000)}k`;
}

/** The first thing wrong with an endpoint about to be added, in words, or '' when it can be saved. */
export function endpointProblem(name: string, baseUrl: string, taken: string[]): string {
  if (!ENDPOINT_NAME.test(name)) return 'Its name is lowercase letters, digits and hyphens, starting with a letter: lab-gpu.';
  if (taken.includes(name)) return `There is already a connection called "${name}".`;
  if (!/^https?:\/\/[^\s/]+/.test(baseUrl.trim())) return 'Its address starts with http:// or https://, for example http://10.0.0.5:8000/v1.';
  return '';
}

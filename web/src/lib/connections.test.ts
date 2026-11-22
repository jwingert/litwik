import { describe, expect, it } from 'vitest';

import type { Connection, ModelOffer } from '../connectionsApi';
import {
  connectionOption,
  connectionsFor,
  contextLabel,
  decisionSeatLabel,
  endpointProblem,
  ENDPOINT_NAME,
  estimateCell,
  estimateLabel,
  groupOffers,
  money,
  offerOption,
  perMillion,
  priceLabel,
  seatConnection,
  seatFor,
  stateTone,
  usesInWords,
} from './connections';

const connection = (over: Partial<Connection>): Connection => ({
  id: 'openrouter',
  kind: 'openai-compatible',
  group: 'hosted',
  label: 'OpenRouter',
  state: 'ok',
  detail: '',
  fix: '',
  used_for: ['chat', 'reading', 'decision'],
  sends_to: 'openrouter.ai',
  local: false,
  base_url: 'https://openrouter.ai/api/v1',
  model: '',
  key: null,
  builtin: true,
  ...over,
});

const offer = (over: Partial<ModelOffer>): ModelOffer => ({
  id: 'typesafe/jev-1.14',
  name: 'TypeSafe: Jev 1.14',
  group: 'Decision models',
  route: 'decisions',
  in_per_m: 0.042,
  out_per_m: 0,
  context: 262144,
  index: 66.2,
  estimate_usd: 0.038,
  free: false,
  price_note: '',
  ...over,
});

describe('connections and seats', () => {
  it('says what a connection can fill, and how it stands', () => {
    expect(usesInWords(['chat'])).toBe('the chat');
    expect(usesInWords(['chat', 'reading'])).toBe('the chat and the reading agent');
    expect(usesInWords(['chat', 'reading', 'decision'])).toBe('the chat, the reading agent and the decision model');
    expect(usesInWords([])).toBe('nothing yet');
    expect([stateTone('ok'), stateTone('missing'), stateTone('off')]).toEqual(['ok', 'warn', '']);
    expect(connectionOption({ label: 'OpenRouter', state: 'ok' })).toBe('OpenRouter');
    expect(connectionOption({ label: 'Ollama (local models)', state: 'off' })).toBe('Ollama (local models) (not connected)');
  });

  it('offers a seat only the connections that can fill it', () => {
    const all = [
      connection({ id: 'claude', kind: 'claude-code', used_for: ['chat', 'reading'] }),
      connection({}),
      connection({ id: 'typesafe', kind: 'decision-service', used_for: ['decision'] }),
    ];
    expect(connectionsFor(all, 'decision').map((c) => c.id)).toEqual(['openrouter', 'typesafe']);
    expect(connectionsFor(all, 'reading').map((c) => c.id)).toEqual(['claude', 'openrouter']);
  });

  it('reads which connection a seat is given to', () => {
    expect(seatConnection('decision', { provider: 'typesafe', model: 'jev-1.14.0' })).toBe('typesafe');
    expect(seatConnection('decision', { model: 'jev-1.14.0' })).toBe('typesafe');
    expect(seatConnection('decision', { provider: 'decisions', agent: 'openrouter', model: 'liquid/d1.2' })).toBe('openrouter');
    expect(seatConnection('decision', { provider: 'openai-compatible', agent: 'ollama', model: 'qwen3:14b' })).toBe('ollama');
    expect(seatConnection('chat', { agent: 'claude' })).toBe('claude');
    expect(seatConnection('reading', {})).toBe('');
  });

  it('writes a decision seat by how the chosen model is called', () => {
    expect(seatFor('decision', 'typesafe', { id: 'jev-1.14.0', route: '' })).toEqual({ provider: 'typesafe', agent: '', model: 'jev-1.14.0' });
    expect(seatFor('decision', 'openrouter', { id: 'liquid/d1.2-ultra', route: 'decisions' })).toEqual({ provider: 'decisions', agent: 'openrouter', model: 'liquid/d1.2-ultra' });
    expect(seatFor('decision', 'openrouter', { id: 'openai/gpt-6-luna', route: 'chat' })).toEqual({ provider: 'openai-compatible', agent: 'openrouter', model: 'openai/gpt-6-luna' });
    expect(seatFor('decision', 'ollama', { id: 'qwen3:14b', route: '' })).toEqual({ provider: 'openai-compatible', agent: 'ollama', model: 'qwen3:14b' });
  });

  it('keeps how a model that is not in the list was called, and forgets it when the connection changes', () => {
    const before = { provider: 'decisions', agent: 'openrouter', model: 'typesafe/jev-1.13' };
    expect(seatFor('decision', 'openrouter', null, before, 'typesafe/jev-1.13')).toEqual(before);
    expect(seatFor('decision', 'lab-gpu', null, before, '')).toEqual({ provider: 'openai-compatible', agent: 'lab-gpu', model: '' });
    expect(seatFor('decision', 'openrouter', null, { provider: 'typesafe', model: 'jev-1.14.0' }, '')).toEqual({ provider: 'openai-compatible', agent: 'openrouter', model: '' });
  });

  it('writes the other seats as an agent and a model', () => {
    expect(seatFor('chat', 'claude', { id: '', route: '' })).toEqual({ agent: 'claude', model: '' });
    expect(seatFor('reading', 'openrouter', { id: 'anthropic/claude-opus-5.5', route: 'chat' })).toEqual({ agent: 'openrouter', model: 'anthropic/claude-opus-5.5' });
    expect(seatFor('chat', 'ollama', null, {}, 'qwen3:14b')).toEqual({ agent: 'ollama', model: 'qwen3:14b' });
  });

  it('says the decision seat in a sentence', () => {
    expect(decisionSeatLabel({ provider: 'typesafe', model: 'jev-1.14.0' })).toBe('TypeSafe jev-1.14.0');
    expect(decisionSeatLabel({ provider: 'decisions', agent: 'openrouter', model: 'liquid/d1.2' })).toBe("liquid/d1.2 through openrouter's decision route");
    expect(decisionSeatLabel({ provider: 'openai-compatible', agent: 'ollama', model: '' })).toBe('(no model named) at ollama');
    expect(decisionSeatLabel({ provider: 'openai-compatible', model: 'm' })).toBe('m at (no endpoint chosen)');
  });
});

describe('prices in words', () => {
  it('writes a price per million tokens with the decimals it needs', () => {
    expect(perMillion(0)).toBe('$0');
    expect(perMillion(0.042)).toBe('$0.042');
    expect(perMillion(0.02)).toBe('$0.02');
    expect(perMillion(0.1)).toBe('$0.10');
    expect(perMillion(0.417)).toBe('$0.417');
    expect(perMillion(4)).toBe('$4.00');
    expect(perMillion(20)).toBe('$20.00');
    expect(perMillion(0.0004)).toBe('under $0.001');
  });

  it('says what a model costs, or what stands in the price place', () => {
    expect(priceLabel(offer({}))).toBe('$0.042 in / $0 out per M');
    expect(priceLabel(offer({ in_per_m: 4, out_per_m: 20 }))).toBe('$4.00 in / $20.00 out per M');
    expect(priceLabel(offer({ in_per_m: 0, out_per_m: 0, free: true }))).toBe('free');
    expect(priceLabel(offer({ in_per_m: null, out_per_m: null, free: true, price_note: 'your Claude plan' }))).toBe('your Claude plan');
    expect(priceLabel(offer({ in_per_m: null, out_per_m: null, free: true, price_note: 'runs on this computer' }))).toBe('runs on this computer');
    expect(priceLabel(offer({ in_per_m: null, out_per_m: null }))).toBe('price not listed');
  });

  it('writes an estimate as a sentence', () => {
    expect(money(0.004)).toBe('less than $0.01');
    expect(money(0.038)).toBe('$0.04');
    expect(money(3.5)).toBe('$3.50');
    expect(money(1240.4)).toBe('$1,240');
    expect(estimateLabel(offer({}), '1,000 candidates')).toBe('About $0.04 for 1,000 candidates.');
    expect(estimateLabel(offer({ estimate_usd: 0, free: true }), '1,000 candidates')).toBe('No charge for 1,000 candidates.');
    expect(estimateLabel(offer({ estimate_usd: null, free: true, price_note: 'your Claude plan' }), 'a paper read in full')).toBe('No charge per token: your Claude plan.');
    expect(estimateLabel(offer({ estimate_usd: null }), 'a paper read in full')).toBe('No estimate: its price is not listed.');
  });

  it('writes an estimate for a table whose heading names the unit', () => {
    expect(estimateCell(offer({}))).toBe('about $0.04');
    expect(estimateCell(offer({ estimate_usd: 0.004 }))).toBe('less than $0.01');
    expect(estimateLabel(offer({ estimate_usd: 0.004 }), 'a question')).toBe('Less than $0.01 for a question.');
    expect(estimateCell(offer({ estimate_usd: 0 }))).toBe('no charge');
    expect(estimateCell(offer({ estimate_usd: null, price_note: 'your Claude plan' }))).toBe('your Claude plan');
    expect(estimateCell(offer({ estimate_usd: null }))).toBe('not known');
  });

  it('lists a model on one line, with its decision index when it has one', () => {
    expect(offerOption(offer({}))).toBe('TypeSafe: Jev 1.14 · $0.042 in / $0 out per M · index 66.2');
    expect(offerOption(offer({ name: 'Sonnet', index: null, in_per_m: null, out_per_m: null, free: true, price_note: 'your Claude plan' }))).toBe('Sonnet · your Claude plan');
    expect(offerOption(offer({ id: '', name: '', index: null, in_per_m: null, out_per_m: null, free: true, price_note: 'your Claude plan' }))).toBe('Default model · your Claude plan');
  });

  it('keeps offers under their headings, in the order the headings first appear', () => {
    const grouped = groupOffers([offer({ id: 'a' }), offer({ id: 'b', group: 'Language models, answering as JSON' }), offer({ id: 'c' }), offer({ id: 'd', group: '' })]);
    expect(grouped.map(([group, items]) => [group, items.map((o) => o.id)])).toEqual([
      ['Decision models', ['a', 'c']],
      ['Language models, answering as JSON', ['b']],
      ['', ['d']],
    ]);
    expect(groupOffers([])).toEqual([]);
  });

  it('shortens a context length', () => {
    expect(contextLabel(8192)).toBe('8k');
    expect(contextLabel(65536)).toBe('66k');
    expect(contextLabel(262144)).toBe('262k');
    expect(contextLabel(1048576)).toBe('1M');
    expect(contextLabel(1500000)).toBe('1.5M');
    expect(contextLabel(null)).toBe('');
  });
});

describe('an endpoint added by hand', () => {
  it('needs a plain name, one that is free, and an address', () => {
    expect(ENDPOINT_NAME.test('lab-gpu')).toBe(true);
    expect(ENDPOINT_NAME.test('Lab GPU')).toBe(false);
    expect(endpointProblem('Lab', 'http://10.0.0.5:8000/v1', [])).toContain('lowercase');
    expect(endpointProblem('ollama', 'http://10.0.0.5:8000/v1', ['claude', 'ollama'])).toContain('already');
    expect(endpointProblem('lab-gpu', '10.0.0.5:8000', [])).toContain('http://');
    expect(endpointProblem('lab-gpu', ' http://10.0.0.5:8000/v1 ', ['claude'])).toBe('');
  });
});

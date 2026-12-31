import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { agentApi, type AgentEvent, type AgentInfo, type ChatInfo } from '../agentApi';
import { api, type Health, type WikiInfo } from '../api';
import { currentSpot, floatChat, loadSpot, minimizeChat, showChat } from '../lib/chatspot';
import { AgentPane } from './AgentPane';
import { WikiChat } from './ChatProvider';
import { Shell } from './Shell';

const NAME = 'Shorten the introduction';
const AGENT: AgentInfo = { id: 'local', kind: 'openai-compatible', label: 'Local', model: 'm', models: ['m'], edits: false, edit_scope: '', available: true, local: true, note: '', sends_to: 'here' };
const WIKI = { name: 'a', title: 'Wiki a', folder: '', database: true, embed_model: '', rerank_model: '', mcp: '', documents_dir: '', works: { included: 0 } } as unknown as WikiInfo;
const QUESTION = {
  type: 'question',
  request_id: 'r1',
  questions: [
    { question: 'Which species?', header: 'Species', multiSelect: false, options: [{ label: 'Bees', description: '' }, { label: 'Ants', description: '' }] },
    { question: 'Which years?', header: 'Years', multiSelect: false, options: [{ label: 'All', description: '' }] },
  ],
} satisfies AgentEvent;

/** the running turn of the chat: what it says, and its end */
let say: (event: AgentEvent) => void = () => undefined;
let end: () => void = () => undefined;

beforeEach(() => {
  localStorage.clear();
  loadSpot();
  Element.prototype.scrollTo ??= () => undefined; // (the test page does not have it)
  vi.spyOn(api, 'wikis').mockResolvedValue([WIKI]);
  vi.spyOn(api, 'health').mockResolvedValue({ version: '0', models: {} } as unknown as Health);
  vi.spyOn(api, 'pages').mockResolvedValue([]);
  vi.spyOn(agentApi, 'list').mockResolvedValue([AGENT]);
  vi.spyOn(agentApi, 'open').mockResolvedValue({ id: 's1', wiki: 'a' } as ChatInfo);
  vi.spyOn(agentApi, 'close').mockResolvedValue({ ok: true });
  vi.spyOn(agentApi, 'turn').mockImplementation(
    (_chat, _text, onEvent) =>
      new Promise((resolve) => {
        say = onEvent;
        end = resolve;
      }),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

const queries = (): QueryClient => new QueryClient({ defaultOptions: { queries: { retry: false } } });

/** The Library of a wiki inside the app's frame, with the chat open. */
async function library(): Promise<void> {
  act(showChat);
  render(
    <QueryClientProvider client={queries()}>
      <MemoryRouter initialEntries={['/a/library']}>
        <Routes>
          <Route path="/:wiki" element={<WikiChat><Shell /></WikiChat>}>
            <Route path="library" element={<p>Works</p>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await waitFor(() => expect((box() as HTMLTextAreaElement | null)?.disabled).toBe(false));
}

const box = (): HTMLElement | null => screen.queryByRole('textbox', { name: 'Message' });
const click = (name: string): void => void fireEvent.click(screen.getByRole('button', { name }));
const floating = (): HTMLElement | null => screen.queryByRole('dialog');
const minimized = (): HTMLElement | null => document.querySelector('.chattab');

/** Send a message; its answer goes on until `end` is called. */
async function send(text: string): Promise<void> {
  const before = vi.mocked(agentApi.turn).mock.calls.length;
  fireEvent.change(box() as HTMLElement, { target: { value: text } });
  click('Send');
  await waitFor(() => expect(vi.mocked(agentApi.turn).mock.calls.length).toBe(before + 1));
}

describe('the floating chat and its tab', () => {
  it('test_tab_brings_the_chat_back', async () => {
    await library();
    await send(NAME);
    await act(async () => end());
    click('Minimize the chat');
    expect(box()).toBeNull();
    click(NAME); // the tab, by its name
    expect(box()).not.toBeNull();
    expect(floating()).toBeNull();
    expect(minimized()).toBeNull();

    click('Float the chat');
    expect(floating()?.getAttribute('aria-label')).toBe(NAME);
    expect(screen.getAllByRole('textbox', { name: 'Message' })).toHaveLength(1);
    click('Minimize the chat');
    expect(floating()).toBeNull();
    expect(box()).toBeNull();
    click(NAME);
    expect(within(floating() as HTMLElement).getByRole('textbox', { name: 'Message' })).toBe(document.activeElement);
  });

  it('test_tab_marks_any_chat', async () => {
    await library();
    await send(NAME);
    click('New');
    act(minimizeChat);
    const tab = minimized() as HTMLElement;
    expect(tab.textContent).toContain('New chat');
    expect(within(tab).getByLabelText('Working')).toBeTruthy();
    act(() => say(QUESTION));
    expect(within(tab).getByText('Waits for you')).toBeTruthy();
    expect(within(tab).queryByLabelText('Working')).toBeNull();
  });

  it('test_close_leaves_no_tab', async () => {
    await library();
    act(floatChat);
    click('Close the chat');
    expect([floating(), minimized(), box()]).toEqual([null, null, null]);
    act(loadSpot);
    expect([floating(), minimized(), box()]).toEqual([null, null, null]);
    click('Chat');
    expect(floating()).not.toBeNull();
    expect(screen.getByRole('button', { name: 'Chat' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('test_ask_opens_a_minimized_chat', async () => {
    await library();
    act(minimizeChat);
    expect(box()).toBeNull();
    act(() => void window.dispatchEvent(new CustomEvent('litwik:ask', { detail: 'Write a page.' })));
    expect((box() as HTMLTextAreaElement).value).toBe('Write a page.');
    expect(currentSpot().minimized).toBe(false);
  });

  it('test_picks_survive_a_move', async () => {
    const pane = (shown: boolean) => (
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/a/library']}>
          <Routes>
            <Route path="/:wiki/library" element={<WikiChat>{shown ? <AgentPane /> : null}</WikiChat>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );
    const client = queries();
    const { rerender } = render(pane(true));
    await waitFor(() => expect((box() as HTMLTextAreaElement | null)?.disabled).toBe(false));
    await send(NAME);
    act(() => say(QUESTION));
    fireEvent.click(screen.getByRole('radio', { name: 'Ants' }));
    fireEvent.change(screen.getByRole('textbox', { name: /^Which years/ }), { target: { value: 'After 2015' } });
    rerender(pane(false));
    expect(box()).toBeNull();
    rerender(pane(true));
    expect(screen.getByRole('radio', { name: 'Ants' }).getAttribute('aria-checked')).toBe('true');
    expect((screen.getByRole('textbox', { name: /^Which years/ }) as HTMLInputElement).value).toBe('After 2015');
  });
});

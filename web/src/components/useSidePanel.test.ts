import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { act, cleanup, renderHook } from '@testing-library/react';

import { currentSpot, dockChat, floatChat, loadSpot, minimizeChat, showChat } from '../lib/chatspot';
import { useSidePanel } from './useSidePanel';

const call = (): void => void window.dispatchEvent(new CustomEvent('litwik:chat'));

describe("the writer's side panel", () => {
  beforeEach(() => {
    localStorage.clear();
    loadSpot();
  });
  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it('test_panel_closes_when_the_chat_leaves', () => {
    const { result } = renderHook(useSidePanel);
    expect(result.current).toMatchObject({ tab: 'chat', away: false, drawer: false }); // nothing is done at the first render
    for (const [leave, comeBack] of [
      [floatChat, dockChat],
      [minimizeChat, showChat],
    ] as const) {
      act(() => result.current.setPanel('chat'));
      act(leave);
      expect(result.current).toMatchObject({ tab: 'cite', away: true, drawer: false });
      act(comeBack);
      expect(result.current).toMatchObject({ tab: 'chat', away: false, drawer: true });
    }
  });

  it('test_cite_opens_beside_a_floating_chat', () => {
    floatChat();
    const { result } = renderHook(useSidePanel);
    act(() => result.current.setPanel('cite'));
    expect(result.current).toMatchObject({ tab: 'cite', drawer: true });
    expect(currentSpot().place).toBe('floating');
  });

  it('test_call_for_the_chat_goes_where_it_stands', () => {
    floatChat();
    const { result } = renderHook(useSidePanel);
    act(call);
    expect(result.current).toMatchObject({ tab: 'cite', drawer: false });
    act(dockChat);
    act(() => result.current.setPanel('cite'));
    act(call);
    expect(result.current.tab).toBe('chat');
  });
});

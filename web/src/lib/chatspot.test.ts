import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, renderHook } from '@testing-library/react';

import { closeChat, currentSpot, dockChat, fitBox, firstBox, floatChat, isAway, keepBox, loadSpot, minimizeChat, showChat, sizedBox, useChatSpot } from './chatspot';

const KEPT = 'litwik.chat.spot';
const view = { width: 1600, height: 900 };

describe('the box of the floating chat', () => {
  it('test_box_stays_in_the_window', () => {
    const box = { left: 1500, top: -20, width: 430, height: 530 };
    expect(fitBox(box, view)).toEqual({ left: 1170, top: 0, width: 430, height: 530 });
    expect(fitBox(box, { width: 400, height: 500 })).toEqual({ left: 0, top: 0, width: 400, height: 500 });
    expect(firstBox(view)).toEqual({ left: 1130, top: 330, width: 430, height: 530 });
  });

  it('test_each_edge_sizes_its_side', () => {
    const box = { left: 1130, top: 330, width: 430, height: 530 };
    expect(sizedBox(box, 'nw', -100, -50, view)).toEqual({ left: 1030, top: 280, width: 530, height: 580 });
    expect(sizedBox(box, 'e', 1000, 0, view)).toEqual({ ...box, width: 470 });
    expect(sizedBox(box, 'w', 1000, 0, view)).toEqual({ ...box, left: 1260, width: 300 });
    expect(sizedBox(box, 's', 70, 1000, view)).toEqual({ ...box, height: 570 }); // dx is not used
    const half = sizedBox(box, 'w', 10.5, 0, view);
    expect(half.left + half.width).toBe(1560); // rounding does not move the opposite edge
  });
});

describe('where the chat stands', () => {
  beforeEach(() => {
    localStorage.clear();
    loadSpot();
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('test_place_survives_a_reload', () => {
    const b = { left: 10, top: 20, width: 430, height: 530 };
    const { result } = renderHook(() => useChatSpot());
    act(() => {
      floatChat();
      keepBox(b);
      minimizeChat();
      loadSpot();
    });
    expect(result.current).toEqual({ open: true, place: 'floating', minimized: true, box: b });
    act(showChat);
    expect(result.current).toEqual({ open: true, place: 'floating', minimized: false, box: b });
    expect(isAway(currentSpot())).toBe(true);
    act(dockChat);
    expect(isAway(currentSpot())).toBe(false);
    act(closeChat);
    expect(currentSpot()).toEqual({ open: false, place: 'docked', minimized: false, box: b });

    const nothing = { open: false, place: 'docked', minimized: false, box: null };
    for (const text of ['{"place":7,"box":{"left":"x"}}', 'nonsense', 'null', '{"minimized":true}']) {
      localStorage.setItem(KEPT, text);
      act(loadSpot);
      expect(currentSpot()).toEqual(nothing);
    }

    localStorage.removeItem(KEPT);
    localStorage.setItem('litwik.agent.open', '1');
    act(loadSpot);
    expect(currentSpot()).toEqual({ ...nothing, open: true });

    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('refused');
    });
    act(floatChat);
    expect(result.current.place).toBe('floating'); // holds until the page is closed
  });
});

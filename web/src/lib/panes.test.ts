// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';

import { draggedWidth, keepPane, keptPane, PANES, paneWidth } from './panes';

describe('paneWidth', () => {
  it('keeps a wanted width that the frame has room for, in whole pixels', () => {
    expect(paneWidth(512.4, 300, 1600)).toBe(512);
  });

  it("stops at the pane's least width and at its frame's width", () => {
    expect(paneWidth(120, 300, 1600)).toBe(300);
    expect(paneWidth(5000, 300, 1600)).toBe(1600);
  });

  it('holds the least width in a frame narrower than it', () => {
    expect(paneWidth(200, 300, 260)).toBe(300);
    expect(paneWidth(900, 300, 260)).toBe(300);
  });
});

describe('draggedWidth', () => {
  const frame = { left: 100, right: 1500 };

  it('measures a pane on the right from the line to the right side', () => {
    expect(draggedWidth('right', 1080, frame)).toBe(420);
    expect(draggedWidth('right', 900, frame)).toBe(600); // dragged left: wider
  });

  it('measures a pane on the left from the left side to the line', () => {
    expect(draggedWidth('left', 380, frame)).toBe(280);
    expect(draggedWidth('left', 300, frame)).toBe(200); // dragged left: narrower
  });
});

describe('a kept width', () => {
  beforeEach(() => localStorage.clear());

  it('is none until the person has dragged the line', () => {
    expect(keptPane('chat')).toBeNull();
  });

  it('is kept per pane, and given back as it was', () => {
    keepPane('chat', 512.3);
    keepPane('wiki', 220);
    expect(keptPane('chat')).toBe(512);
    expect(keptPane('wiki')).toBe(220);
    expect(keptPane('write')).toBeNull();
  });

  it('test_over_the_page_has_its_own_width', () => {
    keepPane('over', 520);
    keepPane('write', 390);
    expect(keptPane('over')).toBe(520);
    expect(keptPane('write')).toBe(390);
    expect(PANES.over).toBe(280);
  });

  it('is dropped when the pane gets its own width back, and a word that is no width counts as none', () => {
    keepPane('chat', 512);
    keepPane('chat', null);
    expect(keptPane('chat')).toBeNull();
    localStorage.setItem('litwik.pane.chat', 'wide');
    expect(keptPane('chat')).toBeNull();
    localStorage.setItem('litwik.pane.chat', '3');
    expect(keptPane('chat')).toBeNull();
  });

  it('keeps no width under the least of any pane as if it were none', () => {
    // a kept width counts from 100 pixels: every pane's least width is above that
    for (const least of Object.values(PANES)) expect(least).toBeGreaterThanOrEqual(100);
  });
});

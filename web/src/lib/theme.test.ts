// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';

import html from '../../index.html?raw';
import { chooseTheme, startTheme, THEME_KEPT, themeOf } from './theme';

describe('themeOf', () => {
  it("is the person's choice when there is one", () => {
    expect(themeOf('dark', false)).toBe('dark');
    expect(themeOf('light', true)).toBe('light');
  });

  it("is the system's otherwise, and takes no other word for a choice", () => {
    expect(themeOf(null, true)).toBe('dark');
    expect(themeOf(null, false)).toBe('light');
    expect(themeOf('', true)).toBe('dark');
    expect(themeOf('sepia', false)).toBe('light');
  });
});

describe('the theme on the page', () => {
  beforeEach(() => {
    localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it('starts with the kept choice', () => {
    localStorage.setItem(THEME_KEPT, 'dark');
    startTheme();
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('starts light where the system says nothing', () => {
    startTheme();
    expect(document.documentElement.dataset.theme).toBe('light');
  });

  it('shows a choice at once and keeps it', () => {
    startTheme();
    chooseTheme('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(localStorage.getItem(THEME_KEPT)).toBe('dark');
    chooseTheme('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(localStorage.getItem(THEME_KEPT)).toBe('light');
  });

  it('is set by index.html before the first paint, from the same key', () => {
    expect(html).toContain(`localStorage.getItem('${THEME_KEPT}')`);
    expect(html).toContain('document.documentElement.dataset.theme');
  });
});

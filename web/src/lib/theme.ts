/* Lights on, lights out: the app's light and dark ground. The root element carries data-theme, and the stylesheet's
   dark colours hang on [data-theme='dark'] alone (no prefers-color-scheme rule: such a rule would not follow the
   person's own choice). The choice is the person's once they have clicked the flame in the top bar; until then it is
   the system's. index.html sets it before the first paint, with the same rule as themeOf. */

import { useSyncExternalStore } from 'react';

export type Theme = 'light' | 'dark';

/** Where the person's choice is kept. index.html reads the same key. */
export const THEME_KEPT = 'litwik.theme';

/** The theme to show: what the person chose, else what the system prefers. */
export function themeOf(kept: string | null, systemDark: boolean): Theme {
  return kept === 'light' || kept === 'dark' ? kept : systemDark ? 'dark' : 'light';
}

function kept(): string | null {
  try {
    return localStorage.getItem(THEME_KEPT);
  } catch {
    return null; // storage switched off: the system's preference stands
  }
}

function systemDark(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

const listeners = new Set<() => void>();

function shown(): Theme {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

function show(theme: Theme): void {
  if (document.documentElement.dataset.theme === theme) return;
  document.documentElement.dataset.theme = theme;
  for (const listener of listeners) listener();
}

/** Called once as the app starts: shows the theme, and follows the system for as long as the person has not chosen. */
export function startTheme(): void {
  show(themeOf(kept(), systemDark()));
  if (typeof window.matchMedia !== 'function') return;
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (event) => show(themeOf(kept(), event.matches)));
}

/** The person's choice: shown at once and kept for the next visit. */
export function chooseTheme(theme: Theme): void {
  try {
    localStorage.setItem(THEME_KEPT, theme);
  } catch {
    /* not kept: it still holds until the page is closed */
  }
  show(theme);
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The theme on show. A component that draws with the theme's colours itself (a canvas) draws again when it changes. */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, shown, () => 'light');
}

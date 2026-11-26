/* Pure helpers for the Library's map: what the points are coloured by, and where a point is on the screen. */

import type { Stage } from '../api';
import { splitTag } from './text';

export interface MapPoint {
  id: string;
  x: number;
  y: number;
  title: string;
  author: string;
  year: number | null;
  type: string;
  stage: Stage;
  citekey: string | null;
  tags: string[];
}

export interface Category {
  key: string;
  label: string;
  /** a colour, or the name of a CSS variable ("--accent") the canvas reads */
  color: string;
  count: number;
}

export interface Colouring {
  /** each point's category key, in the points' order */
  of: string[];
  /** the legend: for stages furthest first, for tags most works first, the works without one last */
  categories: Category[];
}

/** Colour by how far each work has come. */
export const BY_STAGE = 'stage';
/** Colour by the tags picked in the Library's filter: one colour a tag. */
export const BY_PICKED = 'picked';
export const SEVERAL = '+';
export const NONE = '';
export const OTHER = '…';

/** Hues that hold on paper and on the dark ground alike. */
export const PALETTE = ['#3b82f6', '#f97316', '#22a06b', '#e5484d', '#a56eff', '#d4a017', '#14b8a6', '#ec6fa6', '#8d6e4f', '#6e8bb5', '#84a82e'];

const STAGES: { key: Stage; label: string; color: string }[] = [
  { key: 'wiki', label: 'In the wiki', color: '--accent' },
  { key: 'search', label: 'Searchable', color: '#3b82f6' },
  { key: 'fulltext', label: 'Full text on disk', color: '#22a06b' },
  { key: 'scope', label: 'In scope only', color: '--text-3' },
];

/** The tag groups the works carry (state, area, species ...), most used first. */
export function tagGroups(points: Pick<MapPoint, 'tags'>[]): string[] {
  const n = new Map<string, number>();
  for (const p of points) for (const g of new Set(p.tags.map((t) => splitTag(t).group).filter(Boolean))) n.set(g, (n.get(g) ?? 0) + 1);
  return [...n.entries()].sort((a, b) => b[1] - a[1]).map(([g]) => g);
}

/**
 * What each point is coloured by. By stage: the layer the work has reached. By a tag group: the work's tag of that
 * group; a work with several takes its rarest, which says most about it. Past the palette's length the smallest
 * categories share one grey entry. By the picked tags: which of them the work carries, one colour a tag, with an entry
 * for the works that carry several and one for those that carry none.
 */
export function colouring(points: Pick<MapPoint, 'stage' | 'tags'>[], by: string, hasWiki = true, picked: string[] = []): Colouring {
  if (by === BY_PICKED) {
    const want = picked.slice(0, PALETTE.length - 1);
    const of = points.map((p) => {
      const has = want.filter((t) => p.tags.includes(t));
      return has.length > 1 ? SEVERAL : (has[0] ?? NONE);
    });
    const n = (key: string): number => of.filter((k) => k === key).length;
    return {
      of,
      categories: [
        ...want.map((t, i) => ({ key: t, label: want.length > 1 ? `${splitTag(t).name} only` : splitTag(t).name, color: PALETTE[i] ?? '--text-2', count: n(t) })),
        ...(want.length > 1 ? [{ key: SEVERAL, label: 'several of them', color: PALETTE[want.length] ?? '--text', count: n(SEVERAL) }] : []),
        { key: NONE, label: 'none of them', color: '--text-3', count: n(NONE) },
      ].filter((c) => c.count > 0 || c.key !== SEVERAL),
    };
  }
  if (by === BY_STAGE) {
    const of = points.map((p) => (!hasWiki && p.stage === 'wiki' ? 'search' : p.stage));
    return {
      of,
      categories: STAGES.map((s) => ({ ...s, count: of.filter((k) => k === s.key).length })).filter((c) => c.count > 0),
    };
  }
  const own = points.map((p) => p.tags.filter((t) => splitTag(t).group === by));
  const used = new Map<string, number>();
  for (const tags of own) for (const t of tags) used.set(t, (used.get(t) ?? 0) + 1);
  let of = own.map((tags) => [...tags].sort((a, b) => (used.get(a) ?? 0) - (used.get(b) ?? 0) || a.localeCompare(b))[0] ?? NONE);
  const count = new Map<string, number>();
  for (const k of of) count.set(k, (count.get(k) ?? 0) + 1);
  const ranked = [...count.entries()].filter(([k]) => k !== NONE).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const shown = new Set(ranked.slice(0, PALETTE.length).map(([k]) => k));
  of = of.map((k) => (k === NONE || shown.has(k) ? k : OTHER));
  const rest = ranked.slice(PALETTE.length).reduce((sum, [, n]) => sum + n, 0);
  return {
    of,
    categories: [
      ...ranked.slice(0, PALETTE.length).map(([k, n], i) => ({ key: k, label: splitTag(k).name, color: PALETTE[i] ?? '--text-3', count: n })),
      ...(rest ? [{ key: OTHER, label: 'other', color: '--text-2', count: rest }] : []),
      ...(count.get(NONE) ? [{ key: NONE, label: `no ${by} tag`, color: '--text-3', count: count.get(NONE) ?? 0 }] : []),
    ],
  };
}

export interface View {
  /** zoom: 1 shows the whole map */
  k: number;
  /** the pan, in screen pixels */
  ox: number;
  oy: number;
}

const MARGIN = 0.04;

/** Where a map position (0 to 1 on each axis) is on a canvas of this size: the map is a centred square. */
export function toScreen(x: number, y: number, width: number, height: number, view: View): [number, number] {
  const side = Math.min(width, height);
  const at = (v: number): number => (MARGIN + v * (1 - 2 * MARGIN)) * side * view.k;
  return [(width - side) / 2 + at(x) + view.ox, (height - side) / 2 + at(y) + view.oy];
}

/** The view after zooming by `factor` about a screen position, which stays where it is. */
export function zoomAbout(view: View, factor: number, sx: number, sy: number, width: number, height: number): View {
  const k = Math.min(Math.max(view.k * factor, 0.6), 40);
  const f = k / view.k;
  const side = Math.min(width, height);
  const cx = sx - (width - side) / 2;
  const cy = sy - (height - side) / 2;
  return { k, ox: cx - (cx - view.ox) * f, oy: cy - (cy - view.oy) * f };
}

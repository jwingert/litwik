/* Where the chat stands: whether it is open, docked or floating, minimized, and the box of its floating window.

   This is the only owner of that state: the shell, the writer and the chat itself read it here and change it here.
   It is kept in the browser. When what is kept is missing, malformed or refused, the chat is docked at its own size. */

import { useSyncExternalStore } from 'react';

/** The floating window, in CSS pixels from the upper left corner of the browser window. */
export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** The inner size of the browser window. */
export interface View {
  width: number;
  height: number;
}

export type Edge = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw';

export interface ChatSpot {
  open: boolean;
  place: 'docked' | 'floating';
  minimized: boolean;
  /** where the chat floated last; null before the first time */
  box: Box | null;
}

/** The least size of the floating window; a smaller browser window makes it smaller still. */
export const LEAST = { width: 300, height: 320 };

const FIRST = { width: 430, height: 530 };
const GAP = 40; // from the right and the bottom of the browser window, the first time

const within = (value: number, least: number, most: number): number => Math.min(Math.max(value, least), most);

/** The box, whole inside the browser window. */
export function fitBox(box: Box, view: View): Box {
  const width = Math.round(within(box.width, LEAST.width, view.width));
  const height = Math.round(within(box.height, LEAST.height, view.height));
  return {
    left: Math.round(within(box.left, 0, view.width - width)),
    top: Math.round(within(box.top, 0, view.height - height)),
    width,
    height,
  };
}

/** The box of a chat that has not floated before: at the lower right. */
export function firstBox(view: View): Box {
  return fitBox({ left: view.width - GAP - FIRST.width, top: view.height - GAP - FIRST.height, ...FIRST }, view);
}

/** One direction of `sizedBox`. The size is rounded before the start is taken from it, so the opposite edge stays. */
function sized(start: number, size: number, by: number, moves: 'start' | 'end' | null, least: number, room: number): [number, number] {
  if (moves === 'end') return [start, Math.round(within(size + by, least, room - start))];
  if (moves === null) return [start, size];
  const end = start + size;
  const next = Math.round(within(size - by, least, end));
  return [end - next, next];
}

/** The box after the named edge (or corner) is dragged by dx, dy; the opposite edges stay where they are. */
export function sizedBox(box: Box, edge: Edge, dx: number, dy: number, view: View): Box {
  const across = edge.includes('w') ? 'start' : edge.includes('e') ? 'end' : null;
  const down = edge.includes('n') ? 'start' : edge.includes('s') ? 'end' : null;
  const [left, width] = sized(Math.round(box.left), Math.round(box.width), dx, across, LEAST.width, view.width);
  const [top, height] = sized(Math.round(box.top), Math.round(box.height), dy, down, LEAST.height, view.height);
  return { left, top, width, height };
}

const KEPT = 'litwik.chat.spot';
const KEPT_BEFORE = 'litwik.agent.open'; // read while KEPT is missing, so an open chat stays open over the update

const fresh: ChatSpot = { open: false, place: 'docked', minimized: false, box: null };

function readBox(kept: unknown): Box | null {
  if (typeof kept !== 'object' || kept === null) return null;
  const { left, top, width, height } = kept as Record<keyof Box, unknown>;
  const box = { left, top, width, height };
  return Object.values(box).every((n) => Number.isFinite(n)) ? (box as Box) : null;
}

function readSpot(): ChatSpot {
  try {
    const text = localStorage.getItem(KEPT);
    if (text === null) return { ...fresh, open: localStorage.getItem(KEPT_BEFORE) === '1' };
    const kept: unknown = JSON.parse(text);
    if (typeof kept !== 'object' || kept === null) return fresh;
    const { open, place, minimized, box } = kept as Record<keyof ChatSpot, unknown>;
    return {
      open: open === true,
      place: place === 'floating' ? 'floating' : 'docked',
      minimized: minimized === true && open === true,
      box: readBox(box),
    };
  } catch {
    return fresh; // no JSON, or the browser refuses to read
  }
}

let spot: ChatSpot = fresh;
const watchers = new Set<() => void>();

function setSpot(next: ChatSpot): void {
  spot = next;
  watchers.forEach((watch) => watch());
}

function change(next: Partial<ChatSpot>): void {
  const changed = { ...spot, ...next };
  try {
    localStorage.setItem(KEPT, JSON.stringify(changed));
  } catch {
    // the browser refuses to keep it: it holds until the page is closed
  }
  setSpot(changed);
}

/** Read what the browser kept; done once when this module loads. */
export function loadSpot(): void {
  setSpot(readSpot());
}

export function currentSpot(): ChatSpot {
  return spot;
}

function watchSpot(watch: () => void): () => void {
  watchers.add(watch);
  return () => {
    watchers.delete(watch);
  };
}

/** Where the chat stands, kept up to date. */
export function useChatSpot(): ChatSpot {
  return useSyncExternalStore(watchSpot, currentSpot);
}

/** The writer's side panel does not hold the chat: it floats, or it is minimized. */
export function isAway(spot: ChatSpot): boolean {
  return spot.place === 'floating' || spot.minimized;
}

/** Open the chat where it stood last. */
export function showChat(): void {
  change({ open: true, minimized: false });
}

export function closeChat(): void {
  change({ open: false, minimized: false });
}

export function floatChat(): void {
  change({ open: true, place: 'floating', minimized: false });
}

export function dockChat(): void {
  change({ open: true, place: 'docked', minimized: false });
}

export function minimizeChat(): void {
  change({ open: true, minimized: true });
}

/** Keep where the floating window stands and its size. */
export function keepBox(box: Box): void {
  change({ box });
}

loadSpot();

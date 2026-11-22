/* What the chat pane and the open document need from each other, without either knowing the other's parts.

   The Write screen fills these in while a document is open; the chat calls them. With no document open they do
   nothing. */

import { useSyncExternalStore } from 'react';

/** Where the user is in the open document: what is selected, and in which blocks. */
export interface DocumentPlace {
  /** the selected text, or '' */
  selected: string;
  /** the selected text with its citations written out as [@key#p7], when it holds any: what an agent needs to keep them */
  source?: string;
  /** the ids of the blocks the selection covers, or of the one the cursor is in: the ids the agent's outline of the document gives */
  blocks: string[];
}

export interface DocumentBridge {
  /** save what is typed and not saved yet, so an agent that reads or changes the draft sees the text on screen */
  flush: () => Promise<void>;
  /** the draft may have been changed on disk (an agent's tool ran): load it again */
  changed: () => void;
  /** what is open and selected, for the agent: the document's name, the selected text and the blocks it is in */
  context: () => string;
  /** read the place again from the editor (a selection inside a footnote does not report itself) */
  refresh: () => void;
}

const idle: DocumentBridge = { flush: async () => undefined, changed: () => undefined, context: () => '', refresh: () => undefined };

export const bridge: DocumentBridge = { ...idle };

export function connectDocument(next: DocumentBridge): () => void {
  Object.assign(bridge, next);
  next.refresh();
  return () => {
    Object.assign(bridge, idle);
    setPlace(null);
  };
}

/** Tools whose result may mean the draft on disk is no longer the one on screen. */
export function changesDocuments(tool: string): boolean {
  return /(^|__)(edit_document|Edit|Write|MultiEdit)$/.test(tool);
}

/* The place, kept where the chat pane can watch it: it shows what is selected before a message is sent. */
let place: DocumentPlace | null = null;
const watchers = new Set<() => void>();

/** The Write screen reports where the user is in the document; null when no document is open. */
export function setPlace(next: DocumentPlace | null): void {
  const same = next === place || (next !== null && place !== null && next.selected === place.selected && next.blocks.join() === place.blocks.join());
  if (same) return;
  place = next;
  watchers.forEach((watch) => watch());
}

export function currentPlace(): DocumentPlace | null {
  return place;
}

function watchPlace(watch: () => void): () => void {
  watchers.add(watch);
  return () => {
    watchers.delete(watch);
  };
}

/** Where the user is in the open document, kept up to date; null when no document is open. */
export function usePlace(): DocumentPlace | null {
  return useSyncExternalStore(watchPlace, currentPlace);
}

/* What the chat pane and the open document need from each other, without either knowing the other's parts.

   The Write screen fills these in while a document is open; the chat pane calls them. With no document open they
   do nothing. */

export interface DocumentBridge {
  /** save what is typed and not saved yet, so an agent that reads or changes the draft sees the text on screen */
  flush: () => Promise<void>;
  /** the draft may have been changed on disk (an agent's tool ran): load it again */
  changed: () => void;
  /** what is open and selected, for the agent: the document's name and the selected text */
  context: () => string;
}

const idle: DocumentBridge = { flush: async () => undefined, changed: () => undefined, context: () => '' };

export const bridge: DocumentBridge = { ...idle };

export function connectDocument(next: DocumentBridge): () => void {
  Object.assign(bridge, next);
  return () => Object.assign(bridge, idle);
}

/** Tools whose result may mean the draft on disk is no longer the one on screen. */
export function changesDocuments(tool: string): boolean {
  return /(^|__)(edit_document|Edit|Write|MultiEdit)$/.test(tool);
}

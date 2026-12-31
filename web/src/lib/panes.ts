/* Panes whose width the person sets by dragging the line between them (components/Splitter.tsx): the chat beside a
   page, the writer's side panel (`write` beside the page, `over` where it slides over the page: two widths, kept apart), the
   reader's, the list of wiki pages. A width is kept per pane, in this browser.
   The stylesheet says how much room a pane must leave the one beside it; here is only the least width of each. */

/** The least width of each pane that can be dragged, in pixels. The stylesheet's column rules name the same numbers. */
export const PANES = { chat: 300, write: 280, over: 280, reader: 260, wiki: 160 } satisfies Record<string, number>;

export type PaneName = keyof typeof PANES;

/** A wanted width as it can be: in whole pixels, not under the pane's least width, not wider than its frame. In a
    frame narrower than the least width, the least width holds. */
export function paneWidth(wanted: number, least: number, frameWidth: number): number {
  return Math.round(Math.min(Math.max(wanted, least), Math.max(least, frameWidth)));
}

/**
 * The width a drag gives a pane. `side` is the side of its frame the pane lies on; `edge` is where the line between
 * the panes now is (the pointer, less where on the line it took hold), and `frame` the frame's left and right.
 */
export function draggedWidth(side: 'left' | 'right', edge: number, frame: { left: number; right: number }): number {
  return side === 'right' ? frame.right - edge : edge - frame.left;
}

const key = (name: PaneName): string => `litwik.pane.${name}`;

/** The width the person gave a pane, or null: the pane has its own width. */
export function keptPane(name: PaneName): number | null {
  try {
    const width = Number(localStorage.getItem(key(name)));
    return Number.isFinite(width) && width >= 100 ? width : null;
  } catch {
    return null;
  }
}

/** Keeps a pane's width; null gives the pane its own width back. */
export function keepPane(name: PaneName, width: number | null): void {
  try {
    if (width === null) localStorage.removeItem(key(name));
    else localStorage.setItem(key(name), String(Math.round(width)));
  } catch {
    /* not kept: the width still holds until the page is closed */
  }
}

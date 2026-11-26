/* Where the line is drawn that shows, while something is dragged over the page, the break it will be put at
   (editor/dropline.ts draws it). */

export interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

/** The most room between two blocks that still reads as one break. With more, a page ends between them. */
export const NEAR = 40;

/**
 * The line for a drop between two blocks: as wide as the text they stand in (`column`), at the break itself.
 * `before` and `after` are the boxes of the blocks on either side, null where there is none; `pointerY` is where the
 * pointer is.
 *
 * Between two blocks that follow each other closely it lies in the middle of the room between them. Where a page ends
 * between them, it lies at the one the pointer is nearer to: at the foot of the page or at the head of the next.
 * Where they stand side by side (a picture the text flows around, and that text), it lies where the second begins.
 */
export function lineBetween(column: Box, before: Box | null, after: Box | null, pointerY: number): { left: number; right: number; y: number } | null {
  let y: number;
  if (before && after) {
    const room = after.top - before.bottom;
    if (room < 0) y = after.top;
    else if (room <= NEAR) y = before.bottom + room / 2;
    else y = Math.abs(pointerY - before.bottom) <= Math.abs(pointerY - after.top) ? before.bottom : after.top;
  } else if (before) y = before.bottom;
  else if (after) y = after.top;
  else return null;
  return { left: column.left, right: column.right, y };
}

/** A length on the screen as a length on the sheet, which may be shown enlarged (its zoom). */
export function onSheet(screen: number, origin: number, zoom: number): number {
  return (screen - origin) / (zoom > 0 ? zoom : 1);
}

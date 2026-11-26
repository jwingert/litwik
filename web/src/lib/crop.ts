/* A picture's crop: how much of it is cut from each side, in percent of its width (left, right) and of its height
   (top, bottom). The picture's file is never changed: the document says which part of it shows, as Word does, so a
   crop can be changed or taken back at any time. A figure carries it as data-crop="left top right bottom"; richdoc.py
   reads the same, and the Word export writes it as the picture's source rectangle. */

export interface Crop {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** The least share of a picture's width and of its height that a crop leaves, in percent. */
export const KEPT = 5;

const most = 100 - KEPT;
const round = (value: number): number => Math.round(value * 100) / 100;
const within = (value: number, low: number, high: number): number => Math.min(Math.max(value, low), high);

/** A crop as it can be: nothing cut twice, and at least KEPT percent left each way. */
function sound(crop: Crop): Crop {
  const left = within(crop.left, 0, most);
  const top = within(crop.top, 0, most);
  return { left, top, right: within(crop.right, 0, most - left), bottom: within(crop.bottom, 0, most - top) };
}

/** A figure's data-crop as a crop; null when there is none, or it does not say four amounts. */
export function parseCrop(value: string | null | undefined): Crop | null {
  const parts = (value ?? '').trim().split(/[\s,]+/).filter(Boolean).map(Number);
  if (parts.length !== 4 || parts.some((n) => !Number.isFinite(n) || n < 0)) return null;
  const [left = 0, top = 0, right = 0, bottom = 0] = parts;
  const crop = sound({ left, top, right, bottom });
  return cropValue(crop) ? crop : null;
}

/** A crop as a figure carries it: "10 0 12.5 5". '' when nothing is cut. */
export function cropValue(crop: Crop | null): string {
  if (!crop) return '';
  const parts = [crop.left, crop.top, crop.right, crop.bottom].map(round);
  return parts.some((n) => n > 0) ? parts.join(' ') : '';
}

/** What of the frame is dragged: a side, a corner, or the whole frame. */
export type Hold = 'n' | 's' | 'e' | 'w' | 'nw' | 'ne' | 'sw' | 'se' | 'move';

/**
 * A crop after its frame was dragged by `hold`, `dx` to the right and `dy` down, in percent of the whole picture.
 * A side stops at the picture's edge and KEPT percent short of the opposite side; the whole frame stops at the edges.
 */
export function dragCrop(start: Crop, hold: Hold, dx: number, dy: number): Crop {
  const from = sound(start);
  if (hold === 'move') {
    const across = within(dx, -from.left, from.right);
    const down = within(dy, -from.top, from.bottom);
    return { left: from.left + across, right: from.right - across, top: from.top + down, bottom: from.bottom - down };
  }
  const next = { ...from };
  if (hold.includes('w')) next.left = within(from.left + dx, 0, most - from.right);
  if (hold.includes('e')) next.right = within(from.right - dx, 0, most - from.left);
  if (hold.includes('n')) next.top = within(from.top + dy, 0, most - from.bottom);
  if (hold.includes('s')) next.bottom = within(from.bottom - dy, 0, most - from.top);
  return next;
}

/**
 * How a cropped picture is laid out in the box that shows it. The box has the shape of the part that is kept
 * (`ratio`: its width over its height); the whole picture is placed in it, larger than the box and moved up and to
 * the left, so that only the kept part shows. `width` and `height` are the picture's own, in pixels.
 */
export function cropLayout(crop: Crop, width: number, height: number): { ratio: number; picture: { left: string; top: string; width: string; height: string } } {
  const c = sound(crop);
  const across = 1 - (c.left + c.right) / 100;
  const down = 1 - (c.top + c.bottom) / 100;
  const percent = (value: number): string => `${Math.round(value * 1000) / 1000}%`;
  return {
    ratio: (width * across) / (height * down),
    picture: { left: percent(-c.left / across), top: percent(-c.top / down), width: percent(100 / across), height: percent(100 / down) },
  };
}

/**
 * A figure's width (percent of the text width) after its crop changed from `before` to `after`. The part that is
 * kept stays the size it was on the page, as when a picture is cropped in Word: cut half of the width away, and the
 * picture is half as wide. Between 10 and 100 percent, as a figure's width always is.
 */
export function widthAfterCrop(width: number, before: Crop | null, after: Crop | null): number {
  const kept = (crop: Crop | null): number => (crop ? 100 - sound(crop).left - sound(crop).right : 100);
  return Math.round(within((width * kept(after)) / kept(before), 10, 100));
}

/* The flame of the mark. One outline serves everywhere it burns: over each i of the name, at the head of a running
   bar, as the lamp in the top bar that switches the lights, and where the app waits. */

/**
 * The outline of a flame whose round part has its centre at (x, y) and the radius r: a point two radii above the
 * centre, a round part below. So the flame is three radii tall and two wide. Numbers are given to two decimals.
 */
export function flameOutline(x: number, y: number, r: number): string {
  const k = r / 8; // (drawn first with a radius of 8: these are that drawing's measures)
  const n = (value: number): number => Math.round(value * 100) / 100;
  return (
    `M${n(x)} ${n(y - 16 * k)} C${n(x + 1.5 * k)} ${n(y - 10 * k)} ${n(x + 8 * k)} ${n(y - 7 * k)} ${n(x + 8 * k)} ${n(y)} ` +
    `A${n(r)} ${n(r)} 0 0 1 ${n(x - 8 * k)} ${n(y)} C${n(x - 8 * k)} ${n(y - 7 * k)} ${n(x - 1.5 * k)} ${n(y - 10 * k)} ${n(x)} ${n(y - 16 * k)} Z`
  );
}

/** The flame by itself, as the Flame component and the stylesheet's waiting mark draw it: radius 8 around the origin. */
export const FLAME = flameOutline(0, 0, 8);

/** Its paler core, standing low in it. */
export const FLAME_CORE = flameOutline(0, 2.6, 4.4);

/** The box the flame by itself is drawn in, with room for its line: x, y, width, height. */
export const FLAME_BOX = { x: -10, y: -18, width: 20, height: 28 };

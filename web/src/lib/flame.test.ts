import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import { FLAME, FLAME_BOX, FLAME_CORE, flameOutline } from './flame';

describe('flameOutline', () => {
  it("draws the mark's flames as they were drawn before the outline was shared", () => {
    // the flames over the two i of the name: radius 9.5, standing on the height 160
    expect(flameOutline(170, 150.5, 9.5)).toBe('M170 131.5 C171.78 138.63 179.5 142.19 179.5 150.5 A9.5 9.5 0 0 1 160.5 150.5 C160.5 142.19 168.22 138.63 170 131.5 Z');
    expect(flameOutline(354, 150.5, 9.5)).toBe('M354 131.5 C355.78 138.63 363.5 142.19 363.5 150.5 A9.5 9.5 0 0 1 344.5 150.5 C344.5 142.19 352.22 138.63 354 131.5 Z');
  });

  it('is three radii tall and two wide: a point two radii above the centre, a round part below', () => {
    expect(FLAME).toBe('M0 -16 C1.5 -10 8 -7 8 0 A8 8 0 0 1 -8 0 C-8 -7 -1.5 -10 0 -16 Z');
    const numbers = (FLAME.match(/-?\d+(\.\d+)?/g) ?? []).map(Number);
    expect(Math.min(...numbers)).toBe(-16);
    expect(Math.max(...numbers)).toBe(8);
  });

  it('has a box that holds the flame and its line, and a core that lies within the flame', () => {
    expect(FLAME_BOX.y).toBeLessThan(-16);
    expect(FLAME_BOX.y + FLAME_BOX.height).toBeGreaterThan(8);
    expect(FLAME_BOX.x).toBeLessThan(-8);
    expect(FLAME_BOX.x + FLAME_BOX.width).toBeGreaterThan(8);
    const core = (FLAME_CORE.match(/^M(-?[\d.]+) (-?[\d.]+)/) ?? []).slice(1).map(Number);
    expect(core[0]).toBe(0);
    expect(core[1]).toBeGreaterThan(-16); // its point is below the flame's
    expect(FLAME_CORE).toContain('A4.4 4.4');
  });
});

describe('the stylesheet', () => {
  // read from the file: the test runner hands a stylesheet over empty
  const css = readFileSync('src/styles.css', 'utf8');

  it("draws the waiting mark with the mark's own flame", () => {
    expect(css).toContain(`d='${FLAME}'`);
  });

  it("hangs its dark colours on data-theme, never on the system's preference alone", () => {
    // a prefers-color-scheme rule would not follow the lamp in the top bar: write :root[data-theme='dark'] instead
    expect(css).not.toContain('prefers-color-scheme');
    expect(css).toContain(":root[data-theme='dark'] {");
  });
});

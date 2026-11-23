/* Where the pages of a document end.

   The writer shows the document as pages. Each page's text area is held open by a spacer of exactly its height, and
   between two pages stands a gap that text cannot enter, so the browser itself carries each line that does not fit
   over to the next page (editor/pages.ts draws these). What the browser cannot decide is worked out here, from the
   page as it is laid out: how many pages there are, how much of a page a forced page break takes, where a table is
   cut between rows, how much room the footnotes of a page take at its foot, and when a page ends early, as Word
   ends it: so that a paragraph's single first or last line is not left alone, a heading stays with what follows it,
   a line whose footnote would not fit with it goes to the next page with its note, and a paragraph that ends above
   a page's footnotes keeps the space after it.

   `revise` looks at one layout and gives the plan one correction: the first one, top down, since a change on a page
   moves everything after it. The editor lays the page out again and asks again until nothing changes. All lengths
   are CSS pixels, measured down from the top of the first page's text. */

export interface Geometry {
  /** the height of a page's text area */
  text: number;
  /** from the foot of one page's text to the top of the next page's: bottom margin, the space between sheets, top margin */
  gap: number;
  /** the room the short rule above a page's footnotes takes: in Word a paragraph of its own, one single-spaced
      line of the body font. The page's last line stands above it whole, with its line spacing. */
  rule: number;
  /** how far a page's last line may hang below the text area: its extra line spacing, which Word lets hang (0: none) */
  hang?: number;
}

/** A footnote: the line its number stands on, and how tall its text is at the foot of a page. */
export interface Note {
  /** its place among the document's notes, from 0 */
  index: number;
  top: number;
  bottom: number;
  height: number;
  /** the id of the paragraph its number stands in */
  block: string;
}

/**
 * text: paragraphs, headings, lists, quotes, code: its lines go from page to page.  table: cut between rows.
 * figure: a picture standing in the text, kept whole.  float: a picture text wraps around.  break: a forced page break.
 */
export type BlockKind = 'text' | 'table' | 'figure' | 'float' | 'break' | 'other';

export interface Block {
  /** the position before the block in the document, and after it */
  pos: number;
  end: number;
  kind: BlockKind;
  heading: boolean;
  id: string;
  top: number;
  bottom: number;
  /** a float only: where it would stand if nothing held it down, and its height with its margins */
  flow?: number;
  outer?: number;
}

export interface Line {
  top: number;
  bottom: number;
}

/** The paragraph (or heading, list item, code block) that holds the first line at or below a page end. */
export interface Split {
  id: string;
  top: number;
  lines: Line[];
  /** it is the first paragraph of its block: when it goes over whole, so does the block */
  first: boolean;
}

/** The paragraph whose last line is the last line of a page: the page ends after it, not inside it. */
export interface Closing {
  id: string;
  top: number;
  lines: Line[];
  /** the space kept after the paragraph */
  after: number;
}

export interface Span {
  top: number;
  bottom: number;
}

/** One layout of the document. */
export interface Measure {
  /** the spacer that holds each page's text area open, and the gap after each page but the last */
  struts: Span[];
  gaps: Span[];
  /** the top-level blocks in order, wrapped pictures among them */
  blocks: Block[];
  /** every wrapped picture in order, with `flow` and `outer` */
  floats: Block[];
  /** where the content ends: the last line of text, the last picture or table */
  bottom: number;
  /** the footnotes, in the order of their numbers */
  notes: Note[];
  lines: (block: Block) => Line[];
  split: (block: Block, gapTop: number) => Split | null;
  /** the paragraph that ends just above a page end at `gapTop`, where `next` is the first block to reach below
      it, when text ends the page there; with no `next`, the last paragraph of the document */
  closing: (next: Block | null, gapTop: number) => Closing | null;
  /** a table's rows, without the spacers put between them */
  rows: (table: Block) => Span[];
  /** a block or paragraph by its id, as it now stands, with the id of the block after it */
  probe: (id: string) => { top: number; lines: number; next?: string } | null;
}

/**
 * What a decision rested on: this paragraph, with this many lines, this far down its page (null: wherever it
 * stands, for one that the decision itself moves), and followed by this block (a heading: by what it heads). A
 * decision that rested on the page's footnotes names the height of those that stand above where the page stops.
 */
export interface Trigger {
  id: string;
  lines: number;
  top: number | null;
  next?: string;
  notes?: number;
}

/** The end of one page. */
export interface PageEnd {
  /** where in the document its gap is put: after every wrapped picture of the page */
  anchor: number;
  /** the room the page's footnotes take at its foot, their rule included */
  reserve: number;
  /** where the page's text ends when that is earlier than its notes allow, measured down from the page's start */
  stop: number | null;
  why: Trigger[];
  /** the note that did not fit with its line, which is why the page stops before that line: its place among the
      notes, the height of that line's notes, and the height of the notes that did fit */
  note: { index: number; height: number; before: number } | null;
  /** the page ends inside this table, before this row (0: before its first); `height` is the space put there */
  split: { table: number; row: number; height: number } | null;
  /** this wrapped picture was let onto the page and did not fit: not tried again while nothing above it moved */
  held: { pos: number; top: number } | null;
}

export interface Plan {
  /** one for each page but the last */
  ends: PageEnd[];
  /** the height each forced page break takes: the rest of its page */
  breaks: { pos: number; height: number }[];
  /** the height of each table. A table is lifted out of the flow of the text, so that no gap moves it, and the place it leaves is kept this tall. */
  tables: { pos: number; height: number }[];
  /** the room the last page's footnotes take */
  tail: number;
}

export const EMPTY_PLAN: Plan = { ends: [], breaks: [], tables: [], tail: 0 };

export const NEW_END: PageEnd = { anchor: 0, reserve: 0, stop: null, why: [], note: null, split: null, held: null };

/** How far down a page's text may run when nothing stops it early: to its notes, or, with none, to the foot of the
    text area and the little a last line may hang below it. */
export function room(reserve: number, geo: Geometry): number {
  return reserve > 0 ? geo.text - reserve : geo.text + (geo.hang ?? 0);
}

/** How far down from its start a page's text runs: to its notes, or to where it stops early. */
export function textEnd(end: PageEnd | undefined, geo: Geometry, tail = 0): number {
  if (!end) return Math.max(0, room(tail, geo));
  return Math.max(0, Math.min(room(end.reserve, geo), end.stop ?? Infinity));
}

/** lengths this close are the same length: the browser places things to 1/64 of a pixel, and zoom rounds */
const EPS = 0.75;
/** a wrapped picture is let onto a page only with this much room to spare, so that an estimate a few pixels off
    does not move it back and forth */
const SPARE = 4;
/** a page that stops before a line stops this far inside that line's box: the line cannot stay, and the line above,
    which ends where this one begins, is not caught by a rounding */
const INSIDE = 1.5;

const high = (s: Span): number => s.bottom - s.top;
const middle = (l: Line): number => (l.top + l.bottom) / 2;

export function pageCount(plan: Plan): number {
  return plan.ends.length + 1;
}

/** The first row of a table that does not fit above `limit`, when a space already stands before row `at`. Null: all fit. */
export function cutRow(rows: Span[], at: number, tableTop: number, limit: number): number | null {
  const from = Math.min(Math.max(at, 0), rows.length);
  for (let i = 0; i < from; i += 1) if ((rows[i] as Span).bottom > limit + EPS) return i;
  let y = from > 0 ? (rows[from - 1] as Span).bottom : tableTop;
  for (let i = from; i < rows.length; i += 1) {
    const h = high(rows[i] as Span);
    if (y + h > limit + EPS) return i;
    y += h;
  }
  return null;
}

/**
 * Where a page's text must end so that no line is left alone: null when the page may end where it does.
 * `above` lines of the paragraph stand on the page, the rest on the next. Word's widow and orphan control: at least
 * two lines of a paragraph at the foot of a page and two at the head of the next, or the paragraph is not divided.
 */
export function keepTogether(lines: Line[], above: number): number | null {
  const below = lines.length - above;
  if (above < 1 || below < 1 || lines.length < 2) return null;
  if (above === 1 || (below === 1 && above === 2)) return (lines[0] as Line).top; // too few lines to divide: all go over
  if (below === 1) return (lines[above - 1] as Line).top; // a last line alone: the one before goes with it
  return null;
}

/**
 * Where a page with footnotes must end so that the paragraph that ends on it keeps the space after it above the
 * notes: null when it does, or when none of its lines can go over. Word sets it so: above a page's footnotes the
 * space after a paragraph has to fit, where at the foot of a page without notes it may hang. The last line goes
 * over, and the one before it too rather than be left a widow.
 */
export function spaceStop(closing: Closing | null, start: number, limit: number): number | null {
  const last = closing?.lines[closing.lines.length - 1];
  if (!closing || !last || last.bottom + closing.after <= limit + EPS) return null;
  const from = keepTogether(closing.lines, closing.lines.length - 1) ?? last.top;
  return from > start + EPS ? from : null;
}

export function revise(plan: Plan, m: Measure, geo: Geometry): Plan {
  const pages = pageCount(plan);
  if (m.struts.length !== pages || m.gaps.length !== pages - 1 || geo.text <= 0) return plan; // not drawn yet
  const flow = m.blocks.filter((b) => b.kind !== 'float');
  const breaks = flow.filter((b) => b.kind === 'break');
  const taken = (pos: number): number => plan.breaks.find((b) => b.pos === pos)?.height ?? 0;
  const withBreak = (pos: number, height: number): Plan => ({
    ...plan,
    breaks: [...plan.breaks.filter((b) => b.pos !== pos && breaks.some((x) => x.pos === b.pos)), { pos, height }],
  });
  const withEnd = (k: number, end: PageEnd): Plan => ({ ...plan, ends: plan.ends.map((e, i) => (i === k ? end : e)) });
  const trigger = (id: string, top: number, lines: number, start: number): Trigger => ({ id, lines, top: Math.round(top - start) });
  const sameSplit = (a: PageEnd['split'], b: PageEnd['split']): boolean =>
    a === b || (!!a && !!b && a.table === b.table && a.row === b.row && Math.abs(a.height - b.height) <= EPS);
  const freed: Partial<PageEnd> = { stop: null, why: [], note: null }; // a page that ends where its text and notes let it

  // 0. the place each table leaves in the text is as tall as the table
  const tables = flow.filter((b) => b.kind === 'table').map((t) => ({ pos: t.pos, height: high(t) }));
  if (tables.length !== plan.tables.length || tables.some((t, i) => t.pos !== plan.tables[i]?.pos || Math.abs(t.height - (plan.tables[i]?.height ?? 0)) > EPS)) {
    return { ...plan, tables };
  }

  for (let k = 0; k < pages - 1; k += 1) {
    const end = plan.ends[k] as PageEnd;
    const gap = m.gaps[k] as Span;
    const start = (m.struts[k] as Span).top;
    const foot = start + geo.text; // the foot of the page's text area: its notes stand above it
    const want = start + textEnd(end, geo); // where the gap's top should stand
    const before = k > 0 ? (m.gaps[k - 1] as Span).bottom : -Infinity;

    // 1. a forced break takes the rest of its page
    const forced = breaks.find((b) => b.top >= before - EPS && b.top < gap.bottom - EPS);
    if (forced) {
      const needed = Math.max(0, gap.bottom - forced.top);
      if (Math.abs(needed - taken(forced.pos)) > EPS) return withBreak(forced.pos, needed);
    }

    // 2. the gap stands after every wrapped picture of the page: a picture later in the document cannot rise above it
    const low = k > 0 ? (plan.ends[k - 1] as PageEnd).anchor : 0;
    let anchor = Math.max(end.anchor, low);
    let held = end.held;
    // (one that starts its page stays even when it is too tall for it: there is no better place)
    const inside = Math.min(want, foot); // a picture does not hang below the text area as a line's spacing may
    const tooLow = m.floats.find((f) => f.end <= anchor && f.pos >= low && f.bottom > inside + EPS && (f.flow ?? f.top) > start + SPARE);
    if (tooLow) {
      anchor = Math.max(low, tooLow.pos);
      held = { pos: tooLow.pos, top: Math.round((tooLow.flow ?? tooLow.top) - start) };
    } else {
      for (const f of m.floats) {
        if (f.pos < anchor) continue;
        const flowTop = f.flow ?? f.top;
        if (held && held.pos === f.pos && held.top === Math.round(flowTop - start)) break;
        if (flowTop + (f.outer ?? high(f)) <= inside - SPARE) anchor = f.end;
        else break;
      }
    }
    // (a picture let onto the page since, or taken out of the document, is no longer held back)
    if (held && (anchor > held.pos || !m.floats.some((f) => f.pos === held?.pos))) held = null;
    if (anchor !== end.anchor || held !== end.held) return withEnd(k, { ...end, anchor, held });

    // 3. the page's footnotes stand at its foot. A line stays on the page only if its note fits there with it;
    //    the first line whose note does not fit goes to the next page, and the page's text stops before it.
    const on = m.notes.filter((n) => n.top >= start - EPS && n.bottom <= gap.top + EPS);
    const sameLine = (a: Note, b: Note): boolean => Math.abs(a.top - b.top) <= EPS;
    const lineNeed = (of: Note): number => m.notes.reduce((all, n) => all + (sameLine(n, of) ? n.height : 0), 0); // the notes of one line, together
    let sum = 0;
    let lowest = start;
    let kept = 0;
    let fail: Note | null = null;
    for (let i = 0; i < on.length; ) {
      const first = on[i] as Note;
      let j = i;
      while (j < on.length && sameLine(on[j] as Note, first)) j += 1;
      const need = lineNeed(first);
      // (a note on the page's first line stays whatever its length: there is no earlier place to end the page)
      if (first.bottom - start + geo.rule + sum + need <= geo.text + EPS || first.top <= start + EPS) {
        sum += need;
        lowest = Math.max(lowest, first.bottom);
        kept += j - i;
      } else {
        fail = first;
        break;
      }
      i = j;
    }
    const reserve = kept ? Math.max(0, Math.min(geo.rule + sum, geo.text - (lowest - start))) : 0;
    if (end.note) {
      const was = m.notes[end.note.index];
      const holds = !fail && !!was && !on.includes(was) && Math.round(lineNeed(was)) === end.note.height && Math.round(sum) === end.note.before;
      if (!holds) return withEnd(k, { ...end, ...freed, reserve });
    }
    if (fail) {
      const who = m.probe(fail.block);
      return withEnd(k, {
        ...end,
        reserve,
        stop: fail.top - start + INSIDE,
        note: { index: fail.index, height: Math.round(lineNeed(fail)), before: Math.round(sum) },
        why: who ? [{ id: fail.block, lines: who.lines, top: Math.round(who.top - start) }] : [],
      });
    }
    if (Math.abs(reserve - end.reserve) > EPS) return withEnd(k, { ...end, reserve });
    const limit = foot - end.reserve; // as far down as text may run on this page

    // 4. a table that crosses the page end is cut there: a space between two rows carries the rest to the next page
    const table = flow.find((b) => b.kind === 'table' && b.top < limit - EPS && b.bottom > limit + EPS);
    let split: PageEnd['split'] = null;
    if (table) {
      const rows = m.rows(table);
      const mine = end.split && end.split.table === table.pos ? end.split.row : rows.length; // with no space yet, every row stands where it is measured
      let cut = cutRow(rows, mine, table.top, limit);
      const earlier = k > 0 ? (plan.ends[k - 1] as PageEnd).split : null;
      if (cut !== null && earlier && earlier.table === table.pos && earlier.row >= cut) cut = earlier.row + 1; // a row taller than a page runs on
      if (cut === 0 && table.top <= start + SPARE) cut = 1; // and so does one that starts its page
      if (cut !== null && cut < rows.length) {
        split = { table: table.pos, row: cut, height: Math.max(0, foot - (cut > 0 ? (rows[cut - 1] as Span).bottom : table.top)) + geo.gap };
      }
    }
    if (!sameSplit(split, end.split)) {
      // the table grows or shrinks by the space that changes, and its place with it
      const grown = (pos: number): number => (split?.table === pos ? split.height : 0) - (end.split?.table === pos ? end.split.height : 0);
      return { ...withEnd(k, { ...end, split }), tables: plan.tables.map((t) => ({ ...t, height: t.height + grown(t.pos) })) };
    }

    // 5. the page ends early rather than leave a line alone, or a heading without what it heads
    if (forced || (split && split.row > 0)) {
      if (end.stop !== null && !end.note) return withEnd(k, { ...end, ...freed });
      continue;
    }
    // a wrapped picture that did not fit goes to the next page, and the text after it with it: the page stops where
    // the picture would have begun
    const carried = m.floats.find((f) => f.pos >= end.anchor); // the first picture after the gap
    const itsPlace = carried ? (carried.flow ?? carried.top) : 0;
    const before_picture = carried && carried.top >= gap.top - EPS && itsPlace > start + SPARE && itsPlace < Math.min(foot, start + room(end.reserve, geo)) - EPS ? itsPlace : null;
    const moved = end.why.some((t) => {
      const now = m.probe(t.id);
      if (t.notes !== undefined && Math.round(sum) !== t.notes) return true; // the notes it was measured against are not the same
      return !now || now.lines !== t.lines || (t.top !== null && Math.round(now.top - start) !== t.top) || (t.next !== undefined && now.next !== t.next);
    });
    const forPicture = before_picture !== null && end.stop !== null && Math.abs(start + end.stop - before_picture) <= EPS;
    if (moved || (end.stop !== null && end.why.length === 0 && !end.note && !forPicture)) return withEnd(k, { ...end, ...freed });
    if (before_picture !== null && before_picture < want - EPS) return withEnd(k, { ...end, stop: before_picture - start });
    const next = flow.find((b) => b.bottom > gap.top + EPS && (b.kind === 'text' || b.kind === 'table' || b.kind === 'figure')) ?? null;
    const at = next?.kind === 'text' ? m.split(next, gap.top) : null;
    const above = at ? at.lines.filter((l) => middle(l) < gap.top).length : 0;
    let target: number | null = null;
    let why = end.why;
    if (at && above >= 1) {
      target = keepTogether(at.lines, above);
      if (target !== null && !why.some((t) => t.id === at.id)) why = [...why, trigger(at.id, at.top, at.lines.length, start)];
    } else if (next && (!at || at.first)) {
      // the block goes over whole: headings just before it go with it
      const heads: Trigger[] = [];
      let after = next.id;
      for (let i = flow.indexOf(next) - 1; i >= 0; i -= 1) {
        const head = flow[i] as Block;
        if (!head.heading || head.top <= start + EPS || head.bottom > gap.top + EPS) break;
        const lines = m.lines(head);
        target = lines[0]?.top ?? head.top;
        heads.forEach((t) => (t.top = null)); // only the first of them stays where it stood: the others follow it over
        heads.push({ ...trigger(head.id, head.top, lines.length, start), next: after });
        after = head.id;
      }
      // what goes over after them is part of the reason, wherever the change puts it
      if (target !== null) {
        const over: Trigger = at ? { id: at.id, lines: at.lines.length, top: null } : { id: next.id, lines: m.probe(next.id)?.lines ?? 0, top: null };
        why = [...why.map((t) => ({ ...t, top: null })), over, ...heads];
      }
    }
    // the page ends after a paragraph, above its footnotes: the space after that paragraph stays above them
    if (target === null && end.reserve > 0 && (!at || above === 0)) {
      const closing = m.closing(next, gap.top);
      const from = closing && (closing.lines[closing.lines.length - 1] as Line).bottom <= gap.top + EPS ? spaceStop(closing, start, limit) : null;
      if (closing && from !== null) {
        target = from;
        const under = on.reduce((all, n) => all + (n.top < from - EPS ? n.height : 0), 0);
        why = [...why.filter((t) => t.id !== closing.id), { ...trigger(closing.id, closing.top, closing.lines.length, start), notes: Math.round(under) }];
      }
    }
    if (target !== null && target > start + EPS && target + INSIDE < want - EPS) {
      // (a note that stopped the page lower is still the reason no later line comes back: it now counts the notes above this stop)
      const stopAt = target;
      const before = Math.round(on.reduce((all, n) => all + (n.top < stopAt - EPS ? n.height : 0), 0));
      return withEnd(k, { ...end, stop: target - start + INSIDE, why, note: end.note ? { ...end.note, before } : null });
    }
  }

  // the last page: its notes stand at its foot too, and whatever does not fit above them asks for another page
  const lastStart = (m.struts[pages - 1] as Span).top;
  const onLast = m.notes.filter((n) => n.top >= lastStart - EPS);
  const tail = onLast.length ? Math.min(geo.rule + onLast.reduce((all, n) => all + n.height, 0), geo.text) : 0;
  if (Math.abs(tail - plan.tail) > EPS) return { ...plan, tail };
  const lastFull = lastStart + room(plan.tail, geo);
  const prior = pages > 1 ? (m.gaps[pages - 2] as Span).bottom : -Infinity;
  const forced = breaks.find((b) => b.top >= prior - EPS);
  if (forced) {
    const needed = Math.max(0, lastStart + geo.text - forced.top) + geo.gap;
    if (Math.abs(needed - taken(forced.pos)) > EPS) return withBreak(forced.pos, needed);
  }
  if (plan.breaks.some((b) => !breaks.some((x) => x.pos === b.pos))) {
    return { ...plan, breaks: plan.breaks.filter((b) => breaks.some((x) => x.pos === b.pos)) };
  }

  // as many pages as the content fills, and no more. On a last page with footnotes the last paragraph keeps the
  // space after it above them, as on any other page: when it does not, a page more takes its last lines.
  const over = m.bottom - lastFull;
  const cramped = plan.tail > 0 && spaceStop(m.closing(null, Infinity), lastStart, lastStart + geo.text - plan.tail) !== null;
  if (over > EPS || cramped) {
    const more = Math.max(1, Math.ceil(over / geo.text));
    const anchor = plan.ends[pages - 2]?.anchor ?? 0;
    return { ...plan, tail: 0, ends: [...plan.ends, ...Array.from({ length: more }, () => ({ ...NEW_END, anchor }))] };
  }
  let keep = pages;
  while (keep > 1 && m.bottom <= (m.gaps[keep - 2] as Span).top + EPS) keep -= 1;
  if (keep < pages) return { ...plan, tail: (plan.ends[keep - 1] as PageEnd).reserve, ends: plan.ends.slice(0, keep - 1) };
  return plan;
}

/** Group the boxes of a paragraph's text into its lines, top to bottom. Boxes of one line overlap in height. */
export function linesOf(boxes: Span[]): Line[] {
  const sorted = boxes.filter((b) => b.bottom > b.top).sort((a, b) => a.top - b.top || a.bottom - b.bottom);
  const out: Line[] = [];
  for (const box of sorted) {
    const line = out[out.length - 1];
    if (line && middle(box) < line.bottom) {
      line.bottom = Math.max(line.bottom, box.bottom);
    } else out.push({ top: box.top, bottom: box.bottom });
  }
  return out;
}

/** The plan after a change to the document: positions follow the text; `map` gives a position's new place, or null when what stood there is gone. */
export function mapPlan(plan: Plan, map: (pos: number, side: -1 | 1) => number | null): Plan {
  return {
    ends: plan.ends.map((end) => {
      const table = end.split ? map(end.split.table, 1) : null;
      const heldAt = end.held ? map(end.held.pos, 1) : null;
      return {
        ...end,
        anchor: map(end.anchor, -1) ?? 0,
        split: end.split && table !== null ? { ...end.split, table } : null,
        held: end.held && heldAt !== null ? { ...end.held, pos: heldAt } : null,
      };
    }),
    breaks: plan.breaks.flatMap((b) => {
      const pos = map(b.pos, 1);
      return pos === null ? [] : [{ ...b, pos }];
    }),
    tables: plan.tables.flatMap((t) => {
      const pos = map(t.pos, 1);
      return pos === null ? [] : [{ ...t, pos }];
    }),
    tail: plan.tail,
  };
}

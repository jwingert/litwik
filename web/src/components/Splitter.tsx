import { type JSX, type KeyboardEvent, type PointerEvent, useLayoutEffect, useRef, useState } from 'react';

import { draggedWidth, keepPane, keptPane, PANES, type PaneName, paneWidth } from '../lib/panes';

/** The panes whose line shows a grip, in the middle of its height. */
const GRIPPED: PaneName[] = ['chat', 'write', 'over'];

/**
 * The line between two panes: dragged, it gives the pane named `pane` more or less of the room; the arrow keys move
 * it too, and a double click gives the pane its own width back. The width is kept for the next visit.
 *
 * It stands in the frame that lays the two panes out (a grid; position: relative), as that frame's child, and its
 * left edge is the border between the panes. The pane lies on the frame's `side`. The wanted width is written on the
 * frame as the custom property --pane-<name>; the stylesheet gives the pane's column that width as far as the pane
 * beside it has room left, and puts this line where the column begins. Nothing is drawn again while it is dragged.
 */
export function Splitter({ pane, side, label }: { pane: PaneName; side: 'left' | 'right'; label: string }): JSX.Element {
  const line = useRef<HTMLDivElement>(null);
  const grab = useRef<number | null>(null); // where on the line the pointer took hold, from the line's left edge
  const [width, setWidth] = useState<number | null>(() => keptPane(pane));
  const [dragging, setDragging] = useState(false);
  const least = PANES[pane];
  const property = `--pane-${pane}`;

  const put = (wanted: number | null): void => {
    const frame = line.current?.parentElement;
    if (!frame) return;
    if (wanted === null) frame.style.removeProperty(property);
    else frame.style.setProperty(property, `${paneWidth(wanted, least, frame.getBoundingClientRect().width)}px`);
  };
  // the width as it is on the page now: from the line's left edge, which is the border between the panes, to the frame's side
  const measured = (): number | null => {
    const el = line.current;
    const frame = el?.parentElement;
    if (!el || !frame) return null;
    return draggedWidth(side, el.getBoundingClientRect().left, frame.getBoundingClientRect());
  };
  // what is kept is the width the pane got: the stylesheet may have given less than was wanted
  const settle = (wanted: number | null): void => {
    put(wanted);
    const got = wanted === null ? null : Math.round(measured() ?? wanted);
    if (got !== null) put(got);
    keepPane(pane, got);
    setWidth(got);
  };

  // the kept width, on the frame before the first paint
  useLayoutEffect(() => {
    const kept = keptPane(pane);
    if (kept !== null) put(kept);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const end = (event: PointerEvent<HTMLDivElement>): void => {
    if (grab.current === null) return;
    grab.current = null;
    setDragging(false);
    document.body.classList.remove('is-resizing');
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    const now = measured();
    if (now !== null) settle(now);
  };
  const onKey = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    const now = measured();
    if (now === null) return;
    event.preventDefault();
    const outward = (event.key === 'ArrowLeft') === (side === 'right'); // the line moves away from the pane's side: the pane grows
    settle(now + (outward ? 24 : -24));
  };

  return (
    <div
      ref={line}
      className={`splitter splitter--${pane}${dragging ? ' is-dragging' : ''}`}
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={least}
      aria-valuenow={width ?? undefined}
      tabIndex={0}
      title="Drag to resize"
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        grab.current = event.clientX - event.currentTarget.getBoundingClientRect().left;
        event.currentTarget.setPointerCapture(event.pointerId);
        document.body.classList.add('is-resizing');
        setDragging(true);
        event.preventDefault(); // no text is selected along the way
      }}
      onPointerMove={(event) => {
        const frame = event.currentTarget.parentElement;
        if (grab.current === null || !frame) return;
        put(draggedWidth(side, event.clientX - grab.current, frame.getBoundingClientRect()));
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onDoubleClick={() => settle(null)}
      onKeyDown={onKey}
    >
      {GRIPPED.includes(pane) ? <span className="splitter__grip" /> : null}
    </div>
  );
}

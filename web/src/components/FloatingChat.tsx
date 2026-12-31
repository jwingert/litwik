import { ChevronUp, GripVertical, MessageSquare, Minus, PanelRight, X } from 'lucide-react';
import { type JSX, type KeyboardEvent, type PointerEvent, useEffect, useRef, useSyncExternalStore } from 'react';

import { type Box, closeChat, dockChat, type Edge, firstBox, fitBox, keepBox, minimizeChat, sizedBox, useChatSpot, type View } from '../lib/chatspot';
import { AgentPane } from './AgentPane';
import { useTabs } from './ChatProvider';

const EDGES: Edge[] = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];
const STEP = 24; // what one press of an arrow key moves or sizes, in px

/** The chat away from its side: a window that floats over the page, or minimized to a tab at the bottom right. */
export function FloatingChat(): JSX.Element | null {
  const spot = useChatSpot();
  const { tabs, shown } = useTabs();
  if (!spot.open || (spot.place === 'docked' && !spot.minimized)) return null;
  const name = tabs.find((t) => t.id === shown)?.title ?? 'New chat';
  if (!spot.minimized) return <ChatWindow name={name} kept={spot.box} />;
  return (
    <button type="button" className="chattab" title={name} onClick={() => window.dispatchEvent(new CustomEvent('litwik:chat'))}>
      <MessageSquare size={14} />
      <span className="chattab__name">{name}</span>
      {tabs.some((t) => t.attention) ? (
        <span className="badge warn">Waits for you</span>
      ) : tabs.some((t) => t.busy) ? (
        <span className="agent__tabbusy" role="img" aria-label="Working" />
      ) : null}
      <ChevronUp size={14} />
    </button>
  );
}

const viewNow = (): View => ({ width: window.innerWidth, height: window.innerHeight });

function watchView(watch: () => void): () => void {
  window.addEventListener('resize', watch);
  return () => window.removeEventListener('resize', watch);
}

interface Drag {
  pointer: number;
  /** the edge that is dragged; null: the whole window */
  edge: Edge | null;
  x: number;
  y: number;
  /** the box when the drag began */
  from: Box;
  /** the box as it is shown now; null until the pointer moves */
  now: Box | null;
}

/**
 * The window: dragged by its title bar and sized by its edges and corners; the grip does both with the arrow keys.
 * During a drag the box is written on the element and nothing is drawn again; it is kept when the drag ends.
 */
function ChatWindow({ name, kept }: { name: string; kept: Box | null }): JSX.Element {
  const frame = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);
  const width = useSyncExternalStore(watchView, () => window.innerWidth);
  const height = useSyncExternalStore(watchView, () => window.innerHeight);
  const view = { width, height };
  const box = fitBox(drag.current?.now ?? kept ?? firstBox(view), view); // (drawn again during a drag, it stays where it was dragged)

  // the window went away during a drag: nothing is kept
  useEffect(
    () => () => {
      if (drag.current) document.body.classList.remove('is-moving');
      drag.current = null;
    },
    [],
  );

  const changed = (from: Box, edge: Edge | null, dx: number, dy: number): Box => {
    const now = viewNow();
    return fitBox(edge ? sizedBox(from, edge, dx, dy, now) : { ...from, left: from.left + dx, top: from.top + dy }, now);
  };
  const put = (next: Box): void => {
    if (!frame.current) return;
    for (const side of ['left', 'top', 'width', 'height'] as const) frame.current.style[side] = `${next[side]}px`;
  };

  const start = (event: PointerEvent<HTMLDivElement>, edge: Edge | null): void => {
    if (event.button !== 0 || drag.current) return;
    if ((event.target as Element).closest('.chatwindow__buttons')) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointer: event.pointerId, edge, x: event.clientX, y: event.clientY, from: box, now: null };
    document.body.classList.add('is-moving');
  };
  const move = (event: PointerEvent<HTMLDivElement>): void => {
    const held = drag.current;
    if (held?.pointer !== event.pointerId) return;
    held.now = changed(held.from, held.edge, event.clientX - held.x, event.clientY - held.y);
    put(held.now);
  };
  const end = (event: PointerEvent<HTMLDivElement>): void => {
    const held = drag.current;
    if (held?.pointer !== event.pointerId) return;
    drag.current = null;
    document.body.classList.remove('is-moving');
    if (!held.now) return; // a press that did not move
    const last = fitBox(held.now, viewNow());
    put(last);
    keepBox(last);
  };
  const dragged = (edge: Edge | null) => ({
    onPointerDown: (event: PointerEvent<HTMLDivElement>) => start(event, edge),
    onPointerMove: move,
    onLostPointerCapture: end, // (it follows pointerup and pointercancel)
  });

  const onKey = (event: KeyboardEvent<HTMLButtonElement>): void => {
    const [dx, dy] = { ArrowLeft: [-STEP, 0], ArrowRight: [STEP, 0], ArrowUp: [0, -STEP], ArrowDown: [0, STEP] }[event.key] ?? [0, 0];
    if ((!dx && !dy) || event.altKey || event.ctrlKey || event.metaKey || drag.current) return;
    event.preventDefault();
    keepBox(changed(box, event.shiftKey ? 'se' : null, dx ?? 0, dy ?? 0));
  };

  return (
    <div ref={frame} className="chatwindow" role="dialog" aria-label={name} style={box}>
      <div className="chatwindow__bar" {...dragged(null)}>
        <button type="button" className="chatwindow__grip" title="Move the chat" aria-label="Move the chat" onKeyDown={onKey}>
          <GripVertical size={14} />
        </button>
        <b className="chatwindow__name">{name}</b>
        <span className="chatwindow__buttons">
          <button type="button" className="chatbtn" title="Dock the chat" aria-label="Dock the chat" onClick={dockChat}>
            <PanelRight size={14} />
          </button>
          <button type="button" className="chatbtn" title="Minimize the chat" aria-label="Minimize the chat" onClick={minimizeChat}>
            <Minus size={14} className="chatbtn__low" />
          </button>
          <button type="button" className="chatbtn" title="Close the chat" aria-label="Close the chat" onClick={closeChat}>
            <X size={14} />
          </button>
        </span>
      </div>
      <AgentPane embedded />
      {EDGES.map((edge) => (
        <div key={edge} className={`chatwindow__edge chatwindow__edge--${edge}`} {...dragged(edge)} />
      ))}
    </div>
  );
}

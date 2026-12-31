import { useCallback, useEffect, useRef, useState } from 'react';

import { currentSpot, isAway, useChatSpot } from '../lib/chatspot';

export type Panel = 'chat' | 'cite' | 'figures' | 'files' | 'check';
const PANELS: Panel[] = ['chat', 'cite', 'figures', 'files', 'check'];
const PANEL_KEPT = 'litwik.write.panel';

/** The side panel last used, or the chat. */
function keptPanel(): Panel {
  try {
    const kept = localStorage.getItem(PANEL_KEPT) as Panel | null;
    return kept && PANELS.includes(kept) ? kept : 'chat';
  } catch {
    return 'chat';
  }
}

export interface SidePanel {
  /** the tab that shows; never the chat while the chat is away */
  tab: Panel;
  /** the chat floats or is minimized: the panel is closed until it is called for */
  away: boolean;
  /** the panel was called for: it shows where it is not always beside the page (a narrow window, or the chat away) */
  drawer: boolean;
  /** Share & review stands in the panel's place; closing it brings back the tab that was there */
  reviewing: boolean;
  setPanel: (next: Panel) => void;
  setDrawer: (open: boolean) => void;
  showReview: (open: boolean) => void;
}

/** The writer's side panel: which tab it shows, and whether it is called for. Where the chat stands is lib/chatspot's. */
export function useSidePanel(): SidePanel {
  const away = isAway(useChatSpot());
  const [panel, showPanel] = useState<Panel>(keptPanel);
  const [drawer, setDrawer] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const shown = useRef({ panel, drawer, reviewing });
  shown.current = { panel, drawer, reviewing };
  const setPanel = useCallback((next: Panel): void => {
    showPanel(next);
    setReviewing(false);
    setDrawer(true);
    try {
      localStorage.setItem(PANEL_KEPT, next);
    } catch {
      /* remembering the panel is a convenience only */
    }
  }, []);
  const showReview = useCallback((open: boolean): void => {
    setReviewing(open);
    setDrawer(open);
  }, []);

  // the chat leaves the panel: the page gets the room; it comes back: its tab comes forward
  const wasAway = useRef(away);
  useEffect(() => {
    if (wasAway.current === away) return;
    wasAway.current = away;
    if (away) setDrawer(false);
    else setPanel('chat');
  }, [away, setPanel]);

  // the chat was called for (the Chat button, "Ask the agent" on a selection, a prepared request): bring its tab forward
  useEffect(() => {
    const onChat = (event: Event): void => {
      if (isAway(currentSpot())) return; // the shell opens it where it stands
      // the Chat button of the top bar puts the panel away again when the chat is already showing
      if ((event as CustomEvent<string>).detail === 'toggle' && shown.current.drawer && !shown.current.reviewing && shown.current.panel === 'chat') setDrawer(false);
      else setPanel('chat');
    };
    const calls = ['litwik:chat', 'litwik:ask', 'litwik:send'];
    calls.forEach((call) => window.addEventListener(call, onChat));
    return () => calls.forEach((call) => window.removeEventListener(call, onChat));
  }, [setPanel]);

  return { tab: away && panel === 'chat' ? 'cite' : panel, away, drawer, reviewing, setPanel, setDrawer, showReview };
}

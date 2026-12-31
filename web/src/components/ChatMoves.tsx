import { Copy, Minus } from 'lucide-react';
import type { JSX } from 'react';

import { floatChat, minimizeChat } from '../lib/chatspot';

/** The docked chat's two ways out of its side: into a floating window, and down to the tab (FloatingChat shows both). */
export function ChatMoves(): JSX.Element {
  return (
    <>
      <button type="button" className="chatbtn" title="Float the chat" aria-label="Float the chat" onClick={floatChat}>
        <Copy size={14} className="chatbtn__float" />
      </button>
      <button type="button" className="chatbtn" title="Minimize the chat" aria-label="Minimize the chat" onClick={minimizeChat}>
        <Minus size={14} className="chatbtn__low" />
      </button>
    </>
  );
}

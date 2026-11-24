import { MessageSquare } from 'lucide-react';
import type { JSX } from 'react';

import type { SetupRequest } from '../../lib/build';

/** Requests about this part of the setup, put to the chat with one click: each goes into the message box, to be changed or sent as it is. */
export function AskChat({ requests }: { requests: SetupRequest[] }): JSX.Element {
  return (
    <div className="askchat" aria-label="Requests to put to the chat">
      <span className="muted small">
        <MessageSquare size={13} /> Ask the chat to
      </span>
      {requests.map((request) => (
        <button key={request.id} type="button" className="btn small" title={request.prompt} onClick={() => window.dispatchEvent(new CustomEvent('litwik:ask', { detail: request.prompt }))}>
          {request.label}
        </button>
      ))}
    </div>
  );
}

/* Stop litwik from the app: the service exits (open chats end, running steps are stopped), then this tab says so. The
   same as `litwik stop` (stop.py). While work is running the service says what, and the person confirms a second time. */

import { Power } from 'lucide-react';
import { type JSX, useState } from 'react';

import { headersFor } from '../lib/request';

interface StopAnswer {
  ok: boolean;
  busy?: string[];
  error?: string;
}

async function askStop(force: boolean): Promise<{ status: number; data: StopAnswer }> {
  const body = { force };
  const response = await fetch('/api/service/stop', { method: 'POST', headers: headersFor(body), body: JSON.stringify(body) });
  let data: StopAnswer = { ok: false };
  try {
    data = (await response.json()) as StopAnswer;
  } catch {
    /* no JSON: the status says enough */
  }
  return { status: response.status, data };
}

export function StopService(): JSX.Element {
  const [state, setState] = useState<'idle' | 'stopping' | 'stopped'>('idle');
  const [error, setError] = useState('');

  const stop = async (): Promise<void> => {
    if (!window.confirm('Stop litwik? The service exits; click the litwik icon to start it again.')) return;
    setState('stopping');
    setError('');
    try {
      let answer = await askStop(false);
      if (answer.status === 409) {
        const busy = (answer.data.busy ?? []).map((b) => `• ${b}`).join('\n');
        if (!window.confirm(`Still running:\n${busy}\n\nStop litwik anyway? That work is stopped.`)) {
          setState('idle');
          return;
        }
        answer = await askStop(true);
      }
      if (answer.status !== 200) throw new Error(answer.data.error ?? `the service answered HTTP ${answer.status}`);
      setState('stopped');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setState('idle');
    }
  };

  if (state === 'stopped')
    return (
      <div className="stopped" role="alertdialog" aria-label="litwik stopped">
        <div className="stopped__card">
          <Power size={28} />
          <h1>litwik has stopped</h1>
          <p>You can close this tab. Click the litwik icon to start it again.</p>
        </div>
      </div>
    );
  return (
    <>
      <button type="button" className="stop-service" title="Stop litwik (the service exits)" disabled={state === 'stopping'} onClick={() => void stop()}>
        <Power size={13} /> <span className="label">{state === 'stopping' ? 'Stopping…' : 'Stop litwik'}</span>
      </button>
      {error ? <div className="stop-service__error">Not stopped: {error}</div> : null}
    </>
  );
}

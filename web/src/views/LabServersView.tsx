import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy } from 'lucide-react';
import { type FormEvent, type JSX, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { ErrorNote, Spinner } from '../components/common';
import { SERVERS } from '../components/Shell';
import { type Connected, remotesApi } from '../remotesApi';

/** A text to copy, with its Copy button. With no clipboard the text stays on the page to select by hand. */
function CopyBlock({ label, text }: { label: string; text: string }): JSX.Element {
  const [copied, setCopied] = useState(false);
  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="connection__command">
      <span className="muted small">{label}</span>
      <pre>
        <code>{text}</code>
      </pre>
      <button type="button" className="btn small" onClick={() => void copy()} title={`Copy ${label}`}>
        <Copy size={12} /> {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  );
}

/** The lab server wikis this computer reads: connect one with a member's token, see the connected ones, disconnect one.
    Shown at /<wiki>/servers and at /_servers (outside any wiki). */
export function LabServersView(): JSX.Element {
  const { wiki: open } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const remotes = useQuery({ queryKey: ['remotes'], queryFn: ({ signal }) => remotesApi.list(signal) });
  const [url, setUrl] = useState('');
  const [alias, setAlias] = useState('');
  const [token, setToken] = useState('');
  const [wiki, setWiki] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [made, setMade] = useState<Connected | null>(null);
  const [leaving, setLeaving] = useState('');
  const [leaveError, setLeaveError] = useState<unknown>(null);

  const refresh = async (): Promise<void> => {
    await Promise.all([queryClient.invalidateQueries({ queryKey: ['wikis'] }), queryClient.invalidateQueries({ queryKey: ['remotes'] })]);
  };

  const connect = (event: FormEvent): void => {
    event.preventDefault();
    const sent = token;
    setToken(''); // the token is cleared after each try
    setError(null);
    setMade(null);
    setBusy(true);
    remotesApi
      .connect({ url: url.trim(), alias: alias.trim(), token: sent, wiki: wiki.trim() })
      .then(async (got) => {
        setMade(got);
        await refresh();
      })
      .catch(setError)
      .finally(() => setBusy(false));
  };

  const disconnect = (name: string): void => {
    setLeaving(name);
    setLeaveError(null);
    remotesApi
      .disconnect(name)
      .then(async () => {
        if (made?.alias === name) setMade(null);
        await refresh();
        if (open === name) navigate(SERVERS); // this page was open inside the wiki just disconnected
      })
      .catch(setLeaveError)
      .finally(() => setLeaving(''));
  };

  const list = remotes.data?.remotes ?? [];

  return (
    <div className="page">
      <h1>Lab servers</h1>
      <p className="muted">Wikis on a lab server, for every wiki on this computer</p>

      <form className="listform" onSubmit={connect}>
        <input className="input" aria-label="URL" placeholder="URL" value={url} onChange={(e) => setUrl(e.target.value)} />
        <input className="input" aria-label="Name" placeholder="lab-ac" value={alias} onChange={(e) => setAlias(e.target.value)} />
        <input className="input" type="password" aria-label="Token" placeholder="Token" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} />
        <input className="input" aria-label="Server wiki (optional)" placeholder="Server wiki (optional)" value={wiki} onChange={(e) => setWiki(e.target.value)} />
        <button type="submit" className="btn" disabled={busy || !url.trim() || !alias.trim() || !token.trim()}>
          Connect
        </button>
      </form>
      {error ? <ErrorNote error={error} /> : null}

      {made ? (
        <div>
          <p>
            Connected {made.alias}: {made.title}
          </p>
          <CopyBlock label=".mcp.json entry" text={JSON.stringify(made.mcp, null, 2)} />
          <CopyBlock label="export line" text={made.export} />
        </div>
      ) : null}

      <h2>Connected</h2>
      {remotes.isLoading ? <Spinner /> : null}
      {remotes.isError ? <ErrorNote error={remotes.error} /> : null}
      {leaveError ? <ErrorNote error={leaveError} /> : null}
      {remotes.isSuccess && list.length === 0 ? <p className="muted">None</p> : null}
      {list.length ? (
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>URL</th>
              <th>Wiki</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {list.map((r) => (
              <tr key={r.alias}>
                <td>{r.alias}</td>
                <td>{r.url}</td>
                <td>{r.wiki}</td>
                <td>
                  <Link to={`/${encodeURIComponent(r.alias)}`}>Open</Link>{' '}
                  <button type="button" className="btn small" disabled={leaving !== ''} onClick={() => disconnect(r.alias)}>
                    Disconnect
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </div>
  );
}

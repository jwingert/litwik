import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type JSX, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { builderApi, type WikiRow } from '../builderApi';
import { NewWikiForm } from '../components/builder/NewWikiForm';
import { ErrorNote } from '../components/common';
import { Logo } from '../components/Logo';

/** Where a wiki made in the app opens: its scope, with the request to set it up waiting in the chat. */
export function setupAddress(name: string): string {
  return `/${name}/build?tab=scope&ask=setup`;
}

/** What the app shows on a machine with no wiki yet: the form that makes the first one. */
export function FirstWikiView(): JSX.Element {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [path, setPath] = useState('');
  const [error, setError] = useState<unknown>(null);

  const open = async (row: WikiRow, to: string): Promise<void> => {
    await queryClient.invalidateQueries(); // the service has just started around this wiki: everything asked before is out of date
    navigate(to || `/${row.name}`);
  };
  const register = (event: FormEvent): void => {
    event.preventDefault();
    setError(null);
    builderApi
      .register(path, '')
      .then((row) => open(row, ''))
      .catch(setError);
  };

  return (
    <div className="page build firstwiki">
      <Logo label="litwik" />
      <h1>Your first wiki</h1>
      <p className="sub">Say what it is about. litwik finds the papers, makes them searchable and, if you want, has an agent read them into pages.</p>
      <NewWikiForm onMade={(row) => open(row, setupAddress(row.name))} />
      <details className="more">
        <summary className="muted small">I already have a wiki folder</summary>
        {error ? <ErrorNote error={error} /> : null}
        <form className="card form-card" onSubmit={register}>
          <label className="field wide">
            <span>Its folder (the one that holds wiki.toml)</span>
            <input className="input" value={path} onChange={(e) => setPath(e.target.value)} />
          </label>
          <div className="form-card__foot">
            <span />
            <button type="submit" className="btn" disabled={!path.trim()}>
              Add it
            </button>
          </div>
        </form>
      </details>
    </div>
  );
}

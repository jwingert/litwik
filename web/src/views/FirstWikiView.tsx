import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type JSX, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { api } from '../api';
import { builderApi, type WikiRow } from '../builderApi';
import { NewWikiForm } from '../components/builder/NewWikiForm';
import { ErrorNote } from '../components/common';
import { Logo } from '../components/Logo';
import { SERVERS } from '../components/Shell';

/** Where a wiki made in the app opens: its Build page, where the build starts at once, unless auto-generate was
 * turned off on the form. (Told by the router's state,
 * not the address: a link from anywhere can carry an address, and a build costs.) */
export function setupAddress(name: string): string {
  return `/${name}/build`;
}

/** The router state that tells the Build page to start the build. */
export const START_BUILD = { go: true } as const;

/** The form that makes a wiki: what the app shows on a machine with none yet, and what "New wiki…" opens. */
export function FirstWikiView(): JSX.Element {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const [path, setPath] = useState('');
  const [error, setError] = useState<unknown>(null);

  const open = async (row: WikiRow, to: string, start = false): Promise<void> => {
    await queryClient.invalidateQueries(); // the service has just started around this wiki: everything asked before is out of date
    navigate(to || `/${row.name}`, start ? { state: START_BUILD } : undefined);
  };
  const register = (event: FormEvent): void => {
    event.preventDefault();
    setError(null);
    builderApi
      .register(path, '')
      .then((row) => open(row, ''))
      .catch(setError);
  };
  const back = wikis.data?.[0];

  return (
    <div className="page lean firstwiki">
      <Logo label="litwik" />
      <NewWikiForm onMade={(row, auto) => open(row, setupAddress(row.name), auto)} />
      <p className="lean__back">
        <Link to={SERVERS}>Connect a lab server wiki</Link>
      </p>
      <details className="lean__more">
        <summary>A wiki folder that already exists</summary>
        {error ? <ErrorNote error={error} /> : null}
        <form className="listform__row" onSubmit={register}>
          <input className="input" aria-label="The folder that holds wiki.toml" placeholder="The folder that holds wiki.toml" value={path} onChange={(e) => setPath(e.target.value)} />
          <button type="submit" className="btn small" disabled={!path.trim()}>
            Add
          </button>
        </form>
      </details>
      {back ? (
        <p className="lean__back">
          <Link to={`/${back.name}`}>Back to {back.title}</Link>
        </p>
      ) : null}
    </div>
  );
}

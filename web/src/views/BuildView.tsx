import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type JSX, useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useOutletContext, useSearchParams } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { builderApi, type WikiRow } from '../builderApi';
import { AdvancedTab } from '../components/builder/AdvancedTab';
import { NewWikiForm } from '../components/builder/NewWikiForm';
import { ScopeTab } from '../components/builder/ScopeTab';
import { SetupTab } from '../components/builder/SetupTab';
import { UpdatesTab } from '../components/builder/UpdatesTab';
import { ErrorNote, Spinner } from '../components/common';
import { type BuildTab, showSetup, tabOf } from '../lib/updates';
import { setupAddress } from './FirstWikiView';

const LABELS: Record<BuildTab, string> = { updates: 'Updates', scope: 'Scope and sources', wikis: 'Wikis', setup: 'Setup', advanced: 'Advanced' };

/** Build: one page that keeps the open wiki up to date (Updates), what belongs in it (Scope and sources), the wikis on
    this machine, and, out of the way, single steps, questions and models (Advanced). Setup shows when something is missing. */
export function BuildView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const [params, setParams] = useSearchParams();
  const { tab, open } = tabOf(params.get('tab'), params.get('open'));
  const state = useQuery({ queryKey: ['builder', wiki.name], queryFn: () => builderApi.state(wiki.name), staleTime: 0 });
  // Setup is a tab only while something is missing on this computer (or while it is the tab that is open)
  const setup = useQuery({ queryKey: ['setup', wiki.name], queryFn: () => builderApi.setup(wiki.name), staleTime: 60_000 });
  const openalex = setup.data?.keys.find((k) => k.id === 'openalex');
  const withSetup = showSetup(setup.data?.counts.missing ?? 0, !openalex || openalex.present || openalex.in_environment, tab === 'setup');
  const tabs = (['updates', 'scope', 'wikis', 'setup', 'advanced'] as const).filter((t) => t !== 'setup' || withSetup);
  const queryClient = useQueryClient();
  const reload = useCallback((): void => void queryClient.invalidateQueries({ queryKey: ['builder', wiki.name] }), [queryClient, wiki.name]);
  // what is typed in a tab and not saved yet, and whether the chat has changed the saved setup meanwhile
  const dirty = useRef(false);
  const setDirty = useCallback((now: boolean): void => void (dirty.current = now), []);
  const [behind, setBehind] = useState(false);
  useEffect(() => {
    const onChanged = (): void => {
      void queryClient.invalidateQueries({ queryKey: ['pipeline', wiki.name] });
      void queryClient.invalidateQueries({ queryKey: ['updates', wiki.name] });
      if (dirty.current) setBehind(true); // a reload would drop what is typed: the person chooses when
      else reload();
    };
    window.addEventListener('litwik:setup-changed', onChanged);
    return () => window.removeEventListener('litwik:setup-changed', onChanged);
  }, [queryClient, reload, wiki.name]);
  return (
    <div className="page build">
      <h1>Build</h1>
      <p className="sub">
        What goes into <b>{wiki.title}</b>, and keeping it up to date: one button finds new papers, screens them and makes them searchable. Everything here is kept in plain
        files in the wiki's folder. The models themselves are connected under <Link to={`/${wiki.name}/agents`}>Agents</Link>.
      </p>
      <div className="tabs build__tabs" role="tablist">
        {tabs.map((t) => (
          <button type="button" role="tab" key={t} aria-selected={tab === t} onClick={() => setParams({ tab: t })}>
            {LABELS[t]}
            {t === 'setup' && (setup.data?.counts.missing ?? 0) > 0 ? <span className="badge bad build__count">{setup.data?.counts.missing}</span> : null}
          </button>
        ))}
      </div>
      {behind ? (
        <p className="notice">
          The chat changed this wiki's setup.{' '}
          <button
            type="button"
            className="btn small"
            onClick={() => {
              setBehind(false);
              reload();
            }}
          >
            Show it
          </button>{' '}
          <span className="muted small">What you have typed here and not saved is dropped.</span>
        </p>
      ) : null}
      {tab === 'updates' ? <UpdatesTab wiki={wiki.name} /> : null}
      {tab === 'wikis' ? <WikisTab current={wiki.name} /> : null}
      {tab === 'scope' && state.isLoading ? <Spinner /> : null}
      {(tab === 'scope' || tab === 'advanced') && state.isError ? <ErrorNote error={state.error} /> : null}
      {state.data && tab === 'scope' ? <ScopeTab key={state.dataUpdatedAt} wiki={wiki.name} scope={state.data.scope} facets={state.data.facets} onSaved={reload} onDirty={setDirty} /> : null}
      {tab === 'advanced' ? <AdvancedTab wiki={wiki.name} state={state.data} stamp={state.dataUpdatedAt} open={open} onSaved={reload} onDirty={setDirty} /> : null}
      {tab === 'setup' ? <SetupTab wiki={wiki.name} /> : null}
    </div>
  );
}

function count(n: number | undefined): string {
  return n === undefined ? '' : n.toLocaleString('en-US');
}

function WikisTab({ current }: { current: string }): JSX.Element {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const list = useQuery({ queryKey: ['builder-wikis'], queryFn: () => builderApi.wikis(), staleTime: 0 });
  const [path, setPath] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [made, setMade] = useState<WikiRow | null>(null);
  const [sure, setSure] = useState('');
  const [busy, setBusy] = useState(false);

  const done = async (row: WikiRow): Promise<void> => {
    setMade(row);
    await Promise.all([queryClient.invalidateQueries({ queryKey: ['wikis'] }), queryClient.invalidateQueries({ queryKey: ['builder-wikis'] })]);
  };
  const run = async (work: () => Promise<void>): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const open = async (row: WikiRow): Promise<void> => {
    await done(row);
    navigate(setupAddress(row.name)); // its start page, where its setup is drafted
  };
  const register = (event: FormEvent): void => {
    event.preventDefault();
    void run(async () => {
      await done(await builderApi.register(path, ''));
      setPath('');
    });
  };
  const forget = (name: string): void => {
    if (sure !== name) return setSure(name);
    setSure('');
    void run(async () => {
      await builderApi.forget(name);
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['wikis'] }), queryClient.invalidateQueries({ queryKey: ['builder-wikis'] })]);
      if (name === current) navigate('/');
    });
  };

  return (
    <div className="build__tab">
      {list.isLoading ? <Spinner /> : null}
      {list.isError ? <ErrorNote error={list.error} /> : null}
      {error ? <ErrorNote error={error} /> : null}
      {made ? (
        <p className="notice">
          <b>{made.title ?? made.name}</b> is ready. <Link to={`/${made.name}/build?tab=scope`}>Set its scope and sources</Link>. {made.note ? `Note: ${made.note}.` : ''}
        </p>
      ) : null}
      {list.data ? (
        <div className="card">
          <table className="grid">
            <thead>
              <tr>
                <th>Wiki</th>
                <th>Folder</th>
                <th className="num">Pages</th>
                <th className="num">Papers read</th>
                <th className="num">Candidates</th>
                <th className="num">In scope</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.data.wikis.map((w) => (
                <tr key={w.name}>
                  <td>
                    {w.served && !w.error ? <Link to={`/${w.name}/build?tab=scope`}>{w.title ?? w.name}</Link> : <span>{w.title ?? w.name}</span>}
                    <div className="muted small">
                      {w.name} {w.name === current ? <span className="badge accent">open</span> : null} {w.error ? <span className="badge bad">not readable</span> : null}
                      {!w.error && !w.served ? <span className="badge warn">after a restart</span> : null}
                    </div>
                  </td>
                  <td className="path">
                    {w.root ?? w.path}
                    {w.error ? <div className="flag">{w.error}</div> : null}
                  </td>
                  <td className="num">{count(w.pages)}</td>
                  <td className="num">{count(w.counts?.papers)}</td>
                  <td className="num">{count(w.counts?.candidates)}</td>
                  <td className="num">{count(w.counts?.included)}</td>
                  <td className="num">
                    {w.registered ? (
                      <button type="button" className="btn small" disabled={busy} onClick={() => forget(w.name)} title="Takes the wiki off this list. Its folder and its knowledge base are not touched.">
                        {sure === w.name ? 'Yes, take it off the list' : 'Forget'}
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {list.data ? <p className="muted small">The list is kept in {list.data.registry}. Forgetting a wiki only takes it off the list.</p> : null}

      <h2>A new wiki</h2>
      <NewWikiForm onMade={open} />

      <h2>A wiki folder that already exists</h2>
      <form className="card form-card" onSubmit={register}>
        <label className="field wide">
          <span>Its folder (the one that holds wiki.toml)</span>
          <input className="input" value={path} placeholder="G:\My Drive\Another_wiki" onChange={(e) => setPath(e.target.value)} />
        </label>
        <div className="form-card__foot">
          <span />
          <button type="submit" className="btn" disabled={!path.trim() || busy}>
            Add it to the list
          </button>
        </div>
      </form>
    </div>
  );
}

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type JSX, useEffect, useState } from 'react';
import { Link, useNavigate, useOutletContext, useSearchParams } from 'react-router-dom';

import { agentApi } from '../agentApi';
import type { WikiInfo } from '../api';
import { type BuilderState, builderApi, type Seat, type Settings, type WikiRow } from '../builderApi';
import { PipelineTab } from '../components/builder/PipelineTab';
import { QuestionsTab } from '../components/builder/QuestionsTab';
import { ScopeTab } from '../components/builder/ScopeTab';
import { SetupTab } from '../components/builder/SetupTab';
import { Empty, ErrorNote, Spinner } from '../components/common';
import { settingsChanges, slug, WIKI_NAME } from '../lib/build';

const TABS = [
  { id: 'wikis', label: 'Wikis' },
  { id: 'setup', label: 'Setup' },
  { id: 'scope', label: 'Scope and sources' },
  { id: 'questions', label: 'Tags and questions' },
  { id: 'models', label: 'Models' },
  { id: 'pipeline', label: 'Pipeline' },
] as const;
type Tab = (typeof TABS)[number]['id'];

/** Build: the wikis on this machine, and for the open one its scope, sources, questions, tags, models and pipeline. */
export function BuildView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const [params, setParams] = useSearchParams();
  const tab = (TABS.find((t) => t.id === params.get('tab'))?.id ?? 'wikis') as Tab;
  const state = useQuery({ queryKey: ['builder', wiki.name], queryFn: () => builderApi.state(wiki.name), staleTime: 0 });
  const queryClient = useQueryClient();
  const reload = (): void => void queryClient.invalidateQueries({ queryKey: ['builder', wiki.name] });

  return (
    <div className="page build">
      <h1>Build</h1>
      <p className="sub">
        What goes into <b>{wiki.title}</b> and how: the topic's scope, where candidates are searched for, the questions a decision model answers about each one, the tags
        those answers assign, and the model in each seat. Everything here is kept in plain files in the wiki's folder.
      </p>
      <div className="tabs build__tabs" role="tablist">
        {TABS.map((t) => (
          <button type="button" role="tab" key={t.id} aria-selected={tab === t.id} onClick={() => setParams({ tab: t.id })}>
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'wikis' ? <WikisTab current={wiki.name} /> : null}
      {tab !== 'wikis' && state.isLoading ? <Spinner /> : null}
      {tab !== 'wikis' && state.isError ? <ErrorNote error={state.error} /> : null}
      {state.data && tab === 'scope' ? <ScopeTab key={state.dataUpdatedAt} wiki={wiki.name} scope={state.data.scope} onSaved={reload} /> : null}
      {state.data && tab === 'questions' ? <QuestionsTab key={state.dataUpdatedAt} wiki={wiki.name} facets={state.data.facets} onSaved={reload} /> : null}
      {state.data && tab === 'models' ? <ModelsTab key={state.dataUpdatedAt} wiki={wiki.name} state={state.data} onSaved={reload} /> : null}
      {tab === 'setup' ? <SetupTab wiki={wiki.name} /> : null}
      {tab === 'pipeline' ? <PipelineTab wiki={wiki.name} /> : null}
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
  const [form, setForm] = useState({ name: '', title: '', folder: '', topic: '', kb_dir: '' });
  const [named, setNamed] = useState(false); // the name follows the title until it is typed by hand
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
  const create = (event: FormEvent): void => {
    event.preventDefault();
    void run(async () => {
      await done(await builderApi.create(form));
      setForm({ name: '', title: '', folder: '', topic: '', kb_dir: '' });
      setNamed(false);
    });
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
  const ok = WIKI_NAME.test(form.name) && form.folder.trim() !== '' && form.topic.trim().length >= 15;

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
      <form className="card form-card" onSubmit={create}>
        <label className="field">
          <span>Title</span>
          <input
            className="input"
            value={form.title}
            placeholder="Sleep and memory"
            onChange={(e) => setForm({ ...form, title: e.target.value, name: named ? form.name : slug(e.target.value) })}
          />
        </label>
        <label className="field">
          <span>Short name (lowercase, used in addresses and commands)</span>
          <input
            className="input"
            value={form.name}
            placeholder="sleep-memory"
            onChange={(e) => {
              setNamed(true);
              setForm({ ...form, name: e.target.value.toLowerCase() });
            }}
          />
        </label>
        <label className="field wide">
          <span>What it is about, in a sentence or two. The scope rules and the first screening question start from this.</span>
          <textarea className="input" rows={3} value={form.topic} placeholder="How sleep stages and replay consolidate memories in the hippocampus and neocortex." onChange={(e) => setForm({ ...form, topic: e.target.value })} />
        </label>
        <label className="field wide">
          <span>Folder to make it in (full path; new or empty)</span>
          <input className="input" value={form.folder} placeholder="D:\Wikis\sleep-memory" onChange={(e) => setForm({ ...form, folder: e.target.value })} />
        </label>
        <label className="field wide">
          <span>Folder for its knowledge base (optional; the search index and candidates, best kept outside a synced drive)</span>
          <input className="input" value={form.kb_dir} placeholder={list.data ? `${list.data.default_kb}\\${form.name || '<name>'}` : ''} onChange={(e) => setForm({ ...form, kb_dir: e.target.value })} />
        </label>
        <div className="form-card__foot">
          <span className="muted small">Makes the folder with its manual, empty pages and starting scope, and adds it to the list.</span>
          <button type="submit" className="btn primary" disabled={!ok || busy}>
            Make the wiki
          </button>
        </div>
      </form>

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

function ModelsTab({ wiki, state, onSaved }: { wiki: string; state: BuilderState; onSaved: () => void }): JSX.Element {
  const saved = state.settings;
  const agents = useQuery({ queryKey: ['agents'], queryFn: () => agentApi.list(), staleTime: 20_000 });
  const [title, setTitle] = useState(saved.title);
  const [embed, setEmbed] = useState(saved.models.embed);
  const [rerank, setRerank] = useState(saved.models.rerank);
  const [documents, setDocuments] = useState(saved.documents_dir);
  const [seats, setSeats] = useState<Settings['seats']>(saved.seats);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => setNote(''), [title, embed, rerank, documents, seats]);

  const changes = settingsChanges(saved, { title, embed, rerank, documents_dir: documents, seats });
  const seat = (name: keyof Settings['seats'], change: Partial<Seat>): void => setSeats({ ...seats, [name]: { ...seats[name], ...change } });
  const endpoints = (agents.data ?? []).filter((a) => a.kind === 'openai-compatible');
  const save = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      const result = await builderApi.saveSettings(wiki, changes);
      setNote(result.note || 'Saved.');
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const agentSelect = (name: 'reading' | 'chat'): JSX.Element => (
    <select className="input" aria-label={`${name} agent`} value={seats[name].agent ?? ''} onChange={(e) => seat(name, { agent: e.target.value })}>
      {(agents.data ?? []).map((a) => (
        <option key={a.id} value={a.id}>
          {a.label}
          {a.available ? '' : ' (not available now)'}
        </option>
      ))}
      {seats[name].agent && !(agents.data ?? []).some((a) => a.id === seats[name].agent) ? <option value={seats[name].agent}>{seats[name].agent}</option> : null}
    </select>
  );

  return (
    <div className="build__tab">
      {error ? <ErrorNote error={error} /> : null}
      <h2>Seats</h2>
      <p className="muted small">A seat is a job a model does for this wiki. Each can be given to another model without changing anything else.</p>
      <div className="card seats">
        <div className="seat">
          <h3>Embeddings</h3>
          <p className="muted small">{saved.seat_notes.embed}</p>
          <input className="input" aria-label="Embedding model" value={embed} onChange={(e) => setEmbed(e.target.value)} />
          {embed.trim() !== saved.models.embed ? (
            <p className="flag small">A different embedding model makes the stored vectors unusable: after saving, restart the service and rebuild the knowledge base.</p>
          ) : (
            <p className="muted small">A model from Hugging Face, by organisation/name. It runs on this computer.</p>
          )}
        </div>
        <div className="seat">
          <h3>Reranker</h3>
          <p className="muted small">{saved.seat_notes.rerank}</p>
          <input className="input" aria-label="Reranking model" value={rerank} onChange={(e) => setRerank(e.target.value)} />
          <p className="muted small">A model from Hugging Face. It runs on this computer; a change takes effect when the service restarts.</p>
        </div>
        <div className="seat">
          <h3>Decision model</h3>
          <p className="muted small">{saved.seat_notes.decision}</p>
          <select className="input" aria-label="Decision model provider" value={seats.decision.provider ?? 'typesafe'} onChange={(e) => seat('decision', { provider: e.target.value })}>
            <option value="typesafe">TypeSafe Jev</option>
            <option value="openai-compatible">A model behind an OpenAI-compatible endpoint</option>
          </select>
          {seats.decision.provider === 'openai-compatible' ? (
            <>
              <select className="input" aria-label="Endpoint" value={seats.decision.agent ?? ''} onChange={(e) => seat('decision', { agent: e.target.value })}>
                <option value="">Choose the endpoint…</option>
                {endpoints.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.label}
                    {a.available ? '' : ' (not available now)'}
                  </option>
                ))}
              </select>
              <input className="input" aria-label="Decision model name" placeholder="The model's name at that endpoint" value={seats.decision.model ?? ''} onChange={(e) => seat('decision', { model: e.target.value })} />
              <p className="muted small">Titles, abstracts, journal names and publication types go to that endpoint. Answers are kept per model, so nothing already answered is lost.</p>
            </>
          ) : (
            <>
              <input className="input" aria-label="Decision model name" value={seats.decision.model ?? ''} onChange={(e) => seat('decision', { model: e.target.value })} />
              <p className="muted small">A pinned version keeps answers comparable across runs.</p>
            </>
          )}
        </div>
        <div className="seat">
          <h3>Reading agent</h3>
          <p className="muted small">{saved.seat_notes.reading}</p>
          {agentSelect('reading')}
        </div>
        <div className="seat">
          <h3>Chat</h3>
          <p className="muted small">{saved.seat_notes.chat}</p>
          {agentSelect('chat')}
        </div>
      </div>

      <h2>Keys</h2>
      <p className="muted small">
        A key is read from its file when a request is sent. To add or replace one, paste it in under <Link to="?tab=setup">Setup</Link>; the app writes the file and never
        shows the key again.
      </p>
      <div className="card">
        <table className="grid">
          <thead>
            <tr>
              <th>Service</th>
              <th>Used for</th>
              <th>Where the key goes</th>
              <th>State</th>
            </tr>
          </thead>
          <tbody>
            {saved.keys.map((k) => (
              <tr key={k.service}>
                <td>{k.label}</td>
                <td>{k.used_for}</td>
                <td className="path">
                  {k.file}
                  <div className="muted small">or the environment variable {k.env}</div>
                </td>
                <td>{k.present ? <span className="badge ok">present</span> : k.in_environment ? <span className="badge ok">in the environment</span> : <span className="badge warn">missing</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2>This wiki</h2>
      <div className="card form-card">
        <label className="field">
          <span>Title</span>
          <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <label className="field">
          <span>Folder for documents written in the app (empty: the usual one)</span>
          <input className="input" value={documents} onChange={(e) => setDocuments(e.target.value)} />
        </label>
        <div className="field wide muted small">
          Folder {saved.root} · settings {saved.config} · knowledge base {saved.db} {saved.has_kb ? '' : '(not built yet)'}
        </div>
      </div>
      {Object.keys(saved.files).length === 0 ? <Empty>No topic files are named in wiki.toml.</Empty> : null}
      <div className="savebar">
        <span className="muted small">{note || (Object.keys(changes).length ? 'Changes not saved yet.' : 'Nothing to save.')}</span>
        <button type="button" className="btn primary" disabled={busy || Object.keys(changes).length === 0} onClick={() => void save()}>
          Save to wiki.toml
        </button>
      </div>
    </div>
  );
}

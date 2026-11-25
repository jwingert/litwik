import { useQuery } from '@tanstack/react-query';
import { type JSX, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { type BuilderState, builderApi, type Seat, type Settings } from '../../builderApi';
import { connectionsApi, type Use } from '../../connectionsApi';
import { settingsChanges } from '../../lib/build';
import { Empty, ErrorNote, Spinner } from '../common';
import { SeatPicker } from './SeatPicker';

/** Models: the model in each seat of this wiki (decision, reading, chat, embeddings, reranker), and the wiki's title and folders. */
export function ModelsTab({ wiki, state, onSaved }: { wiki: string; state: BuilderState; onSaved: () => void }): JSX.Element {
  const saved = state.settings;
  const connections = useQuery({ queryKey: ['connections', wiki], queryFn: () => connectionsApi.list(wiki), staleTime: 20_000 });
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
  const seat = (name: keyof Settings['seats'], change: Partial<Seat>): void => setSeats((now) => ({ ...now, [name]: { ...now[name], ...change } }));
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
  // a seat is given to one of the connections set up under Agents, and to one of its models
  const picker = (use: Use): JSX.Element =>
    connections.data ? (
      <SeatPicker use={use} wiki={wiki} seat={seats[use]} connections={connections.data.connections} onChange={(next) => seat(use, next)} />
    ) : connections.isError ? (
      <ErrorNote error={connections.error} />
    ) : (
      <Spinner label="Asking which models are connected" />
    );

  return (
    <div className="build__tab">
      {error ? <ErrorNote error={error} /> : null}
      <h2>Seats</h2>
      <p className="muted small">
        A seat is a job a model does for this wiki. Each can be given to another model without changing anything else. The models to choose from are the ones connected
        on this computer under <Link to={`/${wiki}/agents`}>Agents</Link>; prices are per million tokens, and each estimate says what it assumes.
      </p>
      <div className="card seats">
        <div className="seat">
          <h3>Decision model</h3>
          <p className="muted small">{saved.seat_notes.decision}</p>
          {picker('decision')}
          <p className="muted small">
            Titles, abstracts, journal names and publication types go to the model chosen. Answers are kept per model, so nothing already answered is lost when it changes.
          </p>
        </div>
        <div className="seat">
          <h3>Reading agent</h3>
          <p className="muted small">{saved.seat_notes.reading}</p>
          {picker('reading')}
        </div>
        <div className="seat">
          <h3>Chat</h3>
          <p className="muted small">{saved.seat_notes.chat}</p>
          {picker('chat')}
          <p className="muted small">The chat pane starts with this agent and model until you choose another one there.</p>
        </div>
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
      </div>

      <h2>Keys and sign-ins</h2>
      <p className="muted small">
        Keys for model services, Claude Code's sign-in and local model servers are set up once for this computer, under <Link to={`/${wiki}/agents`}>Agents</Link>. The key
        of a literature source (OpenAlex) is under <Link to={`/${wiki}/build?tab=setup`}>Setup</Link>.
      </p>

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

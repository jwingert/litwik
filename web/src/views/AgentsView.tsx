import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, Plug } from 'lucide-react';
import { type FormEvent, type JSX, type ReactNode, useState } from 'react';
import { Link, useOutletContext } from 'react-router-dom';

import type { WikiInfo } from '../api';
import type { KeyCheck } from '../builderApi';
import { ErrorNote, Spinner } from '../components/common';
import { CheckAnswer, KeyRow } from '../components/KeyRow';
import { type Connection, type Connections, connectionsApi, type Use } from '../connectionsApi';
import { contextLabel, endpointProblem, estimateCell, groupOffers, priceLabel, STATE_LABEL, stateTone, USE_LABEL, usesInWords } from '../lib/connections';

const GROUPS: { id: Connection['group']; title: string; about: string }[] = [
  { id: 'claude', title: 'Claude Code', about: 'The Claude Code installed on this computer, with your own sign-in. It can chat, read papers and maintain the wiki.' },
  { id: 'hosted', title: 'Hosted services', about: 'Services that take a key. Paste the key in here: it is written to a file on this computer and never shown again.' },
  { id: 'local', title: 'Local models', about: 'Model servers running on this computer. Nothing a model reads leaves it.' },
  { id: 'custom', title: 'Other endpoints', about: 'Any other server that speaks the OpenAI chat protocol: a lab machine, a cloud deployment, another local server.' },
];

/**
 * Agents: the model services and agents this computer can reach, and what each needs before it can be used: a
 * sign-in, a key, a server that is running. Connected here once, they are what each wiki chooses among for its seats
 * under Build, Models.
 */
export function AgentsView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const queryClient = useQueryClient();
  const list = useQuery({ queryKey: ['connections', wiki.name], queryFn: () => connectionsApi.list(wiki.name), staleTime: 0 });
  // what changed here shows elsewhere too: the chat's list of agents, the setup checklist, a wiki's keys
  const others = (): void => {
    for (const key of [['agents'], ['setup', wiki.name], ['builder', wiki.name], ['pipeline', wiki.name], ['updates', wiki.name], ['catalogue']]) void queryClient.invalidateQueries({ queryKey: key });
  };
  const reload = (): void => {
    void queryClient.invalidateQueries({ queryKey: ['connections', wiki.name] });
    others();
  };
  const adopt = (next: Connections): void => {
    queryClient.setQueryData(['connections', wiki.name], next);
    others();
  };

  const data = list.data;
  return (
    <div className="page build agents">
      <h1>
        <Plug size={19} /> Agents
      </h1>
      <p className="sub">
        Connect the models and agents this computer can reach. Each wiki then chooses among them under{' '}
        <Link to={`/${wiki.name}/build?tab=advanced&open=models`}>Build, Advanced, Models</Link>. What is set up here holds for every wiki on this computer.
      </p>
      {list.isLoading ? <Spinner label="Asking each one how it stands" /> : null}
      {list.isError ? <ErrorNote error={list.error} /> : null}
      {data
        ? GROUPS.map((group) => {
            const members = data.connections.filter((c) => c.group === group.id);
            if (members.length === 0 && group.id !== 'custom') return null;
            return (
              <section key={group.id} className="build__tab">
                <h2>{group.title}</h2>
                <p className="muted small">{group.about}</p>
                {members.map((c) => (
                  <ConnectionCard key={c.id} connection={c} wiki={wiki.name} reload={reload} adopt={adopt} />
                ))}
                {group.id === 'custom' ? <AddEndpoint wiki={wiki.name} taken={data.connections.map((c) => c.id)} adopt={adopt} /> : null}
              </section>
            );
          })
        : null}
      {data ? (
        <p className="muted small">
          Endpoints added here are kept in <span className="path">{data.file}</span>, keys in files under <span className="path">{data.home}</span>. A key for a literature source
          (OpenAlex) is under <Link to={`/${wiki.name}/build?tab=setup`}>Build, Setup</Link>.
        </p>
      ) : null}
    </div>
  );
}

/** One connection: how it stands, what it can fill, what it needs, and the models it offers. */
function ConnectionCard({ connection: c, wiki, reload, adopt }: { connection: Connection; wiki: string; reload: () => void; adopt: (next: Connections) => void }): JSX.Element {
  return (
    <div className="card connection">
      <div className="keyrow__head">
        <h3>{c.label}</h3>
        <span className={`badge ${stateTone(c.state)}`}>{STATE_LABEL[c.state]}</span>
      </div>
      <p className="connection__detail">{c.detail}</p>
      {c.fix ? <p className="small setup__fix">{c.fix}</p> : null}
      <p className="muted small">
        Can fill {usesInWords(c.used_for)}. {c.local ? 'What a model reads stays on ' : 'What a model reads here is sent to '}
        {c.local ? 'this computer' : c.sends_to}.
      </p>
      {c.kind === 'claude-code' ? <ClaudeSignIn connection={c} wiki={wiki} reload={reload} /> : null}
      {c.key ? (
        <KeyRow bare slot={c.key} save={(key, where) => connectionsApi.saveKey(c.id, key, wiki, where)} check={() => connectionsApi.check(c.id, wiki)} onSaved={reload} />
      ) : null}
      {c.kind === 'openai-compatible' && (c.group === 'local' || c.group === 'custom') ? <EndpointForm connection={c} wiki={wiki} reload={reload} adopt={adopt} /> : null}
      <ModelsAndPrices connection={c} wiki={wiki} />
    </div>
  );
}

/** Runs something that talks to the service, with its busy state and its error. */
function useWork(): { busy: boolean; error: unknown; run: (work: () => Promise<void>) => Promise<void> } {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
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
  return { busy, error, run };
}

/** Claude Code's sign-in: its own, started in a terminal window. This page only opens that window and reads the result. */
function ClaudeSignIn({ connection: c, wiki, reload }: { connection: Connection; wiki: string; reload: () => void }): JSX.Element {
  const { busy, error, run } = useWork();
  const [note, setNote] = useState('');
  const [answer, setAnswer] = useState<KeyCheck | null>(null);
  const [copied, setCopied] = useState(false);
  const command = c.sign_in_command ?? '';

  const signIn = (): Promise<void> =>
    run(async () => {
      setAnswer(null);
      const started = await connectionsApi.signIn();
      setNote(started.note || (started.started ? 'A terminal window is open for the sign-in. When it is done, choose Check again.' : 'The window could not be opened. Run the command below in a terminal.'));
    });
  const check = (): Promise<void> =>
    run(async () => {
      setAnswer(await connectionsApi.check(c.id, wiki));
      setNote('');
      reload();
    });
  const copy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false); // no clipboard here: the command is on the page to select and copy by hand
    }
  };

  return (
    <div className="connection__part">
      <p className="muted small">
        The sign-in is Claude Code's own. It runs in a terminal window and finishes in your browser, with your own Claude account. litwik takes no part in it and never sees
        your account or a password; it only asks Claude Code whether it is signed in.
      </p>
      <div className="connection__actions">
        {c.can_sign_in && c.state !== 'ok' ? (
          <button type="button" className="btn primary" disabled={busy} onClick={() => void signIn()}>
            Sign in
          </button>
        ) : null}
        <button type="button" className="btn" disabled={busy} onClick={() => void check()}>
          Check again
        </button>
      </div>
      {command && c.state !== 'ok' ? (
        <div className="connection__command">
          <span className="muted small">Or run this in a terminal yourself:</span>
          <code>{command}</code>
          <button type="button" className="btn small" onClick={() => void copy()} title="Copy the command">
            <Copy size={12} /> {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      ) : null}
      {error ? <ErrorNote error={error} /> : null}
      {note ? <div className="small">{note}</div> : null}
      {answer ? <CheckAnswer answer={answer} words={['signed in', 'not signed in', 'could not tell']} /> : null}
    </div>
  );
}

/** A local or added endpoint: where it listens, the model it uses when a seat names none, and whether it answers. */
function EndpointForm({ connection: c, wiki, reload, adopt }: { connection: Connection; wiki: string; reload: () => void; adopt: (next: Connections) => void }): JSX.Element {
  const { busy, error, run } = useWork();
  const [label, setLabel] = useState(c.label);
  const [address, setAddress] = useState(c.base_url);
  const [model, setModel] = useState(c.model);
  const [answer, setAnswer] = useState<KeyCheck | null>(null);
  const [sure, setSure] = useState(false);
  const changed = address.trim() !== c.base_url || model.trim() !== c.model || (!c.builtin && label.trim() !== c.label);

  const save = (event: FormEvent): void => {
    event.preventDefault();
    void run(async () => {
      setAnswer(null);
      adopt(await connectionsApi.save(c.id, c.builtin ? { base_url: address.trim(), model: model.trim() } : { label: label.trim(), base_url: address.trim(), model: model.trim() }, wiki));
    });
  };
  const check = (): Promise<void> =>
    run(async () => {
      setAnswer(await connectionsApi.check(c.id, wiki));
      reload();
    });
  const remove = (): void => {
    if (!sure) return setSure(true);
    void run(async () => adopt(await connectionsApi.remove(c.id, wiki)));
  };

  return (
    <div className="connection__part">
      {c.state !== 'ok' && c.steps?.length ? (
        <ol className="connection__steps small">
          {c.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      ) : null}
      <form className="connection__form" onSubmit={save}>
        {c.builtin ? null : (
          <label className="field">
            <span>Name shown in lists</span>
            <input className="input" value={label} onChange={(e) => setLabel(e.target.value)} />
          </label>
        )}
        <label className="field">
          <span>Address</span>
          <input className="input" value={address} spellCheck={false} placeholder="http://127.0.0.1:8001/v1" onChange={(e) => setAddress(e.target.value)} />
        </label>
        <label className="field">
          <span>Model used when a seat names none</span>
          <input className="input" value={model} spellCheck={false} placeholder="as the server lists it" onChange={(e) => setModel(e.target.value)} />
        </label>
        <div className="connection__actions">
          <button type="submit" className="btn primary" disabled={busy || !changed || !address.trim()}>
            Save
          </button>
          {c.key ? null : (
            <button type="button" className="btn" disabled={busy} title="Asks the server for its list of models. Nothing else is sent." onClick={() => void check()}>
              Check
            </button>
          )}
          {c.builtin ? null : (
            <button type="button" className="btn" disabled={busy} title="Takes this endpoint off the list. Its key file, if it has one, is left where it is." onClick={remove}>
              {sure ? 'Yes, remove it' : 'Remove'}
            </button>
          )}
        </div>
      </form>
      {error ? <ErrorNote error={error} /> : null}
      {answer ? <CheckAnswer answer={answer} words={['answers', 'does not answer', 'could not tell']} /> : null}
    </div>
  );
}

/** A new endpoint: any server that speaks the OpenAI chat protocol. Its key, if it needs one, is pasted in once it is on the list. */
function AddEndpoint({ wiki, taken, adopt }: { wiki: string; taken: string[]; adopt: (next: Connections) => void }): JSX.Element {
  const { busy, error, run } = useWork();
  const empty = { name: '', label: '', base_url: '', model: '', needs_key: false };
  const [form, setForm] = useState(empty);
  const [tried, setTried] = useState(false);
  const problem = endpointProblem(form.name, form.base_url, taken);

  const add = (event: FormEvent): void => {
    event.preventDefault();
    setTried(true);
    if (problem) return;
    void run(async () => {
      adopt(await connectionsApi.save(form.name, { label: form.label.trim() || form.name, base_url: form.base_url.trim(), model: form.model.trim(), needs_key: form.needs_key }, wiki));
      setForm(empty);
      setTried(false);
    });
  };

  return (
    <form className="card form-card connection__add" onSubmit={add}>
      <label className="field">
        <span>Short name (lowercase letters, digits, hyphens)</span>
        <input className="input" value={form.name} spellCheck={false} placeholder="lab-gpu" onChange={(e) => setForm({ ...form, name: e.target.value.toLowerCase() })} />
      </label>
      <label className="field">
        <span>Name shown in lists</span>
        <input className="input" value={form.label} placeholder="Lab GPU box" onChange={(e) => setForm({ ...form, label: e.target.value })} />
      </label>
      <label className="field">
        <span>Address (where its chat route starts)</span>
        <input className="input" value={form.base_url} spellCheck={false} placeholder="http://10.0.0.5:8000/v1" onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
      </label>
      <label className="field">
        <span>Model used when a seat names none (optional)</span>
        <input className="input" value={form.model} spellCheck={false} onChange={(e) => setForm({ ...form, model: e.target.value })} />
      </label>
      <label className="checkline field wide">
        <input type="checkbox" checked={form.needs_key} onChange={(e) => setForm({ ...form, needs_key: e.target.checked })} /> It needs a key. The field to paste it in appears once the
        endpoint is added.
      </label>
      {error ? (
        <div className="field wide">
          <ErrorNote error={error} />
        </div>
      ) : null}
      <div className="form-card__foot">
        <span className={tried && problem ? 'flag small' : 'muted small'}>{tried && problem ? problem : 'Adds the endpoint to the list. Nothing is sent to it until you check it or use it.'}</span>
        <button type="submit" className="btn primary" disabled={busy || !form.name || !form.base_url.trim()}>
          Add the endpoint
        </button>
      </div>
    </form>
  );
}

/** The models a connection offers for one use, with their prices and what a usual piece of work would cost. Loaded when opened. */
function ModelsAndPrices({ connection: c, wiki }: { connection: Connection; wiki: string }): JSX.Element | null {
  const [open, setOpen] = useState(false);
  const [use, setUse] = useState<Use>(c.used_for[0] ?? 'chat');
  const catalogue = useQuery({
    queryKey: ['catalogue', c.id, use, wiki, ''],
    queryFn: () => connectionsApi.models(c.id, use, wiki),
    enabled: open && c.used_for.length > 0,
    staleTime: 5 * 60_000,
  });
  if (c.used_for.length === 0) return null;
  const data = catalogue.data;
  const indexed = (data?.models ?? []).some((m) => m.index !== null);
  const cell = (children: ReactNode): JSX.Element => <td>{children}</td>;

  return (
    <details className="connection__models" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Models and prices</summary>
      {c.used_for.length > 1 ? (
        <div className="connection__uses" role="radiogroup" aria-label={`${c.label}: models for which seat`}>
          <span className="muted small">For</span>
          {c.used_for.map((u) => (
            <button key={u} type="button" role="radio" aria-checked={use === u} className={use === u ? 'on' : ''} onClick={() => setUse(u)}>
              {USE_LABEL[u]}
            </button>
          ))}
        </div>
      ) : null}
      {catalogue.isLoading ? <Spinner label="Fetching the list" /> : null}
      {catalogue.isError ? <ErrorNote error={catalogue.error} /> : null}
      {data ? (
        <>
          {data.note ? <p className="small setup__fix">{data.note}</p> : null}
          {data.models.length === 0 ? (
            <p className="muted small">No models are listed for {USE_LABEL[use]}.</p>
          ) : (
            <div className="connection__table">
              <table className="grid">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Price per million tokens</th>
                    <th className="num">Context</th>
                    {indexed ? <th className="num" title="The Artificial Analysis Decision Index OpenRouter publishes, 0 to 100. Higher is better.">Decision index</th> : null}
                    <th>For {data.unit}</th>
                  </tr>
                </thead>
                {groupOffers(data.models).map(([group, offers]) => (
                  <tbody key={group || 'models'}>
                    {group ? (
                      <tr className="connection__group">
                        <td colSpan={indexed ? 5 : 4}>{group}</td>
                      </tr>
                    ) : null}
                    {offers.map((m) => (
                      <tr key={`${m.route}:${m.id}`}>
                        {cell(
                          <>
                            {m.name || 'Default model'}
                            {m.id && m.id !== m.name ? <div className="muted small path">{m.id}</div> : null}
                          </>,
                        )}
                        {cell(priceLabel(m))}
                        <td className="num">{contextLabel(m.context)}</td>
                        {indexed ? <td className="num">{m.index ?? ''}</td> : null}
                        {cell(estimateCell(m))}
                      </tr>
                    ))}
                  </tbody>
                ))}
              </table>
            </div>
          )}
          <p className="muted small">
            {data.assumes ? `An estimate assumes ${data.assumes}. ` : ''}
            {data.source}
          </p>
        </>
      ) : null}
    </details>
  );
}

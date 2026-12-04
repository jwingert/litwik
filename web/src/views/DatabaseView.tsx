import { RefreshCw } from 'lucide-react';
import { type FormEvent, type JSX, useState } from 'react';
import { Link, Navigate, useOutletContext } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { Spinner } from '../components/common';
import { Needs } from '../components/Needs';
import { UpdateBar } from '../components/UpdateBar';
import { type Update, useUpdate } from '../components/useUpdate';
import { type DatabaseStat, databaseStats, dayOf, hasStarted, isRemote, movedText, needsFor } from '../lib/layout';
import { dollars, limitProblem, stateBadge } from '../lib/updates';
import { type Ended, type Spend, type UpdatesPage, updatesApi } from '../updatesApi';

/**
 * Database: what was built, as four numbers that narrow from left to right, each with a few words on what it counts;
 * Refresh, which finds, screens and indexes what is new; what may be spent a month; each update as one line that
 * opens; and Rebuild from scratch, which asks first. What belongs in the database is the scope, on Build. A lab
 * server wiki shows the four numbers only.
 */
export function DatabaseView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  return isRemote(wiki) ? <RemoteDatabase wiki={wiki} /> : <LocalDatabase wiki={wiki} />;
}

/** A lab server wiki's Database: its four numbers only. Refresh, the limit, the history and Rebuild are the server's. */
function RemoteDatabase({ wiki }: { wiki: WikiInfo }): JSX.Element {
  if (!hasStarted(wiki)) return <Navigate to={`/${wiki.name}/library`} replace />;
  return (
    <div className="page lean lean--wide">
      <div className="lean__head">
        <h1>Database</h1>
      </div>
      <Stats stats={databaseStats(wiki)} />
    </div>
  );
}

function Stats({ stats }: { stats: DatabaseStat[] }): JSX.Element {
  return (
    <div className="stats">
      {stats.map((s) =>
        s.to ? (
          <Link key={s.label} className={`card stat${s.main ? ' stat--main' : ''}`} to={s.to}>
            <b>{s.value.toLocaleString('en-US')}</b>
            <span>{s.label}</span>
            <small>{s.what}</small>
          </Link>
        ) : (
          <div key={s.label} className="card stat">
            <b>{s.value.toLocaleString('en-US')}</b>
            <span>{s.label}</span>
            <small>{s.what}</small>
          </div>
        ),
      )}
    </div>
  );
}

function LocalDatabase({ wiki }: { wiki: WikiInfo }): JSX.Element {
  const u = useUpdate(wiki.name);
  const page = u.data;
  if (!hasStarted(wiki)) return <Navigate to={`/${wiki.name}/build`} replace />;
  const failed = !u.running && page?.update?.state === 'failed';

  return (
    <div className="page lean lean--wide">
      <div className="lean__head">
        <h1>Database</h1>
        {u.running ? (
          <button type="button" className="btn" disabled={u.busy} onClick={() => void u.stop()}>
            Stop
          </button>
        ) : (
          <button type="button" className="btn primary" disabled={u.busy || !page} onClick={() => void u.start(page?.can_resume ? { resume: true } : { search: true })}>
            <RefreshCw size={14} /> {failed ? 'Try again' : 'Refresh'}
          </button>
        )}
      </div>

      <Stats stats={databaseStats(wiki)} />

      <UpdateBar u={u} />
      {page ? (
        <>
          <Needs wiki={wiki.name} needs={needsFor('database', page.needs)} />

          <div className="card settings">
            <LimitRow spend={page.spend} onSaved={u.reload} />
          </div>

          {page.history?.length ? (
            <div className="card record">
              {page.history.map((entry) => (
                <RecordLine key={entry.id} entry={entry} />
              ))}
            </div>
          ) : null}

          <Rebuild u={u} page={page} />
        </>
      ) : u.error ? null : (
        <p className="lean__wait">
          <Spinner />
        </p>
      )}
    </div>
  );
}

/** What may be spent a month on services billed by use: the amount, and how much of it is gone. */
function LimitRow({ spend, onSaved }: { spend: Spend; onSaved: () => void }): JSX.Element {
  const saved = String(spend.monthly_limit_usd);
  const [typed, setTyped] = useState(saved);
  const [error, setError] = useState('');
  const problem = limitProblem(typed);
  const changed = typed.trim() !== saved && Number(typed) !== spend.monthly_limit_usd;
  const used = spend.monthly_limit_usd > 0 ? Math.min(spend.spent_usd / spend.monthly_limit_usd, 1) : spend.spent_usd > 0 ? 1 : 0;
  const save = (event: FormEvent): void => {
    event.preventDefault();
    if (problem) return;
    setError('');
    updatesApi
      .setLimit(Number(typed))
      .then(onSaved)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  };
  return (
    <form className="settings__row" onSubmit={save}>
      <label htmlFor="limit">Monthly limit</label>
      <span className="settings__money">
        $
        <input id="limit" className="input" inputMode="decimal" value={typed} aria-invalid={changed && problem ? true : undefined} onChange={(e) => setTyped(e.target.value)} />
      </span>
      <span className={`meter${spend.reached ? ' meter--full' : ''}`} title="Spent this month on services billed by use">
        <i style={{ width: `${used * 100}%` }} />
      </span>
      <span className="settings__said">
        {dollars(spend.spent_usd)} of {dollars(spend.monthly_limit_usd)}
      </span>
      {changed ? (
        <button type="submit" className="btn small primary" disabled={problem !== ''}>
          Save
        </button>
      ) : null}
      {changed && problem ? <span className="flag">{problem}</span> : error ? <span className="flag">{error}</span> : null}
    </form>
  );
}

/** One update that has ended: its day and what it moved; opened, what each of its lines did. */
function RecordLine({ entry }: { entry: Ended }): JSX.Element {
  const badge = entry.state === 'done' ? null : stateBadge(entry.state);
  return (
    <details className="record__line">
      <summary>
        <span className="record__day">{dayOf(entry.ended)}</span>
        <span>{movedText(entry)}</span>
        {badge ? <span className={`badge ${badge.tone}`}>{badge.label}</span> : null}
      </summary>
      <dl>
        {entry.lines.map((line) => (
          <div key={line.id}>
            <dt>{line.title}</dt>
            <dd>{line.summary}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

/** Rebuild from scratch: every paper parsed and indexed again, then an update. It asks first. */
function Rebuild({ u, page }: { u: Update; page: UpdatesPage }): JSX.Element {
  const [asking, setAsking] = useState(false);
  if (!asking)
    return (
      <div className="lean__foot">
        <button type="button" className="btn small" disabled={u.running || u.busy} onClick={() => setAsking(true)}>
          Rebuild from scratch
        </button>
      </div>
    );
  return (
    <div className="lean__foot lean__ask" role="alertdialog" aria-label="Rebuild from scratch">
      <span>Parse and index every {page.builds_wiki ? 'paper and page' : 'paper'} again? On a large database this takes hours.</span>
      <button
        type="button"
        className="btn small primary"
        disabled={u.busy}
        onClick={() => {
          setAsking(false);
          void u.start({ rebuild: true, confirmed: true });
        }}
      >
        Rebuild
      </button>
      <button type="button" className="btn small" onClick={() => setAsking(false)}>
        Cancel
      </button>
    </div>
  );
}

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Pause, Play, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { type FormEvent, type JSX, useState } from 'react';
import { Link } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { dayOf, needsFor } from '../lib/layout';
import { flaggedText, inWiki, money, num, pagesOf, queueState, questionsOf, stateBadge } from '../lib/runs';
import { type QueueList, queueKey, type RunRecord, type RunsOverview, runsApi } from '../runsApi';
import { type Held, updatesApi, updatesKey } from '../updatesApi';
import { Needs } from './Needs';
import { UpdateBar } from './UpdateBar';
import { useUpdate } from './useUpdate';

/**
 * The wiki's update, above its pages: how many papers are read, when the next update is, Pause and Refresh, the two
 * settings (how often, and its share of the plan), and what came in, each as one line that opens.
 */
export function WikiStrip({ wiki }: { wiki: WikiInfo }): JSX.Element {
  const name = wiki.name;
  const queryClient = useQueryClient();
  const u = useUpdate(name);
  const runs = useQuery({ queryKey: ['runs', name], queryFn: ({ signal }) => runsApi.get(name, signal), staleTime: 0, refetchInterval: 60_000 });
  const queue = useQuery({ queryKey: queueKey(name), queryFn: ({ signal }) => runsApi.queue(name, signal), staleTime: 0, refetchInterval: 60_000 });
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const page = u.data;
  const read = wiki.works.stages?.wiki ?? wiki.works.ingested;
  const inScope = wiki.works.included;
  const paused = runs.data?.settings.runs.paused ?? false;
  const next = page?.schedule.scheduled ? page.schedule.next_run : null;
  const held = (page?.held ?? []).filter((h) => h.state === 'left out');
  const waiting = (queue.data?.items ?? []).filter((i) => i.state === 'queued' || i.state === 'selected');
  const asked = runs.data?.latest ? questionsOf(runs.data.latest) : [];

  const setPaused = (now: boolean): void => {
    setError('');
    runsApi
      .save(name, { runs: { paused: now } })
      .then((result) => {
        queryClient.setQueryData(['runs', name], result);
        u.reload();
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  };
  // Reading papers is an agent's work, which the app does not start yet: a refresh indexes and checks the pages, and
  // puts the reading that waits into the chat as one request, to be sent from there.
  const refresh = (): void => {
    const request = page?.agent.request ?? '';
    void u.start(page?.can_resume ? { resume: true } : {}).then(() => {
      if (request) window.dispatchEvent(new CustomEvent('litwik:ask', { detail: request }));
    });
  };

  return (
    <div className="strip">
      <div className="strip__row">
        <span className="strip__count" title="Papers read into the wiki, of those in scope">
          <b>{read.toLocaleString('en-US')}</b> / {inScope.toLocaleString('en-US')} read
        </span>
        <span className="meter">
          <i style={{ width: `${inScope ? Math.min(read / inScope, 1) * 100 : 0}%` }} />
        </span>
        <span className="muted">{paused ? 'Paused' : next ? `Next ${dayOf(next.at)}` : ''}</span>
        <span className="strip__space" />
        <button type="button" className="btn small" aria-pressed={paused} disabled={!runs.data} onClick={() => setPaused(!paused)}>
          {paused ? <Play size={13} /> : <Pause size={13} />} {paused ? 'Resume' : 'Pause'}
        </button>
        {u.running ? (
          <button type="button" className="btn small" disabled={u.busy} onClick={() => void u.stop()}>
            Stop
          </button>
        ) : (
          <button type="button" className="btn small primary" disabled={u.busy || !page} onClick={refresh}>
            <RefreshCw size={13} /> Refresh
          </button>
        )}
        <button type="button" className="btn small" aria-expanded={open} aria-label="Update settings" title="Update settings" onClick={() => setOpen(!open)}>
          <SlidersHorizontal size={13} />
        </button>
      </div>
      <UpdateBar u={u} compact />
      {error ? <div className="flag">{error}</div> : null}
      {asked.length ? (
        <div className="needs">
          {asked.map((question) => (
            <div className="need" key={question}>
              <span>The last run asks: {question}</span>
            </div>
          ))}
        </div>
      ) : null}
      <Needs wiki={name} needs={needsFor('wiki', page?.needs ?? [])} />
      {open && runs.data ? <Schedule key={JSON.stringify(runs.data.settings)} data={runs.data} onSaved={(result) => queryClient.setQueryData(['runs', name], result)} /> : null}
      {open ? (
        <div className="record strip__record">
          {waiting.length ? <QueueLine wiki={name} waiting={waiting} /> : null}
          {held.length ? <HeldLine wiki={name} held={held} onTaken={() => void queryClient.invalidateQueries({ queryKey: updatesKey(name) })} /> : null}
          {(runs.data?.history ?? []).slice(0, 8).map((run, i) => (
            <RunLine key={`${run.started ?? ''}-${i}`} run={run} root={runs.data?.root ?? ''} wiki={name} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** How often new papers are looked for, the share of the plan's week the wiki's runs may use, and how many of the works
 * lab members requested most are queued before each batch, and from which served wiki (empty: all). */
function Schedule({ data, onSaved }: { data: RunsOverview; onSaved: (result: RunsOverview) => void }): JSX.Element {
  const saved = {
    weeks: String(data.settings.discovery.every_weeks),
    share: String(data.settings.runs.weekly_cap_percent),
    requested: String(data.settings.runs.queue_requested ?? 0),
    from: data.settings.runs.queue_requested_from ?? '',
  };
  const [weeks, setWeeks] = useState(saved.weeks);
  const [share, setShare] = useState(saved.share);
  const [requested, setRequested] = useState(saved.requested);
  const [from, setFrom] = useState(saved.from);
  const [error, setError] = useState('');
  const changed = weeks !== saved.weeks || share !== saved.share || requested !== saved.requested || from !== saved.from;
  const ok =
    /^\d+$/.test(weeks.trim()) &&
    Number(weeks) >= 1 &&
    Number(weeks) <= 52 &&
    /^\d+(\.\d+)?$/.test(share.trim()) &&
    Number(share) <= 100 &&
    /^\d+$/.test(requested.trim()) &&
    Number(requested) <= 50 &&
    /^[A-Za-z0-9._-]{0,64}$/.test(from.trim());
  const save = (event: FormEvent): void => {
    event.preventDefault();
    setError('');
    runsApi
      .save(data.wiki, {
        runs: { weekly_cap_percent: Number(share), queue_requested: Number(requested), queue_requested_from: from.trim() },
        discovery: { every_weeks: Number(weeks) },
      })
      .then(onSaved)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  };
  return (
    <form className="strip__settings" onSubmit={save}>
      <label>
        New papers every
        <input className="input" type="number" min={1} max={52} step={1} value={weeks} onChange={(e) => setWeeks(e.target.value)} />
        weeks
      </label>
      <label>
        Share of the plan
        <input className="input" type="number" min={0} max={100} step={1} value={share} onChange={(e) => setShare(e.target.value)} />%
      </label>
      <label>
        Requested papers first
        <input className="input" type="number" min={0} max={50} step={1} value={requested} onChange={(e) => setRequested(e.target.value)} />
      </label>
      <label>
        Requests from server wiki
        <input className="input" type="text" placeholder="all" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      {changed ? (
        <button type="submit" className="btn small primary" disabled={!ok}>
          Save
        </button>
      ) : null}
      {error ? <span className="flag">{error}</span> : null}
    </form>
  );
}

/** One run that read papers into the wiki: its day and how many; opened, what it made and where its digest is. */
function RunLine({ run, root, wiki }: { run: RunRecord; root: string; wiki: string }): JSX.Element {
  const badge = stateBadge(run);
  const papers = num(run.papers_ingested);
  const cost = num(run.cost_usd);
  const created = pagesOf(run.pages_created);
  const flagged = flaggedText(run.flagged);
  return (
    <details className="record__line">
      <summary>
        <span className="record__day">{run.started ? dayOf(run.started) : ''}</span>
        <span>{papers !== null ? `${papers.toLocaleString('en-US')} ${papers === 1 ? 'paper' : 'papers'} read` : 'a run'}</span>
        {run.state === 'done' ? null : <span className={`badge ${badge.tone}`}>{badge.label}</span>}
      </summary>
      <dl>
        {run.stopped_on ? (
          <div>
            <dt>Stopped on</dt>
            <dd>{run.stopped_on}</dd>
          </div>
        ) : null}
        {created.length ? (
          <div>
            <dt>New pages</dt>
            <dd>
              {created.map((slug, i) => (
                <span key={slug}>
                  {i ? ', ' : ''}
                  <Link to={`/${wiki}/wiki/${encodeURIComponent(slug)}`}>{slug}</Link>
                </span>
              ))}
            </dd>
          </div>
        ) : null}
        {flagged ? (
          <div>
            <dt>Flagged</dt>
            <dd>{flagged}</dd>
          </div>
        ) : null}
        {cost !== null ? (
          <div>
            <dt>Cost</dt>
            <dd>{money(cost)} at list prices</dd>
          </div>
        ) : null}
        {run.digest ? (
          <div>
            <dt>Digest</dt>
            <dd className="path">{inWiki(root, run.digest)}</dd>
          </div>
        ) : null}
      </dl>
    </details>
  );
}

/** The papers the person queued to be read first. */
function QueueLine({ wiki, waiting }: { wiki: string; waiting: QueueList['items'] }): JSX.Element {
  const queryClient = useQueryClient();
  const remove = (key: string): void => void runsApi.dequeue(wiki, key).then((result) => queryClient.setQueryData(queueKey(wiki), result));
  return (
    <details className="record__line">
      <summary>
        <span className="record__day">Queue</span>
        <span>{waiting.length} to read first</span>
      </summary>
      <ul>
        {waiting.map((item) => (
          <li key={item.openalex}>
            <Link to={`/${wiki}/work/${encodeURIComponent(item.openalex)}`}>{item.title || item.doi || item.openalex}</Link>
            <span className={`badge ${queueState(item).tone}`}>{queueState(item).label}</span>
            <button type="button" className="btn small" onClick={() => remove(item.openalex)}>
              Remove
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}

/** Papers the full-text readers could not place: left out, and one click takes one in. */
function HeldLine({ wiki, held, onTaken }: { wiki: string; held: Held[]; onTaken: () => void }): JSX.Element {
  const take = (openalex: string): void => void updatesApi.takeIn(wiki, openalex).then(onTaken);
  return (
    <details className="record__line">
      <summary>
        <span className="record__day">Left out</span>
        <span>{held.length} could go either way</span>
      </summary>
      <ul>
        {held.map((h) => (
          <li key={h.openalex}>
            <span>
              <Link to={`/${wiki}/work/${encodeURIComponent(h.openalex)}`}>{h.title || h.citekey || h.openalex}</Link>
              <span className="muted"> {h.why}</span>
            </span>
            <button type="button" className="btn small" onClick={() => take(h.openalex)}>
              Take it in
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}

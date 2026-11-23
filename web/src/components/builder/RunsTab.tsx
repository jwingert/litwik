import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type JSX, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import {
  allOf,
  capText,
  ceilingText,
  changesOf,
  costText,
  duration,
  everyText,
  flaggedText,
  formErrors,
  formOf,
  fromNow,
  inWiki,
  money,
  nextDiscovery,
  nextSearchText,
  num,
  otherFields,
  pagesOf,
  parseNumber,
  pct,
  points,
  queueState,
  questionsOf,
  type RunsForm,
  settingsMissing,
  stateBadge,
  timeOf,
  useText,
  weekText,
} from '../../lib/runs';
import { type QueueList, queueKey, type RunRecord, type RunsOverview, runsApi } from '../../runsApi';
import { Empty, ErrorNote, Spinner } from '../common';

/** The scheduled weekly run: when it starts next, what the last one did, the limits it keeps to (wiki.toml [runs]),
    how often it also searches for new sources ([discovery]), and every run it recorded. */
export function RunsTab({ wiki }: { wiki: string }): JSX.Element {
  const queryClient = useQueryClient();
  const overview = useQuery({
    queryKey: ['runs', wiki],
    queryFn: ({ signal }) => runsApi.get(wiki, signal),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.next_run.running ? 15_000 : 60_000),
  });
  const [note, setNote] = useState('');
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  if (overview.isLoading) return <Spinner />;
  if (overview.isError) return <ErrorNote error={overview.error} />;
  const data = overview.data;
  if (!data) return <Spinner />;
  const saved = (result: RunsOverview): void => {
    queryClient.setQueryData(['runs', wiki], result);
    setNote(`Saved to wiki.toml (${(result.saved ?? []).join(', ') || 'nothing changed'}). The next run reads it.`);
  };
  const kept = (['runs', 'discovery'] as const).flatMap((table) => data.other_keys[table].map((key) => `[${table}] ${key}`));

  return (
    <div className="build__tab">
      <p className="muted small">
        The weekly run is a Claude desktop scheduled task, {data.next_run.schedule}, just after the plan's weekly allowance resets. It works through the backlog, ingests
        the next batch of papers and, every few weeks, searches for new sources, within the limits below. Claude sessions can read the plan's usage and this app cannot, so
        each run records what it measured, and this tab shows that. The app never starts a run.
      </p>
      {data.problems.length ? (
        <div className="error">
          {data.problems.length === 1 ? 'One problem' : `${data.problems.length} problems`} in the run's files:
          <ul>
            {data.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <h2>Next run</h2>
      <NextRun data={data} now={now} />

      <h2>Last run</h2>
      {data.latest ? (
        <RunCard run={data.latest} root={data.root} wiki={wiki} />
      ) : (
        <Empty>
          No run has recorded anything yet. The first one writes <span className="path">{data.files.status}</span> when it starts, and again when it ends.
        </Empty>
      )}

      <h2>Ingest queue</h2>
      <QueuePanel wiki={wiki} />

      <h2>Limits and new sources</h2>
      <SettingsForm key={JSON.stringify(data.settings)} data={data} note={note} onNote={setNote} onSaved={saved} />
      {kept.length ? <p className="muted small">Also in wiki.toml, kept as they are: {kept.join(', ')}.</p> : null}

      <h2>Every run</h2>
      <History runs={data.history} />
      <p className="muted small">
        Settings: <span className="path">{data.config}</span> · runs: <span className="path">{data.files.status}</span> and{' '}
        <span className="path">{data.files.history}</span>
      </p>
    </div>
  );
}

function NextRun({ data, now }: { data: RunsOverview; now: Date }): JSX.Element {
  const next = data.next_run;
  const paused = data.settings.runs.paused;
  const last = data.latest;
  const after = last ? num(last.allowance_after) : null;
  const measured = last ? (last.ended || last.started) : '';
  return (
    <div className="card stage">
      <div className="stage__head">
        <h3>
          {timeOf(next.at)} <span className="muted small">{fromNow(next.at, now)}</span>
        </h3>
        <div className="stage__numbers">
          {next.running ? <span className="badge accent">a run is going on now</span> : null}
          {paused ? <span className="badge warn">paused: it will do nothing</span> : <span className="badge ok">scheduled</span>}
        </div>
      </div>
      <p className="muted small">
        {next.source === 'run'
          ? 'The next start of the scheduled task, as the last run recorded it.'
          : `The scheduled task starts ${next.schedule}; this is the next of those.`}{' '}
        {paused ? 'While the run is paused, the task still starts, finds the pause in wiki.toml and stops.' : ''}
      </p>
      <p className="small">{nextSearchText(data.discovery.last_run, data.discovery.next_on, next.at.slice(0, 10))}</p>
      <p className="small">{weekText(data.week, data.settings.runs.weekly_cap_percent, data.settings.runs.weekly_cost_cap_usd)}</p>
      {after !== null ? (
        <p className="small">
          Weekly use when the last run {last?.ended ? 'ended' : 'last recorded it'}: <b>{pct(after)}</b>
          {measured ? ` (${timeOf(measured)})` : ''}. The app cannot read the meter itself; Claude's own usage page has the live figure.
        </p>
      ) : null}
    </div>
  );
}

function RunCard({ run, root, wiki }: { run: RunRecord; root: string; wiki: string }): JSX.Element {
  const badge = stateBadge(run);
  const cost = num(run.cost_usd);
  const papers = num(run.papers_ingested);
  const excluded = num(run.papers_excluded);
  const extra = otherFields(run);
  const asked = questionsOf(run);
  const flagged = flaggedText(run.flagged);
  const pageLinks = (slugs: string[]): JSX.Element[] =>
    slugs.map((slug, i) => (
      <span key={slug}>
        {i ? ', ' : ''}
        <Link to={`/${wiki}/wiki/${encodeURIComponent(slug)}`}>{slug}</Link>
      </span>
    ));
  const created = pagesOf(run.pages_created);
  const split = pagesOf(run.pages_split);
  return (
    <div className="card stage">
      {asked.length ? (
        <div className="notice" style={{ borderColor: 'var(--warn)', background: 'var(--warn-soft)' }}>
          <b>The run asks you{asked.length > 1 ? ` (${asked.length} questions)` : ''}:</b>
          {asked.length === 1 ? (
            <> {asked[0]}</>
          ) : (
            <ul>
              {asked.map((q) => (
                <li key={q}>{q}</li>
              ))}
            </ul>
          )}
          <div className="muted small">Answer in the run's own Claude session, or in any session about this wiki. The digest has the details.</div>
        </div>
      ) : null}
      <div className="stage__head">
        <h3>{run.started ? timeOf(run.started) : 'Start not recorded'}</h3>
        <div className="stage__numbers">
          <span className={`badge ${badge.tone}`}>{badge.label}</span>
          {run.ended ? <span className="muted">ended {timeOf(run.ended)}</span> : null}
          {run.minutes !== null ? <span className="muted">{duration(run.minutes)}</span> : null}
        </div>
      </div>
      <div className="stage__numbers">
        {useText(run) ? (
          <span>
            weekly use <b>{useText(run)}</b>
            {run.points_used !== null ? ` (${points(run.points_used)})` : ''}
          </span>
        ) : null}
        {cost !== null ? (
          <span>
            <b>{money(cost)}</b> at list prices
          </span>
        ) : null}
        {papers !== null ? (
          <span>
            <b>{papers.toLocaleString('en-US')}</b> {papers === 1 ? 'paper' : 'papers'} ingested
          </span>
        ) : null}
        {excluded ? (
          <span>
            <b>{excluded.toLocaleString('en-US')}</b> excluded at full text
          </span>
        ) : null}
        {run.discovery_ran !== undefined ? (
          <span>
            new sources <b>{run.discovery_ran ? 'searched' : 'not searched'}</b>
          </span>
        ) : null}
      </div>
      {run.stale ? (
        <p className="flag">It is still marked as running a day after it started, so it most likely stopped without recording its end. Its Claude session says why.</p>
      ) : null}
      {run.stopped_on ? (
        <p className="small">
          Stopped on: <b>{run.stopped_on}</b>
        </p>
      ) : null}
      {created.length ? <p className="small">New pages: {pageLinks(created)}</p> : null}
      {split.length ? <p className="small">Pages split: {pageLinks(split)}</p> : null}
      {flagged ? <p className="small">Flagged by the reviewer, listed on their own source pages: {flagged}</p> : null}
      {run.digest ? (
        <p className="small">
          Digest: <span className="path">{inWiki(root, run.digest)}</span>
        </p>
      ) : null}
      {run.steps?.length ? (
        <table className="grid">
          <thead>
            <tr>
              <th>Step</th>
              <th>State</th>
              <th className="num">Papers</th>
              <th className="num">Cost</th>
              <th className="num">Weekly use after</th>
            </tr>
          </thead>
          <tbody>
            {run.steps.map((step, i) => (
              <tr key={`${step.step ?? ''}-${i}`}>
                <td>{step.step ?? ''}</td>
                <td>{step.state ?? ''}</td>
                <td className="num">{num(step.papers) ?? ''}</td>
                <td className="num">{num(step.cost_usd) !== null ? money(step.cost_usd as number) : ''}</td>
                <td className="num">{num(step.allowance_after) !== null ? pct(step.allowance_after as number) : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {extra.length ? <p className="muted small">Also recorded: {extra.map(([key, value]) => `${key}: ${value}`).join(' · ')}</p> : null}
    </div>
  );
}

function SettingsForm({
  data,
  note,
  onNote,
  onSaved,
}: {
  data: RunsOverview;
  note: string;
  onNote: (note: string) => void;
  onSaved: (result: RunsOverview) => void;
}): JSX.Element {
  const saved = data.settings;
  const [form, setForm] = useState<RunsForm>(() => formOf(saved));
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const errors = formErrors(form, data.spec);
  const changes = changesOf(saved, form);
  const changed = Object.keys(changes).length > 0;
  const bad = Object.keys(errors).length > 0;
  // while wiki.toml leaves settings out, the defaults stand in, and a save writes every setting there, changed or not
  const missing = settingsMissing(data.in_file);
  const sending = changed ? changes : missing ? allOf(form) : null;
  const set = (patch: Partial<RunsForm>): void => {
    setForm((now) => ({ ...now, ...patch }));
    onNote('');
  };
  const save = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      if (sending) onSaved(await runsApi.save(data.wiki, sending));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  // the explanations follow what is typed; a field marked in red is explained by its saved value
  const typed = (key: 'weekly_cap_percent' | 'total_ceiling_percent' | 'weekly_cost_cap_usd' | 'every_weeks', fallback: number): number =>
    errors[key] ? fallback : (parseNumber(form[key]) ?? fallback);
  const cap = typed('weekly_cap_percent', saved.runs.weekly_cap_percent);
  const ceiling = typed('total_ceiling_percent', saved.runs.total_ceiling_percent);
  const usd = typed('weekly_cost_cap_usd', saved.runs.weekly_cost_cap_usd);
  const weeks = typed('every_weeks', saved.discovery.every_weeks);
  const nextRunDay = data.next_run.at.slice(0, 10);
  const nextOn = nextDiscovery(data.discovery.last_run, weeks, data.discovery.slack_days, nextRunDay);
  const status =
    note ||
    (bad
      ? 'Fix the fields marked in red.'
      : changed
        ? 'Changes not saved yet.'
        : missing
          ? 'wiki.toml does not hold these settings yet: the run uses the defaults shown.'
          : 'Nothing to save.');

  return (
    <>
      {error ? <ErrorNote error={error} /> : null}
      <div className="card form-card">
        <label className="field">
          <span>Weekly cap: the share of each week's plan allowance the wiki's runs may use (%)</span>
          <input
            className="input narrow"
            type="number"
            inputMode="decimal"
            min={0}
            max={100}
            step={1}
            aria-label="Weekly cap (% of the week's allowance)"
            value={form.weekly_cap_percent}
            aria-invalid={errors.weekly_cap_percent ? true : undefined}
            onChange={(e) => set({ weekly_cap_percent: e.target.value })}
          />
          {errors.weekly_cap_percent ? <span className="flag">{errors.weekly_cap_percent}</span> : <span className="muted small">{capText(cap, data.estimates)}</span>}
        </label>
        <label className="field">
          <span>Ceiling on the week's total use (%)</span>
          <input
            className="input narrow"
            type="number"
            inputMode="decimal"
            min={0}
            max={100}
            step={1}
            aria-label="Ceiling on the week's total use (%)"
            value={form.total_ceiling_percent}
            aria-invalid={errors.total_ceiling_percent ? true : undefined}
            onChange={(e) => set({ total_ceiling_percent: e.target.value })}
          />
          {errors.total_ceiling_percent ? <span className="flag">{errors.total_ceiling_percent}</span> : <span className="muted small">{ceilingText(ceiling, cap)}</span>}
        </label>
        <label className="field">
          <span>Dollar cap a week, at list prices ($; 0 for none)</span>
          <input
            className="input narrow"
            type="number"
            inputMode="decimal"
            min={0}
            step="any"
            aria-label="Dollar cap a week ($)"
            value={form.weekly_cost_cap_usd}
            aria-invalid={errors.weekly_cost_cap_usd ? true : undefined}
            onChange={(e) => set({ weekly_cost_cap_usd: e.target.value })}
          />
          {errors.weekly_cost_cap_usd ? <span className="flag">{errors.weekly_cost_cap_usd}</span> : <span className="muted small">{costText(usd, cap, data.estimates)}</span>}
        </label>
        <label className="field">
          <span>Search for new sources every (weeks)</span>
          <input
            className="input narrow"
            type="number"
            inputMode="numeric"
            min={1}
            max={52}
            step={1}
            aria-label="Search for new sources every (weeks)"
            value={form.every_weeks}
            aria-invalid={errors.every_weeks ? true : undefined}
            onChange={(e) => set({ every_weeks: e.target.value })}
          />
          {errors.every_weeks ? (
            <span className="flag">{errors.every_weeks}</span>
          ) : (
            <span className="muted small">
              {everyText(weeks)} {nextSearchText(data.discovery.last_run, nextOn, nextRunDay)}
            </span>
          )}
        </label>
        <label className="field checkline wide">
          <input type="checkbox" aria-label="Pause the weekly run" checked={form.paused} onChange={(e) => set({ paused: e.target.checked })} />
          <span>
            Pause the weekly run. The scheduled task still starts on Sunday, finds the pause and does nothing until you clear it; Claude desktop's own switch stops the task
            itself.
          </span>
        </label>
        <div className="field wide muted small">
          {missing
            ? 'wiki.toml does not hold these settings yet, so the values shown are the defaults the run uses. Saving writes them there, each with a comment saying what it does.'
            : `The estimates come from ${data.estimates.points_measured ? 'what recent runs recorded' : "litwik's starting figures, until runs have recorded this wiki's own"}: a paper takes about ${Number(
                data.estimates.points_per_paper.toFixed(2),
              )}% of a week's allowance and ${money(data.estimates.usd_per_paper)} at list prices, with linking and integration.`}
        </div>
      </div>
      <div className="savebar">
        <span className="muted small">{status}</span>
        <button type="button" className="btn" disabled={busy || !changed} onClick={() => setForm(formOf(saved))}>
          Undo changes
        </button>
        <button type="button" className="btn primary" disabled={busy || !sending || bad} onClick={() => void save()}>
          {changed || !missing ? 'Save to wiki.toml' : 'Write them to wiki.toml'}
        </button>
      </div>
    </>
  );
}

/** The papers the user wants ingested first, in the order the next run takes them, with what the run did with
    each; a form to queue one by DOI or OpenAlex id. */
function QueuePanel({ wiki }: { wiki: string }): JSX.Element {
  const queryClient = useQueryClient();
  const queue = useQuery({ queryKey: queueKey(wiki), queryFn: ({ signal }) => runsApi.queue(wiki, signal), staleTime: 0, refetchInterval: 60_000 });
  const [id, setId] = useState('');
  const [note, setNote] = useState('');
  const [said, setSaid] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const act = async (todo: () => Promise<QueueList>, done: (q: QueueList) => string): Promise<boolean> => {
    setBusy(true);
    setError('');
    setSaid('');
    try {
      const result = await todo();
      queryClient.setQueryData(queueKey(wiki), result);
      setSaid(done(result));
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = (event: FormEvent): void => {
    event.preventDefault();
    void act(
      () => runsApi.enqueue(wiki, id.trim(), note),
      (q) => `Queued: ${q.added?.title || q.added?.openalex || id.trim()}.`,
    ).then((ok) => {
      if (ok) {
        setId('');
        setNote('');
      }
    });
  };
  const items = queue.data?.items ?? [];
  const waiting = items.filter((i) => i.state === 'queued');

  return (
    <>
      <p className="muted small">
        Papers you want in the wiki first, whatever their priority: the next weekly run reads them before the papers it chooses itself, in this order (a paper screened
        out of scope is read too, and the full-text reader decides). Queue one with <b>Ingest first</b> on its row in the Library or in Search, on its own page, or
        below by its DOI or OpenAlex id.
      </p>
      {queue.isLoading ? <Spinner /> : null}
      {queue.isError ? <ErrorNote error={queue.error} /> : null}
      {queue.data && items.length === 0 ? <p className="small">Nothing is queued.</p> : null}
      {items.length ? (
        <div className="card">
          <table className="grid">
            <thead>
              <tr>
                <th className="num">#</th>
                <th>Paper</th>
                <th>Queued</th>
                <th>Where it stands</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const state = queueState(item);
                const citekey = item.citekey || (item.state === 'ingested' ? item.why : '');
                const place = waiting.indexOf(item);
                return (
                  <tr key={item.openalex}>
                    <td className="num">{place >= 0 ? place + 1 : ''}</td>
                    <td>
                      <Link to={citekey ? `/${wiki}/paper/${encodeURIComponent(citekey)}` : `/${wiki}/work/${encodeURIComponent(item.openalex)}`}>
                        {item.title || item.doi || item.openalex}
                      </Link>
                      <div className="muted small">
                        {[item.first_author, item.year].filter(Boolean).join(' ')}
                        {item.note ? ` · ${item.note}` : ''}
                      </div>
                    </td>
                    <td className="small">{item.added ? timeOf(item.added) : ''}</td>
                    <td>
                      <span className={`badge ${state.tone}`}>{state.label}</span>
                      <div className="muted small">{state.about}</div>
                      {item.state === 'no-fulltext' && (item.links.doi || item.links.open_access_pdf) ? (
                        <div className="small">
                          {item.links.doi ? (
                            <a href={item.links.doi} target="_blank" rel="noreferrer">
                              Open at the publisher
                            </a>
                          ) : null}
                          {item.links.doi && item.links.open_access_pdf ? ' · ' : ''}
                          {item.links.open_access_pdf ? (
                            <a href={item.links.open_access_pdf} target="_blank" rel="noreferrer">
                              Open-access PDF
                            </a>
                          ) : null}
                        </div>
                      ) : null}
                    </td>
                    <td className="num">
                      <button
                        type="button"
                        className="btn small"
                        disabled={busy}
                        onClick={() => void act(() => runsApi.dequeue(wiki, item.openalex), () => `Taken out: ${item.title || item.openalex}.`)}
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      <form className="card form-card" onSubmit={add} style={{ marginTop: 12 }}>
        <label className="field">
          <span>DOI or OpenAlex id of a paper the wiki has found</span>
          <input className="input" aria-label="DOI or OpenAlex id to queue" value={id} placeholder="10.1038/nature13724 or W2002667643" onChange={(e) => setId(e.target.value)} />
        </label>
        <label className="field">
          <span>Note for yourself (optional)</span>
          <input className="input" aria-label="Note" value={note} maxLength={500} placeholder="cite in the introduction" onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="form-card__foot">
          {error ? <span className="flag">{error}</span> : <span className="muted small">{said}</span>}
          <button type="submit" className="btn primary" disabled={busy || !id.trim()}>
            Ingest first
          </button>
        </div>
      </form>
      {queue.data?.problems.length ? <p className="flag">{queue.data.problems.join('; ')}</p> : null}
    </>
  );
}

function History({ runs }: { runs: RunRecord[] }): JSX.Element {
  if (!runs.length) return <p className="muted small">No runs recorded yet.</p>;
  return (
    <div className="card">
      <table className="grid">
        <thead>
          <tr>
            <th>Started</th>
            <th>State</th>
            <th className="num">Weekly use</th>
            <th className="num">Points</th>
            <th className="num">Cost</th>
            <th className="num">Papers</th>
            <th>New sources</th>
            <th>Stopped on</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run, i) => {
            const badge = stateBadge(run);
            const cost = num(run.cost_usd);
            const papers = num(run.papers_ingested);
            return (
              <tr key={`${run.started ?? ''}-${i}`}>
                <td>{run.started ? timeOf(run.started) : '?'}</td>
                <td>
                  <span className={`badge ${badge.tone}`}>{badge.label}</span>
                </td>
                <td className="num">{useText(run)}</td>
                <td className="num">{run.points_used !== null ? run.points_used : ''}</td>
                <td className="num">{cost !== null ? money(cost) : ''}</td>
                <td className="num">{papers !== null ? papers.toLocaleString('en-US') : ''}</td>
                <td>{run.discovery_ran === undefined ? '' : run.discovery_ran ? 'searched' : 'no'}</td>
                <td>{run.stopped_on ?? ''}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

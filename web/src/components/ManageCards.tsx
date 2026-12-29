import { useQuery, useQueryClient } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { type FormEvent, type HTMLAttributes, type JSX, type ReactNode, useState } from 'react';
import { Link } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { barParts, databaseStats, movedText } from '../lib/layout';
import * as r from '../lib/runs';
import { limitProblem, stateBadge as updateBadge } from '../lib/updates';
import { type Ahead, aheadKey, queueKey, type RunRecord, type RunsChanges, type RunsOverview, runsApi } from '../runsApi';
import { type Ended, type Held, type UpdatesPage, updatesApi } from '../updatesApi';
import { ErrorNote, Spinner } from './common';
import { Needs } from './Needs';
import type { Update } from './useUpdate';

const messageOf = (e: unknown): string => (e instanceof Error ? e.message : String(e));
const workOf = (wiki: string, openalex: string): string => `/${wiki}/work/${encodeURIComponent(openalex)}`;

/** Saves settings of the wiki's runs and shows them as saved. */
function useSaveRuns(wiki: string, reload: () => Promise<void>): (changes: RunsChanges) => Promise<void> {
  const queryClient = useQueryClient();
  return async (changes) => {
    queryClient.setQueryData(['runs', wiki], await runsApi.save(wiki, changes));
    await reload();
  };
}

// ------------------------------------------------------------------------------------------------ progress
/** How far the wiki has come: its numbers, and one bar as long as what is in scope. */
export function ProgressCard({ wiki }: { wiki: WikiInfo }): JSX.Element {
  const parts = barParts(wiki);
  const said = [...(parts.wiki === null ? [] : [`${r.shareText(parts.wiki)} in the wiki`]), `${r.shareText(parts.searchable)} searchable`].join(' · ');
  return (
    <section className="card manage__card" aria-label="Progress">
      <div className="funnel">
        {databaseStats(wiki).map((s) => {
          const body = (
            <>
              <b>{s.value.toLocaleString('en-US')}</b>
              <span>
                {s.id === 'found' ? null : <i className={`funnel__key is-${s.id}`} />}
                {s.label}
              </span>
            </>
          );
          return s.to ? (
            <Link key={s.id} className="funnel__step" to={s.to}>
              {body}
            </Link>
          ) : (
            <div key={s.id} className="funnel__step">
              {body}
            </div>
          );
        })}
      </div>
      <div className="funnel__bar" role="img" aria-label={`Of papers in scope: ${said}`}>
        <i className="is-search" style={{ width: `${parts.searchable * 100}%` }} />
        {parts.wiki === null ? null : <i className="is-wiki" style={{ width: `${parts.wiki * 100}%` }} />}
      </div>
      <div className="funnel__note muted">
        <span>{said}</span>
        <span>of in scope</span>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ what needs the person
/** What is read next; the queue card and the suggested topic pages share it. */
export function useAhead(wiki: string, enabled: boolean): { data: Ahead | undefined; error: unknown } {
  const ahead = useQuery({ queryKey: aheadKey(wiki), queryFn: ({ signal }) => runsApi.ahead(wiki, signal), staleTime: 0, enabled });
  return { data: ahead.data, error: ahead.isError ? ahead.error : null };
}

/** Everything that waits for the person; no card when nothing does. */
export function NeedsCard({ wiki, page, runs, ahead, reload }: { wiki: string; page: UpdatesPage; runs: RunsOverview | undefined; ahead: Ahead | undefined; reload: () => Promise<void> }): JSX.Element | null {
  const asked = runs?.latest ? r.questionsOf(runs.latest) : [];
  const held = page.held.filter((h) => h.state === 'left out');
  const suggested = ahead?.suggested ?? [];
  if (!page.needs.length && !asked.length && !held.length && !suggested.length) return null;
  return (
    <section className="card manage__card" aria-label="Needs you">
      <h2>Needs you</h2>
      <Needs wiki={wiki} needs={page.needs} />
      {asked.length ? (
        <div className="needs">
          {asked.map((question) => (
            <div className="need" key={question}>
              <span>The last run asks: {question}</span>
            </div>
          ))}
        </div>
      ) : null}
      {held.length || suggested.length ? (
        <div className="manage__lines">
          {held.length ? <HeldLine wiki={wiki} held={held} reload={reload} /> : null}
          {suggested.length ? <SuggestedLine suggested={suggested} /> : null}
        </div>
      ) : null}
    </section>
  );
}

/** Papers the full-text readers could not place: left out, and one click takes one in. */
function HeldLine({ wiki, held, reload }: { wiki: string; held: Held[]; reload: () => Promise<void> }): JSX.Element {
  const queryClient = useQueryClient();
  const [error, setError] = useState('');
  const take = (openalex: string): void => {
    setError('');
    updatesApi
      .takeIn(wiki, openalex)
      .then(() => Promise.all([reload(), queryClient.invalidateQueries({ queryKey: aheadKey(wiki) })]))
      .catch((e: unknown) => setError(messageOf(e)));
  };
  return (
    <details className="record__line">
      <summary>
        <span>{held.length} could go either way</span>
      </summary>
      <ul>
        {held.map((h) => (
          <li key={h.openalex}>
            <span>
              <Link to={workOf(wiki, h.openalex)}>{h.title || h.citekey || h.openalex}</Link>
              <span className="muted"> {h.why}</span>
            </span>
            <button type="button" className="btn small" onClick={() => take(h.openalex)}>
              Take it in
            </button>
          </li>
        ))}
      </ul>
      {error ? <div className="flag">{error}</div> : null}
    </details>
  );
}

/** Tags that no topic page covers: Ask puts the request into the chat, to be sent from there. */
function SuggestedLine({ suggested }: { suggested: Ahead['suggested'] }): JSX.Element {
  const ask = (tag: string): void => void window.dispatchEvent(new CustomEvent('litwik:ask', { detail: `Write a topic page on "${tag}".` }));
  return (
    <details className="record__line">
      <summary>
        <span>{r.plural(suggested.length, 'suggested topic page')}</span>
      </summary>
      <ul>
        {suggested.map((s) => (
          <li key={s.tag}>
            <span>
              {s.tag}
              <span className="muted">
                {' '}
                {r.plural(s.findings, 'finding')} · {r.plural(s.papers, 'paper')}
              </span>
            </span>
            <button type="button" className="btn small" aria-label={`Ask for a page on ${s.tag}`} onClick={() => ask(s.tag)}>
              Ask
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}

// ------------------------------------------------------------------------------------------------ what is read next
const SOURCES = { queue: { label: 'Requested', tone: 'accent' }, new: { label: 'New', tone: 'ok' }, priority: { label: 'Backlog', tone: '' } };

/** The papers read next, each with where it comes from; × passes one over, or takes a requested one off the queue. */
export function QueueCard({ wiki, ahead, error }: { wiki: string; ahead: Ahead | undefined; error: unknown }): JSX.Element {
  const queryClient = useQueryClient();
  const [refused, setRefused] = useState('');
  const [busy, setBusy] = useState(false);
  const remove = async (paper: Ahead['papers'][number]): Promise<void> => {
    setBusy(true);
    setRefused('');
    try {
      queryClient.setQueryData(queueKey(wiki), await (paper.source === 'queue' ? runsApi.dequeue(wiki, paper.openalex) : runsApi.skip(wiki, paper.openalex)));
      await queryClient.invalidateQueries({ queryKey: aheadKey(wiki) });
    } catch (e) {
      setRefused(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="card manage__card" aria-label="Reading queue">
      <div className="manage__head">
        <h2>Reading queue</h2>
        {ahead && !ahead.problem ? <span className="muted">{ahead.total.toLocaleString('en-US')} waiting</span> : null}
      </div>
      {ahead ? (
        <>
          {ahead.problem ? <div className="flag">{ahead.problem}</div> : null}
          {ahead.papers.length || ahead.problem ? null : <p className="muted">Empty</p>}
          {ahead.papers.map((paper) => {
            const title = paper.title || paper.openalex;
            const source = SOURCES[paper.source];
            return (
              <div className="manage__row" key={paper.openalex}>
                <Link className="manage__title" to={workOf(wiki, paper.openalex)} title={title}>
                  {title}
                </Link>
                <span className={`badge ${source.tone}`}>{source.label}</span>
                <button type="button" className="manage__x" aria-label={`Remove ${title}`} title="Remove" disabled={busy} onClick={() => void remove(paper)}>
                  <X size={14} />
                </button>
              </div>
            );
          })}
        </>
      ) : error ? (
        <ErrorNote error={error} />
      ) : (
        <p className="muted">
          <Spinner /> Loading
        </p>
      )}
      {refused ? <div className="flag">{refused}</div> : null}
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ settings, one a row
/** One setting on its own line: its name, what stands before the field, the field, and Save once it differs. */
function FieldRow({
  name,
  about = '',
  saved,
  check,
  save,
  before,
  after,
  mode = 'decimal',
  placeholder = '',
}: {
  name: string;
  about?: string;
  saved: string;
  check: (typed: string) => string;
  save: (typed: string) => Promise<void>;
  before?: ReactNode;
  after?: ReactNode;
  mode?: HTMLAttributes<HTMLInputElement>['inputMode'];
  placeholder?: string;
}): JSX.Element {
  const [typed, setTyped] = useState(saved);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const number = mode !== 'text' ? r.parseNumber(typed) : null;
  const changed = number === null ? typed.trim() !== saved : number !== Number(saved);
  const problem = changed ? check(typed.trim()) : '';
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    if (problem || !changed) return;
    setBusy(true);
    setError('');
    save(typed.trim())
      .catch((e: unknown) => setError(messageOf(e)))
      .finally(() => setBusy(false));
  };
  return (
    <form className="manage__row manage__field" onSubmit={submit}>
      <span className="manage__name">
        {name}
        {about ? <span className="muted">{about}</span> : null}
      </span>
      {before}
      <span className="manage__input">
        <input
          className="input"
          inputMode={mode}
          aria-label={about ? `${name}, ${about}` : name}
          placeholder={placeholder}
          value={typed}
          aria-invalid={problem ? true : undefined}
          onChange={(e) => setTyped(e.target.value)}
        />
        {after}
      </span>
      {changed ? (
        <button type="submit" className="btn small primary" disabled={busy || problem !== ''}>
          Save
        </button>
      ) : null}
      {problem || error ? <span className="flag">{problem || error}</span> : null}
    </form>
  );
}

/** What is used of a limit: a small bar and the amount. `used` is null when it is not known. */
function Used({ used, limit, text }: { used: number | null; limit: number; text: string }): JSX.Element {
  const part = used === null ? 0 : limit > 0 ? Math.min(used / limit, 1) : used > 0 ? 1 : 0;
  return (
    <>
      <span className={`meter${part >= 1 ? ' meter--full' : ''}`}>
        <i style={{ width: `${part * 100}%` }} />
      </span>
      <span className="manage__used">{text}</span>
    </>
  );
}

/** The one place where a limit is set, one line for each. */
export function SpendingCard({ wiki, page, runs, reload }: { wiki: string; page: UpdatesPage; runs: RunsOverview | undefined; reload: () => Promise<void> }): JSX.Element {
  const saveRuns = useSaveRuns(wiki, reload);
  const pagesUsed = page.schedule.pages?.spent_usd ?? null;
  const { monthly_limit_usd: monthly, spent_usd: spent } = page.spend;
  const cap = runs?.settings.schedule.pages_cap_usd;
  const share = runs?.settings.runs.weekly_cap_percent;
  return (
    <section className="card manage__card" aria-label="Spending">
      <h2>Spending</h2>
      {page.builds_wiki && cap !== undefined ? (
        <FieldRow
          key={`pages ${cap}`}
          name="Wiki pages"
          about="this wiki, a week"
          saved={String(cap)}
          check={(typed) => limitProblem(typed) || (Number(typed) < 1 ? 'At least $1' : '')}
          save={(typed) => saveRuns({ schedule: { pages_cap_usd: Number(typed) } })}
          before={<Used used={pagesUsed} limit={cap} text={`${pagesUsed === null ? '–' : r.money(pagesUsed)} of $`} />}
        />
      ) : null}
      <FieldRow
        key={`keys ${monthly}`}
        name="API keys"
        about="all wikis, a month"
        saved={String(monthly)}
        check={limitProblem}
        save={(typed) => updatesApi.setLimit(Number(typed)).then(reload)}
        before={<Used used={spent} limit={monthly} text={`${r.money(spent)} of $`} />}
      />
      {page.schedule.scheduled && runs && share !== undefined ? (
        <FieldRow
          key={`outside ${share}`}
          name="Outside run"
          about="share of the plan, a week"
          saved={String(share)}
          check={(typed) => (/^\d+(\.\d+)?$/.test(typed) && Number(typed) <= 100 ? '' : '0 to 100')}
          save={(typed) => saveRuns({ runs: { weekly_cap_percent: Number(typed) } })}
          before={<Used used={runs.week.points_used} limit={share} text={`${r.pct(runs.week.points_used)} of`} />}
          after="%"
        />
      ) : null}
    </section>
  );
}

// ------------------------------------------------------------------------------------------------ what was done
const SHOWN = 8;

/** The updates that ended and the runs that read papers, newest first, each as one line that opens. */
export function ActivityCard({ wiki, updates, runs }: { wiki: string; updates: Ended[]; runs: RunsOverview | undefined }): JSX.Element | null {
  const [all, setAll] = useState(false);
  const list = r.activityOf(updates, runs?.history ?? []);
  if (!list.length) return null;
  return (
    <section className="card manage__card" aria-label="Activity">
      <h2>Activity</h2>
      <div className="manage__lines">
        {(all ? list : list.slice(0, SHOWN)).map((a, i) =>
          a.kind === 'library' ? <UpdateLine key={a.update.id} entry={a.update} /> : <RunLine key={`${a.at} ${i}`} run={a.run} root={runs?.root ?? ''} wiki={wiki} />,
        )}
      </div>
      {list.length > SHOWN && !all ? (
        <button type="button" className="linklike" onClick={() => setAll(true)}>
          Show all
        </button>
      ) : null}
    </section>
  );
}

/** One update that has ended: its day and what it moved; opened, what each of its lines did. */
function UpdateLine({ entry }: { entry: Ended }): JSX.Element {
  const badge = entry.state === 'done' ? null : updateBadge(entry.state);
  return (
    <details className="record__line">
      <summary>
        <span className="record__day">{r.dateText(entry.ended)}</span>
        <b>Library update</b>
        <span className="manage__what">{movedText(entry)}</span>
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

/** One run that read papers into the wiki, litwik's or the outside one, with its cost; opened, what it made and where its digest is. */
function RunLine({ run, root, wiki }: { run: RunRecord; root: string; wiki: string }): JSX.Element {
  const badge = run.state === 'done' ? null : r.stateBadge(run);
  const cost = r.num(run.cost_usd);
  const created = r.pagesOf(run.pages_created);
  const flagged = r.flaggedText(run.flagged);
  return (
    <details className="record__line">
      <summary>
        <span className="record__day">{r.dateText(run.ended || run.started || '')}</span>
        <b>{run.by === 'litwik' ? 'Wiki pages' : 'Outside run'}</b>
        <span className="manage__what">{r.runText(run)}</span>
        {badge ? <span className={`badge ${badge.tone}`}>{badge.label}</span> : null}
        {cost !== null ? <span className="manage__cost">{r.money(cost)}</span> : null}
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
            <dd>{r.money(cost)} at list prices</dd>
          </div>
        ) : null}
        {run.digest ? (
          <div>
            <dt>Digest</dt>
            <dd className="path">{r.inWiki(root, run.digest)}</dd>
          </div>
        ) : null}
      </dl>
    </details>
  );
}

// ------------------------------------------------------------------------------------------------ more settings
const whole = (typed: string, min: number, max: number): string => (/^\d+$/.test(typed) && Number(typed) >= min && Number(typed) <= max ? '' : `${min} to ${max}`);

/** What is seldom set, closed until it is asked for. */
export function MoreCard({ wiki, u, page, runs }: { wiki: string; u: Update; page: UpdatesPage; runs: RunsOverview | undefined }): JSX.Element {
  const saveRuns = useSaveRuns(wiki, u.reload);
  const requested = String(runs?.settings.runs.queue_requested ?? 0);
  const from = runs?.settings.runs.queue_requested_from ?? '';
  const weeks = String(runs?.settings.discovery.every_weeks ?? '');
  return (
    <details className="card manage__card manage__more">
      <summary>
        <h2>More settings</h2>
      </summary>
      {runs && page.builds_wiki ? (
        <>
          <FieldRow key={`requested ${requested}`} name="Requested papers first" mode="numeric" saved={requested} check={(typed) => whole(typed, 0, 50)} save={(typed) => saveRuns({ runs: { queue_requested: Number(typed) } })} />
          <FieldRow
            key={`from ${from}`}
            name="Requests from"
            mode="text"
            placeholder="all"
            saved={from}
            check={(typed) => (/^[A-Za-z0-9._-]{0,64}$/.test(typed) ? '' : 'Not a wiki name')}
            save={(typed) => saveRuns({ runs: { queue_requested_from: typed } })}
          />
        </>
      ) : null}
      {runs && (page.builds_wiki || page.schedule.scheduled) ? (
        <FieldRow key={`weeks ${weeks}`} name="Outside run" about="search every" mode="numeric" saved={weeks} check={(typed) => whole(typed, 1, 52)} save={(typed) => saveRuns({ discovery: { every_weeks: Number(typed) } })} after="weeks" />
      ) : null}
      <Rebuild u={u} page={page} />
    </details>
  );
}

/** Rebuild from scratch: every paper parsed and indexed again, then an update. It asks first. */
function Rebuild({ u, page }: { u: Update; page: UpdatesPage }): JSX.Element {
  const [asking, setAsking] = useState(false);
  const atWork = u.running || u.busy || Boolean(page.schedule.pages?.job);
  if (!asking)
    return (
      <div className="manage__row">
        <span className="manage__name">Search index</span>
        <button type="button" className="btn small" disabled={atWork} onClick={() => setAsking(true)}>
          Rebuild from scratch
        </button>
      </div>
    );
  return (
    <div className="lean__ask manage__ask" role="alertdialog" aria-label="Rebuild from scratch">
      <span>Index every {page.builds_wiki ? 'paper and page' : 'paper'} again · takes hours</span>
      <button
        type="button"
        className="btn small primary"
        disabled={atWork}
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

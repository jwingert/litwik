import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type JSX, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';

import { builderApi } from '../../builderApi';
import { money, plural, timeOf, weekText } from '../../lib/runs';
import { dollars, limitProblem, lineText, mainAction, needLink, runningStep, scheduleText, spendText, stateBadge, updateText } from '../../lib/updates';
import { type RunsOverview, runsApi } from '../../runsApi';
import { type Held, type Kind, type Line, type LineRecord, type Need, type Spend, type UpdatesPage, type UpdateStep, updatesApi, updatesKey } from '../../updatesApi';
import { ErrorNote, Spinner } from '../common';
import { History, QueuePanel, RunCard, SettingsForm } from './RunsTab';

/** Updates: one button that brings the wiki up to date, five lines that say what each part last did, what needs the
    person, what waits for an agent, and the limits. Every single step is under Advanced. */
export function UpdatesTab({ wiki }: { wiki: string }): JSX.Element {
  const queryClient = useQueryClient();
  const page = useQuery({
    queryKey: updatesKey(wiki),
    queryFn: ({ signal }) => updatesApi.get(wiki, signal),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running ? 2000 : 15_000),
  });
  const runs = useQuery({ queryKey: ['runs', wiki], queryFn: ({ signal }) => runsApi.get(wiki, signal), staleTime: 0, refetchInterval: 60_000 });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  // when an update ends, what the other screens show of the wiki is out of date
  const running = page.data?.running ?? false;
  useEffect(() => {
    if (running) return;
    for (const key of [['pipeline', wiki], ['wikis'], ['builder', wiki], ['runs', wiki], ['runs-queue', wiki], ['setup', wiki]]) void queryClient.invalidateQueries({ queryKey: key });
  }, [running, queryClient, wiki]);

  const act = async (work: () => Promise<UpdatesPage | void>): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      const result = await work();
      if (result) queryClient.setQueryData(updatesKey(wiki), result);
      else await queryClient.invalidateQueries({ queryKey: updatesKey(wiki) });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  if (page.isLoading) return <Spinner />;
  if (page.isError) return <ErrorNote error={page.error} />;
  const data = page.data;
  if (!data) return <Spinner />;
  const action = mainAction(data);
  const at = runningStep(data.lines);
  const failed = data.update?.failed ?? null;
  const setLayer = (on: boolean): Promise<void> =>
    act(async () => {
      await builderApi.saveSettings(wiki, { wiki_layer: on });
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['wikis'] }), queryClient.invalidateQueries({ queryKey: ['builder', wiki] })]);
    });
  const setPaused = (paused: boolean): Promise<void> =>
    act(async () => {
      queryClient.setQueryData(['runs', wiki], await runsApi.save(wiki, { runs: { paused } }));
    });

  return (
    <div className="build__tab updates">
      {error ? <ErrorNote error={error} /> : null}

      <div className="card updates__head">
        <div className="updates__go">
          <button
            type="button"
            className={`btn ${action.how === 'stop' ? '' : 'primary'} updates__button`}
            disabled={busy}
            onClick={() => void act(() => (action.how === 'stop' ? updatesApi.stop(wiki) : updatesApi.start(wiki, { resume: action.how === 'resume' })))}
          >
            {action.label}
          </button>
          {data.can_resume ? (
            <button type="button" className="btn" disabled={busy} onClick={() => void act(() => updatesApi.start(wiki))}>
              Start over
            </button>
          ) : null}
          <div className="updates__status">
            {data.running ? (
              <>
                <b>Updating.</b> {at ? `${at.label}: ${at.why}.` : 'Seeing what is due.'}
              </>
            ) : (
              updateText(data.update)
            )}
            <div className="muted small">
              It finds new papers, screens them, makes them searchable{data.builds_wiki ? ', indexes the wiki’s pages' : ''} and checks the result. It does what is due and
              skips the rest, and it does not ask you anything on the way.
            </div>
          </div>
        </div>
        <div className="updates__when">
          <span>{scheduleText(data.schedule, now)}</span>
          {data.schedule.scheduled ? (
            <button type="button" className="btn small" disabled={busy} onClick={() => void setPaused(!data.schedule.paused)}>
              {data.schedule.paused ? 'Take the pause off' : 'Pause it'}
            </button>
          ) : null}
        </div>
      </div>

      {failed ? (
        <div className="error updates__failed" role="alert">
          <b>{failed.line_title}</b> stopped at &ldquo;{failed.label}&rdquo;: {failed.reason}
          <div className="small">Try again goes on from that step; what was done before it is not done again.</div>
        </div>
      ) : null}

      <Limits wiki={wiki} spend={data.spend} runs={runs.data} scheduled={data.schedule.scheduled} onSpend={() => void queryClient.invalidateQueries({ queryKey: updatesKey(wiki) })} />

      {data.needs.length ? (
        <>
          <h2>
            Needs you <span className="badge warn">{data.needs.length}</span>
          </h2>
          <div className="card updates__needs">
            {data.needs.map((need) => (
              <NeedRow key={need.id} wiki={wiki} need={need} busy={busy} onRaise={(usd) => void act(async () => void (await updatesApi.setLimit(usd)))} />
            ))}
            <div className="muted small">None of these stops an update: what needs them waits, and the rest goes on.</div>
          </div>
        </>
      ) : null}

      {data.agent.items.length ? (
        <>
          <h2>For an agent</h2>
          <div className="card updates__agent">
            <ul>
              {data.agent.items.map((item) => (
                <li key={item.id}>{item.text}</li>
              ))}
            </ul>
            <div className="updates__agentfoot">
              <span className="muted small">
                This is reading and judgement, which an agent does.{' '}
                {data.schedule.scheduled ? 'The scheduled run does it, within its limits; or put it to the chat now.' : 'Put it to the chat: the request can be changed there before it is sent.'}{' '}
                Tick &ldquo;Let it change ...&rdquo; in the chat, so that the agent may write its results.
              </span>
              <button type="button" className="btn small" title={data.agent.request} onClick={() => window.dispatchEvent(new CustomEvent('litwik:ask', { detail: data.agent.request }))}>
                Put it to the chat
              </button>
            </div>
          </div>
        </>
      ) : null}

      <h2>What an update does</h2>
      <div className="updates__lines">
        {data.lines.map((line, i) => (
          <LineCard key={line.id} wiki={wiki} line={line} n={i + 1} page={data} runs={runs.data} busy={busy || data.running} onSearch={() => void act(() => updatesApi.start(wiki, { search: true }))} />
        ))}
      </div>

      {data.held.length ? (
        <>
          <h2>Left out, could go either way</h2>
          <HeldList wiki={wiki} held={data.held} onTaken={() => void queryClient.invalidateQueries({ queryKey: updatesKey(wiki) })} />
        </>
      ) : null}

      {data.coming ? (
        <>
          <h2>What is coming in</h2>
          <Coming wiki={wiki} coming={data.coming} />
        </>
      ) : null}

      <h2>What this wiki builds</h2>
      <div className="card layers__mode" role="radiogroup" aria-label="What this wiki builds">
        <button type="button" role="radio" aria-checked={data.builds_wiki} className={data.builds_wiki ? 'on' : ''} disabled={busy || data.running} onClick={() => void setLayer(true)}>
          Search + wiki
        </button>
        <button type="button" role="radio" aria-checked={!data.builds_wiki} className={data.builds_wiki ? '' : 'on'} disabled={busy || data.running} onClick={() => void setLayer(false)}>
          Search only
        </button>
        <span className="muted small">
          {data.builds_wiki
            ? 'Papers are found, made searchable, and read by an agent into pages.'
            : 'Papers are found and made searchable. No pages are written, and the app hides the wiki’s parts.'}
        </span>
      </div>
      <p className="muted small">
        Every single step, with its options, is under <Link to={`/${wiki}/build?tab=advanced`}>Advanced</Link>. Updates are recorded in{' '}
        <span className="path">{data.folder}</span>.
      </p>
    </div>
  );
}

/** The limits: dollars a month for what is billed by use, and, for a wiki with a scheduled run, its share of the plan. */
function Limits({ wiki, spend, runs, scheduled, onSpend }: { wiki: string; spend: Spend; runs: RunsOverview | undefined; scheduled: boolean; onSpend: () => void }): JSX.Element {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [typed, setTyped] = useState(String(spend.monthly_limit_usd));
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [open, setOpen] = useState(false);
  const problem = limitProblem(typed);
  const save = async (): Promise<void> => {
    setError('');
    try {
      await updatesApi.setLimit(Number(typed));
      setEditing(false);
      onSpend();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const left = spend.monthly_limit_usd - spend.spent_usd;
  return (
    <div className="card updates__limits">
      <div className="updates__limit">
        <div>
          <span className={spend.reached ? 'flag' : ''}>{spendText(spend)}</span>{' '}
          {spend.reached ? <b>The limit is reached: nothing billed is sent; everything that is free goes on.</b> : <span className="muted">{dollars(Math.max(left, 0))} left.</span>}
          {!spend.is_set ? <span className="muted"> ({money(spend.default)} is litwik&rsquo;s starting limit; change it to yours.)</span> : null}
          <div className="muted small">
            It covers the decision model and any model reached with a key, for every wiki on this computer, and is kept by the tools themselves: from here, from a terminal
            and from an agent. {spend.note}
            {spend.unpriced_calls ? ` ${plural(spend.unpriced_calls, 'call')} to a model with no list price are logged and not counted.` : ''}
          </div>
        </div>
        {editing ? (
          <form
            className="updates__limitform"
            onSubmit={(e) => {
              e.preventDefault();
              if (!problem) void save();
            }}
          >
            <span>$</span>
            <input className="input narrow" aria-label="Dollars a month for services billed by use" inputMode="decimal" value={typed} onChange={(e) => setTyped(e.target.value)} autoFocus />
            <button type="submit" className="btn small primary" disabled={problem !== ''}>
              Save
            </button>
            <button type="button" className="btn small" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </form>
        ) : (
          <button
            type="button"
            className="btn small"
            onClick={() => {
              setTyped(String(spend.monthly_limit_usd));
              setEditing(true);
            }}
          >
            Change
          </button>
        )}
      </div>
      {editing && (problem || error) ? <div className="flag small">{error || problem}</div> : null}
      {runs ? (
        <details className="updates__more" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
          <summary>
            {scheduled
              ? `The scheduled run: up to ${runs.settings.runs.weekly_cap_percent}% of each week's plan allowance, nothing past ${runs.settings.runs.total_ceiling_percent}% of the week; new papers are searched for every ${plural(runs.settings.discovery.every_weeks, 'week')}.`
              : `New papers are searched for every ${plural(runs.settings.discovery.every_weeks, 'week')}. The limits of a scheduled run, for when this wiki has one.`}
          </summary>
          {open && scheduled ? <p className="small">{weekText(runs.week, runs.settings.runs.weekly_cap_percent, runs.settings.runs.weekly_cost_cap_usd)}</p> : null}
          {open ? (
            <SettingsForm
              key={JSON.stringify(runs.settings)}
              data={runs}
              note={note}
              onNote={setNote}
              onSaved={(result) => {
                queryClient.setQueryData(['runs', wiki], result);
                setNote(`Saved to wiki.toml (${(result.saved ?? []).join(', ') || 'nothing changed'}).`);
                onSpend();
              }}
            />
          ) : null}
        </details>
      ) : null}
    </div>
  );
}

function NeedRow({ wiki, need, busy, onRaise }: { wiki: string; need: Need; busy: boolean; onRaise: (usd: number) => void }): JSX.Element {
  const link = needLink(wiki, need);
  return (
    <div className="updates__need">
      <span>{need.text}</span>
      {link ? (
        <Link className="btn small" to={link.to}>
          {link.label}
        </Link>
      ) : need.raise_to ? (
        <button type="button" className="btn small" disabled={busy} onClick={() => onRaise(need.raise_to as number)}>
          Raise the limit to {money(need.raise_to)}
        </button>
      ) : null}
    </div>
  );
}

/** One of the five lines: what it last did, and, opened, its record. */
function LineCard({
  wiki,
  line,
  n,
  page,
  runs,
  busy,
  onSearch,
}: {
  wiki: string;
  line: Line;
  n: number;
  page: UpdatesPage;
  runs: RunsOverview | undefined;
  busy: boolean;
  onSearch: () => void;
}): JSX.Element {
  const [open, setOpen] = useState(false);
  const badge = stateBadge(line.state);
  const said = lineText(line);
  return (
    <details className="card updates__line" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>
        <span className="updates__n">{n}</span>
        <span className="updates__title">{line.title}</span>
        <span className={`badge ${badge.tone}`}>{badge.label}</span>
        <span className="updates__said">
          {said.text}
          {said.old && said.when ? <span className="muted"> (the last time it had something to do, {timeOf(said.when.replace(' ', 'T'))})</span> : null}
        </span>
      </summary>
      {open ? <Record wiki={wiki} line={line} page={page} runs={runs} busy={busy} onSearch={onSearch} /> : null}
    </details>
  );
}

function Numbers({ numbers }: { numbers: { label: string; value: number }[] }): JSX.Element | null {
  if (!numbers.length) return null;
  return (
    <div className="stage__numbers">
      {numbers.map((x) => (
        <span key={x.label}>
          <b>{x.value.toLocaleString('en-US')}</b> {x.label}
        </span>
      ))}
    </div>
  );
}

/** What a line opens to: what came in, what was left out and why, and each step of the last update. */
function Record({ wiki, line, page, runs, busy, onSearch }: { wiki: string; line: Line; page: UpdatesPage; runs: RunsOverview | undefined; busy: boolean; onSearch: () => void }): JSX.Element {
  const record = useQuery({ queryKey: ['updates-record', wiki, line.id, page.update?.id ?? '', page.update?.state ?? ''], queryFn: ({ signal }) => updatesApi.record(wiki, line.id, signal), staleTime: 0 });
  const r = record.data;
  return (
    <div className="updates__record">
      <p className="muted small">{line.about}</p>
      <Numbers numbers={line.numbers} />
      {record.isError ? <ErrorNote error={record.error} /> : null}
      {r && line.id === 'find' ? <FindRecord r={r} busy={busy} onSearch={onSearch} searches={page.searches} wiki={wiki} /> : null}
      {r && line.id === 'screen' ? <ScreenRecord r={r} wiki={wiki} /> : null}
      {r && line.id === 'search' ? <SearchRecord r={r} wiki={wiki} /> : null}
      {line.id === 'wiki' ? <WikiRecord wiki={wiki} runs={runs} scheduled={page.schedule.scheduled} /> : null}
      <h3>{page.update ? (page.running ? 'This update' : 'The last update') : 'No update yet'}</h3>
      {line.steps.length ? (
        <div className="updates__steps">
          {line.steps.map((step, i) => (
            <StepRow key={`${step.step}-${i}`} wiki={wiki} step={step} />
          ))}
        </div>
      ) : (
        <p className="muted small">Nothing has run on this line yet.</p>
      )}
      {r && r.history.length > 1 ? (
        <>
          <h3>Earlier</h3>
          <ul className="updates__history small">
            {r.history.slice(1).map((u) => (
              <li key={u.id}>
                {timeOf((u.ended || u.started).replace(' ', 'T'))}: {u.summary || stateBadge(u.state as 'done').label}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}

function StepRow({ wiki, step }: { wiki: string; step: UpdateStep }): JSX.Element {
  const [log, setLog] = useState<string | null>(null);
  const [error, setError] = useState('');
  const badge = stateBadge(step.state);
  const show = async (): Promise<void> => {
    if (log !== null) return setLog(null);
    try {
      setLog((await updatesApi.log(wiki, step.log)).log || '(no output)');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const batches = step.result?.batches ?? [];
  return (
    <div className="updates__step">
      <div className="updates__stephead">
        <span className={`badge ${badge.tone}`}>{badge.label}</span>
        <b>{step.label}</b>
        {step.log ? (
          <button type="button" className="linkish small" onClick={() => void show()}>
            {log === null ? 'its output' : 'hide the output'}
          </button>
        ) : null}
      </div>
      <div className="small">
        {step.state === 'skipped' || step.state === 'waiting' ? step.why : step.said || step.why}
        {step.state === 'waiting' && step.said ? <div className="muted">{step.said}</div> : null}
        {step.spend && !step.spend.free ? (
          <div className="muted">
            {step.spend.priced ? `${dollars(step.spend.usd)} at list prices (${step.spend.basis}).` : `Not priced: ${step.spend.basis}.`}
            {step.spend.left && step.spend.limit_reached
              ? ` ${step.spend.left.toLocaleString('en-US')} ${step.spend.what} were left, because the month's limit was reached${
                  step.spend.left_usd !== null ? `: they would cost about ${dollars(step.spend.left_usd)}` : ''
                }.`
              : ''}
          </div>
        ) : null}
      </div>
      {batches.length ? (
        <div className="muted small">
          To be read: {batches.map((b) => `${b.name} (${b.n})`).join(', ')}, in <span className="path">{batches[0]?.file.replace(/[\\/][^\\/]+$/, '')}</span>
        </div>
      ) : null}
      {error ? <div className="flag small">{error}</div> : null}
      {log !== null ? <pre className="updates__log">{log}</pre> : null}
    </div>
  );
}

function FindRecord({ r, busy, onSearch, searches, wiki }: { r: LineRecord; busy: boolean; onSearch: () => void; searches: number; wiki: string }): JSX.Element {
  const sources = Object.entries(r.by_source ?? {}).sort(([, a], [, b]) => b - a);
  return (
    <div className="updates__facts">
      <p className="small">
        {searches
          ? `${searches} ${searches === 1 ? 'search' : 'searches'} in ${plural(Object.keys(r.searches ?? {}).length, 'source')} (${Object.entries(r.searches ?? {})
              .map(([s, n]) => `${s} ${n}`)
              .join(', ')}). ${r.last_search ? `Last searched ${r.last_search}` : 'Not searched yet'}; a search is due every ${plural(r.every_weeks ?? 4, 'week')}.`
          : 'No search is set up yet, so nothing can be found. '}
        {searches ? null : <Link to={`/${wiki}/build?tab=scope`}>Scope and sources</Link>}{' '}
        {searches ? (
          <button type="button" className="btn small" disabled={busy} onClick={onSearch} title="Starts an update that searches now, whether or not a search is due">
            Search now
          </button>
        ) : null}
      </p>
      {sources.length ? <p className="small">Candidates by where they were found: {sources.map(([s, n]) => `${s} ${n.toLocaleString('en-US')}`).join(' · ')}.</p> : null}
      {r.no_abstract ? <p className="small muted">{plural(r.no_abstract, 'candidate')} have no abstract anywhere we look; they are screened on their title.</p> : null}
    </div>
  );
}

function ScreenRecord({ r, wiki }: { r: LineRecord; wiki: string }): JSX.Element {
  const [side, setSide] = useState<'near' | 'out' | 'in'>('near');
  const list = side === 'near' ? (r.near ?? []) : side === 'out' ? (r.excluded ?? []) : (r.included ?? []);
  const apart = (r.pairs_apart ?? 0) + (r.conflicts_apart ?? 0);
  return (
    <div className="updates__facts">
      <p className="small">
        The decision model{r.model ? ` (${r.model})` : ''} gives each candidate its probability of being in scope, and its word settles it: a paper is in at{' '}
        <b>{r.cut ?? 0.5}</b> or more. {(r.in_scope ?? 0).toLocaleString('en-US')} {r.in_scope === 1 ? 'is' : 'are'} in scope and {(r.parked ?? 0).toLocaleString('en-US')}{' '}
        {r.parked === 1 ? 'was' : 'were'} parked under it
        {r.excluded_n ? `; ${r.excluded_n.toLocaleString('en-US')} were left out by a reader` : ''}
        {r.undecided ? `; ${r.undecided.toLocaleString('en-US')} are not judged yet` : ''}. The number is set under <Link to={`/${wiki}/build?tab=scope`}>Scope and sources</Link>
        ; a paper of the wiki is judged again on its full text when it is read.
      </p>
      {(r.rounds ?? []).map((round) => (
        <p className="small" key={round.round}>
          Re-read by agents, round {round.round}
          {round.state === 'done' ? '' : ' (going on)'}: of {plural(round.pool, 'candidate')}, {round.read.toLocaleString('en-US')}{' '}
          {round.state === 'done' ? 'were read' : 'have been handed out to be read'} from the likeliest down and {round.found.toLocaleString('en-US')} found in scope
          {round.floor !== null ? `; reading stopped at a probability of ${round.floor.toFixed(2)}` : ''}. {round.left.toLocaleString('en-US')} were left unread
          {round.checked
            ? `: a random ${round.checked.toLocaleString('en-US')} of them were read as a check, ${round.check_found} were in scope, so about ${round.missed.toLocaleString('en-US')} in-scope papers (${round.missed_low} to ${round.missed_high}) are among the unread, ${Math.round(round.share_missed * 100)}% of all.`
            : '.'}
          {round.skipped ? ` ${plural(round.skipped, 'paper')} got no decision.` : ''}
        </p>
      ))}
      {r.out_now ? <p className="small">{plural(r.out_now, 'paper')} are out with agents for a re-read.</p> : null}
      {r.merged ? <p className="small">{plural(r.merged, 'record')} were merged into another record of the same work (discovery/dedupe-report.md says which).</p> : null}
      {apart ? (
        <p className="small muted">
          {plural(apart, 'batch')} of records that may be one work, or whose decisions differ, were left apart: the rules and the model were not sure. Advanced (Duplicates)
          can send them to checkers.
        </p>
      ) : null}
      <div className="tabs updates__sides" role="tablist">
        <button type="button" role="tab" aria-selected={side === 'near'} onClick={() => setSide('near')}>
          Parked, the nearest first ({(r.parked ?? 0).toLocaleString('en-US')})
        </button>
        {r.excluded_n ? (
          <button type="button" role="tab" aria-selected={side === 'out'} onClick={() => setSide('out')}>
            Left out by a reader ({r.excluded_n.toLocaleString('en-US')})
          </button>
        ) : null}
        <button type="button" role="tab" aria-selected={side === 'in'} onClick={() => setSide('in')}>
          In scope ({(r.in_scope ?? 0).toLocaleString('en-US')})
        </button>
      </div>
      {list.length ? (
        <table className="grid">
          <tbody>
            {list.map((p) => (
              <tr key={p.openalex}>
                <td>
                  <Link to={`/${wiki}/work/${encodeURIComponent(p.openalex)}`}>{p.title || p.openalex}</Link> <span className="muted">{p.year ?? ''}</span>
                </td>
                <td className="small">{side === 'near' ? (p.score !== null ? `probability ${p.score.toFixed(2)}` : '') : p.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted small">None yet.</p>
      )}
      {list.length ? (
        <p className="muted small">
          {side === 'near' ? `The parked ${list.length === 1 ? 'paper' : `${list.length} papers`} nearest to the cut: where a paper that belongs would be.` : `The latest ${list.length}, each with its reason.`} Every
          decision is in <span className="path">{r.report}</span>. A paper left out wrongly is taken in from its page in the Library (Ingest first), and a lower number under
          Scope and sources takes in all that are near.
        </p>
      ) : null}
    </div>
  );
}

function SearchRecord({ r, wiki }: { r: LineRecord; wiki: string }): JSX.Element {
  const left = r.left ?? [];
  return (
    <div className="updates__facts">
      <p className="small">
        Of {plural(r.in_scope ?? 0, 'work')} in scope, {plural(r.searchable ?? 0, 'paper')} can be searched and quoted ({(r.passages ?? 0).toLocaleString('en-US')} passages).
        {r.waiting ? ` ${plural(r.waiting, 'paper')} are fetched and wait to be indexed.` : ''}
      </p>
      {left.length || r.untried ? (
        <>
          <p className="small">Not searchable, and why:</p>
          <ul className="small">
            {left.map((x) => (
              <li key={x.state}>
                {x.n.toLocaleString('en-US')}: {x.why}
              </li>
            ))}
            {r.untried ? <li>{r.untried.toLocaleString('en-US')}: no PMC copy and no open PDF on their record</li> : null}
          </ul>
          <p className="muted small">
            A PDF you can get yourself makes such a paper searchable: the <Link to={`/${wiki}/library?pdf=missing`}>Library</Link> lists them, and the browser extension hands
            one over with a click.
          </p>
        </>
      ) : null}
    </div>
  );
}

function WikiRecord({ wiki, runs, scheduled }: { wiki: string; runs: RunsOverview | undefined; scheduled: boolean }): JSX.Element {
  if (!runs) return <Spinner />;
  return (
    <div className="updates__facts">
      <p className="small">
        Reading a paper into the wiki is an agent&rsquo;s work: it reads the full text, checks every claim against it, writes the source page and updates the topic pages.{' '}
        {scheduled ? 'The scheduled run does it, the papers you queued first.' : 'This wiki has no scheduled run, so it happens when you put it to the chat.'} An update indexes
        the pages for search.
      </p>
      {runs.latest ? (
        <>
          <h3>The last scheduled run</h3>
          <RunCard run={runs.latest} root={runs.root} wiki={wiki} />
        </>
      ) : null}
      <h3>Papers to read first</h3>
      <QueuePanel wiki={wiki} />
      {runs.history.length > 1 ? (
        <>
          <h3>Every scheduled run</h3>
          <History runs={runs.history} />
        </>
      ) : null}
    </div>
  );
}

function HeldList({ wiki, held, onTaken }: { wiki: string; held: Held[]; onTaken: () => void }): JSX.Element {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const take = async (openalex: string): Promise<void> => {
    setBusy(openalex);
    setError('');
    try {
      await updatesApi.takeIn(wiki, openalex);
      onTaken();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy('');
    }
  };
  return (
    <div className="card">
      <p className="muted small updates__heldnote">
        Papers the full-text readers could not place. They are left out; nothing waits on them. Take one in and the next run reads it into the wiki as your own choice.
      </p>
      {error ? <div className="flag small">{error}</div> : null}
      <table className="grid">
        <tbody>
          {held.map((h) => (
            <tr key={h.openalex}>
              <td>
                <Link to={`/${wiki}/work/${encodeURIComponent(h.openalex)}`}>{h.title || h.citekey || h.openalex}</Link>
                <div className="muted small">{h.why}</div>
              </td>
              <td className="num">
                {h.state === 'left out' ? (
                  <button type="button" className="btn small" disabled={busy !== ''} onClick={() => void take(h.openalex)}>
                    Take it in
                  </button>
                ) : (
                  <span className={`badge ${h.state === 'in the wiki' ? 'ok' : 'accent'}`}>{h.state}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** What is coming in and what is left out, by kind of paper, with example titles. A view, not a question. */
function Coming({ wiki, coming }: { wiki: string; coming: NonNullable<UpdatesPage['coming']> }): JSX.Element {
  const side = (title: string, kinds: Kind[], total: number): JSX.Element => (
    <div className="updates__side">
      <h3>
        {title} <span className="muted">({total.toLocaleString('en-US')})</span>
      </h3>
      {kinds.map((k) => (
        <div key={k.kind} className="updates__kind">
          <b>{k.kind}</b> <span className="muted">{k.n.toLocaleString('en-US')}</span>
          <ul className="small">
            {k.examples.map((e) => (
              <li key={e.openalex}>
                <Link to={`/${wiki}/work/${encodeURIComponent(e.openalex)}`}>{e.title || e.openalex}</Link> <span className="muted">{e.year ?? ''}</span>
                {e.reason ? <div className="muted">{e.reason}</div> : null}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {kinds.length === 0 ? <p className="muted small">None yet.</p> : null}
    </div>
  );
  return (
    <div className="card updates__coming">
      <div className="updates__sidesgrid">
        {side('In scope', coming.in, coming.in_scope)}
        {side('Left out', coming.out, coming.left_out)}
      </div>
      <div className="updates__agentfoot">
        <span className="muted small">
          By kind of paper, with examples. Nothing here needs an answer. If a kind does not belong, say so in the chat, in words: the scope rules are changed, and the papers
          they concern are judged again.
        </span>
        <button
          type="button"
          className="btn small"
          onClick={() =>
            window.dispatchEvent(
              new CustomEvent('litwik:ask', {
                detail: 'Looking at what is coming into this wiki, this kind of paper does not belong: [say which, and why]. Change the scope rules to leave it out (read_scope, then save_scope), and tell me how many works in scope the change concerns.',
              }),
            )
          }
        >
          Leave a kind out
        </button>
      </div>
    </div>
  );
}


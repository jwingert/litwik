import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { type FormEvent, type JSX, useState } from 'react';
import { Link, Navigate, useOutletContext } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { builderApi, type Focus } from '../builderApi';
import { Spinner, Tag } from '../components/common';
import { Needs } from '../components/Needs';
import { UpdateBar } from '../components/UpdateBar';
import { type Update, useUpdate } from '../components/useUpdate';
import { dayOf, focusProblem, hasStarted, movedText, needsFor } from '../lib/layout';
import { cutProblem, dollars, limitProblem, stateBadge } from '../lib/updates';
import { type Ended, type Spend, type UpdatesPage, updatesApi } from '../updatesApi';

/**
 * Database: what was built, as numbers; Refresh, which finds, screens and indexes what is new; the three settings
 * that change it (what may be spent a month, how sure the screening must be, and the wiki's focus); each update as
 * one line that opens; and Rebuild from scratch, which asks first.
 */
export function DatabaseView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const u = useUpdate(wiki.name);
  const page = u.data;
  if (!hasStarted(wiki)) return <Navigate to={`/${wiki.name}/build`} replace />;
  const failed = !u.running && page?.update?.state === 'failed';
  const library = `/${wiki.name}/library`;
  const stats: { value: number; label: string; to?: string }[] = [
    { value: wiki.works.included, label: 'in scope', to: library },
    { value: wiki.papers ?? 0, label: 'searchable', to: `${library}?stage=search` },
    { value: wiki.passages ?? 0, label: 'passages' },
    { value: wiki.works.candidates, label: 'found' },
  ];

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

      <div className="stats">
        {stats.map((s) =>
          s.to ? (
            <Link key={s.label} className="card stat" to={s.to}>
              <b>{s.value.toLocaleString('en-US')}</b>
              <span>{s.label}</span>
            </Link>
          ) : (
            <div key={s.label} className="card stat">
              <b>{s.value.toLocaleString('en-US')}</b>
              <span>{s.label}</span>
            </div>
          ),
        )}
      </div>

      <UpdateBar u={u} />
      {page ? (
        <>
          <Needs wiki={wiki.name} needs={needsFor('database', page.needs)} />

          <div className="card settings">
            <LimitRow spend={page.spend} onSaved={u.reload} />
            {page.cut?.question ? <CutRow key={page.cut.value} wiki={wiki.name} cut={page.cut} onSaved={u.reload} /> : null}
            <FocusSetting wiki={wiki.name} />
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

/** How sure the decision model must be for a paper to come in: one number. Moved, it says how many parked papers it would take in. */
function CutRow({ wiki, cut, onSaved }: { wiki: string; cut: NonNullable<UpdatesPage['cut']>; onSaved: () => void }): JSX.Element {
  const queryClient = useQueryClient();
  const [value, setValue] = useState(cut.value);
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  // counted by the screening tool itself, only once the number is moved: it takes a moment
  const preview = useQuery({ queryKey: ['updates-cut', wiki, cut.value], queryFn: ({ signal }) => updatesApi.cut(wiki, signal), staleTime: 60_000, enabled: touched });
  const changed = Math.abs(value - cut.value) > 0.0001;
  const at = preview.data?.counted ? preview.data.at?.[String(Number(value.toFixed(1)))] : undefined; // the tool counts at each tenth, which are the slider's stops
  const save = async (): Promise<void> => {
    setBusy(true);
    setError('');
    try {
      const facets = (await queryClient.fetchQuery({ queryKey: ['builder', wiki], queryFn: () => builderApi.state(wiki), staleTime: 0 })).facets;
      await builderApi.saveCuts(wiki, { ...facets.thresholds, [cut.question]: value }, `the in-scope cut set to ${value}`);
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="settings__row">
      <label htmlFor="cut">Screening</label>
      <span className="settings__range">
        <span className="muted">more</span>
        <input
          id="cut"
          type="range"
          min={0.1}
          max={0.9}
          step={0.1}
          value={value}
          aria-label="In-scope probability from which a paper comes in"
          onChange={(e) => {
            setTouched(true);
            setValue(Number(e.target.value));
          }}
        />
        <span className="muted">fewer</span>
      </span>
      <b className="settings__value">{value.toFixed(2)}</b>
      <span className="settings__said">{changed && at ? `+${at.toLocaleString('en-US')} in scope` : ''}</span>
      {changed ? (
        <button type="button" className="btn small primary" disabled={busy || cutProblem(String(value)) !== ''} onClick={() => void save()}>
          Save
        </button>
      ) : null}
      {error ? <span className="flag">{error}</span> : null}
    </div>
  );
}

/** The wiki's focus, once it is read. */
function FocusSetting({ wiki }: { wiki: string }): JSX.Element | null {
  const queryClient = useQueryClient();
  const focus = useQuery({ queryKey: ['focus', wiki], queryFn: () => builderApi.focus(wiki), staleTime: 0 });
  if (!focus.data) return null;
  return <FocusRow key={JSON.stringify(focus.data)} wiki={wiki} focus={focus.data} onSaved={(saved) => queryClient.setQueryData(['focus', wiki], saved)} />;
}

/**
 * The focus: a core topic (its name, and the tags that make a work core) and the number of core works any other work
 * must be tied to by citation; 0 ties is no focus. It says how many works in scope the number keeps, counted for the
 * saved core. The next update applies a change.
 */
function FocusRow({ wiki, focus, onSaved }: { wiki: string; focus: Focus; onSaved: (saved: Focus) => void }): JSX.Element {
  const [core, setCore] = useState(focus.core);
  const [ties, setTies] = useState(String(focus.ties));
  const [tags, setTags] = useState(focus.tags);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  // the wiki's own tags, to choose the core's from
  const builder = useQuery({ queryKey: ['builder', wiki], queryFn: () => builderApi.state(wiki), staleTime: 30_000, enabled: open });
  const n = /^\d+$/.test(ties.trim()) ? Number(ties) : -1;
  const sameCore = tags.length === focus.tags.length && tags.every((t) => focus.tags.includes(t));
  const changed = core.trim() !== focus.core || n !== focus.ties || !sameCore;
  const problem = focusProblem(n, tags.length > 0 || focus.questions > 0 || focus.words);
  // counted by the tool for the saved core, so only while the core is as saved and a focus is on
  const report = useQuery({
    queryKey: ['focus-report', wiki, focus.ties, n],
    queryFn: () => builderApi.focusReport(wiki, [n]),
    staleTime: 60_000,
    enabled: focus.on && sameCore && n > 0,
  });
  const kept = report.data?.focus ? report.data.at?.[String(n)]?.works : undefined;
  const all = [...new Set([...Object.keys(builder.data?.facets.tag_map ?? {}), ...focus.tags])].sort();
  const save = async (): Promise<void> => {
    setBusy(true);
    setError('');
    try {
      onSaved(await builderApi.saveFocus(wiki, { core: core.trim(), tags, ties: n }));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="settings__row settings__row--focus">
      <label htmlFor="focus-core">Focus</label>
      <input id="focus-core" className="input settings__core" placeholder="Core topic" aria-label="The core topic's name" value={core} onChange={(e) => setCore(e.target.value)} />
      <button type="button" className="btn small" aria-expanded={open} onClick={() => setOpen(!open)}>
        {tags.length} core {tags.length === 1 ? 'tag' : 'tags'}
      </button>
      <span className="settings__ties">
        <input className="input" type="number" min={0} max={1000} step={1} aria-label="Citation ties to core works that any other work needs (0: no focus)" value={ties} onChange={(e) => setTies(e.target.value)} />
        ties
      </span>
      <span className="settings__said">
        {n === 0 ? 'off' : kept !== undefined && report.data?.works !== undefined ? `${kept.toLocaleString('en-US')} of ${report.data.works.toLocaleString('en-US')} kept` : ''}
      </span>
      {changed ? (
        <button type="button" className="btn small primary" disabled={busy || problem !== ''} onClick={() => void save()}>
          Save
        </button>
      ) : null}
      {changed && problem ? <span className="flag">{problem}</span> : error ? <span className="flag">{error}</span> : null}
      {open ? (
        <div className="settings__tags">
          {builder.isLoading ? <Spinner /> : null}
          {all.map((tag) => (
            <Tag key={tag} tag={tag} pressed={tags.includes(tag)} onClick={() => setTags(tags.includes(tag) ? tags.filter((t) => t !== tag) : [...tags, tag])} />
          ))}
          {!builder.isLoading && all.length === 0 ? <span className="muted">This wiki has no tags yet</span> : null}
        </div>
      ) : null}
    </div>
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

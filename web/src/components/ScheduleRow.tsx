import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type JSX, type ReactNode, useState } from 'react';

import { builderApi } from '../builderApi';
import { movedText } from '../lib/layout';
import * as r from '../lib/runs';
import { stateBadge as updateBadge } from '../lib/updates';
import { type RunsChanges, type RunsOverview, runsApi } from '../runsApi';
import type { OwnSchedule } from '../updatesApi';
import { BuildBar } from './BuildBar';
import { UpdateBar } from './UpdateBar';
import type { Update } from './useUpdate';

const messageOf = (e: unknown): string => (e instanceof Error ? e.message : String(e));

interface RowProps {
  wiki: string;
  u: Update;
  runs: RunsOverview;
}

/** Library updates: find, screen and index what is new, by the clock or now. */
export function LibraryRow({ wiki, u, runs }: RowProps): JSX.Element {
  const page = u.data;
  const failed = !u.running && page?.update?.state === 'failed';
  const last = page?.history?.[0];
  return (
    <ScheduleRow
      kind="library"
      name="Library updates"
      wiki={wiki}
      runs={runs}
      plan={page?.schedule.library}
      onSaved={u.reload}
      action={
        u.running ? (
          <button type="button" className="btn" disabled={u.busy} onClick={() => void u.stop()}>
            Stop
          </button>
        ) : (
          <button type="button" className="btn" disabled={u.busy || !page || Boolean(page.schedule.pages?.job)} onClick={() => void u.start(failed && page.can_resume ? { resume: true } : { search: true })}>
            {failed ? 'Try again' : 'Run now'}
          </button>
        )
      }
      last={last && !u.running ? <Last when={last.ended} text={movedText(last)} badge={last.state === 'done' ? null : updateBadge(last.state)} /> : null}
    >
      <UpdateBar u={u} compact />
    </ScheduleRow>
  );
}

/** Wiki pages: an agent reads the next papers into the pages, by the clock or now. */
export function PagesRow({ wiki, u, runs }: RowProps): JSX.Element {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const plan = u.data?.schedule.pages;
  const job = plan?.job ?? '';
  const parts = r.readingParts(plan?.stage ?? '');
  const last = runs.history.find((run) => run.by === 'litwik' && (run.state !== 'running' || run.stale));
  const act = (work: () => Promise<unknown>): void => {
    setBusy(true);
    setError('');
    work()
      .then(u.reload) // the button waits until the page knows of the start or the stop
      .catch((e: unknown) => setError(messageOf(e)))
      .finally(() => setBusy(false));
  };
  return (
    <ScheduleRow
      kind="pages"
      name="Wiki pages"
      wiki={wiki}
      runs={runs}
      plan={plan}
      onSaved={u.reload}
      action={
        job ? (
          <button type="button" className="btn" disabled={busy} onClick={() => act(() => builderApi.stop(job))}>
            Stop
          </button>
        ) : (
          <button type="button" className="btn" disabled={busy || !u.data || u.running} onClick={() => act(() => builderApi.start(wiki, 'pages', {}, true))}>
            Run now
          </button>
        )
      }
      last={last && !job ? <Last when={last.ended || last.started || ''} text={r.runText(last)} badge={last.state === 'done' ? null : r.stateBadge(last)} note={last.stopped_on} /> : null}
    >
      {job ? (
        <div className="lean__progress">
          <BuildBar list={parts} state="running" compact />
          <div className="lean__status">
            <span>{plan?.stage || 'Starting'}</span>
            <span className="lean__percent">
              {parts.findIndex((part) => part.state === 'now') + 1} of {parts.length}
            </span>
          </div>
        </div>
      ) : null}
      {error ? <div className="flag">{error}</div> : null}
    </ScheduleRow>
  );
}

/** A schedule's last result: its day, what it did, and how it ended when that was not well. */
function Last({ when, text, badge, note = '' }: { when: string; text: string; badge: { label: string; tone: string } | null; note?: string | undefined }): JSX.Element {
  return (
    <>
      <span>{[r.dateText(when), text].filter(Boolean).join(' · ')}</span>
      {badge ? <span className={`badge ${badge.tone}`}>{badge.label}</span> : null}
      {note ? <span className="muted">{note}</span> : null}
    </>
  );
}

/** One of litwik's own schedules: its switch, when it starts (which opens its fields), its next start, and Run now. */
export function ScheduleRow({
  kind,
  name,
  wiki,
  runs,
  plan,
  onSaved,
  action,
  last,
  children,
}: {
  kind: r.ScheduleKind;
  name: string;
  wiki: string;
  runs: RunsOverview;
  plan: OwnSchedule | undefined;
  onSaved: () => Promise<void>;
  action: ReactNode;
  last: ReactNode;
  children: ReactNode;
}): JSX.Element {
  const queryClient = useQueryClient();
  const { schedule, runs: limits } = runs.settings;
  const savedOn = kind === 'library' ? schedule.library : !limits.paused;
  const [pending, setPending] = useState<boolean | null>(null); // the switch as it was set, until the service has answered
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const on = pending ?? savedOn;
  const form = r.scheduleFormOf(kind, schedule);

  const save = async (changes: RunsChanges): Promise<boolean> => {
    setError('');
    try {
      queryClient.setQueryData(['runs', wiki], await runsApi.save(wiki, changes));
      await onSaved(); // the next start is the service's to say
      return true;
    } catch (e) {
      setError(messageOf(e));
      return false;
    }
  };
  const turn = (now: boolean): void => {
    setPending(now);
    void save(kind === 'library' ? { schedule: { library: now } } : { runs: { paused: !now } }).then(() => setPending(null));
  };
  const outside = on && plan?.outside ? `Outside run ${r.dateText(plan.outside)}` : '';
  // "stopped" is on the last result, and an outside run stands in the next start's place
  const why = on && pending === null && plan && !outside && plan.why !== 'stopped' ? plan.why : '';

  return (
    <section className={`sched${on ? '' : ' sched--off'}`} aria-label={name}>
      <label className="switch">
        <input type="checkbox" checked={on} disabled={pending !== null} aria-label={name} onChange={(e) => turn(e.target.checked)} />
      </label>
      <h2>{name}</h2>
      {action}
      <div className="sched__line sched__when">
        <button type="button" className="linklike" aria-expanded={open} onClick={() => setOpen(!open)}>
          {r.whenText(Number(form.weeks), form.day, form.time)}
        </button>
        <span className="muted">{on ? outside || r.nextText(plan && { ...plan, on }) : 'Off'}</span>
      </div>
      {open ? <Fields key={JSON.stringify(form)} kind={kind} name={name} runs={runs} save={save} onDone={() => setOpen(false)} /> : null}
      {last || why ? (
        <div className="sched__line sched__last">
          {last}
          {why ? <span className="flag">{why}</span> : null}
        </div>
      ) : null}
      <div className="sched__line sched__run">
        {error ? <div className="flag">{error}</div> : null}
        {children}
      </div>
    </section>
  );
}

/** How often, the day and the time; Save stands there once something differs from what is saved. */
function Fields({ kind, name, runs, save, onDone }: { kind: r.ScheduleKind; name: string; runs: RunsOverview; save: (changes: RunsChanges) => Promise<boolean>; onDone: () => void }): JSX.Element {
  const saved = runs.settings.schedule;
  const [form, setForm] = useState(() => r.scheduleFormOf(kind, saved));
  const [busy, setBusy] = useState(false);
  const problem = r.scheduleProblem(form);
  const changes = r.scheduleChanges(kind, form, saved);
  const weeks = [...new Set([1, 2, 4, saved[`${kind}_weeks`]])].sort((a, b) => a - b);
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    if (problem) return;
    setBusy(true);
    void save(changes).then((done) => (done ? onDone() : setBusy(false)));
  };
  return (
    <form className="sched__line sched__fields" onSubmit={submit}>
      <select className="input" aria-label={`${name}: interval`} value={form.weeks} onChange={(e) => setForm({ ...form, weeks: e.target.value })}>
        {weeks.map((n) => (
          <option key={n} value={n}>
            {r.weeksText(n)}
          </option>
        ))}
      </select>
      <select className="input" aria-label={`${name}: day`} value={form.day} onChange={(e) => setForm({ ...form, day: e.target.value })}>
        {r.WEEK_DAYS.map((day) => (
          <option key={day} value={day}>
            {r.dayName(day)}
          </option>
        ))}
      </select>
      <input className="input" type="time" aria-label={`${name}: time`} value={form.time} onChange={(e) => setForm({ ...form, time: e.target.value })} />
      {changes.schedule ? (
        <button type="submit" className="btn small primary" disabled={busy || problem !== ''}>
          Save
        </button>
      ) : null}
      {problem ? <span className="flag">{problem}</span> : null}
    </form>
  );
}

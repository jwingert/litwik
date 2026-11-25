import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type JSX, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { type BuilderState, builderApi, type Job, type Step, type StepGroup, type StepLine } from '../../builderApi';
import { decisionSeatLabel } from '../../lib/connections';
import { type AdvancedSection, wantsYes } from '../../lib/updates';
import { ErrorNote, Spinner } from '../common';
import { ModelsTab } from './ModelsTab';
import { QuestionsTab } from './QuestionsTab';

/** Advanced: what an update does for you, one step at a time, with each step's options; the decision model's questions
    and the tags; and the model in each seat. Everything here is closed until it is opened. */
export function AdvancedTab({
  wiki,
  state,
  stamp,
  open,
  onSaved,
  onDirty,
}: {
  wiki: string;
  state: BuilderState | undefined;
  /** changes when the saved setup was read again, so that the forms start over from it */
  stamp: number;
  /** the section an address asks to have open */
  open: AdvancedSection | null;
  onSaved: () => void;
  onDirty: (dirty: boolean) => void;
}): JSX.Element {
  return (
    <div className="build__tab advanced">
      <p className="muted small">
        An update (the Updates tab) runs the steps below in order, the ones that are due, and needs none of this. It is here for when you want one step alone, with its
        options, or to change what the decision model is asked and which model sits where.
      </p>
      <h2>Single steps</h2>
      <StepsPanel wiki={wiki} />

      <h2>Tags and questions</h2>
      <Section title="The questions a decision model answers about each paper, and the tags the answers assign" open={open === 'questions'}>
        {state ? <QuestionsTab key={stamp} wiki={wiki} facets={state.facets} onSaved={onSaved} onDirty={onDirty} /> : <Spinner />}
      </Section>

      <h2>Models</h2>
      <Section title="The model in each seat: decision model, reading agent, chat, embeddings, reranker; and this wiki's title and folders" open={open === 'models'}>
        {state ? <ModelsTab key={stamp} wiki={wiki} state={state} onSaved={onSaved} /> : <Spinner />}
      </Section>

      <p className="muted small">
        What litwik uses on this computer, and whether it is there, is under <Link to={`/${wiki}/build?tab=setup`}>Setup</Link>.
      </p>
    </div>
  );
}

/** A part that stays closed until it is opened; what is inside is not made before that. */
function Section({ title, open, children }: { title: string; open: boolean; children: React.ReactNode }): JSX.Element {
  const [shown, setShown] = useState(open);
  useEffect(() => {
    if (open) setShown(true);
  }, [open]);
  return (
    <details className="card adv" open={shown} onToggle={(e) => setShown((e.target as HTMLDetailsElement).open)}>
      <summary>{title}</summary>
      {shown ? <div className="adv__body">{children}</div> : null}
    </details>
  );
}

/** Every step, under the line of an update it belongs to, with its options, a Start button and its output. */
function StepsPanel({ wiki }: { wiki: string }): JSX.Element {
  const queryClient = useQueryClient();
  const [watching, setWatching] = useState<string>('');
  const pipeline = useQuery({
    queryKey: ['pipeline', wiki],
    queryFn: () => builderApi.pipeline(wiki),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running ? 2500 : 15_000),
  });
  const running = pipeline.data?.running ?? null;
  const shown = watching || running?.id || pipeline.data?.recent[0]?.id || '';
  const job = useQuery({
    queryKey: ['job', shown],
    queryFn: () => builderApi.job(shown),
    enabled: shown !== '',
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running ? 1500 : false),
  });
  const [error, setError] = useState<unknown>(null);
  const [options, setOptions] = useState<Record<string, Record<string, string>>>({});
  const [sure, setSure] = useState('');
  const log = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [job.data?.log]);
  // when the job on screen ends, the numbers above it are out of date
  const ended = job.data ? !job.data.running : false;
  useEffect(() => {
    if (ended) {
      void queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] });
      void queryClient.invalidateQueries({ queryKey: ['updates', wiki] });
    }
  }, [ended, queryClient, wiki]);

  const start = async (step: Step): Promise<void> => {
    const chosen = options[step.id] ?? {};
    const yes = wantsYes(step, chosen);
    if (yes && sure !== step.id) return setSure(step.id); // it says what it would do, and waits for the yes
    setSure('');
    setError(null);
    try {
      const sent: Record<string, string | number | boolean> = {};
      for (const [name, spec] of Object.entries(step.options ?? {})) {
        const value = (chosen[name] ?? '').trim();
        if (value !== '') sent[name] = spec.kind === 'flag' ? true : spec.kind === 'choice' ? value : Number(value);
      }
      const made = await builderApi.start(wiki, step.id, sent, yes !== '');
      setWatching(made.id);
      await queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] });
    } catch (e) {
      setError(e);
    }
  };
  const stop = async (id: string): Promise<void> => {
    try {
      await builderApi.stop(id);
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] }), queryClient.invalidateQueries({ queryKey: ['job', id] })]);
    } catch (e) {
      setError(e);
    }
  };

  if (pipeline.isLoading) return <Spinner />;
  if (pipeline.isError) return <ErrorNote error={pipeline.error} />;
  const data = pipeline.data;
  if (!data) return <Spinner />;
  const missing = data.keys.filter((k) => !k.present && !k.in_environment);
  const busy = running !== null || data.held !== '';

  return (
    <>
      {error ? <ErrorNote error={error} /> : null}
      <p className="muted small">
        Each step is one of litwik&rsquo;s tools run on this wiki, exactly as from a terminal; the command is shown under it. One step runs at a time. A step that is billed,
        or that rewrites a lot, says what it would do and wants a yes first. Decision model: <b>{decisionSeatLabel(data.decision_seat)}</b>.
        {missing.length ? ` No key yet for: ${missing.map((k) => k.label).join(', ')} (a model's key is pasted in under Agents, a literature source's under Setup).` : ''}
      </p>
      {data.held ? <p className="notice">{data.held[0]?.toUpperCase() + data.held.slice(1)}: single steps can be started again when it has finished.</p> : null}
      {data.lines.map((line) => (
        <LineSteps
          key={line.id}
          line={line}
          busy={busy}
          sure={sure}
          options={options}
          onOption={(step, name, value) => {
            setSure('');
            setOptions({ ...options, [step]: { ...(options[step] ?? {}), [name]: value } });
          }}
          onStart={(step) => void start(step)}
          onCancel={() => setSure('')}
        />
      ))}

      <h3>Output</h3>
      {data.recent.length === 0 ? <p className="muted small">No step has been started since the service started. Earlier output is in the knowledge-base folder, under jobs.</p> : null}
      {data.recent.length ? (
        <div className="jobs">
          <div className="card jobs__list">
            {data.recent.map((j: Job) => (
              <button type="button" key={j.id} className="jobs__item" aria-pressed={j.id === shown} onClick={() => setWatching(j.id)}>
                <span>{j.label}</span>
                <span className={`badge ${j.running ? 'accent' : j.ok ? 'ok' : j.stopped ? 'warn' : 'bad'}`}>{j.running ? 'running' : j.ok ? 'done' : j.stopped ? 'stopped' : 'failed'}</span>
                <span className="muted small">
                  {j.started}
                  {j.by === 'update' ? ' · by an update' : ''}
                </span>
              </button>
            ))}
          </div>
          <div className="card jobs__log">
            {job.data ? (
              <>
                <div className="jobs__head">
                  <code>{job.data.command}</code>
                  {job.data.running && job.data.by !== 'update' ? (
                    <button type="button" className="btn small" onClick={() => void stop(job.data.id)}>
                      Stop
                    </button>
                  ) : (
                    <span className="muted small">
                      {job.data.running ? 'running' : job.data.ok ? 'finished' : job.data.stopped ? 'stopped' : `ended with code ${job.data.returncode}`} {job.data.ended}
                    </span>
                  )}
                </div>
                <pre ref={log}>{job.data.log || (job.data.running ? 'Starting…' : '(no output)')}</pre>
              </>
            ) : job.isError ? (
              <ErrorNote error={job.error} />
            ) : (
              <Spinner />
            )}
          </div>
        </div>
      ) : null}
    </>
  );
}

interface StepProps {
  busy: boolean;
  sure: string;
  options: Record<string, Record<string, string>>;
  onOption: (step: string, name: string, value: string) => void;
  onStart: (step: Step) => void;
  onCancel: () => void;
}

/** One line of an update, closed until opened: its numbers, then its steps under their sub-headings. */
function LineSteps({ line, ...props }: { line: StepLine } & StepProps): JSX.Element {
  const steps = line.groups.reduce((n, g) => n + g.steps.length, 0);
  return (
    <details className="card adv">
      <summary>
        <span className="adv__title">{line.title}</span>
        <span className="stage__numbers">
          {line.numbers.map((n) => (
            <span key={n.label}>
              <b>{n.value.toLocaleString('en-US')}</b> {n.label}
            </span>
          ))}
          <span>
            {steps} {steps === 1 ? 'step' : 'steps'}
          </span>
        </span>
      </summary>
      <div className="adv__body">
        <p className="muted small">{line.about}</p>
        {line.groups.map((group) => (
          <Group key={group.title} group={group} {...props} />
        ))}
        {line.agent_request ? <AgentRequest request={line.agent_request} /> : null}
      </div>
    </details>
  );
}

function Group({ group, busy, sure, options, onOption, onStart, onCancel }: { group: StepGroup } & StepProps): JSX.Element {
  return (
    <div className="adv__group">
      {group.title ? <h3>{group.title}</h3> : null}
      {group.steps.map((step) => {
        const chosen = options[step.id] ?? {};
        const yes = wantsYes(step, chosen);
        const asking = sure === step.id;
        return (
          <div className="step" key={step.id}>
            <div className="step__text">
              <b>{step.label}</b>{' '}
              <span className={`badge ${yes ? 'warn' : ''}`}>{yes === 'billed' ? 'billed' : yes === 'rewrites' ? 'asks first' : step.calls.length ? 'uses the network' : 'this computer only'}</span>
              <div className="muted small">{step.about}</div>
              <div className="muted small">
                {step.calls.length ? `Calls: ${step.calls.join(', ')}. ` : ''}
                <code>{step.command}</code>
              </div>
              {asking ? (
                <div className="adv__ask" role="alert">
                  {yes === 'rewrites' ? step.asks : 'It sends titles and abstracts to a service that bills for them, as many as the month’s limit has room for.'}
                </div>
              ) : null}
            </div>
            <div className="step__run">
              {Object.entries(step.options ?? {}).map(([name, spec]) =>
                spec.kind === 'choice' || spec.kind === 'flag' ? (
                  <select className="input" key={name} aria-label={spec.label} title={spec.label} value={chosen[name] ?? ''} onChange={(e) => onOption(step.id, name, e.target.value)}>
                    <option value="">
                      {spec.kind === 'flag' ? 'As it is' : name === 'backend' ? 'Real run' : name === 'model' ? 'The decision model’s answers' : name === 'source' ? 'Every source' : name === 'embed' ? 'With embeddings' : 'Default'}
                    </option>
                    {spec.kind === 'flag' ? (
                      <option value="yes">{spec.label}</option>
                    ) : (
                      (spec.choices ?? []).filter(Boolean).map((c) => (
                        <option key={c} value={c}>
                          {c === 'mock' ? (name === 'backend' ? 'Practice run (made-up answers)' : 'A practice run’s made-up answers') : name === 'embed' && c === 'no' ? 'Full text only (no model)' : c}
                        </option>
                      ))
                    )}
                  </select>
                ) : (
                  <input
                    className="input narrow"
                    key={name}
                    type="number"
                    min={spec.min}
                    max={spec.max}
                    step={spec.kind === 'float' ? 0.05 : 1}
                    aria-label={spec.label}
                    title={spec.label}
                    placeholder={spec.default !== undefined ? String(spec.default) : name}
                    value={chosen[name] ?? ''}
                    onChange={(e) => onOption(step.id, name, e.target.value)}
                  />
                ),
              )}
              {asking ? (
                <button type="button" className="btn small" onClick={onCancel}>
                  No
                </button>
              ) : null}
              <button type="button" className={`btn small${asking ? ' primary' : ''}`} disabled={busy} onClick={() => onStart(step)}>
                {asking ? (yes === 'billed' ? 'Yes: send and be billed' : 'Yes: do it') : 'Start'}
              </button>
            </div>
          </div>
        );
      })}
      {group.agent_request ? <AgentRequest request={group.agent_request} /> : null}
    </div>
  );
}

function AgentRequest({ request }: { request: string }): JSX.Element {
  return (
    <div className="step">
      <div className="step__text">
        <b>Done by an agent</b>
        <div className="muted small">
          This needs reading and judgement. The request below goes into the chat pane, where you can change it before sending; tick &ldquo;Let it change ...&rdquo; there, so that
          the agent may write its results.
        </div>
        <div className="quote">{request}</div>
      </div>
      <div className="step__run">
        <button type="button" className="btn small" onClick={() => window.dispatchEvent(new CustomEvent('litwik:ask', { detail: request }))}>
          Put it to the chat
        </button>
      </div>
    </div>
  );
}

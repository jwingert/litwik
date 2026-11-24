import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type JSX, useEffect, useRef, useState } from 'react';

import { builderApi, type Job, type Layer, type Stage, type Step } from '../../builderApi';
import { decisionSeatLabel } from '../../lib/connections';
import { ErrorNote, Spinner } from '../common';

/** What this wiki builds, layer by layer (scope, search, wiki), and under each layer its stages: how far each has
    come, the steps that can be started, and their output. A search-only wiki leaves the wiki layer out. */
export function PipelineTab({ wiki }: { wiki: string }): JSX.Element {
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
  useEffect(() => {
    if (!sure) return;
    const timer = window.setTimeout(() => setSure(''), 5000);
    return () => window.clearTimeout(timer);
  }, [sure]);
  // when the job on screen ends, the numbers above it are out of date
  const ended = job.data ? !job.data.running : false;
  useEffect(() => {
    if (ended) void queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] });
  }, [ended, queryClient, wiki]);

  const start = async (step: Step): Promise<void> => {
    const chosen = options[step.id] ?? {};
    const billed = step.paid && chosen.backend !== 'mock';
    if (billed && sure !== step.id) return setSure(step.id);
    setSure('');
    setError(null);
    try {
      const sent: Record<string, string | number> = {};
      for (const [name, spec] of Object.entries(step.options ?? {})) {
        const value = (chosen[name] ?? '').trim();
        if (value !== '') sent[name] = spec.kind === 'choice' ? value : Number(value);
      }
      const made = await builderApi.start(wiki, step.id, sent);
      setWatching(made.id);
      await queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] });
    } catch (e) {
      setError(e);
    }
  };
  const setWikiLayer = async (on: boolean): Promise<void> => {
    setError(null);
    try {
      await builderApi.saveSettings(wiki, { wiki_layer: on });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['pipeline', wiki] }),
        queryClient.invalidateQueries({ queryKey: ['wikis'] }),
        queryClient.invalidateQueries({ queryKey: ['builder', wiki] }),
      ]);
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
  const seat = data.decision_seat;

  return (
    <div className="build__tab">
      {error ? <ErrorNote error={error} /> : null}
      <p className="muted small">
        Each step is one of litwik's tools run on this wiki, exactly as from a terminal; the command is shown under it. One step runs at a time. Decision model:{' '}
        <b>{decisionSeatLabel(seat)}</b>.
        {missing.length ? ` No key yet for: ${missing.map((k) => k.label).join(', ')} (a model's key is pasted in under Agents, a literature source's under Setup).` : ''}
      </p>
      {Object.keys(data.by_source).length ? (
        <p className="small">
          Candidates by where they were found:{' '}
          {Object.entries(data.by_source)
            .sort(([, a], [, b]) => b - a)
            .map(([source, n]) => `${source} ${n.toLocaleString('en-US')}`)
            .join(' · ')}
        </p>
      ) : null}

      {data.layers ? (
        <div className="card layers__mode" role="radiogroup" aria-label="What this wiki builds">
          <span className="muted">This wiki builds</span>
          <button type="button" role="radio" aria-checked={data.builds_wiki === true} className={data.builds_wiki ? 'on' : ''} onClick={() => void setWikiLayer(true)}>
            Search + wiki
          </button>
          <button type="button" role="radio" aria-checked={data.builds_wiki === false} className={data.builds_wiki ? '' : 'on'} onClick={() => void setWikiLayer(false)}>
            Search only
          </button>
          <span className="muted small">
            {data.builds_wiki
              ? 'Papers are found, made searchable, and read by an agent into pages.'
              : 'Papers are found and made searchable. No pages are written, and the app hides the wiki\u2019s parts.'}
            {data.wiki_chosen === false
              ? data.builds_wiki
                ? ' Not set yet: read from the folder, which has pages.'
                : ' Not set yet: read from the folder, which has no pages. Choose Search + wiki to build them.'
              : ''}
          </span>
        </div>
      ) : null}

      {(data.layers ?? [{ id: '', title: '', about: '', shows: '', cost: '', on: true, numbers: [] } as unknown as Layer]).map((layer) => (
        <section key={layer.id} className="layer">
          {layer.title ? <LayerHead layer={layer} /> : null}
          {data.stages
            .filter((stage) => !data.layers || stage.layer === layer.id)
            .map((stage) => (
              <StageCard
                key={stage.id}
                stage={stage}
                busy={running !== null}
                sure={sure}
                options={options}
                onOption={(step, name, value) => setOptions({ ...options, [step]: { ...(options[step] ?? {}), [name]: value } })}
                onStart={(step) => void start(step)}
              />
            ))}
        </section>
      ))}
      {data.layers
        ? data.stages
            .filter((stage) => !stage.layer)
            .map((stage) => (
              <section key={stage.id} className="layer">
                <StageCard
                  stage={stage}
                  busy={running !== null}
                  sure={sure}
                  options={options}
                  onOption={(step, name, value) => setOptions({ ...options, [step]: { ...(options[step] ?? {}), [name]: value } })}
                  onStart={(step) => void start(step)}
                />
              </section>
            ))
        : null}

      <h2>Output</h2>
      {data.recent.length === 0 ? <p className="muted small">No step has been started since the service started. Earlier logs are in the knowledge-base folder, under jobs.</p> : null}
      {data.recent.length ? (
        <div className="jobs">
          <div className="card jobs__list">
            {data.recent.map((j: Job) => (
              <button type="button" key={j.id} className="jobs__item" aria-pressed={j.id === shown} onClick={() => setWatching(j.id)}>
                <span>{j.label}</span>
                <span className={`badge ${j.running ? 'accent' : j.ok ? 'ok' : j.stopped ? 'warn' : 'bad'}`}>{j.running ? 'running' : j.ok ? 'done' : j.stopped ? 'stopped' : 'failed'}</span>
                <span className="muted small">{j.started}</span>
              </button>
            ))}
          </div>
          <div className="card jobs__log">
            {job.data ? (
              <>
                <div className="jobs__head">
                  <code>{job.data.command}</code>
                  {job.data.running ? (
                    <button type="button" className="btn small" onClick={() => void stop(job.data.id)}>
                      Stop
                    </button>
                  ) : (
                    <span className="muted small">
                      {job.data.ok ? 'finished' : job.data.stopped ? 'stopped' : `ended with code ${job.data.returncode}`} {job.data.ended}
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
    </div>
  );
}

/** One layer's heading: what it holds, what shows it in the app, what it costs, and how much is in it. */
function LayerHead({ layer }: { layer: Layer }): JSX.Element {
  return (
    <div className={`layer__head${layer.on ? '' : ' layer__head--off'}`}>
      <div className="layer__title">
        <h2>{layer.title}</h2>
        {layer.on ? (
          <div className="stage__numbers">
            {layer.numbers.map((n) => (
              <span key={n.label}>
                <b>{n.value.toLocaleString('en-US')}</b> {n.label}
              </span>
            ))}
          </div>
        ) : (
          <span className="badge">off for this wiki</span>
        )}
      </div>
      <p className="small">{layer.about}</p>
      <p className="muted small">
        Shows in: {layer.shows}. Cost: {layer.cost}
      </p>
    </div>
  );
}

function StageCard({
  stage,
  busy,
  sure,
  options,
  onOption,
  onStart,
}: {
  stage: Stage;
  busy: boolean;
  sure: string;
  options: Record<string, Record<string, string>>;
  onOption: (step: string, name: string, value: string) => void;
  onStart: (step: Step) => void;
}): JSX.Element {
  return (
    <div className="card stage">
      <div className="stage__head">
        <h3>{stage.title}</h3>
        <div className="stage__numbers">
          {stage.numbers.map((n) => (
            <span key={n.label}>
              <b>{n.value.toLocaleString('en-US')}</b> {n.label}
            </span>
          ))}
        </div>
      </div>
      <p className="muted small">{stage.about}</p>
      {stage.steps.map((step) => {
        const chosen = options[step.id] ?? {};
        const billed = step.paid && chosen.backend !== 'mock';
        return (
          <div className="step" key={step.id}>
            <div className="step__text">
              <b>{step.label}</b> <span className={`badge ${billed ? 'warn' : ''}`}>{billed ? 'billed' : step.calls.length ? 'uses the network' : 'this computer only'}</span>
              <div className="muted small">{step.about}</div>
              <div className="muted small">
                {step.calls.length ? `Calls: ${step.calls.join(', ')}. ` : ''}
                <code>{step.command}</code>
              </div>
            </div>
            <div className="step__run">
              {Object.entries(step.options ?? {}).map(([name, spec]) =>
                spec.kind === 'choice' ? (
                  <select className="input" key={name} aria-label={spec.label} title={spec.label} value={chosen[name] ?? ''} onChange={(e) => onOption(step.id, name, e.target.value)}>
                    <option value="">{name === 'backend' ? 'Real run' : name === 'source' ? 'Every source' : name === 'embed' ? 'With embeddings' : 'Default'}</option>
                    {(spec.choices ?? [])
                      .filter(Boolean)
                      .map((c) => (
                        <option key={c} value={c}>
                          {name === 'backend' && c === 'mock' ? 'Practice run (made-up answers)' : name === 'embed' && c === 'no' ? 'Full text only (no model)' : c}
                        </option>
                      ))}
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
              <button type="button" className={`btn small${sure === step.id ? ' primary' : ''}`} disabled={busy} onClick={() => onStart(step)}>
                {sure === step.id ? 'Yes: send and be billed' : 'Start'}
              </button>
            </div>
          </div>
        );
      })}
      {stage.agent_request ? (
        <div className="step">
          <div className="step__text">
            <b>Done by an agent</b>
            <div className="muted small">This stage needs reading and judgement. The request below goes into the chat pane, where you can change it before sending; tick "Let it change ..." there, so that the agent may write its results.</div>
            <div className="quote">{stage.agent_request}</div>
          </div>
          <div className="step__run">
            <button type="button" className="btn small" onClick={() => window.dispatchEvent(new CustomEvent('litwik:ask', { detail: stage.agent_request }))}>
              Put it to the agent
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

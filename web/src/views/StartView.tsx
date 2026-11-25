import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check } from 'lucide-react';
import { type JSX, useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useOutletContext, useSearchParams } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { builderApi, type StartState } from '../builderApi';
import { useChat } from '../components/ChatProvider';
import { ErrorNote, Spinner } from '../components/common';
import { answersRequest, changeRequest, draftProgress, lastTurn, SETUP_DRAFT } from '../lib/build';

/**
 * A wiki that has not been built yet, on one page. The agent drafts its whole setup in one run that asks nothing;
 * the page then says what the wiki will hold (in and out in plain words, example titles on each side, how many
 * records, what the first screening costs) and puts at most three open choices, each with its default. Start
 * accepts them and the build begins.
 */
export function StartView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const chat = useChat();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const state = useQuery({ queryKey: ['start', wiki.name], queryFn: () => builderApi.startState(wiki.name), staleTime: 0 });
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [change, setChange] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [beginning, setBeginning] = useState(false);
  const drafted = useRef(false); // the draft was started from here once: arriving again does not start another
  const beginAfter = useRef(false); // Start was pressed with other answers than the defaults: the build begins when they are applied
  const { busy, send, agent, loading, blocks } = chat;

  const reload = useCallback((): void => void queryClient.invalidateQueries({ queryKey: ['start', wiki.name] }), [queryClient, wiki.name]);
  // what the agent saves shows as it is saved, and again when its run ends
  useEffect(() => {
    window.addEventListener('litwik:setup-changed', reload);
    return () => window.removeEventListener('litwik:setup-changed', reload);
  }, [reload]);
  useEffect(() => {
    if (!busy) reload();
  }, [busy, reload]);

  const draft = useCallback((): void => {
    setError(null);
    void send(SETUP_DRAFT, { setup: true, fresh: true });
  }, [send]);
  // arriving from the form that made the wiki, the draft starts by itself, once
  const wanted = params.get('draft') === '1';
  useEffect(() => {
    if (!wanted || !state.data || loading || drafted.current) return;
    drafted.current = true;
    setParams({}, { replace: true });
    if (!state.data.drafted && !state.data.started && agent?.available && !busy) draft();
  }, [wanted, state.data, loading, agent?.available, busy, draft, setParams]);

  const begin = useCallback(async (): Promise<void> => {
    setBeginning(true);
    setError(null);
    try {
      await builderApi.begin(wiki.name);
      await queryClient.invalidateQueries();
      navigate(`/${wiki.name}/build?tab=updates`); // the first update is running: its page shows how far it is
    } catch (e) {
      setError(e);
    } finally {
      setBeginning(false);
    }
  }, [navigate, queryClient, wiki.name]);
  // answers that differ from the defaults are applied by the agent first; the build begins when that run has ended well
  useEffect(() => {
    if (busy || !beginAfter.current) return;
    beginAfter.current = false;
    if (!draftProgress(lastTurn(blocks)).failed) void begin();
  }, [busy, blocks, begin]);

  if (state.isLoading) return <div className="page"><Spinner /></div>;
  if (state.isError || !state.data) return <div className="page"><ErrorNote error={state.error} /></div>;
  const data = state.data;
  const summary = data.summary;
  const progress = draftProgress(lastTurn(blocks));
  const start = (): void => {
    const changed = (summary?.questions ?? []).filter((q) => (answers[q.question] ?? q.default) !== q.default).map((q) => ({ question: q.question, answer: answers[q.question] ?? q.default }));
    if (!changed.length) return void begin();
    beginAfter.current = true;
    void send(answersRequest(changed), { setup: true });
  };
  const redraft = (): void => {
    if (!change.trim()) return;
    void send(changeRequest(change), { setup: true });
    setChange('');
  };

  return (
    <div className="page build start">
      <h1>{data.wiki.title}</h1>
      <p className="sub">{data.topic}</p>
      {error ? <ErrorNote error={error} /> : null}
      {!busy && progress.failed ? <ErrorNote error={progress.failed} /> : null}

      {data.started ? (
        <p className="notice">
          The build has begun{data.candidates ? `: ${data.candidates.toLocaleString('en-US')} candidates found so far` : ''}. <Link to={`/${wiki.name}/build?tab=updates`}>See how far it is</Link>.
        </p>
      ) : null}

      {busy ? <Drafting progress={progress} first={!data.ready} onStop={chat.stop} /> : null}

      {!busy && !data.started && !data.ready ? (
        <div className="card start__progress">
          <b>{data.drafted ? 'The draft is not finished.' : 'Nothing is drafted yet.'}</b>
          <p className="muted small">
            The agent writes the scope rules, tries and saves searches, and proposes tags, without asking anything. You then see on this page what the wiki will hold, and start it.
          </p>
          {agent && !agent.available ? <p className="flag small">{agent.note}</p> : null}
          <div className="start__actions">
            <button type="button" className="btn primary" disabled={!agent?.available} onClick={draft}>
              {data.drafted ? 'Carry on drafting' : 'Draft the setup'}
            </button>
            {agent && !agent.available ? <Link to={`/${wiki.name}/agents`}>Connect an agent</Link> : null}
            <Link to={`/${wiki.name}/build?tab=scope`}>Fill it in by hand</Link>
          </div>
        </div>
      ) : null}

      {summary ? <Summary data={data} summary={summary} answers={answers} onAnswer={(q, a) => setAnswers({ ...answers, [q]: a })} locked={busy || data.started} /> : null}

      {summary && !data.started ? (
        <>
          <div className="start__actions">
            <button type="button" className="btn primary" disabled={busy || beginning || !data.ready} onClick={start}>
              {beginning ? 'Starting…' : 'Start'}
            </button>
            <Link to={`/${wiki.name}/build?tab=scope`}>Every detail</Link>
          </div>
          <div className="start__actions">
            <input className="input" aria-label="What to change in the draft" placeholder="Something to change? Say it in a sentence." value={change} disabled={busy} onChange={(e) => setChange(e.target.value)} />
            <button type="button" className="btn" disabled={busy || !change.trim() || !agent?.available} onClick={redraft}>
              Redraft
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}

function Drafting({ progress, first, onStop }: { progress: ReturnType<typeof draftProgress>; first: boolean; onStop: () => void }): JSX.Element {
  const steps: [boolean, string][] = [
    [progress.read, 'Read the topic and your goal'],
    [progress.rules, 'Scope rules written'],
    [progress.searches, progress.tried ? `Searches tried: ${progress.tried}` : 'Searches tried and saved'],
    [progress.tags, 'Tags and their questions'],
    [progress.summary, 'Summary for this page'],
  ];
  return (
    <div className="card start__progress" aria-live="polite">
      <b>
        <Spinner label={first ? 'Drafting the setup. It takes a few minutes and asks nothing.' : 'Changing the draft.'} />
      </b>
      <ul>
        {steps.map(([done, label]) => (
          <li key={label} className={done ? 'done' : ''}>
            {done ? <Check size={14} /> : <span className="spinner" />} {label}
          </li>
        ))}
      </ul>
      <div className="start__actions">
        <button type="button" className="btn small" onClick={onStop}>
          Stop
        </button>
        <button type="button" className="btn small" title="The chat pane shows every step the agent takes" onClick={() => window.dispatchEvent(new CustomEvent('litwik:ask', { detail: '' }))}>
          Watch it work
        </button>
      </div>
    </div>
  );
}

function Summary({
  data,
  summary,
  answers,
  onAnswer,
  locked,
}: {
  data: StartState;
  summary: NonNullable<StartState['summary']>;
  answers: Record<string, string>;
  onAnswer: (question: string, answer: string) => void;
  locked: boolean;
}): JSX.Element {
  const n = (value: number): string => value.toLocaleString('en-US');
  const { searches, cost } = data;
  return (
    <>
      <div className="start__cols">
        <div className="card">
          <h2>In</h2>
          <ul>
            {summary.in_scope.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <div className="start__examples">
            For example:
            <ul>
              {summary.examples_in.map((title) => (
                <li key={title}>{title}</li>
              ))}
            </ul>
          </div>
        </div>
        <div className="card">
          <h2>Out</h2>
          <ul>
            {summary.out_of_scope.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <div className="start__examples">
            For example:
            <ul>
              {summary.examples_out.map((title) => (
                <li key={title}>{title}</li>
              ))}
            </ul>
          </div>
        </div>
      </div>
      <p className="start__numbers">
        <b>{n(searches.count)}</b> searches on {searches.sources.join(', ')} bring about <b>{n(searches.records)}</b> records before duplicates are merged
        {searches.counted < searches.count ? ` (${searches.counted} of the searches counted)` : ''}. <b>{data.tags}</b> tags{data.tag_groups.length ? ` (${data.tag_groups.join(', ')})` : ''}.{' '}
        {cost.free ? (
          'The first screening costs nothing: the decision model is not billed by use.'
        ) : cost.usd !== null ? (
          <>
            The first screening costs about <b>${cost.usd.toFixed(2)}</b> at the decision model.
          </>
        ) : (
          'The decision model\'s price is not known, so the first screening\'s cost cannot be said.'
        )}{' '}
        {data.limit && !cost.free ? (
          <>
            This month's limit for what is billed by use is <b>${data.limit.monthly_usd.toFixed(2)}</b>, with ${data.limit.left_usd.toFixed(2)} left
            {data.limit.fits ? '.' : ': the update screens what fits and says what is left.'}{' '}
          </>
        ) : null}
        {data.wiki.builds_wiki ? 'Papers are then made searchable and read into pages.' : 'Papers are then made searchable; no pages are written.'}
      </p>
      {data.decision && !data.decision.ready && !locked ? (
        <p className="flag small">Not ready yet: {data.decision.why}. Start still finds the papers; the screening waits for it.</p>
      ) : null}
      {summary.questions.map((q) => (
        <div key={q.question} className="card start__progress">
          <b>{q.question}</b>
          {q.why ? <div className="muted small">{q.why}</div> : null}
          <div className="askq__options" role="radiogroup" aria-label={q.question}>
            {q.options.map((option) => {
              const on = (answers[q.question] ?? q.default) === option;
              return (
                <button key={option} type="button" role="radio" aria-checked={on} className={on ? 'on' : ''} disabled={locked} onClick={() => onAnswer(q.question, option)}>
                  <span>{option}</span>
                  {option === q.default ? <small>as drafted</small> : null}
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </>
  );
}

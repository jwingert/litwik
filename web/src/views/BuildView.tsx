import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CircleAlert } from 'lucide-react';
import { type JSX, useEffect, useRef, useState } from 'react';
import { Link, useOutletContext, useSearchParams } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { builderApi, type Seat } from '../builderApi';
import { BuildBar } from '../components/BuildBar';
import { SeatPicker } from '../components/builder/SeatPicker';
import { useChat } from '../components/ChatProvider';
import { ErrorNote, Spinner } from '../components/common';
import { Needs } from '../components/Needs';
import { useUpdate } from '../components/useUpdate';
import { connectionsApi } from '../connectionsApi';
import { draftProgress, lastTurn, SETUP_DRAFT } from '../lib/build';
import { buildIntent, useBuildFailure, useBuildPhase } from '../lib/intent';
import { type BarState, barState, builtNumbers, draftPart, fraction, needsFor, promptOf, promptParts, promptProblem, sentence, stretchLabel, stretches } from '../lib/layout';
import { dollars } from '../lib/updates';
import { updatesKey } from '../updatesApi';

type SeatName = 'decision' | 'reading';

/**
 * Build: what the wiki is about, a key when one is missing, Database or Database + wiki, the models, one button, and
 * how far the build has come. Build drafts the setup (an agent's run that asks nothing), then finds, screens and
 * indexes the papers; everything it does is one bar. What changes a built database or wiki is on their own pages.
 */
export function BuildView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const name = wiki.name;
  const chat = useChat();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const start = useQuery({ queryKey: ['start', name], queryFn: () => builderApi.startState(name), staleTime: 0 });
  const builder = useQuery({ queryKey: ['builder', name], queryFn: () => builderApi.state(name), staleTime: 0 });
  const connections = useQuery({ queryKey: ['connections', name], queryFn: () => connectionsApi.list(name), staleTime: 20_000 });
  const u = useUpdate(name);
  const phase = useBuildPhase(name);
  const failure = useBuildFailure(name);
  const [typed, setTyped] = useState<string | null>(null); // the prompt as typed; null: as saved
  const [seats, setSeats] = useState<Record<SeatName, Seat> | null>(null); // as chosen here; null: as saved
  const [error, setError] = useState<unknown>(null);
  const went = useRef(false); // arriving from the form that made the wiki, the build starts by itself, once
  const saves = useRef<Promise<unknown>>(Promise.resolve()); // settings are written one after the other

  // what the agent saves shows as it is saved
  useEffect(() => {
    const onChanged = (): void => void queryClient.invalidateQueries({ queryKey: ['start', name] });
    window.addEventListener('litwik:setup-changed', onChanged);
    return () => window.removeEventListener('litwik:setup-changed', onChanged);
  }, [queryClient, name]);

  const data = start.data;
  const page = u.data;
  const saved = data ? promptOf(data.topic, data.brief) : '';
  const prompt = typed ?? saved;
  const started = data?.started ?? false;
  const drafting = phase === 'draft';
  const active = phase !== '' || u.running;
  const problem = started ? '' : promptProblem(prompt);
  const needsDraft = !started && (!data?.ready || prompt !== saved);
  const builds = data?.wiki.builds_wiki ?? wiki.has_wiki !== false;
  const shownSeats = seats ?? (builder.data ? { decision: builder.data.settings.seats.decision, reading: builder.data.settings.seats.reading } : null);
  // the agent that reads papers also drafts the setup: it is the one this page shows, not the chat pane's
  const drafter = chat.agents?.find((a) => a.id === (shownSeats?.reading.agent ?? ''));
  const noAgent = needsDraft && !chat.loading && Boolean(shownSeats) && drafter?.available !== true;
  const failed = !active && page?.update?.state === 'failed' ? page.update.failed : null;

  const build = async (): Promise<void> => {
    setError(null);
    try {
      if (started) return void (await u.start(page?.can_resume ? { resume: true } : { search: true }));
      if (prompt !== saved) {
        const parts = promptParts(prompt);
        await builderApi.savePrompt(name, parts.topic, parts.brief);
        await queryClient.invalidateQueries({ queryKey: ['start', name] });
        setTyped(null);
      }
      if (!needsDraft) return buildIntent.want(name, 'begin');
      buildIntent.want(name, 'draft');
      // one run that asks nothing; BuildRunner begins the build when it ends
      void chat.send(SETUP_DRAFT, { setup: true, fresh: true, agent: drafter?.id ?? '', model: shownSeats?.reading.model ?? '' });
    } catch (e) {
      setError(e);
    }
  };
  const stop = (): void => {
    if (phase !== '') {
      buildIntent.clear(name);
      chat.stop();
    } else void u.stop();
  };
  const canBuild = Boolean(data) && !active && !u.busy && !problem && !noAgent && !(needsDraft && (chat.busy || !drafter));

  const wanted = params.get('go') === '1';
  useEffect(() => {
    if (!wanted || went.current || !data || chat.loading || !shownSeats) return;
    went.current = true;
    setParams({}, { replace: true });
    if (canBuild && !data.started) void build();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, data, chat.loading, shownSeats]);

  const save = (changes: Record<string, unknown>): void => {
    setError(null);
    saves.current = saves.current
      .then(() => builderApi.saveSettings(name, changes))
      .then(() => Promise.all([['wikis'], ['start', name], ['builder', name], updatesKey(name)].map((key) => queryClient.invalidateQueries({ queryKey: key }))))
      .catch(setError);
  };
  const setSeat = (seat: SeatName, next: Seat): void => {
    if (!shownSeats) return;
    setSeats({ ...shownSeats, [seat]: next });
    save({ seats: { [seat]: { provider: next.provider ?? '', agent: next.agent ?? '', model: next.model ?? '' } } });
  };

  if (start.isLoading) return <div className="page lean"><Spinner /></div>;
  if (start.isError || !data) return <div className="page lean"><ErrorNote error={start.error} /></div>;

  const draft = draftProgress(lastTurn(chat.blocks));
  const whole = started && !active && !page?.update; // built before its updates were recorded: all of it is there
  const list = stretches(page?.progress, started ? 1 : drafting ? draftPart(draft, false) : data.ready ? 1 : 0, active, whole);
  const state: BarState = phase !== '' ? 'running' : failure ? 'failed' : barState(u.running, page?.update ?? null, whole);
  const doing = drafting ? (draft.tried && !draft.searches ? `${draft.tried} searches tried` : 'Drafting') : phase === 'begin' ? 'Starting' : u.running ? (page?.progress?.label ?? '') : '';
  const numbers = started && page ? builtNumbers(page.lines, builds) : [];
  const spend = page?.spend;
  const shownError = error ?? u.error;

  return (
    <div className="page lean">
      <h1>{wiki.title}</h1>
      <textarea
        className="input lean__prompt"
        rows={5}
        aria-label="What the wiki is about"
        placeholder="What is it about? Say what to cover and what to leave out."
        value={prompt}
        readOnly={started || active}
        onChange={(e) => setTyped(e.target.value)}
      />
      <Needs wiki={name} needs={needsFor('build', page?.needs ?? [])} />
      {noAgent ? (
        <div className="needs">
          <div className="need">
            <CircleAlert size={14} />
            <span>{drafter?.note || `${drafter?.label ?? 'The agent'} is not connected`}</span>
            <Link className="btn small" to={`/${name}/agents`}>
              Agents
            </Link>
          </div>
        </div>
      ) : null}

      <div className="lean__options">
        <div className="seg" role="radiogroup" aria-label="What it builds">
          <button type="button" role="radio" aria-checked={!builds} disabled={active} onClick={() => (builds ? save({ wiki_layer: false }) : undefined)}>
            Database
          </button>
          <button type="button" role="radio" aria-checked={builds} disabled={active} onClick={() => (builds ? undefined : save({ wiki_layer: true }))}>
            Database + wiki
          </button>
        </div>
      </div>
      <div className="lean__seats">
        {shownSeats && connections.data ? (
          <>
            <div className="lean__seat">
              <span>Screens and tags</span>
              <SeatPicker lean use="decision" wiki={name} seat={shownSeats.decision} connections={connections.data.connections} onChange={(next) => setSeat('decision', next)} />
            </div>
            {builds || !started ? (
              <div className="lean__seat">
                <span>{builds ? 'Wiki builder' : 'Drafts the setup'}</span>
                <SeatPicker lean use="reading" wiki={name} seat={shownSeats.reading} connections={connections.data.connections} onChange={(next) => setSeat('reading', next)} />
              </div>
            ) : null}
          </>
        ) : null}
      </div>

      <div className="lean__go">
        <button type="button" className="btn primary lean__build" disabled={!canBuild} onClick={() => void build()}>
          {failed || failure ? 'Try again' : 'Build'}
        </button>
        {active ? (
          <button type="button" className="btn" disabled={u.busy} onClick={stop}>
            Stop
          </button>
        ) : null}
        {typed !== null && problem ? <span className="flag">{problem}</span> : null}
      </div>

      <div className="lean__progress">
        <BuildBar list={list} state={state} />
        <div className="lean__status">
          <span>{doing}</span>
          {state === 'idle' ? null : <span className="lean__percent">{Math.round(fraction(list) * 100)}%</span>}
        </div>
      </div>
      {failure ? (
        <div className="lean__fail" role="alert">
          <b>Draft</b> {sentence(failure)}
        </div>
      ) : failed ? (
        <div className="lean__fail" role="alert">
          <b>{failed.line ? stretchLabel(failed.line) : failed.line_title}</b> {sentence(failed.reason)}
        </div>
      ) : null}
      {shownError ? <ErrorNote error={shownError} /> : null}

      {numbers.length ? (
        <div className="lean__numbers">
          {numbers.map((n) => (
            <span key={n.label}>
              <b>{n.value.toLocaleString('en-US')}</b> {n.label}
            </span>
          ))}
          {spend && spend.spent_usd > 0 ? (
            <span title="Billed by use this month, of the monthly limit">
              <b>{dollars(spend.spent_usd)}</b> of {dollars(spend.monthly_limit_usd)}
            </span>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CircleAlert } from 'lucide-react';
import { type JSX, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useOutletContext } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { builderApi, type Seat } from '../builderApi';
import { BuildBar } from '../components/BuildBar';
import { SeatPicker } from '../components/builder/SeatPicker';
import { useSetupChat } from '../components/ChatProvider';
import { ErrorNote, Spinner } from '../components/common';
import { Needs } from '../components/Needs';
import { ScopeEditor } from '../components/ScopeEditor';
import { useUpdate } from '../components/useUpdate';
import { connectionsApi } from '../connectionsApi';
import { AUTO_SETUP_HELP, AUTO_SETUP_LABEL, autoSetup, draftLabel, draftProgress, keepAutoSetup, lastTurn, SETUP_DRAFT } from '../lib/build';
import { buildIntent, useBuildFailure, useBuildPhase } from '../lib/intent';
import { type BarState, barState, builtNumbers, draftPart, fraction, needsFor, promptParts, sentence, stretchLabel, stretches } from '../lib/layout';
import { hasSearch, queriesToSave, scopeChanges, type ScopeDraft, scopeDraft, scopeProblem } from '../lib/scope';
import { dollars } from '../lib/updates';
import { updatesKey } from '../updatesApi';

type SeatName = 'decision' | 'reading';

/**
 * Build: the wiki's scope (its purpose and tags in view; what is in and out, the sources, the questions and the
 * filters in parts that open), a key when one is missing, Database or Database + wiki, the models, one button, and how
 * far the build has come. The pipeline is not shown: Build drafts what is missing (an agent's run that asks nothing),
 * saves what was edited, and builds from where the change is; everything it does is one bar. Before the first build a
 * switch says whether Build drafts the setup itself: on, unless the person turned it off or wrote the setup by hand.
 */
export function BuildView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const name = wiki.name;
  const chat = useSetupChat();
  const queryClient = useQueryClient();
  const location = useLocation();
  const navigate = useNavigate();
  const start = useQuery({ queryKey: ['start', name], queryFn: () => builderApi.startState(name), staleTime: 0 });
  const builder = useQuery({ queryKey: ['builder', name], queryFn: () => builderApi.state(name), staleTime: 0 });
  const focus = useQuery({ queryKey: ['focus', name], queryFn: () => builderApi.focus(name), staleTime: 0, retry: false });
  const connections = useQuery({ queryKey: ['connections', name], queryFn: () => connectionsApi.list(name), staleTime: 20_000 });
  const u = useUpdate(name);
  const phase = useBuildPhase(name);
  const failure = useBuildFailure(name);
  const [edited, setEdited] = useState<ScopeDraft | null>(null); // the scope as edited here; null: as saved
  const [auto, setAutoState] = useState(() => autoSetup(name)); // the switch: Build drafts the setup itself. Off: it begins with the setup as the person wrote it
  const flipped = useRef(false); // the switch went off by itself, with a first edit by hand: undoing the edit puts it back
  const [seats, setSeats] = useState<Record<SeatName, Seat> | null>(null); // as chosen here; null: as saved
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const went = useRef(false); // arriving from the form that made the wiki, the build starts by itself, once
  const saves = useRef<Promise<unknown>>(Promise.resolve()); // settings are written one after the other
  const setAuto = (on: boolean): void => {
    keepAutoSetup(name, on);
    setAutoState(on);
  };
  useEffect(() => setAutoState(autoSetup(name)), [name]); // each wiki has its own

  // what the agent saves shows as it is saved
  useEffect(() => {
    const onChanged = (): void => {
      for (const key of [['start', name], ['builder', name], ['focus', name]]) void queryClient.invalidateQueries({ queryKey: key });
    };
    window.addEventListener('litwik:setup-changed', onChanged);
    return () => window.removeEventListener('litwik:setup-changed', onChanged);
  }, [queryClient, name]);

  const data = start.data;
  const page = u.data;
  const savedScope = useMemo(() => (builder.data ? scopeDraft(builder.data, focus.data) : null), [builder.data, focus.data]);
  const draft = edited ?? savedScope;
  const changes = savedScope && draft ? scopeChanges(savedScope, draft) : null;
  const started = data?.started ?? false;
  const drafting = phase === 'draft';
  const active = phase !== '' || u.running;
  const problem = draft && (changes?.any || !started) ? scopeProblem(draft, started ? (savedScope ?? undefined) : undefined) : '';
  // what the person writes by hand before any build is theirs: the switch goes off with the first such edit, and an
  // agent drafts over it only if they turn the switch on again
  const handEdits = !started && Boolean(changes && (changes.rules || changes.searches || changes.facets));
  useEffect(() => {
    if (!handEdits || !auto || active) return;
    flipped.current = true;
    setAuto(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handEdits]);
  // an agent drafts the setup when there is none yet, or when the purpose of a wiki not yet built was rewritten
  const needsDraft = !started && auto && (!data?.ready || Boolean(changes?.prompt));
  // written by hand, a setup needs a search before a build can find anything
  const noSearch = !started && !auto && draft !== null && !hasSearch(draft.queries);
  const builds = data?.wiki.builds_wiki ?? wiki.has_wiki !== false;
  const shownSeats = seats ?? (builder.data ? { decision: builder.data.settings.seats.decision, reading: builder.data.settings.seats.reading } : null);
  // the agent that reads papers also drafts the setup: it is the one this page shows, not the chat pane's
  const drafter = chat.agents?.find((a) => a.id === (shownSeats?.reading.agent ?? ''));
  const noAgent = needsDraft && !chat.loading && Boolean(shownSeats) && drafter?.available !== true;
  const failed = !active && page?.update?.state === 'failed' ? page.update.failed : null;

  /** Write what was edited to the wiki's files. The questions go first: a changed rule may then word the in-scope question again. */
  const saveScope = async (): Promise<void> => {
    if (!draft || !savedScope || !changes?.any) return;
    if (changes.facets) await builderApi.saveFacets(name, { ...draft.facets, note: '', version: '' });
    if (changes.filter) await builderApi.saveFocus(name, { core: focus.data?.core ?? '', tags: draft.coreTags, ties: draft.ties });
    if (changes.prompt || changes.rules || changes.searches) {
      const parts = promptParts(draft.prompt);
      await builderApi.saveScopeParts(name, {
        ...(changes.prompt ? { topic: parts.topic, brief: parts.brief } : {}),
        ...(changes.rules ? { rules: draft.rules } : {}),
        ...(changes.searches ? { queries: queriesToSave(draft.queries) } : {}),
      });
    }
    flipped.current = false; // saved: the switch stays as it is now
    await Promise.all([['builder', name], ['focus', name], ['start', name], updatesKey(name)].map((key) => queryClient.invalidateQueries({ queryKey: key })));
    setEdited(null);
  };
  const act = async (work: () => Promise<void>): Promise<void> => {
    setError(null);
    setSaving(true);
    try {
      await work();
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  };
  const build = (): Promise<void> =>
    act(async () => {
      const draftFirst = needsDraft;
      // a built wiki is rebuilt from where the change is: the searches run again when they or the purpose changed, or
      // when nothing was edited (Build then brings the wiki up to date); otherwise the update starts at what the change made due
      const searchNow = !changes?.any || changes.searches || changes.prompt;
      await saveScope();
      setEdited(null);
      if (started) return void (await u.start(page?.can_resume ? { resume: true } : { search: searchNow }));
      if (!draftFirst) return buildIntent.want(name, 'begin'); // the setup is ready, or the person wrote it: it begins as it is
      buildIntent.want(name, 'draft');
      // one run that asks nothing; BuildRunner begins the build when it ends
      void chat.send(SETUP_DRAFT, { setup: true, fresh: true, agent: drafter?.id ?? '', model: shownSeats?.reading.model ?? '' });
    });
  const stop = (): void => {
    if (phase !== '') {
      buildIntent.clear(name);
      chat.stop();
    } else void u.stop();
  };
  const canBuild = Boolean(data) && Boolean(draft) && !active && !u.busy && !saving && !problem && !noSearch && !noAgent && !(needsDraft && (chat.busy || !drafter));

  // sent here by the form that made the wiki (router state: an address a link carries cannot start a build)
  const wanted = (location.state as { go?: boolean } | null)?.go === true;
  useEffect(() => {
    if (!wanted || went.current || !data || !draft || chat.loading || !shownSeats) return;
    went.current = true;
    navigate(location.pathname + location.search, { replace: true, state: null });
    if (canBuild && !data.started) void build();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, data, draft, chat.loading, shownSeats]);

  const save = (changed: Record<string, unknown>): void => {
    setError(null);
    saves.current = saves.current
      .then(() => builderApi.saveSettings(name, changed))
      .then(() => Promise.all([['wikis'], ['start', name], ['builder', name], updatesKey(name)].map((key) => queryClient.invalidateQueries({ queryKey: key }))))
      .catch(setError);
  };
  const setSeat = (seat: SeatName, next: Seat): void => {
    if (!shownSeats) return;
    setSeats({ ...shownSeats, [seat]: next });
    save({ seats: { [seat]: { provider: next.provider ?? '', agent: next.agent ?? '', model: next.model ?? '' } } });
  };

  if (start.isLoading || builder.isLoading) return <div className="page lean"><Spinner /></div>;
  if (start.isError || !data) return <div className="page lean"><ErrorNote error={start.error} /></div>;
  if (builder.isError || !builder.data || !draft) return <div className="page lean"><ErrorNote error={builder.error} /></div>;

  const run = draftProgress(lastTurn(chat.blocks));
  const whole = started && !active && !page?.update; // built before its updates were recorded: all of it is there
  const list = stretches(page?.progress, started ? 1 : drafting ? draftPart(run, false) : data.ready ? 1 : 0, active, whole);
  const state: BarState = phase !== '' ? 'running' : failure ? 'failed' : barState(u.running, page?.update ?? null, whole);
  const doing = drafting ? draftLabel(run) : phase === 'begin' ? 'Starting' : u.running ? (page?.progress?.label ?? '') : '';
  const numbers = started && page ? builtNumbers(page.lines, builds) : [];
  const spend = page?.spend;
  const shownError = error ?? u.error;

  return (
    <div className="page lean">
      <h1>{wiki.title}</h1>
      <ScopeEditor wiki={name} saved={builder.data} focus={focus.data} draft={draft} locked={active || saving} onChange={setEdited} />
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
        {started ? null : (
          <label className="switch" title={AUTO_SETUP_HELP}>
            <input
              type="checkbox"
              role="switch"
              checked={auto}
              disabled={active}
              onChange={(e) => {
                flipped.current = false;
                setAuto(e.target.checked);
              }}
            />
            <span>{AUTO_SETUP_LABEL}</span>
          </label>
        )}
      </div>
      <div className="lean__seats">
        {shownSeats && connections.data ? (
          <>
            <div className="lean__seat">
              <span>Screens and tags</span>
              <SeatPicker lean use="decision" wiki={name} seat={shownSeats.decision} connections={connections.data.connections} onChange={(next) => setSeat('decision', next)} />
            </div>
            {builds || (!started && auto) ? (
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
        {changes?.any && !active ? (
          <>
            <button type="button" className="btn" disabled={saving || problem !== ''} title="Keep the changes without building now. The next build or refresh applies them." onClick={() => void act(saveScope)}>
              Save
            </button>
            <button
              type="button"
              className="btn"
              disabled={saving}
              onClick={() => {
                setEdited(null);
                if (flipped.current) setAuto(true); // the switch went off with this edit
                flipped.current = false;
              }}
            >
              Undo
            </button>
          </>
        ) : null}
        {changes?.any && problem ? <span className="flag">{problem}</span> : null}
        {noSearch && !problem && !active ? <span className="flag">Add a search under Sources, or turn on auto-generate.</span> : null}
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

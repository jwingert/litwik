import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type JSX, useEffect, useState } from 'react';

import { builderApi, type Facets, type Scope, type TrySearch } from '../../builderApi';
import { QUERY_NAME, SETUP_REQUESTS, slug } from '../../lib/build';
import { trySummary } from '../../lib/setup';
import { cutCounts, cutProblem } from '../../lib/updates';
import { updatesApi } from '../../updatesApi';
import { plural } from '../../lib/text';
import { ErrorNote } from '../common';
import { AskChat } from './AskChat';

interface QueryRow {
  name: string;
  query: string;
}

/** The scope file: what the wiki is about, the rules that say what belongs, and each source's searches. */
export function ScopeTab({
  wiki,
  scope,
  facets,
  onSaved,
  onDirty,
}: {
  wiki: string;
  scope: Scope;
  /** the decision model's questions: the cut on the in-scope question is kept with them */
  facets?: Facets;
  onSaved: () => void;
  onDirty?: (dirty: boolean) => void;
}): JSX.Element {
  const [topic, setTopic] = useState(scope.topic ?? '');
  const [brief, setBrief] = useState(scope.brief ?? '');
  const [touched, setTouched] = useState(false); // something typed here is not saved yet
  useEffect(() => {
    onDirty?.(touched);
    return () => onDirty?.(false);
  }, [touched, onDirty]);
  const [rules, setRules] = useState(scope.rules);
  const [queries, setQueries] = useState<Record<string, QueryRow[]>>(() =>
    Object.fromEntries(scope.sources.map((s) => [s.id, Object.entries(s.queries).map(([name, query]) => ({ name, query }))])),
  );
  const [limits, setLimits] = useState<Record<string, string>>(() => Object.fromEntries(Object.entries(scope.limits).map(([k, v]) => [k, String(v)])));
  const [note, setNote] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  // what trying a search found, by source and row; shown only while the row still holds the search that was tried
  const [tries, setTries] = useState<Record<string, { busy?: boolean; found?: TrySearch; error?: string; query: string }>>({});
  const tidy = (query: string): string => query.trim().split(/\s+/).join(' ');
  const tryIt = async (source: string, index: number, query: string): Promise<void> => {
    const at = `${source}:${index}`;
    setTries((t) => ({ ...t, [at]: { busy: true, query: tidy(query) } }));
    try {
      const found = await builderApi.trySearch(wiki, source, query);
      setTries((t) => ({ ...t, [at]: { found, query: tidy(query) } }));
    } catch (e) {
      setTries((t) => ({ ...t, [at]: { error: e instanceof Error ? e.message : String(e), query: tidy(query) } }));
    }
  };

  const touch = (): void => {
    setSaved(false);
    setTouched(true);
  };
  const setRow = (source: string, index: number, change: Partial<QueryRow>): void => {
    touch();
    setQueries({ ...queries, [source]: (queries[source] ?? []).map((row, i) => (i === index ? { ...row, ...change } : row)) });
  };
  const rows = Object.entries(queries).flatMap(([source, list]) => list.map((row) => ({ source, ...row })));
  const badName = rows.find((r) => r.query.trim() && !QUERY_NAME.test(r.name));
  const twice = Object.entries(queries).find(([, list]) => new Set(list.map((r) => r.name)).size !== list.length);
  const problem = !rules.trim()
    ? 'The scope rules cannot be empty: screeners apply them to every candidate.'
    : badName
      ? `"${badName.name || '(no name)'}": a search's name is lowercase letters, digits and hyphens.`
      : twice
        ? 'Two searches of one source have the same name.'
        : '';

  const save = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await builderApi.saveScope(wiki, {
        topic,
        brief,
        rules,
        queries: Object.fromEntries(Object.entries(queries).map(([source, list]) => [source, Object.fromEntries(list.filter((r) => r.query.trim()).map((r) => [r.name, r.query]))])),
        limits: Object.fromEntries(Object.entries(limits).filter(([, v]) => /^\d+$/.test(v.trim())).map(([k, v]) => [k, Number(v)])),
        note,
      });
      setSaved(true);
      setTouched(false);
      setNote('');
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="build__tab">
      {error ? <ErrorNote error={error} /> : null}
      <AskChat requests={SETUP_REQUESTS.scope} />
      <h2>Topic</h2>
      <p className="muted small">
        One sentence saying what this knowledge base is about. Screening agents are told it before they read the rules, as in "a research knowledge base on ...".
      </p>
      <input
        className="input"
        aria-label="Topic"
        placeholder="how neurons of ... encode ..., and how ... shapes that coding"
        value={topic}
        onChange={(e) => {
          touch();
          setTopic(e.target.value);
        }}
      />
      <h2>Goal and coverage</h2>
      <p className="muted small">In your own words: what the wiki is for, and what to cover and leave out. The chat drafts the rules, searches and tags from this.</p>
      <textarea
        className="input"
        rows={3}
        aria-label="Goal and coverage"
        placeholder="For a review on ... Species, methods and years to cover; what to leave out."
        value={brief}
        onChange={(e) => {
          touch();
          setBrief(e.target.value);
        }}
      />
      <h2>Scope rules</h2>
      <p className="muted small">
        What is in and what is out, in plain words. The screening agents apply this text to each candidate's title and abstract, and the first screening question is worded
        from it. Say which subjects, which kinds of study and which kinds of paper; name the borderline cases.
      </p>
      <textarea
        className="input rules"
        rows={9}
        aria-label="Scope rules"
        value={rules}
        onChange={(e) => {
          touch();
          setRules(e.target.value);
        }}
      />

      {facets ? <CutField wiki={wiki} facets={facets} onSaved={onSaved} /> : null}

      <h2>Sources</h2>
      <p className="muted small">
        Where candidates are searched for. Each source says which works match a search; every candidate's record (title, abstract, year, journal) then comes from OpenAlex,
        so a paper looks the same whatever found it and is found once. A source with no searches is not used.
      </p>
      {scope.sources.map((source) => {
        const list = queries[source.id] ?? [];
        return (
          <div className="card source" key={source.id}>
            <div className="source__head">
              <h3>
                {source.label} <span className="muted small">{list.filter((r) => r.query.trim()).length ? plural(list.filter((r) => r.query.trim()).length, 'search', 'searches') : 'not used'}</span>
              </h3>
              {source.id === 'openalex' ? null : (
                <label className="small">
                  At most{' '}
                  <input
                    className="input narrow"
                    type="number"
                    min={1}
                    max={20000}
                    aria-label={`${source.label}: most hits per search`}
                    value={limits[source.id] ?? ''}
                    placeholder="default"
                    onChange={(e) => {
                      touch();
                      setLimits({ ...limits, [source.id]: e.target.value });
                    }}
                  />{' '}
                  hits per search
                </label>
              )}
            </div>
            <p className="muted small">
              {source.note} <span className="syntax">{source.syntax}</span>
            </p>
            {list.map((row, i) => {
              const tried = tries[`${source.id}:${i}`];
              const current = tried && tried.query === tidy(row.query) ? tried : undefined;
              return (
              <div key={i}>
              <div className="listform__row">
                <input className="input name" aria-label={`${source.label} search ${i + 1}: name`} value={row.name} placeholder="short-name" onChange={(e) => setRow(source.id, i, { name: e.target.value })} />
                <input
                  className="input"
                  aria-label={`${source.label} search ${i + 1}: query`}
                  value={row.query}
                  placeholder="The search, in this source's own syntax"
                  onChange={(e) => setRow(source.id, i, { query: e.target.value, name: row.name || slug(e.target.value.replace(/\b(AND|OR|NOT)\b/g, ' ')).slice(0, 24) })}
                />
                <button
                  type="button"
                  className="btn small"
                  aria-label={`Try ${source.label} search ${i + 1}`}
                  title="Ask the source how many works this search finds, and show the first few. Nothing is taken or saved."
                  disabled={!row.query.trim() || current?.busy}
                  onClick={() => void tryIt(source.id, i, row.query)}
                >
                  {current?.busy ? 'Asking…' : 'Try'}
                </button>
                <button
                  type="button"
                  className="btn small"
                  aria-label={`Remove ${source.label} search ${i + 1}`}
                  onClick={() => {
                    touch();
                    setTries({});
                    setQueries({ ...queries, [source.id]: list.filter((_, k) => k !== i) });
                  }}
                >
                  Remove
                </button>
              </div>
              {current?.error ? <div className="tryresult tryresult--bad small">{current.error}</div> : null}
              {current?.found ? (
                <div className="tryresult small" aria-label={`What ${source.label} search ${i + 1} finds`}>
                  <b>{trySummary(current.found)}</b>
                  {current.found.read_as ? <div className="muted">{current.found.label} read it as: {current.found.read_as}</div> : null}
                  {current.found.items.length ? (
                    <ol>
                      {current.found.items.map((hit, k) => (
                        <li key={k}>
                          {hit.title}
                          <span className="muted">
                            {' '}
                            ({[hit.year, hit.venue].filter(Boolean).join(', ') || 'no year or journal given'})
                          </span>
                        </li>
                      ))}
                    </ol>
                  ) : null}
                  {current.found.note ? <div className="muted">{current.found.note}</div> : null}
                </div>
              ) : null}
              </div>
              );
            })}
            <div className="listform__row">
              <button type="button" className="btn small" onClick={() => setQueries({ ...queries, [source.id]: [...list, { name: '', query: '' }] })}>
                Add a search
              </button>
            </div>
          </div>
        );
      })}

      {Object.keys(scope.changelog).length ? (
        <>
          <h2>Earlier changes</h2>
          <div className="card changelog">
            {Object.entries(scope.changelog)
              .sort(([a], [b]) => b.localeCompare(a))
              .slice(0, 5)
              .map(([date, text]) => (
                <p key={date}>
                  <b>{date}</b> {text}
                </p>
              ))}
          </div>
        </>
      ) : null}

      <div className="savebar">
        <input className="input" aria-label="What changed and why" placeholder="What changed and why (kept in the file's change log)" value={note} onChange={(e) => setNote(e.target.value)} />
        <span className={problem ? 'flag small' : 'muted small'}>{problem || (saved ? 'Saved. The file it replaced is kept in config/history.' : scope.path)}</span>
        <button type="button" className="btn primary" disabled={busy || problem !== ''} onClick={() => void save()}>
          Save the scope
        </button>
      </div>
    </div>
  );
}

/** How sure the decision model must be: the one number that says where its word takes a paper in, with what each value
    would take in of the papers it has answered. It is kept with the questions (the in-scope question's cut). */
function CutField({ wiki, facets, onSaved }: { wiki: string; facets: Facets; onSaved: () => void }): JSX.Element | null {
  const queryClient = useQueryClient();
  const question = (facets.sets.screen ?? [])[0] ?? '';
  const saved = facets.thresholds[question] ?? 0.5;
  const [typed, setTyped] = useState(String(saved));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const preview = useQuery({ queryKey: ['updates-cut', wiki, facets.version], queryFn: ({ signal }) => updatesApi.cut(wiki, signal), staleTime: 30_000, enabled: question !== '' });
  if (!question) return null;
  const problem = cutProblem(typed);
  const changed = !problem && Number(typed) !== saved;
  const counts = cutCounts(preview.data?.at, problem ? saved : Number(typed));
  const answered = (preview.data?.in ?? 0) + (preview.data?.parked ?? 0);
  const save = async (): Promise<void> => {
    setBusy(true);
    setError('');
    try {
      await builderApi.saveCuts(wiki, { ...facets.thresholds, [question]: Number(typed) }, `the in-scope cut set to ${Number(typed)}`);
      setNote('Saved. The next update judges by it: a lower number takes in parked papers, a higher one puts none out.');
      await queryClient.invalidateQueries({ queryKey: ['updates', wiki] });
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <h2>How sure the decision model must be</h2>
      <p className="muted small">
        The decision model gives every candidate a probability of being in scope, from 0 to 1, and its word settles it: a paper comes in at this number or more. 0.5 is the
        model&rsquo;s own &ldquo;more likely than not&rdquo;. A lower number takes in more papers, and more that do not belong; a higher one fewer.
      </p>
      <div className="card form-card">
        <label className="field">
          <span>A paper is in scope at a probability of</span>
          <input
            className="input narrow"
            type="number"
            inputMode="decimal"
            min={0.05}
            max={0.95}
            step={0.05}
            aria-label="In-scope probability from which a paper comes in"
            value={typed}
            onChange={(e) => {
              setTyped(e.target.value);
              setNote('');
            }}
          />
          {problem ? <span className="flag">{problem}</span> : null}
        </label>
        <div className="field">
          <span>What it would take in</span>
          <span className="small">
            {preview.isLoading
              ? 'Counting…'
              : preview.data?.counted && answered
                ? `Of the ${plural(answered, 'undecided paper')} the model has answered, how many each number would take in: ` +
                  counts.map((c) => `${c.chosen ? 'at ' : ''}${c.cut}: ${c.n.toLocaleString('en-US')}`).join(' · ')
                : preview.data?.note || 'No undecided paper has a probability just now: every one the model has answered is judged. A change concerns the papers that come in later, and the parked ones.'}
          </span>
        </div>
        <div className="form-card__foot">
          {error ? <span className="flag">{error}</span> : <span className="muted small">{note || (changed ? 'Not saved yet.' : `Kept with the questions, as the cut of "${question}".`)}</span>}
          <button type="button" className="btn primary" disabled={busy || !changed} onClick={() => void save()}>
            Save the number
          </button>
        </div>
      </div>
    </>
  );
}

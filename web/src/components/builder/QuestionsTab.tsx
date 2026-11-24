import { type JSX, useEffect, useMemo, useState } from 'react';

import { builderApi, type Facets, type Question } from '../../builderApi';
import { answersLost, draftOf, facetsProblem, type FacetsDraft, QUESTION_NAME, removeQuestion, renameQuestion, reworded, SETUP_REQUESTS, slug, TAG_NAME, tagSources } from '../../lib/build';
import { plural } from '../../lib/text';
import { ErrorNote } from '../common';
import { AskChat } from './AskChat';

const SET_NOTES: Record<string, string> = {
  screen: 'the in-scope verdict asked of every candidate',
  facets: 'single facts about a paper, used to check the verdict',
  scope: 'the verdict and the facts together',
  tags: 'asked of included works, to assign tags',
};

/** The questions a decision model answers about each candidate, the sets a run asks, and the tags the answers assign. */
export function QuestionsTab({ wiki, facets, onSaved, onDirty }: { wiki: string; facets: Facets; onSaved: () => void; onDirty?: (dirty: boolean) => void }): JSX.Element {
  const [draft, setDraft] = useState<FacetsDraft>(() => draftOf(facets));
  const [open, setOpen] = useState<string>(() => Object.keys(facets.questions)[0] ?? '');
  const [origin, setOrigin] = useState<Record<string, string>>({}); // a renamed question's saved name, by its name now
  const [filter, setFilter] = useState('');
  const [note, setNote] = useState('');
  const [version, setVersion] = useState('');
  const [newTag, setNewTag] = useState('');
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  const change = (next: FacetsDraft): void => {
    setSaved(false);
    setDraft(next);
  };
  const sources = useMemo(() => tagSources(draft.questions), [draft.questions]);
  const setNames = Object.keys(draft.sets).length ? Object.keys(draft.sets) : ['screen', 'facets', 'scope', 'tags'];
  const names = Object.keys(draft.questions).filter((n) => !filter.trim() || n.includes(filter.trim().toLowerCase()) || (draft.questions[n]?.instructions ?? '').toLowerCase().includes(filter.trim().toLowerCase()));
  const q = draft.questions[open];
  const savedName = origin[open] ?? open;
  const savedQuestion = facets.questions[savedName];
  const lost = answersLost(facets, draft); // answers are stored under a question's name and wording: a rename loses them too
  const renamed = savedName !== open && Boolean(facets.questions[savedName]);
  const problem = facetsProblem(draft);
  const dirty = JSON.stringify(draft) !== JSON.stringify(draftOf(facets));
  useEffect(() => {
    onDirty?.(dirty);
    return () => onDirty?.(false);
  }, [dirty, onDirty]);

  const setQuestion = (next: Question): void => change({ ...draft, questions: { ...draft.questions, [open]: next } });
  const rename = (to: string): void => {
    if (!QUESTION_NAME.test(to) || draft.questions[to]) return;
    change(renameQuestion(draft, open, to));
    setOrigin((o) => {
      const next = { ...o };
      if (facets.questions[savedName]) next[to] = savedName;
      delete next[open];
      return next;
    });
    setOpen(to);
  };
  const add = (type: Question['type']): void => {
    let name = 'new_question';
    for (let i = 2; draft.questions[name]; i += 1) name = `new_question_${i}`;
    const criteria: Record<string, string> = type === 'noul' ? { true: '', false: '' } : { option_one: '', option_two: '' };
    change({ ...draft, questions: { ...draft.questions, [name]: { type, instructions: '', criteria } } });
    setOpen(name);
  };
  const toggleSet = (set: string, on: boolean): void => {
    const members = draft.sets[set] ?? [];
    change({ ...draft, sets: { ...draft.sets, [set]: on ? [...members, open] : members.filter((n) => n !== open) } });
  };
  const setOption = (index: number, key: string, text: string): void => {
    if (!q) return;
    const entries = Object.entries(q.criteria).map(([k, v], i) => (i === index ? ([key, text] as [string, string]) : ([k, v] as [string, string])));
    if (new Set(entries.map(([k]) => k)).size !== entries.length) return; // two options cannot share a name
    const old = Object.keys(q.criteria)[index] ?? '';
    const tag_map = key === old ? draft.tag_map : Object.fromEntries(Object.entries(draft.tag_map).map(([t, list]) => [t, list.map((s) => (s === `${open}=${old}` ? `${open}=${key}` : s))]));
    change({ ...draft, tag_map, questions: { ...draft.questions, [open]: { ...q, criteria: Object.fromEntries(entries) } } });
  };

  const save = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await builderApi.saveFacets(wiki, { ...draft, note, version });
      setSaved(true);
      setNote('');
      setVersion('');
      onSaved();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  const tags = Object.entries(draft.tag_map).sort(([a], [b]) => a.localeCompare(b));

  return (
    <div className="build__tab">
      {error ? <ErrorNote error={error} /> : null}
      <AskChat requests={SETUP_REQUESTS.questions} />
      <p className="muted small">
        Each question asks one literal thing about a paper's title and abstract and is answered with a probability. Answers are kept for the exact wording, so a question
        whose wording you change is asked again the next time its set runs; the others are not. Version {facets.version || '(none yet)'}.
      </p>
      <div className="questions">
        <div className="card questions__list">
          <div className="questions__tools">
            <input className="input" placeholder="Find a question" aria-label="Find a question" value={filter} onChange={(e) => setFilter(e.target.value)} />
            <button type="button" className="btn small" onClick={() => add('noul')}>
              New yes/no
            </button>
            <button type="button" className="btn small" onClick={() => add('choice')}>
              New choice
            </button>
          </div>
          <div className="questions__scroll">
            {names.map((name) => {
              const item = draft.questions[name];
              const was = facets.questions[origin[name] ?? name];
              const moved = (origin[name] ?? name) !== name;
              const changed = item ? moved || reworded(was, item) : false;
              return (
                <button type="button" key={name} className="questions__item" aria-pressed={name === open} onClick={() => setOpen(name)}>
                  <span className="questions__name">{name}</span>
                  <span className="muted small">
                    {item?.type === 'choice' ? 'choice' : 'yes/no'} · {setNames.filter((s) => (draft.sets[s] ?? []).includes(name)).join(', ') || 'in no set'}
                  </span>
                  <span className={`badge ${changed ? 'warn' : ''}`}>
                    {!was ? 'new' : moved ? 'renamed' : changed ? 'reworded' : `${(was.answered ?? 0).toLocaleString('en-US')} answered`}
                  </span>
                </button>
              );
            })}
            {names.length === 0 ? <p className="muted small">No question matches.</p> : null}
          </div>
        </div>

        {q ? (
          <div className="card form-card questions__edit" key={open}>
            <label className="field">
              <span>Name (lowercase and underscores; answers are stored under it)</span>
              <input className="input" defaultValue={open} aria-label="Question name" onBlur={(e) => e.target.value !== open && rename(slug(e.target.value, '_'))} />
            </label>
            <label className="field">
              <span>Kind of answer</span>
              <select
                className="input"
                aria-label="Kind of answer"
                value={q.type}
                onChange={(e) => setQuestion({ ...q, type: e.target.value as Question['type'], criteria: e.target.value === 'noul' ? { true: '', false: '' } : { option_one: '', option_two: '' } })}
              >
                <option value="noul">Yes or no, as a probability</option>
                <option value="choice">One of several named options</option>
              </select>
            </label>
            <label className="field wide">
              <span>The question, as the model is asked it</span>
              <textarea className="input" rows={3} aria-label="Question wording" value={q.instructions} onChange={(e) => setQuestion({ ...q, instructions: e.target.value })} />
            </label>
            {q.type === 'noul' ? (
              <>
                <label className="field wide">
                  <span>Counts as yes (name the boundary cases)</span>
                  <textarea className="input" rows={3} aria-label="Counts as yes" value={q.criteria.true ?? ''} onChange={(e) => setQuestion({ ...q, criteria: { ...q.criteria, true: e.target.value } })} />
                </label>
                <label className="field wide">
                  <span>Counts as no</span>
                  <textarea className="input" rows={3} aria-label="Counts as no" value={q.criteria.false ?? ''} onChange={(e) => setQuestion({ ...q, criteria: { ...q.criteria, false: e.target.value } })} />
                </label>
                <label className="field">
                  <span>Probability at which a tag from this question is set (empty: 0.5)</span>
                  <input
                    className="input"
                    type="number"
                    min={0.01}
                    max={0.99}
                    step={0.05}
                    aria-label="Cut"
                    value={draft.thresholds[open] ?? ''}
                    onChange={(e) => {
                      const thresholds = { ...draft.thresholds };
                      if (e.target.value === '') delete thresholds[open];
                      else thresholds[open] = Number(e.target.value);
                      change({ ...draft, thresholds });
                    }}
                  />
                </label>
              </>
            ) : (
              <div className="field wide">
                <span>Options: a short name, and what it means</span>
                {Object.entries(q.criteria).map(([key, text], i) => (
                  <div className="listform__row" key={i}>
                    <input className="input name" aria-label={`Option ${i + 1}: name`} defaultValue={key} onBlur={(e) => e.target.value !== key && setOption(i, slug(e.target.value, '_'), text)} />
                    <input className="input" aria-label={`Option ${i + 1}: meaning`} value={text} onChange={(e) => setOption(i, key, e.target.value)} />
                    <button
                      type="button"
                      className="btn small"
                      aria-label={`Remove option ${key}`}
                      onClick={() => setQuestion({ ...q, criteria: Object.fromEntries(Object.entries(q.criteria).filter(([k]) => k !== key)) })}
                    >
                      Remove
                    </button>
                  </div>
                ))}
                <div className="listform__row">
                  <button type="button" className="btn small" onClick={() => setQuestion({ ...q, criteria: { ...q.criteria, [`option_${Object.keys(q.criteria).length + 1}`]: '' } })}>
                    Add an option
                  </button>
                </div>
              </div>
            )}
            <div className="field wide">
              <span>Asked in these sets</span>
              <div className="checks">
                {setNames.map((set) => (
                  <label key={set} title={SET_NOTES[set] ?? ''}>
                    <input type="checkbox" checked={(draft.sets[set] ?? []).includes(open)} onChange={(e) => toggleSet(set, e.target.checked)} /> {set}
                    <span className="muted small"> {SET_NOTES[set] ?? ''}</span>
                  </label>
                ))}
              </div>
            </div>
            {savedQuestion && (renamed || reworded(savedQuestion, q)) && (savedQuestion.answered ?? 0) > 0 ? (
              <p className="flag small field wide">
                The {renamed ? 'name' : 'wording'} differs from the saved one: this question will be asked again for {plural(savedQuestion.answered ?? 0, 'paper')} that already
                have an answer. The old answers stay stored under the old {renamed ? 'name' : 'wording'}.
              </p>
            ) : null}
            <div className="form-card__foot">
              <span className="muted small">
                {savedQuestion ? `${(savedQuestion.answered ?? 0).toLocaleString('en-US')} papers have an answer to the saved wording.` : 'Not saved yet.'}
              </span>
              <button
                type="button"
                className="btn small"
                onClick={() => {
                  change(removeQuestion(draft, open));
                  setOpen(Object.keys(draft.questions).find((n) => n !== open) ?? '');
                }}
              >
                Remove this question
              </button>
            </div>
          </div>
        ) : (
          <div className="card form-card questions__edit">
            <p className="muted">Choose a question, or make a new one.</p>
          </div>
        )}
      </div>

      <h2>Tags</h2>
      <p className="muted small">
        A tag is group/name, such as species/mouse or method/fmri. Each is set when one of its answers is given: yes to a yes/no question, or one option of a choice. Full-text
        ingest corrects the tags of the papers that are read.
      </p>
      <div className="card">
        <table className="grid">
          <thead>
            <tr>
              <th>Tag</th>
              <th>Set by</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {tags.map(([tag, list]) => (
              <tr key={tag}>
                <td className="path">{tag}</td>
                <td>
                  <div className="chips">
                    {list.map((source) => (
                      <span className="chip" key={source}>
                        {sources.find((s) => s.value === source)?.label ?? `${source} (missing)`}
                        <button type="button" aria-label={`Stop setting ${tag} from ${source}`} onClick={() => change({ ...draft, tag_map: { ...draft.tag_map, [tag]: list.filter((s) => s !== source) } })}>
                          ×
                        </button>
                      </span>
                    ))}
                    <select className="input narrow-select" aria-label={`Set ${tag} from`} value="" onChange={(e) => e.target.value && change({ ...draft, tag_map: { ...draft.tag_map, [tag]: [...list, e.target.value] } })}>
                      <option value="">Add an answer…</option>
                      {sources
                        .filter((s) => !list.includes(s.value))
                        .map((s) => (
                          <option key={s.value} value={s.value}>
                            {s.label}
                          </option>
                        ))}
                    </select>
                  </div>
                </td>
                <td className="num">
                  <button
                    type="button"
                    className="btn small"
                    onClick={() => {
                      const tag_map = { ...draft.tag_map };
                      delete tag_map[tag];
                      change({ ...draft, tag_map });
                    }}
                  >
                    Remove
                  </button>
                </td>
              </tr>
            ))}
            <tr>
              <td>
                <input className="input" aria-label="New tag" placeholder="group/name" value={newTag} onChange={(e) => setNewTag(e.target.value.toLowerCase())} />
              </td>
              <td className="muted small">{newTag && !TAG_NAME.test(newTag) ? 'A tag is group/name in lowercase.' : draft.tag_map[newTag] ? 'That tag exists already.' : ''}</td>
              <td className="num">
                <button
                  type="button"
                  className="btn small"
                  disabled={!TAG_NAME.test(newTag) || Boolean(draft.tag_map[newTag])}
                  onClick={() => {
                    change({ ...draft, tag_map: { ...draft.tag_map, [newTag]: [] } });
                    setNewTag('');
                  }}
                >
                  Add the tag
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="savebar">
        <input className="input" aria-label="What changed and why" placeholder="What changed and why (kept in the file)" value={note} onChange={(e) => setNote(e.target.value)} />
        <input className="input narrow" aria-label="Version label" placeholder="version (optional)" value={version} onChange={(e) => setVersion(e.target.value)} />
        <span className={problem || lost.answers ? 'flag small' : 'muted small'}>
          {problem ||
            (lost.answers
              ? `Saving will ask ${plural(lost.questions.length, 'question')} again (${lost.answers.toLocaleString('en-US')} stored answers no longer used): ${lost.questions.slice(0, 4).join(', ')}.`
              : saved
                ? 'Saved. The version it replaced is kept beside it.'
                : dirty
                  ? 'Changes not saved yet.'
                  : facets.path)}
        </span>
        <button type="button" className="btn primary" disabled={busy || problem !== '' || !dirty} onClick={() => void save()}>
          Save the questions
        </button>
      </div>
    </div>
  );
}

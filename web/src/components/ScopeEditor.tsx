import { useQuery } from '@tanstack/react-query';
import { CircleHelp, Plus, X } from 'lucide-react';
import { type JSX, type ReactNode, useState } from 'react';

import { type BuilderState, builderApi, type Focus, type Question, type TrySearch } from '../builderApi';
import { answersLost, QUESTION_NAME, removeQuestion, renameQuestion, reworded, slug, TAG_NAME } from '../lib/build';
import { addQuestion, addTag, cutOf, cutSaid, filtersSaid, hasCitationFilter, questionsSaid, type QueryRow, removeOption, removeTag, renameOption, type ScopeDraft, screenQuestion, sourcesSaid, tagGroups, tagsOf, withCut } from '../lib/scope';
import { trySummary } from '../lib/setup';
import { updatesApi } from '../updatesApi';
import { Tag } from './common';

/** What each part of the scope is, said on hover: the page itself shows the scope and leaves the explaining out. */
const HELP = {
  purpose: 'What the wiki is about, in your own words: what to cover and what to leave out. The rest of the scope is drafted from it.',
  tags: 'The tags a paper in scope can get. Each is assigned by the answer to one of the questions below.',
  rules: 'What belongs and what does not, in plain words, with the borderline cases. The screening follows this text.',
  sources: 'Where papers are looked for, and the searches run in each source. A source with no search is not used.',
  questions: 'What the decision model is asked about each paper: whether it is in scope, and one question for each tag or group of tags.',
  filters: 'What narrows what comes in after the searches.',
  screening:
    'The decision model gives every paper found a probability of being in scope. A paper comes in at this number or above: lower takes in more papers, higher fewer. A higher number also takes out papers the model took in below it; papers the wiki has read, and those an agent or a person decided, stay.',
  citation:
    'Keeps the wiki close to its core. Papers with one of the core tags are the core. Any other paper stays only when at least this many core papers cite it or are cited by it. 0 turns the filter off.',
};

/**
 * The scope of a wiki, on Build: the purpose and the tags in view, and under them the parts that open (what is in and
 * out, the sources and their searches, the questions behind the tags, the filters). Everything is edited in
 * place; Build saves it and rebuilds from where the change is. The citation filter shows only on a wiki whose scope
 * file holds one (`hasCitationFilter`): a new wiki is narrowed by what its scope says.
 */
export function ScopeEditor({
  wiki,
  saved,
  focus,
  draft,
  locked,
  onChange,
}: {
  wiki: string;
  /** the scope as it is saved: sources with their labels, and how many papers each question has an answer for */
  saved: BuilderState;
  focus: Focus | undefined;
  draft: ScopeDraft;
  /** a build is running: nothing can be changed meanwhile */
  locked: boolean;
  onChange: (next: ScopeDraft) => void;
}): JSX.Element {
  const tags = Object.keys(draft.facets.tag_map);
  const lost = answersLost(saved.facets, draft.facets);
  return (
    <div className={`scope${locked ? ' scope--locked' : ''}`}>
      <Label text="Purpose" help={HELP.purpose} htmlFor="scope-purpose" />
      <textarea
        id="scope-purpose"
        className="input lean__prompt"
        rows={4}
        placeholder="What is it about? Say what to cover and what to leave out."
        value={draft.prompt}
        readOnly={locked}
        onChange={(e) => onChange({ ...draft, prompt: e.target.value })}
      />

      {tags.length ? (
        <>
          <Label text="Tags" help={HELP.tags} />
          <div className="taggroups scope__tags">
            {tagGroups(tags).map(([group, items]) => (
              <div className="line" key={group}>
                <span>{group}</span>
                <span className="tags">
                  {items.map((tag) => (
                    <Tag key={tag} tag={tag} />
                  ))}
                </span>
              </div>
            ))}
          </div>
        </>
      ) : null}

      <Section title="In and out" help={HELP.rules} said={draft.rules.trim().split(/\s+/).slice(0, 14).join(' ')}>
        <textarea className="input scope__rules" rows={9} aria-label="What is in and what is out" value={draft.rules} readOnly={locked} onChange={(e) => onChange({ ...draft, rules: e.target.value })} />
      </Section>

      <Section title="Sources" help={HELP.sources} said={sourcesSaid(saved.scope.sources, draft.queries)}>
        <Sources wiki={wiki} saved={saved} draft={draft} locked={locked} onChange={onChange} />
      </Section>

      <Section title="Tags and questions" help={HELP.questions} said={questionsSaid(draft.facets)} flag={lost.answers ? `asks ${lost.answers.toLocaleString('en-US')} papers again` : ''}>
        <Questions saved={saved} draft={draft} locked={locked} onChange={onChange} />
      </Section>

      <Section title="Filters" help={HELP.filters} said={filtersSaid(draft, hasCitationFilter(focus))}>
        <Filters wiki={wiki} saved={saved} focus={focus} draft={draft} locked={locked} onChange={onChange} />
      </Section>
    </div>
  );
}

function Label({ text, help, htmlFor }: { text: string; help: string; htmlFor?: string }): JSX.Element {
  return (
    <label className="scope__label" htmlFor={htmlFor} title={help}>
      {text} <CircleHelp size={12} aria-hidden="true" />
    </label>
  );
}

/** A part of the scope that opens: its name, its state in a few words, and its editor. */
function Section({ title, help, said, flag = '', children }: { title: string; help: string; said: string; flag?: string; children: ReactNode }): JSX.Element {
  const [open, setOpen] = useState(false);
  return (
    <details className="scope__part" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary title={help}>
        <b>{title}</b>
        <span className="scope__said">{said}</span>
        {flag ? <span className="badge warn">{flag}</span> : null}
      </summary>
      {open ? <div className="scope__body">{children}</div> : null}
    </details>
  );
}

interface Part {
  saved: BuilderState;
  draft: ScopeDraft;
  locked: boolean;
  onChange: (next: ScopeDraft) => void;
}

/** Each source's searches: the text of each, what it would find (Try), and a row to add one. */
function Sources({ wiki, saved, draft, locked, onChange }: Part & { wiki: string }): JSX.Element {
  const [tries, setTries] = useState<Record<string, { busy?: boolean; found?: TrySearch; error?: string; query: string }>>({});
  const [adding, setAdding] = useState(saved.scope.sources[0]?.id ?? '');
  const setRows = (source: string, rows: QueryRow[]): void => onChange({ ...draft, queries: { ...draft.queries, [source]: rows } });
  const tryIt = async (at: string, source: string, query: string): Promise<void> => {
    const text = query.trim();
    setTries((t) => ({ ...t, [at]: { busy: true, query: text } }));
    try {
      const found = await builderApi.trySearch(wiki, source, query);
      setTries((t) => ({ ...t, [at]: { found, query: text } }));
    } catch (e) {
      setTries((t) => ({ ...t, [at]: { error: e instanceof Error ? e.message : String(e), query: text } }));
    }
  };
  const used = saved.scope.sources.filter((s) => (draft.queries[s.id] ?? []).length > 0);
  return (
    <>
      {used.map((source) => {
        const rows = draft.queries[source.id] ?? [];
        return (
          <div className="scope__source" key={source.id}>
            <div className="scope__sub" title={`${source.note} ${source.syntax}`}>
              {source.label}
            </div>
            {rows.map((row, i) => {
              const at = `${source.id}:${i}`;
              const tried = tries[at]?.query === row.query.trim() ? tries[at] : undefined;
              return (
                <div key={i}>
                  <div className="listform__row">
                    <input
                      className="input"
                      aria-label={`${source.label} search ${i + 1}`}
                      placeholder={source.syntax}
                      value={row.query}
                      readOnly={locked}
                      onChange={(e) => setRows(source.id, rows.map((r, k) => (k === i ? { ...r, query: e.target.value } : r)))}
                    />
                    <button type="button" className="btn small" title="Ask the source how many papers this search finds. Nothing is taken or saved." disabled={!row.query.trim() || tried?.busy} onClick={() => void tryIt(at, source.id, row.query)}>
                      {tried?.busy ? '…' : 'Try'}
                    </button>
                    <button type="button" className="btn small icon" aria-label={`Remove ${source.label} search ${i + 1}`} disabled={locked} onClick={() => setRows(source.id, rows.filter((_, k) => k !== i))}>
                      <X size={13} />
                    </button>
                  </div>
                  {tried?.error ? <div className="flag">{tried.error}</div> : null}
                  {tried?.found ? (
                    <div className="scope__found">
                      <b>{trySummary(tried.found)}</b>
                      <ol>
                        {tried.found.items.map((hit, k) => (
                          <li key={k}>
                            {hit.title} <span className="muted">{[hit.year, hit.venue].filter(Boolean).join(', ')}</span>
                          </li>
                        ))}
                      </ol>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        );
      })}
      <div className="listform__row scope__add">
        <select className="input" aria-label="Source to add a search in" value={adding} onChange={(e) => setAdding(e.target.value)}>
          {saved.scope.sources.map((s) => (
            <option key={s.id} value={s.id}>
              {s.label}
            </option>
          ))}
        </select>
        <button type="button" className="btn small" disabled={locked || !adding} onClick={() => setRows(adding, [...(draft.queries[adding] ?? []), { name: '', query: '' }])}>
          <Plus size={13} /> Search
        </button>
      </div>
    </>
  );
}

/** The questions the decision model answers: whether a paper is in scope, and the ones whose answers assign the tags. */
function Questions({ saved, draft, locked, onChange }: Part): JSX.Element {
  const facets = draft.facets;
  const screen = screenQuestion(facets);
  const [origin, setOrigin] = useState<Record<string, string>>({}); // a renamed question's saved name, by its name now
  const [opened, setOpened] = useState('');
  const set = (next: ScopeDraft['facets']): void => onChange({ ...draft, facets: next });
  const names = [...(screen ? [screen] : []), ...Object.keys(facets.questions).filter((n) => n !== screen)];
  const add = (type: Question['type']): void => {
    const made = addQuestion(facets, type);
    set(made.facets);
    setOpened(made.name);
  };
  return (
    <>
      {names.map((name) => {
        const q = facets.questions[name];
        if (!q) return null;
        const was = saved.facets.questions[origin[name] ?? name];
        const changed = was ? (origin[name] ?? name) !== name || reworded(was, q) : false;
        const setQ = (next: Question): void => set({ ...facets, questions: { ...facets.questions, [name]: next } });
        const rename = (to: string): void => {
          if (!QUESTION_NAME.test(to) || facets.questions[to]) return;
          set(renameQuestion(facets, name, to));
          setOrigin((o) => ({ ...Object.fromEntries(Object.entries(o).filter(([k]) => k !== name)), ...(saved.facets.questions[origin[name] ?? name] ? { [to]: origin[name] ?? name } : {}) }));
          setOpened(to);
        };
        const assigned = q.type === 'noul' ? tagsOf(facets, name) : Object.keys(q.criteria).flatMap((option) => tagsOf(facets, name, option));
        return (
          <details className="scope__question" key={name} open={opened === name} onToggle={(e) => ((e.target as HTMLDetailsElement).open ? setOpened(name) : opened === name ? setOpened('') : undefined)}>
            <summary>
              <b>{name === screen ? 'In scope?' : name}</b>
              <span className="tags">
                {assigned.map((tag) => (
                  <Tag key={tag} tag={tag} />
                ))}
              </span>
              <span className={`badge ${!was || changed ? 'warn' : ''}`}>{!was ? 'new' : changed ? 'reworded' : `${(was.answered ?? 0).toLocaleString('en-US')} answered`}</span>
            </summary>
            {opened === name ? (
              <div className="scope__qbody">
                {name === screen ? null : (
                  <input className="input scope__qname" aria-label="Question name" title="A short name in lowercase with underscores. Answers are stored under it." defaultValue={name} readOnly={locked} onBlur={(e) => e.target.value !== name && rename(slug(e.target.value, '_'))} />
                )}
                <textarea className="input" rows={3} aria-label="The question, as the model is asked it" placeholder="The question, as the model is asked it" value={q.instructions} readOnly={locked} onChange={(e) => setQ({ ...q, instructions: e.target.value })} />
                {q.type === 'noul' ? (
                  <>
                    <textarea className="input" rows={2} aria-label="Counts as yes" placeholder="Counts as yes" value={q.criteria.true ?? ''} readOnly={locked} onChange={(e) => setQ({ ...q, criteria: { ...q.criteria, true: e.target.value } })} />
                    <textarea className="input" rows={2} aria-label="Counts as no" placeholder="Counts as no" value={q.criteria.false ?? ''} readOnly={locked} onChange={(e) => setQ({ ...q, criteria: { ...q.criteria, false: e.target.value } })} />
                    {name === screen ? null : <TagList label="A yes assigns" tags={tagsOf(facets, name)} locked={locked} onAdd={(tag) => set(addTag(facets, tag, name))} onRemove={(tag) => set(removeTag(facets, tag, name))} />}
                  </>
                ) : (
                  <>
                    {Object.entries(q.criteria).map(([option, meaning], i) => (
                      <div className="scope__option" key={i}>
                        <div className="listform__row">
                          <input className="input name" aria-label={`Option ${i + 1}: name`} defaultValue={option} readOnly={locked} onBlur={(e) => e.target.value !== option && set(renameOption(facets, name, option, slug(e.target.value, '_')))} />
                          <input className="input" aria-label={`Option ${i + 1}: what it means`} placeholder="What it means" value={meaning} readOnly={locked} onChange={(e) => setQ({ ...q, criteria: { ...q.criteria, [option]: e.target.value } })} />
                          <button type="button" className="btn small icon" aria-label={`Remove option ${option}`} disabled={locked} onClick={() => set(removeOption(facets, name, option))}>
                            <X size={13} />
                          </button>
                        </div>
                        <TagList label="assigns" tags={tagsOf(facets, name, option)} locked={locked} onAdd={(tag) => set(addTag(facets, tag, name, option))} onRemove={(tag) => set(removeTag(facets, tag, name, option))} />
                      </div>
                    ))}
                    <button type="button" className="btn small" disabled={locked} onClick={() => setQ({ ...q, criteria: { ...q.criteria, [`option_${Object.keys(q.criteria).length + 1}`]: '' } })}>
                      <Plus size={13} /> Option
                    </button>
                  </>
                )}
                {name === screen ? null : (
                  <div className="scope__qfoot">
                    <button type="button" className="btn small" disabled={locked} onClick={() => set(removeQuestion(facets, name))}>
                      Remove
                    </button>
                  </div>
                )}
              </div>
            ) : null}
          </details>
        );
      })}
      <div className="listform__row scope__add">
        <button type="button" className="btn small" disabled={locked} title="A question answered yes or no. Its yes assigns a tag." onClick={() => add('noul')}>
          <Plus size={13} /> Yes or no
        </button>
        <button type="button" className="btn small" disabled={locked} title="A question with several named answers. Each answer can assign a tag." onClick={() => add('choice')}>
          <Plus size={13} /> Choice
        </button>
      </div>
    </>
  );
}

/** The tags one answer assigns, with a field to add one (group/name). */
function TagList({ label, tags, locked, onAdd, onRemove }: { label: string; tags: string[]; locked: boolean; onAdd: (tag: string) => void; onRemove: (tag: string) => void }): JSX.Element {
  const [typed, setTyped] = useState('');
  const ok = TAG_NAME.test(typed) && !tags.includes(typed);
  const add = (): void => {
    if (!ok) return;
    onAdd(typed);
    setTyped('');
  };
  return (
    <div className="scope__assign">
      <span className="muted">{label}</span>
      {tags.map((tag) => (
        <span className="scope__chip" key={tag}>
          <Tag tag={tag} />
          <button type="button" aria-label={`Stop assigning ${tag}`} disabled={locked} onClick={() => onRemove(tag)}>
            <X size={11} />
          </button>
        </span>
      ))}
      <input
        className="input"
        aria-label="A tag to assign, as group/name"
        placeholder="group/name"
        value={typed}
        readOnly={locked}
        onChange={(e) => setTyped(e.target.value.toLowerCase())}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            add();
          }
        }}
      />
      <button type="button" className="btn small icon" aria-label="Assign the tag" disabled={locked || !ok} onClick={add}>
        <Plus size={13} />
      </button>
    </div>
  );
}

/** The filters: how sure the screening must be and, on a wiki whose scope file holds one, the citation filter. */
function Filters({ wiki, saved, focus, draft, locked, onChange }: Part & { wiki: string; focus: Focus | undefined }): JSX.Element {
  const [touched, setTouched] = useState(false);
  const cut = cutOf(draft.facets);
  const savedCut = saved.facets.thresholds[screenQuestion(draft.facets)] ?? 0.5;
  // counted by the screening tool itself, only once the number is moved: it takes a moment
  const preview = useQuery({ queryKey: ['updates-cut', wiki, savedCut], queryFn: ({ signal }) => updatesApi.cut(wiki, signal), staleTime: 60_000, enabled: touched });
  const tags = [...new Set([...Object.keys(draft.facets.tag_map), ...draft.coreTags])];
  const sameCore = focus !== undefined && draft.coreTags.length === focus.tags.length && draft.coreTags.every((t) => focus.tags.includes(t));
  // counted for the saved core, so only while the core is as saved and the filter is on
  const report = useQuery({
    queryKey: ['focus-report', wiki, focus?.ties ?? 0, draft.ties],
    queryFn: () => builderApi.focusReport(wiki, [draft.ties]),
    staleTime: 60_000,
    enabled: Boolean(focus?.on) && sameCore && draft.ties > 0,
  });
  const kept = report.data?.focus ? report.data.at?.[String(draft.ties)]?.works : undefined;
  return (
    <>
      <div className="scope__filter">
        <label htmlFor="scope-cut" title={HELP.screening}>
          Screening <CircleHelp size={12} aria-hidden="true" />
        </label>
        <span className="settings__range">
          <span className="muted">more</span>
          <input
            id="scope-cut"
            type="range"
            min={0.1}
            max={0.9}
            step={0.1}
            value={cut}
            disabled={locked}
            onChange={(e) => {
              setTouched(true);
              onChange({ ...draft, facets: withCut(draft.facets, Number(e.target.value)) });
            }}
          />
          <span className="muted">fewer</span>
        </span>
        <b className="settings__value">{cut.toFixed(2)}</b>
        <span className="settings__said">{cutSaid(preview.data, cut, savedCut)}</span>
      </div>
      {hasCitationFilter(focus) && (
        <div className="scope__filter">
          <label htmlFor="scope-ties" title={HELP.citation}>
            Citation filter <CircleHelp size={12} aria-hidden="true" />
          </label>
          <span className="settings__ties" title="How many core papers must cite a paper, or be cited by it, for a paper outside the core to stay. 0: off.">
            <input id="scope-ties" className="input" type="number" min={0} max={1000} step={1} value={draft.ties} readOnly={locked} onChange={(e) => onChange({ ...draft, ties: /^\d+$/.test(e.target.value) ? Number(e.target.value) : 0 })} />
            citations to the core
          </span>
          <span className="settings__said">{draft.ties === 0 ? 'off' : kept !== undefined && report.data?.works !== undefined ? `${kept.toLocaleString('en-US')} of ${report.data.works.toLocaleString('en-US')} kept` : ''}</span>
          <div className="scope__core" title="Papers with one of these tags are the core.">
            <span className="muted">Core</span>
            {tags.length ? (
              tags.map((tag) => (
                <Tag
                  key={tag}
                  tag={tag}
                  pressed={draft.coreTags.includes(tag)}
                  onClick={() => (locked ? undefined : onChange({ ...draft, coreTags: draft.coreTags.includes(tag) ? draft.coreTags.filter((t) => t !== tag) : [...draft.coreTags, tag] }))}
                />
              ))
            ) : (
              <span className="muted">no tags yet</span>
            )}
          </div>
        </div>
      )}
    </>
  );
}

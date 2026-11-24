import { useQuery } from '@tanstack/react-query';
import { type JSX, useState } from 'react';
import { Link, useOutletContext, useSearchParams } from 'react-router-dom';

import { api, type Hit, type WikiHit, type WikiInfo } from '../api';
import { Empty, ErrorNote, Spinner, Tag, WorkRow } from '../components/common';
import { IdentifierHits } from '../components/IdentifierHits';
import { choiceGroups, countOf, describeFilters, type FilterChoices, type FilterMode, limits, readFilters, type SearchFilters, toggleTag, writeFilters } from '../lib/searchFilters';
import { figureLabel, highlight, wikiText } from '../lib/text';

/** Full-text search. First-stage hits show at once; the reranked order replaces them when it arrives. Papers' tags and
    years can be preferred (put a little forward) or kept to; nothing is kept to unless it is chosen here. */
export function SearchView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const [params, setParams] = useSearchParams();
  const q = (params.get('q') ?? '').trim();
  const filters = readFilters(params);
  const filterKey = [filters.only.join(','), filters.prefer.join(','), filters.from ?? '', filters.to ?? '', filters.wikiOnly ? 'w' : ''].join('|');
  const fast = useQuery({
    queryKey: ['search', wiki.name, q, filterKey, 'fast'],
    queryFn: ({ signal }) => api.search(wiki.name, q, { k: 12, rerank: false, layer: 'both', filters }, signal),
    enabled: q !== '',
  });
  const full = useQuery({
    queryKey: ['search', wiki.name, q, filterKey, 'reranked'],
    queryFn: ({ signal }) => api.search(wiki.name, q, { k: 12, rerank: true, layer: 'both', filters }, signal),
    enabled: q !== '',
  });
  const choices = useQuery({
    queryKey: ['search-filters', wiki.name],
    queryFn: ({ signal }) => api.searchFilters(wiki.name, signal),
    staleTime: 300_000,
    retry: false,
  });
  const works = useQuery({
    queryKey: ['works', wiki.name, q, 'search-side'],
    queryFn: ({ signal }) => api.works(wiki.name, { q, limit: 8 }, signal),
    enabled: q !== '',
  });
  const shown = full.data ?? fast.data;

  if (!q)
    return (
      <div className="page">
        <h1>Search</h1>
        <Empty>
          Type a question or a claim in the bar above. Results are verbatim passages and figure legends from the papers read in
          full text, and sections of the wiki's own pages, marked as such.
        </Empty>
      </div>
    );

  return (
    <div className="page">
      <h1>Search</h1>
      <p className="sub">
        “{q}”{' '}
        {shown ? (
          <span className="muted">
            · {shown.hits.length} passages in {shown.ms} ms{' '}
            {full.data ? '(reranked)' : <><span className="spinner" /> refining the order</>}
          </span>
        ) : null}
      </p>
      {choices.isError && countOf(filters) ? (
        // (a service started before the filters existed answers without them)
        <p className="muted">The litwik service is older than the app. Restart it to use these filters.</p>
      ) : (
        <FilterRow
          choices={choices.data}
          filters={filters}
          hasWiki={wiki.has_wiki !== false}
          onChange={(next) => setParams(writeFilters(params, next), { replace: true })}
        />
      )}
      <IdentifierHits wiki={wiki.name} text={q} />
      {fast.isLoading && full.isLoading ? <Spinner label="Searching" /> : null}
      {full.isError ? <ErrorNote error={full.error} /> : null}
      {shown && shown.hits.length === 0 ? (
        <Empty>
          {limits(filters)
            ? 'No passage of these papers matches. Clear the filters to search the whole corpus.'
            : 'No passage matches. The corpus holds only the papers read in full text.'}
        </Empty>
      ) : null}
      {shown && shown.hits.length > 0 ? (
        <div className="card rows">
          {shown.hits.map((h) => (
            h.layer === 'wiki' ? <WikiHitCard key={h.pid} wiki={wiki.name} hit={h} q={q} /> : <HitCard key={h.pid} wiki={wiki.name} hit={h} q={q} hasWiki={wiki.has_wiki !== false} />
          ))}
        </div>
      ) : null}

      <h2 style={{ fontSize: 16, marginTop: 30 }}>Closest works in scope</h2>
      <p className="sub">
        Ranked by title and abstract across all {wiki.works.included.toLocaleString('en-US')} works, including those not yet
        ingested. <Link to={`/${wiki.name}/library?q=${encodeURIComponent(q)}`}>See more in the library</Link>
      </p>
      {works.isLoading ? <Spinner /> : null}
      {works.isError ? <ErrorNote error={works.error} /> : null}
      {works.data ? (
        <div className="card rows">
          {works.data.items.map((w) => (
            <WorkRow key={w.id} wiki={wiki.name} work={w} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** The filters of a search: which tags to prefer or keep to, and from which year to which. Closed until asked for; what
    is chosen always shows, in words and as tags to click away. */
function FilterRow({
  choices,
  filters,
  hasWiki,
  onChange,
}: {
  choices: FilterChoices | undefined;
  filters: SearchFilters;
  hasWiki: boolean;
  onChange: (next: SearchFilters) => void;
}): JSX.Element | null {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<FilterMode>('prefer');
  const groups = choiceGroups(choices);
  const chosen = countOf(filters);
  // papers indexed ahead of the wiki have no source page; a wiki that builds pages can keep a search to those that have one
  const ahead = hasWiki ? (choices?.in_wiki?.false ?? 0) : 0;
  if (!groups.length && !choices?.years && !chosen && !ahead) return null;
  const year = (key: 'from' | 'to', text: string): void => {
    const next: SearchFilters = { ...filters };
    delete next[key];
    const n = Number(text);
    onChange(n ? { ...next, [key]: n } : next);
  };
  return (
    <>
      <div className="filters">
        <button className="btn" type="button" onClick={() => setOpen(!open)} aria-expanded={open}>
          Filters{chosen ? ` (${chosen})` : ''}
        </button>
        {open ? (
          <>
            <YearBox label="From year" value={filters.from} hint={choices?.years?.[0]} onDone={(t) => year('from', t)} />
            <YearBox label="To year" value={filters.to} hint={choices?.years?.[1]} onDone={(t) => year('to', t)} />
            <span className="muted">A tag you click:</span>
            <button className="btn toggle" type="button" aria-pressed={mode === 'prefer'} onClick={() => setMode('prefer')} title="Papers with the tag come a little forward; nothing is left out">
              is preferred
            </button>
            <button className="btn toggle" type="button" aria-pressed={mode === 'only'} onClick={() => setMode('only')} title="Papers without the tag are left out. A paper's tags can be incomplete.">
              is required
            </button>
          </>
        ) : null}
        {ahead || filters.wikiOnly ? (
          <button
            className="btn toggle"
            type="button"
            aria-pressed={filters.wikiOnly === true}
            onClick={() => onChange({ ...filters, wikiOnly: !filters.wikiOnly })}
            title={`${ahead.toLocaleString('en-US')} papers are searchable ahead of the wiki: indexed, with no source page yet. This leaves them out.`}
          >
            Only papers in the wiki
          </button>
        ) : null}
        {chosen ? (
          <button className="btn" type="button" onClick={() => onChange({ only: [], prefer: [] })}>
            Clear
          </button>
        ) : null}
      </div>
      {open ? (
        <div className="taggroups card" style={{ padding: 12 }}>
          {groups.map((g) => (
            <div className="line" key={g.field}>
              <span>{g.field}</span>
              <span className="tags">
                {g.tags.map((t) => (
                  <Tag key={t.tag} tag={t.tag} pressed={filters.only.includes(t.tag) || filters.prefer.includes(t.tag)} onClick={() => onChange(toggleTag(filters, t.tag, mode))} />
                ))}
              </span>
            </div>
          ))}
        </div>
      ) : null}
      {chosen ? (
        <p className="sub">
          {describeFilters(filters)} {limits(filters) ? "The wiki's pages are left out." : ''}
        </p>
      ) : null}
    </>
  );
}

/** A year, taken when the box is left or Enter is pressed, so that a search does not run at every digit. */
function YearBox({ label, value, hint, onDone }: { label: string; value: number | undefined; hint: number | undefined; onDone: (text: string) => void }): JSX.Element {
  return (
    <input
      key={value ?? ''}
      className="input"
      style={{ width: 104 }}
      type="number"
      placeholder={hint ? `${label.split(" ")[0]} ${hint}` : label}
      defaultValue={value ?? ''}
      onBlur={(e) => (e.target.value === String(value ?? '') ? undefined : onDone(e.target.value))}
      onKeyDown={(e) => (e.key === 'Enter' ? e.currentTarget.blur() : undefined)}
      aria-label={label}
    />
  );
}

/** A section of a wiki page among the hits: the wiki's own words, linked to the page. */
function WikiHitCard({ wiki, hit, q }: { wiki: string; hit: WikiHit; q: string }): JSX.Element {
  return (
    <div className="hit hit--wiki">
      <div className="where">
        <Link to={`/${wiki}/wiki/${hit.page}`}>{hit.title}</Link>
        <span className="badge accent" title="A page of this wiki: its synthesis, not a source to cite">
          wiki page · {hit.type}
        </span>
        {hit.section ? <span className="muted">{hit.section}</span> : null}
        {hit.relevance !== undefined ? <span className="muted">· relevance {hit.relevance.toFixed(2)}</span> : null}
      </div>
      <p className="clamp">
        {highlight(wikiText(hit.text), q).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
      </p>
    </div>
  );
}

function HitCard({ wiki, hit, q, hasWiki = true }: { wiki: string; hit: Hit; q: string; hasWiki?: boolean }): JSX.Element {
  const citekey = hit.pid.split('#')[0] ?? '';
  const isFigure = hit.kind === 'figure' || hit.kind === 'table';
  const to = `/${wiki}/paper/${citekey}?p=${encodeURIComponent(hit.pid)}${isFigure ? '&tab=figures' : ''}`;
  return (
    <div className="hit">
      <div className="where">
        <Link to={to}>{hit.cite}</Link>
        <span className="muted">{hit.journal}</span>
        <span className="badge">{isFigure ? figureLabel(hit.pid) : hit.kind}</span>
        {hit.section && !isFigure ? <span className="muted">{hit.section}</span> : null}
        {hit.boosted ? (
          <span className="badge accent" title="Put a little forward: its paper has tags or a year you prefer">
            preferred
          </span>
        ) : null}
        {hasWiki && hit.in_wiki === false ? (
          <span className="badge" title="Indexed ahead of the wiki: its text can be searched and quoted, but no source page has been written about it">
            not in the wiki yet
          </span>
        ) : null}
        {hit.relevance !== undefined ? <span className="muted">· relevance {hit.relevance.toFixed(2)}</span> : null}
      </div>
      <p className="clamp">
        {highlight(hit.text, q).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
      </p>
    </div>
  );
}

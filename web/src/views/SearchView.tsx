import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Link, useOutletContext, useSearchParams } from 'react-router-dom';

import { api, type Hit, type WikiHit, type WikiInfo } from '../api';
import { Empty, ErrorNote, Spinner, WorkRow } from '../components/common';
import { IdentifierHits } from '../components/IdentifierHits';
import { figureLabel, highlight, wikiText } from '../lib/text';

/** Full-text search. First-stage hits show at once; the reranked order replaces them when it arrives. */
export function SearchView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const [params] = useSearchParams();
  const q = (params.get('q') ?? '').trim();
  const fast = useQuery({
    queryKey: ['search', wiki.name, q, 'fast'],
    queryFn: ({ signal }) => api.search(wiki.name, q, { k: 12, rerank: false, layer: 'both' }, signal),
    enabled: q !== '',
  });
  const full = useQuery({
    queryKey: ['search', wiki.name, q, 'reranked'],
    queryFn: ({ signal }) => api.search(wiki.name, q, { k: 12, rerank: true, layer: 'both' }, signal),
    enabled: q !== '',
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
      <IdentifierHits wiki={wiki.name} text={q} />
      {fast.isLoading && full.isLoading ? <Spinner label="Searching" /> : null}
      {full.isError ? <ErrorNote error={full.error} /> : null}
      {shown && shown.hits.length === 0 ? <Empty>No passage matches. The corpus holds only the papers read in full text.</Empty> : null}
      {shown && shown.hits.length > 0 ? (
        <div className="card rows">
          {shown.hits.map((h) => (
            h.layer === 'wiki' ? <WikiHitCard key={h.pid} wiki={wiki.name} hit={h} q={q} /> : <HitCard key={h.pid} wiki={wiki.name} hit={h} q={q} />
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

function HitCard({ wiki, hit, q }: { wiki: string; hit: Hit; q: string }): JSX.Element {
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
        {hit.relevance !== undefined ? <span className="muted">· relevance {hit.relevance.toFixed(2)}</span> : null}
      </div>
      <p className="clamp">
        {highlight(hit.text, q).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
      </p>
    </div>
  );
}

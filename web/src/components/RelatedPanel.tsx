import { useQuery } from '@tanstack/react-query';
import { type JSX, useState } from 'react';
import { Link } from 'react-router-dom';

import { api, type Reference } from '../api';
import { Empty, ErrorNote, Spinner, StatusBadge, WorkMini, workPath } from './common';

type Tab = 'similar' | 'cited_by' | 'cites' | 'references';

/** What surrounds the open work: the closest works by content, who cites it, what it cites, and its reference list. */
export function RelatedPanel({ wiki, workId, citekey }: { wiki: string; workId: string | null; citekey?: string }): JSX.Element {
  const [tab, setTab] = useState<Tab>('similar');
  const similar = useQuery({
    queryKey: ['similar', wiki, workId],
    queryFn: ({ signal }) => api.workSimilar(wiki, workId ?? '', 25, signal),
    enabled: workId !== null,
  });
  const citations = useQuery({
    queryKey: ['citations', wiki, workId],
    queryFn: ({ signal }) => api.workCitations(wiki, workId ?? '', signal),
    enabled: workId !== null,
  });
  const references = useQuery({
    queryKey: ['references', wiki, citekey],
    queryFn: ({ signal }) => api.references(wiki, citekey ?? '', signal),
    enabled: citekey !== undefined,
  });

  const tabs: { id: Tab; label: string; n?: number | undefined }[] = [
    { id: 'similar', label: 'Similar' },
    { id: 'cited_by', label: 'Cited by', n: citations.data?.cited_by.length },
    { id: 'cites', label: 'Cites', n: citations.data?.cites.length },
    ...(citekey ? [{ id: 'references' as const, label: 'References', n: references.data?.length }] : []),
  ];

  return (
    <aside className="reader__side" aria-label="Related works">
      <div className="sidehead">
        <h3>Related works</h3>
        <div className="tabs" role="tablist">
          {tabs.map((t) => (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}>
              {t.label}
              {t.n !== undefined ? <span className="n">{t.n}</span> : null}
            </button>
          ))}
        </div>
      </div>
      <div className="scroll">
        {workId === null && tab !== 'references' ? (
          <Empty>This paper has no record among the screened works, so its neighbours are unknown.</Empty>
        ) : tab === 'similar' ? (
          <List query={similar} empty="No embedding is stored for this work.">
            <p className="muted" style={{ margin: 0, padding: '10px 16px 4px', fontSize: 12.5 }}>
              Closest works in scope by title and abstract.
            </p>
            {(similar.data ?? []).map((w) => (
              <WorkMini key={w.id} wiki={wiki} work={w} />
            ))}
          </List>
        ) : tab === 'cited_by' || tab === 'cites' ? (
          <List query={citations} empty="">
            {(citations.data?.[tab] ?? []).length === 0 ? (
              <Empty>None among the works collected so far.</Empty>
            ) : (
              (citations.data?.[tab] ?? []).map((w) => <WorkMini key={w.id} wiki={wiki} work={w} />)
            )}
            {citations.data && citations.data.unresolved[tab] > 0 ? (
              <p className="muted" style={{ padding: '8px 16px', fontSize: 12.5 }}>
                {citations.data.unresolved[tab]} more are outside the collected candidates.
              </p>
            ) : null}
          </List>
        ) : (
          <List query={references} empty="No reference list was parsed for this paper.">
            {(references.data ?? []).map((r) => (
              <ReferenceRow key={r.ref_id} wiki={wiki} reference={r} />
            ))}
          </List>
        )}
      </div>
    </aside>
  );
}

function List({
  query,
  empty,
  children,
}: {
  query: { isLoading: boolean; isError: boolean; error: unknown; data?: unknown };
  empty: string;
  children: React.ReactNode;
}): JSX.Element {
  if (query.isLoading) return <div style={{ padding: 16 }}><Spinner /></div>;
  if (query.isError) return <div style={{ padding: '0 16px' }}><ErrorNote error={query.error} /></div>;
  if (Array.isArray(query.data) && query.data.length === 0 && empty) return <Empty>{empty}</Empty>;
  return <>{children}</>;
}

function ReferenceRow({ wiki, reference: r }: { wiki: string; reference: Reference }): JSX.Element {
  const title = r.title || r.text || '(no title)';
  return (
    <div className="ref">
      {r.target ? (
        <Link to={`/${wiki}/paper/${r.target}`}>{title}</Link>
      ) : r.work ? (
        <Link to={workPath(wiki, r.work)}>{title}</Link>
      ) : (
        <span>{title}</span>
      )}
      <div className="meta muted">
        {[r.source, r.year].filter(Boolean).join(' · ')}{' '}
        {r.target ? <span className="badge ok">full text</span> : r.work ? <StatusBadge work={r.work} /> : null}{' '}
        {r.doi ? (
          <a href={`https://doi.org/${r.doi}`} target="_blank" rel="noreferrer">
            DOI
          </a>
        ) : null}
      </div>
    </div>
  );
}

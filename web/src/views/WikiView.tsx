import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Link, NavLink, useOutletContext, useParams } from 'react-router-dom';

import { api, type PageInfo, type WikiInfo } from '../api';
import { ErrorNote, Spinner } from '../components/common';
import { WikiPage } from '../components/WikiPage';

const ORDER = ['overview', 'debate', 'concept', 'circuit', 'method', 'synthesis', 'source', 'meta'];
const HEADINGS: Record<string, string> = {
  overview: 'Overview',
  debate: 'Debates',
  concept: 'Concepts',
  circuit: 'Circuits',
  method: 'Methods',
  synthesis: 'Syntheses',
  source: 'Sources',
  meta: 'Lists and maps',
};

/** The wiki's own pages: the synthesis the agent maintains, readable here as in Obsidian. */
export function WikiView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const { slug } = useParams();
  const pages = useQuery({ queryKey: ['pages', wiki.name], queryFn: ({ signal }) => api.pages(wiki.name, signal), staleTime: 60_000 });
  const papers = useQuery({ queryKey: ['papers', wiki.name], queryFn: ({ signal }) => api.papers(wiki.name, signal), staleTime: 60_000 });

  if (pages.isLoading) return <div className="page"><Spinner /></div>;
  if (pages.isError) return <div className="page"><ErrorNote error={pages.error} /></div>;
  const all = pages.data ?? [];
  const groups = new Map<string, PageInfo[]>();
  for (const p of all) {
    const type = ORDER.includes(p.type) ? p.type : 'meta';
    groups.set(type, [...(groups.get(type) ?? []), p]);
  }
  const current = slug ?? (all.find((p) => p.slug === 'overview') ?? all[0])?.slug;
  const inCorpus = papers.data?.some((p) => p.citekey === current) ?? false;

  return (
    <div className="wikilayout">
      <nav className="pagelist" aria-label="Wiki pages">
        {ORDER.filter((t) => groups.has(t)).map((type) => (
          <div key={type}>
            <h4>{HEADINGS[type]}</h4>
            {(groups.get(type) ?? [])
              .slice()
              .sort((a, b) => a.title.localeCompare(b.title))
              .map((p) => (
                <NavLink key={p.slug} to={`/${wiki.name}/wiki/${p.slug}`} title={p.title} className={p.slug === current ? 'active' : ''}>
                  {p.title}
                </NavLink>
              ))}
          </div>
        ))}
      </nav>
      <div style={{ minHeight: 0, overflow: 'auto' }}>
        {inCorpus && current ? (
          <p style={{ maxWidth: 800, margin: '16px auto -10px', padding: '0 32px' }}>
            <Link className="btn small" to={`/${wiki.name}/paper/${current}`}>
              Open this paper in the reader
            </Link>
          </p>
        ) : null}
        {current ? <WikiPage wiki={wiki.name} slug={current} /> : <div className="page"><p className="muted">This wiki has no pages yet.</p></div>}
      </div>
    </div>
  );
}

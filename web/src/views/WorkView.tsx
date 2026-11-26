import { useQuery } from '@tanstack/react-query';
import { ExternalLink } from 'lucide-react';
import type { JSX } from 'react';
import { Navigate, useOutletContext, useParams } from 'react-router-dom';

import { api, type WikiInfo } from '../api';
import { ErrorNote, Spinner, StatusBadge, Tags } from '../components/common';
import { QueueButton } from '../components/QueueButton';
import { RelatedPanel } from '../components/RelatedPanel';
import { Splitter } from '../components/Splitter';
import { authorLine, shortCite } from '../lib/text';

const LINK_NAMES: Record<string, string> = {
  doi: 'Publisher (DOI)',
  pubmed: 'PubMed',
  pmc: 'PubMed Central',
  openalex: 'OpenAlex',
  open_access_pdf: 'Open-access PDF',
};

/** A work that is in scope but not read in full text yet: what is known from its title and abstract. */
export function WorkView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const { id = '' } = useParams();
  const work = useQuery({ queryKey: ['work', wiki.name, id], queryFn: ({ signal }) => api.work(wiki.name, id, signal) });

  if (work.isLoading) return <div className="page"><Spinner /></div>;
  if (work.isError || !work.data) return <div className="page"><ErrorNote error={work.error ?? 'No such work'} /></div>;
  const w = work.data;
  if (w.citekey) return <Navigate to={`/${wiki.name}/paper/${w.citekey}`} replace />;

  return (
    <div className="reader">
      <div className="reader__main">
        <header className="paperhead" style={{ paddingBottom: 14 }}>
          <h1>{w.title}</h1>
          {(w.authors ?? []).length > 1 ? <div className="authors">{authorLine((w.authors ?? []).join(', '), 40)}</div> : null}
          <div className="authors">
            {shortCite(w)}
            {w.venue ? ` · ${w.venue}` : ''}
            {w.type && w.type !== 'article' ? ` · ${w.type}` : ''}
          </div>
          <div className="facts">
            <StatusBadge work={w} />
            <QueueButton wiki={wiki.name} work={w} />
            {w.cited_by ? <span>{w.cited_by.toLocaleString('en-US')} citations</span> : null}
            {w.oa_status ? <span className="badge">open access: {w.oa_status}</span> : null}
            {Object.entries(w.links).map(([key, href]) => (
              <a key={key} href={href} target="_blank" rel="noreferrer">
                {LINK_NAMES[key] ?? key} <ExternalLink size={12} />
              </a>
            ))}
          </div>
          <Tags tags={w.tags} />
        </header>
        <article className="article">
          <div className="abstract">
            {w.abstract ? <p style={{ margin: 0 }}>{w.abstract}</p> : <p className="muted" style={{ margin: 0 }}>No abstract is stored for this work.</p>}
          </div>
          <h3>How it entered the library</h3>
          <p style={{ fontFamily: 'var(--font-ui)', fontSize: 14 }}>
            {w.screening.decision === 'include' ? 'Screened in scope' : w.screening.decision === 'exclude' ? 'Screened out of scope' : 'Not screened yet'}
            {w.screening.by ? ` (${w.screening.by})` : ''}
            {w.screening.reason ? `: ${w.screening.reason}` : '.'}
          </p>
          <p className="muted" style={{ fontFamily: 'var(--font-ui)', fontSize: 13 }}>
            Known from its title and abstract only{w.basis ? ` (tags from the ${w.basis})` : ''}. It becomes searchable passage by
            passage once it is ingested.
          </p>
        </article>
      </div>
      <Splitter pane="reader" side="right" label="Width of the side panel" />
      <RelatedPanel wiki={wiki.name} workId={w.id} />
    </div>
  );
}

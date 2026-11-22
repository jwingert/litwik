import { useQuery } from '@tanstack/react-query';
import { type JSX, type MouseEvent, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';

import { api } from '../api';
import { renderPage } from '../lib/markdown';
import { listField } from '../lib/text';
import { ErrorNote, Spinner, Tags } from './common';

/** One wiki page, rendered. Links between pages stay inside the app. */
export function WikiPage({ wiki, slug }: { wiki: string; slug: string }): JSX.Element {
  const navigate = useNavigate();
  const pages = useQuery({ queryKey: ['pages', wiki], queryFn: ({ signal }) => api.pages(wiki, signal), staleTime: 60_000 });
  const page = useQuery({ queryKey: ['page', wiki, slug], queryFn: ({ signal }) => api.page(wiki, slug, signal), retry: false });

  const html = useMemo(() => {
    if (!page.data) return '';
    const known = new Set((pages.data ?? []).map((p) => p.slug));
    return renderPage(page.data.markdown, {
      link: (target) => (known.has(target) ? `/${wiki}/wiki/${target}` : null),
      image: (name) => api.assetImage(wiki, name),
    });
  }, [page.data, pages.data, wiki]);

  const onClick = (event: MouseEvent<HTMLDivElement>): void => {
    const anchor = (event.target as HTMLElement).closest('a');
    const href = anchor?.getAttribute('href') ?? '';
    if (anchor && href.startsWith('/') && !anchor.target) {
      event.preventDefault();
      navigate(href);
    } else if (anchor?.dataset.missing !== undefined) event.preventDefault();
  };

  if (page.isLoading) return <div className="prose"><Spinner /></div>;
  if (page.isError || !page.data)
    return (
      <div className="prose">
        <ErrorNote error={page.error ?? 'No such page'} />
      </div>
    );
  const fm = page.data.frontmatter;
  return (
    <div className="prose">
      <div className="frontmatter">
        {fm.type ? <span className="badge accent">{fm.type}</span> : null}
        {fm.updated ? <span className="badge">updated {fm.updated}</span> : null}
        {fm.evidence_basis ? <span className="badge">{fm.evidence_basis}</span> : null}
        {fm.human_reviewed === 'true' ? <span className="badge ok">reviewed by you</span> : null}
        <Tags tags={listField(fm.tags)} />
      </div>
      <div onClick={onClick} dangerouslySetInnerHTML={{ __html: html }} />
      <p className="muted" style={{ fontFamily: 'var(--font-ui)', fontSize: 12.5, marginTop: 30 }}>
        {page.data.path}
      </p>
    </div>
  );
}

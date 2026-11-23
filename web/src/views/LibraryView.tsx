import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { type JSX, useEffect, useState } from 'react';
import { useOutletContext, useSearchParams } from 'react-router-dom';

import { api, type WikiInfo } from '../api';
import { Empty, ErrorNote, Spinner, Tag, WorkRow } from '../components/common';
import { IdentifierHits } from '../components/IdentifierHits';
import { MissingPdfs, PdfLinkButtons } from '../components/MissingPdfs';
import { plural, splitTag } from '../lib/text';
import { pdfsApi } from '../pdfsApi';

const PAGE = 50;

/** Every work in scope, ingested or not: filter by tag, year and kind, or rank by closeness to a description.
    "Missing PDFs" keeps the papers read in full text whose PDF the wiki does not have yet, each with the links to
    get it; a PDF that arrives is filed by the service, and its paper leaves the list. */
export function LibraryView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const tags = params.getAll('tag');
  const kind = params.get('kind') ?? '';
  const sort = params.get('sort') ?? '';
  const only = params.get('only') ?? '';
  const pdf = params.get('pdf') === 'missing';
  const yearFrom = Number(params.get('from') ?? '') || undefined;
  const yearTo = Number(params.get('to') ?? '') || undefined;
  const [shown, setShown] = useState(PAGE);
  const [draft, setDraft] = useState(q);
  const [showTags, setShowTags] = useState(tags.length > 0);
  useEffect(() => setDraft(q), [q]);
  const filterKey = params.toString();
  useEffect(() => setShown(PAGE), [filterKey]);

  const set = (changes: Record<string, string | string[] | undefined>): void => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      next.delete(key);
      if (Array.isArray(value)) value.forEach((v) => next.append(key, v));
      else if (value) next.set(key, value);
    }
    setParams(next, { replace: true });
  };
  const toggleTag = (tag: string): void => set({ tag: tags.includes(tag) ? tags.filter((t) => t !== tag) : [...tags, tag] });

  const tagData = useQuery({ queryKey: ['tags', wiki.name], queryFn: ({ signal }) => api.workTags(wiki.name, signal) });
  // which PDFs are missing, and what the service filed: asked again every few seconds while the filter is on, so a
  // paper leaves the list when its PDF has arrived
  const pdfs = useQuery({
    queryKey: ['pdfs', wiki.name],
    queryFn: ({ signal }) => pdfsApi.needs(wiki.name, signal),
    staleTime: 30_000,
    refetchInterval: pdf ? 8_000 : false,
  });
  const missing = pdfs.data?.counts.missing ?? 0;
  const list = useQuery({
    queryKey: ['works', wiki.name, q, tags.join(','), kind, sort, only, yearFrom, yearTo, shown, pdf ? missing : -1],
    queryFn: ({ signal }) =>
      api.works(
        wiki.name,
        {
          q,
          tags,
          kind,
          sort,
          ...(pdf ? { pdf: 'missing' } : {}),
          ...(only ? { ingested: only === 'fulltext' } : {}),
          ...(yearFrom ? { year_from: yearFrom } : {}),
          ...(yearTo ? { year_to: yearTo } : {}),
          limit: shown,
        },
        signal,
      ),
    placeholderData: keepPreviousData,
  });

  const groups = new Map<string, { tag: string; count: number }[]>();
  for (const t of tagData.data?.tags ?? []) {
    const group = splitTag(t.tag).group || 'other';
    groups.set(group, [...(groups.get(group) ?? []), t]);
  }

  return (
    <div className="page">
      <h1>Library</h1>
      <p className="sub">
        Every work screened into scope. {wiki.works.ingested} are read in full text; the rest are known by title, abstract and
        tags.
      </p>
      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          set({ q: draft.trim() || undefined });
        }}
      >
        <input
          className="input"
          style={{ flex: 1, minWidth: 260 }}
          placeholder="Describe what you are looking for (ranks by closeness of title and abstract)"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          aria-label="Describe what you are looking for"
        />
        <button className="btn" type="submit">
          Rank
        </button>
        {q ? (
          <button className="btn" type="button" onClick={() => set({ q: undefined })}>
            Clear
          </button>
        ) : null}
      </form>
      <div className="filters">
        <select className="input" value={only} onChange={(e) => set({ only: e.target.value || undefined })} aria-label="Full text">
          <option value="">All works in scope</option>
          <option value="fulltext">Read in full text</option>
          <option value="abstract">Not yet ingested</option>
        </select>
        <select className="input" value={kind} onChange={(e) => set({ kind: e.target.value || undefined })} aria-label="Kind">
          <option value="">Any kind</option>
          <option value="article">Articles</option>
          <option value="review">Reviews</option>
          <option value="preprint">Preprints</option>
        </select>
        <input
          className="input"
          style={{ width: 92 }}
          type="number"
          placeholder="From year"
          value={yearFrom ?? ''}
          onChange={(e) => set({ from: e.target.value || undefined })}
          aria-label="From year"
        />
        <input
          className="input"
          style={{ width: 92 }}
          type="number"
          placeholder="To year"
          value={yearTo ?? ''}
          onChange={(e) => set({ to: e.target.value || undefined })}
          aria-label="To year"
        />
        {!q ? (
          <select className="input" value={sort} onChange={(e) => set({ sort: e.target.value || undefined })} aria-label="Sort">
            {pdf ? <option value="">Most cited in the wiki first</option> : null}
            <option value={pdf ? 'cited' : ''}>Most cited first</option>
            <option value="year">Newest first</option>
            <option value="title">By title</option>
          </select>
        ) : null}
        <button className="btn" type="button" onClick={() => setShowTags(!showTags)} aria-expanded={showTags}>
          Tags{tags.length ? ` (${tags.length})` : ''}
        </button>
        <button
          className="btn toggle"
          type="button"
          aria-pressed={pdf}
          onClick={() => set({ pdf: pdf ? undefined : 'missing', sort: undefined })}
          title="Only the papers read in full text whose PDF the wiki does not have yet"
        >
          Missing PDFs{missing ? ` (${missing.toLocaleString('en-US')})` : ''}
        </button>
      </div>
      {pdf && pdfs.data ? (
        pdfs.data.filing ? (
          <MissingPdfs wiki={wiki.name} needs={pdfs.data} />
        ) : (
          // (a service started before this filter existed answers without it, and ignores the filter)
          <p className="muted">The litwik service is older than the app. Restart it to use this filter.</p>
        )
      ) : null}
      {showTags ? (
        <div className="taggroups card" style={{ padding: 12 }}>
          {[...groups.entries()].map(([group, items]) => (
            <div className="line" key={group}>
              <span>{group}</span>
              <span className="tags">
                {items.map((t) => (
                  <Tag key={t.tag} tag={t.tag} pressed={tags.includes(t.tag)} onClick={() => toggleTag(t.tag)} />
                ))}
              </span>
            </div>
          ))}
        </div>
      ) : tags.length ? (
        <div className="tags" style={{ margin: '6px 0' }}>
          {tags.map((t) => (
            <Tag key={t} tag={t} pressed onClick={() => toggleTag(t)} />
          ))}
        </div>
      ) : null}

      {list.isError ? <ErrorNote error={list.error} /> : null}
      <IdentifierHits wiki={wiki.name} text={q} />
      <p className="muted" style={{ margin: '12px 0 0' }}>
        {list.data ? (
          <>
            {plural(list.data.total, 'work')}
            {list.data.ranked_by === 'similarity' ? ', closest first' : ''} {list.isFetching ? <span className="spinner" /> : null}
          </>
        ) : (
          <Spinner />
        )}
      </p>
      {list.data && list.data.items.length === 0 ? (
        <Empty>{pdf && !missing ? 'Every paper the wiki has read has its PDF.' : 'No work matches these filters.'}</Empty>
      ) : null}
      {list.data && list.data.items.length > 0 ? (
        <div className="card rows">
          {list.data.items.map((w) => (
            <WorkRow key={w.id} wiki={wiki.name} work={w} extra={w.pdf ? <PdfLinkButtons links={w.pdf.links} /> : undefined} />
          ))}
        </div>
      ) : null}
      {list.data && list.data.items.length < list.data.total ? (
        <p style={{ textAlign: 'center', marginTop: 16 }}>
          <button className="btn" type="button" onClick={() => setShown(shown + PAGE)}>
            Show {Math.min(PAGE, list.data.total - list.data.items.length)} more
          </button>
        </p>
      ) : null}
    </div>
  );
}

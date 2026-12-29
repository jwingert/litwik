import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { List, Map as MapIcon } from 'lucide-react';
import { type JSX, useEffect, useState } from 'react';
import { Link, useOutletContext, useSearchParams } from 'react-router-dom';

import { api, type Stage, type WikiInfo, type WorkFilters } from '../api';
import { Empty, ErrorNote, Spinner, Tag, WorkRow } from '../components/common';
import { IdentifierHits } from '../components/IdentifierHits';
import { ExtensionLink, MissingPdfs, PdfLinkButtons } from '../components/MissingPdfs';
import { WorkMap } from '../components/WorkMap';
import { isRemote, updatedText } from '../lib/layout';
import { plural, splitTag } from '../lib/text';
import { pdfsApi } from '../pdfsApi';
import { updatesApi, updatesKey } from '../updatesApi';

const PAGE = 50;

/** The stages a work can stand at, furthest first, as the Library's status filter names them. */
const STAGE_CHOICES: { value: Stage; label: string }[] = [
  { value: 'wiki', label: 'In the wiki' },
  { value: 'search', label: 'Searchable, not in the wiki' },
  { value: 'fulltext', label: 'Full text on disk, not indexed' },
  { value: 'scope', label: 'Known by abstract only' },
];

/** Every work in scope, ingested or not: filter by tag, year and kind, or rank by closeness to a description.
    "Missing PDFs" keeps the papers read in full text whose PDF the wiki does not have yet, each with the links to
    get it; a PDF that arrives is filed by the service, and its paper leaves the list. "Missing full text" keeps the works
    known by abstract only, most requested first, each with the links to get its PDF for the search. */
export function LibraryView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const [params, setParams] = useSearchParams();
  const remote = isRemote(wiki); // a lab server wiki has no map, identifier lookup or PDF routes
  const q = params.get('q') ?? '';
  const tags = params.getAll('tag');
  const kind = params.get('kind') ?? '';
  const pdfParam = params.get('pdf');
  const pdfMode: 'missing' | 'fulltext' | '' = pdfParam === 'missing' || pdfParam === 'fulltext' ? pdfParam : '';
  const pdf = pdfMode === 'missing';
  const fulltext = pdfMode === 'fulltext';
  // (with "Missing full text" the list is most requested first or most cited first; any other sort reads as the first)
  const sortParam = params.get('sort') ?? '';
  const sort = fulltext && sortParam !== 'cited' ? '' : sortParam;
  const stage = params.get('stage') ?? '';
  const author = params.get('author') ?? '';
  const asMap = !remote && params.get('view') === 'map';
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
  const stages = tagData.data?.counts.stages ?? wiki.works.stages; // (the fresher count, once it has come)
  const hasWiki = wiki.has_wiki !== false; // (a search-only wiki has no wiki stage to filter by)
  const updates = useQuery({ queryKey: updatesKey(wiki.name), queryFn: ({ signal }) => updatesApi.get(wiki.name, signal), staleTime: 30_000, enabled: !remote });
  const updated = remote ? '' : updatedText(updates.data?.history?.find((entry) => entry.state === 'done'));
  // which PDFs are missing, and what the service filed: asked again every few seconds while the filter is on, so a
  // paper leaves the list when its PDF has arrived
  const pdfs = useQuery({
    queryKey: ['pdfs', wiki.name],
    queryFn: ({ signal }) => pdfsApi.needs(wiki.name, signal),
    staleTime: 30_000,
    refetchInterval: pdf ? 8_000 : false,
    enabled: !remote,
  });
  const missing = pdfs.data?.counts.missing ?? 0;
  // what the list and the map are both limited to
  const filters: WorkFilters = {
    q,
    tags,
    kind,
    ...(pdfMode ? { pdf: pdfMode } : {}),
    ...(stage ? { stage } : {}),
    ...(author.trim() ? { author: author.trim() } : {}),
    ...(yearFrom ? { year_from: yearFrom } : {}),
    ...(yearTo ? { year_to: yearTo } : {}),
  };
  const list = useQuery({
    queryKey: ['works', wiki.name, q, tags.join(','), kind, sort, stage, author, yearFrom, yearTo, shown, pdfMode, pdf ? missing : -1],
    queryFn: ({ signal }) => api.works(wiki.name, { ...filters, sort, limit: shown }, signal),
    placeholderData: keepPreviousData,
    enabled: !asMap,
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
        Every work screened into scope.{' '}
        {stages
          ? `${hasWiki ? `${stages.wiki.toLocaleString('en-US')} are in the wiki, ` : ''}${(wiki.papers ?? 0).toLocaleString('en-US')} can be searched in full text`
          : `${wiki.works.ingested} are read in full text`}
        ; the rest are known by title, abstract and tags.
      </p>
      {updated ? (
        <p className="sub">
          <Link to={`/${wiki.name}/manage`}>{updated}</Link>
        </p>
      ) : null}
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
        <select className="input" value={stage} onChange={(e) => set({ stage: e.target.value || undefined })} aria-label="Status">
          <option value="">All works in scope{stages ? ` (${wiki.works.included.toLocaleString('en-US')})` : ''}</option>
          {STAGE_CHOICES.filter((c) => hasWiki || c.value !== 'wiki').map((c) => (
            <option key={c.value} value={c.value}>
              {hasWiki || c.value !== 'search' ? c.label : 'Searchable'}
              {stages ? ` (${stages[c.value].toLocaleString('en-US')})` : ''}
            </option>
          ))}
        </select>
        <select className="input" value={kind} onChange={(e) => set({ kind: e.target.value || undefined })} aria-label="Kind">
          <option value="">Any kind</option>
          <option value="article">Articles</option>
          <option value="review">Reviews</option>
          <option value="preprint">Preprints</option>
        </select>
        <input
          className="input"
          style={{ width: 150 }}
          placeholder="Author"
          value={author}
          onChange={(e) => set({ author: e.target.value || undefined })}
          aria-label="Author"
          title="A name of any author of the work, first to last. A surname is safest: sources write given names differently (Schneider DM, David M. Schneider)."
        />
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
        {!q && !asMap ? (
          <select className="input" value={sort} onChange={(e) => set({ sort: e.target.value || undefined })} aria-label="Sort">
            {pdf ? <option value="">Most cited in the wiki first</option> : null}
            {fulltext ? <option value="">Most requested first</option> : null}
            <option value={pdf || fulltext ? 'cited' : ''}>Most cited first</option>
            {fulltext ? null : <option value="year">Newest first</option>}
            {fulltext ? null : <option value="title">By title</option>}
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
        {remote ? null : (
          <button
            className="btn toggle"
            type="button"
            aria-pressed={fulltext}
            onClick={() => set({ pdf: fulltext ? undefined : 'fulltext', sort: undefined })}
            title="Only the works known by abstract only, most requested first, with the links to get their PDF for the search"
          >
            Missing full text{stages ? ` (${stages.scope.toLocaleString('en-US')})` : ''}
          </button>
        )}
        {remote ? null : (
        <span className="seg" role="group" aria-label="View" style={{ marginLeft: 'auto' }}>
          <button className="btn toggle" type="button" aria-pressed={!asMap} onClick={() => set({ view: undefined })}>
            <List size={14} /> List
          </button>
          <button className="btn toggle" type="button" aria-pressed={asMap} onClick={() => set({ view: 'map' })} title="The works placed by closeness of title and abstract">
            <MapIcon size={14} /> Map
          </button>
        </span>
        )}
      </div>
      {pdf && pdfs.data && !remote ? (
        pdfs.data.filing ? (
          <MissingPdfs wiki={wiki.name} needs={pdfs.data} />
        ) : (
          // (a service started before this filter existed answers without it, and ignores the filter)
          <p className="muted">The litwik service is older than the app. Restart it to use this filter.</p>
        )
      ) : null}
      {fulltext && !remote ? (
        <div className="pdfstrip">
          <div className="pdfstrip__line">
            <span>Open a link, then use the extension's "Save PDF for the search".</span>
            <ExtensionLink url={pdfs.data?.extension.url ?? ''} />
          </div>
        </div>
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

      {asMap ? <WorkMap wiki={wiki.name} filters={filters} hasWiki={hasWiki} /> : null}
      {list.isError ? <ErrorNote error={list.error} /> : null}
      {asMap || remote ? null : <IdentifierHits wiki={wiki.name} text={q} />}
      {asMap ? null : (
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
      )}
      {list.data && list.data.items.length === 0 ? (
        <Empty>{pdf && !missing ? 'Every paper the wiki has read has its PDF.' : 'No work matches these filters.'}</Empty>
      ) : null}
      {list.data && list.data.items.length > 0 ? (
        <div className="card rows">
          {list.data.items.map((w) => (
            <WorkRow
              key={w.id}
              wiki={wiki.name}
              work={w}
              extra={
                w.fulltext ? (
                  <>
                    <PdfLinkButtons links={w.fulltext.links} />
                    {w.fulltext.requests > 0 ? <span className="muted"> requested {w.fulltext.requests.toLocaleString('en-US')}×</span> : null}
                  </>
                ) : w.pdf ? (
                  <PdfLinkButtons links={w.pdf.links} />
                ) : undefined
              }
            />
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

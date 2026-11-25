import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Link, useOutletContext } from 'react-router-dom';

import { api, type WikiInfo } from '../api';
import { ErrorNote, Spinner, Tag } from '../components/common';
import { splitTag } from '../lib/text';

/** One wiki at a glance: what it holds, and ways in. */
export function HomeView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const tags = useQuery({ queryKey: ['tags', wiki.name], queryFn: ({ signal }) => api.workTags(wiki.name, signal) });
  const papers = useQuery({ queryKey: ['papers', wiki.name], queryFn: ({ signal }) => api.papers(wiki.name, signal) });

  const groups = new Map<string, { tag: string; count: number }[]>();
  for (const t of tags.data?.tags ?? []) {
    const group = splitTag(t.tag).group || 'other';
    groups.set(group, [...(groups.get(group) ?? []), t]);
  }

  return (
    <div className="page">
      <h1>{wiki.title}</h1>
      <p className="sub">{wiki.folder}</p>
      <div className="stats">
        <div className="card stat">
          <b>{wiki.works.included.toLocaleString('en-US')}</b>
          <span>works in scope</span>
        </div>
        <div className="card stat">
          <b>{(wiki.papers ?? 0).toLocaleString('en-US')}</b>
          <span>searchable in full text</span>
        </div>
        {wiki.has_wiki === false ? null : (
          <div className="card stat">
            <b>{(wiki.works.stages?.wiki ?? wiki.works.ingested).toLocaleString('en-US')}</b>
            <span>in the wiki</span>
          </div>
        )}
        <div className="card stat">
          <b>{(wiki.passages ?? 0).toLocaleString('en-US')}</b>
          <span>searchable passages</span>
        </div>
        <div className="card stat">
          <b>{wiki.works.candidates.toLocaleString('en-US')}</b>
          <span>candidates screened or waiting</span>
        </div>
      </div>

      {wiki.works.candidates === 0 ? (
        <p className="notice">
          Nothing has been found for this wiki yet. <Link to={`/${wiki.name}/start`}>Set it up and start</Link>.
        </p>
      ) : null}
      <h2 style={{ fontSize: 16 }}>Papers read in full text</h2>
      {papers.isLoading ? <Spinner /> : null}
      {papers.isError ? <ErrorNote error={papers.error} /> : null}
      <div className="card rows">
        {(papers.data ?? []).map((p) => (
          <div className="row" key={p.citekey}>
            <div>
              <Link className="title" to={`/${wiki.name}/paper/${p.citekey}`}>
                {p.title}
              </Link>
              <div className="meta">
                {p.cite} · {p.journal}
              </div>
            </div>
            <div className="side">
              <span className="badge ok">full text</span>
            </div>
          </div>
        ))}
      </div>

      <h2 style={{ fontSize: 16, marginTop: 28 }}>Works in scope, by tag</h2>
      <p className="sub">
        Tags come from the decision model's reading of each title and abstract, replaced by the full text once a paper is
        ingested.
      </p>
      {tags.isLoading ? <Spinner /> : null}
      <div className="taggroups">
        {[...groups.entries()].map(([group, items]) => (
          <div className="line" key={group}>
            <span>{group}</span>
            <span className="tags">
              {items.map((t) => (
                <Link key={t.tag} to={`/${wiki.name}/library?tag=${encodeURIComponent(t.tag)}`} style={{ textDecoration: 'none' }}>
                  <Tag tag={t.tag} /> <span className="muted" style={{ fontSize: 12, marginRight: 6 }}>{t.count.toLocaleString('en-US')}</span>
                </Link>
              ))}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

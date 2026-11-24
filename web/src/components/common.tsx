import type { CSSProperties, JSX, ReactNode } from 'react';
import { Link } from 'react-router-dom';

import type { Work } from '../api';
import { authorsShort, shortCite, splitTag } from '../lib/text';
import { QueueButton } from './QueueButton';

const TAG_COLOR: Record<string, string> = {
  state: 'var(--tag-state)',
  area: 'var(--tag-area)',
  species: 'var(--tag-species)',
  method: 'var(--tag-method)',
  cell: 'var(--tag-cell)',
  mod: 'var(--tag-mod)',
};

export function tagStyle(tag: string): CSSProperties {
  return { '--tag-color': TAG_COLOR[splitTag(tag).group] ?? 'var(--tag-other)' } as CSSProperties;
}

export function Tag({ tag, onClick, pressed }: { tag: string; onClick?: () => void; pressed?: boolean }): JSX.Element {
  const { name } = splitTag(tag);
  if (onClick)
    return (
      <button type="button" className="tag" style={tagStyle(tag)} title={tag} aria-pressed={pressed ?? false} onClick={onClick}>
        {name}
      </button>
    );
  return (
    <span className="tag" style={tagStyle(tag)} title={tag}>
      {name}
    </span>
  );
}

export function Tags({ tags, max }: { tags: string[]; max?: number }): JSX.Element | null {
  if (!tags.length) return null;
  const shown = max ? tags.slice(0, max) : tags;
  return (
    <span className="tags">
      {shown.map((t) => (
        <Tag key={t} tag={t} />
      ))}
      {shown.length < tags.length ? <span className="muted">+{tags.length - shown.length}</span> : null}
    </span>
  );
}

export function Spinner({ label }: { label?: string }): JSX.Element {
  return (
    <span className="muted">
      <span className="spinner" aria-hidden="true" /> {label ?? 'Loading'}
    </span>
  );
}

export function ErrorNote({ error }: { error: unknown }): JSX.Element {
  return <div className="error">{error instanceof Error ? error.message : String(error)}</div>;
}

export function Empty({ children }: { children: ReactNode }): JSX.Element {
  return <div className="empty">{children}</div>;
}

/** Where a work opens: the reader when its text is indexed, its own page otherwise. (A work whose full text is on
    disk but not indexed has a citekey and nothing for the reader to show.) */
export function workPath(wiki: string, work: Pick<Work, 'id' | 'citekey'> & { stage?: string }): string {
  return work.citekey && work.stage !== 'fulltext' ? `/${wiki}/paper/${work.citekey}` : `/${wiki}/work/${encodeURIComponent(work.id)}`;
}

/** How far a work has come: in the wiki, searchable, full text on disk, or known by its title and abstract. */
export function StatusBadge({ work }: { work: Pick<Work, 'status' | 'citekey' | 'stage'> }): JSX.Element {
  if (work.stage === 'wiki') return <span className="badge ok" title="It has a source page, which the topic pages build on">in the wiki</span>;
  if (work.stage === 'search') return <span className="badge ok" title="Its full text is indexed: search finds and quotes it">searchable</span>;
  if (work.stage === 'fulltext') return <span className="badge accent" title="Its full text is on disk, not yet indexed">full text on disk</span>;
  if (work.citekey) return <span className="badge ok">full text</span>;
  if (work.status === 'included') return <span className="badge accent">in scope</span>;
  if (work.status === 'exclude') return <span className="badge">out of scope</span>;
  if (work.status === 'duplicate') return <span className="badge">other record</span>;
  return <span className="badge">not screened</span>;
}

export function ScoreBar({ score }: { score: number }): JSX.Element {
  return (
    <span className="scorebar" title={`similarity ${score.toFixed(2)}`}>
      <i style={{ width: `${Math.max(0, Math.min(1, score)) * 100}%` }} />
    </span>
  );
}

/** A compact work entry for side panels. */
export function WorkMini({ wiki, work }: { wiki: string; work: Work }): JSX.Element {
  return (
    <Link className="mini" to={workPath(wiki, work)}>
      <div className="title">{work.title || '(untitled)'}</div>
      <div className="meta">
        <span>{shortCite(work)}</span>
        {work.venue ? <span>· {work.venue}</span> : null}
        <StatusBadge work={work} />
        {work.score !== undefined ? <ScoreBar score={work.score} /> : null}
      </div>
    </Link>
  );
}

/** A full-width work row for lists. */
export function WorkRow({ wiki, work, extra }: { wiki: string; work: Work; extra?: ReactNode }): JSX.Element {
  return (
    <div className="row">
      <div>
        <Link className="title" to={workPath(wiki, work)}>
          {work.title || '(untitled)'}
        </Link>
        <div className="meta">
          {shortCite(work)}
          {authorsShort(work) ? ` · ${authorsShort(work)}` : ''}
          {work.venue ? ` · ${work.venue}` : ''}
          {work.type && work.type !== 'article' ? ` · ${work.type}` : ''}
        </div>
        <div style={{ marginTop: 5 }}>
          <Tags tags={work.tags} max={9} />
        </div>
        {extra ? <div style={{ marginTop: 7 }}>{extra}</div> : null}
      </div>
      <div className="side">
        <StatusBadge work={work} />
        <QueueButton wiki={wiki} work={work} />
        {work.score !== undefined ? <ScoreBar score={work.score} /> : null}
        {work.cited_by ? <span>{work.cited_by.toLocaleString('en-US')} citations</span> : null}
      </div>
    </div>
  );
}

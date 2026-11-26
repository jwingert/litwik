import { useQuery } from '@tanstack/react-query';
import { Copy, ExternalLink, Quote } from 'lucide-react';
import { type JSX, useEffect, useMemo, useState } from 'react';
import { Link, useOutletContext, useParams, useSearchParams } from 'react-router-dom';

import { api, type Paper, type Passage, type WikiInfo } from '../api';
import { ErrorNote, Spinner } from '../components/common';
import { RelatedPanel } from '../components/RelatedPanel';
import { Splitter } from '../components/Splitter';
import { WikiPage } from '../components/WikiPage';
import { authorLine, figureLabel, listField, ownAndLeftOut, plural, sections } from '../lib/text';
import { LINK_ORDER, pdfsApi } from '../pdfsApi';

type Tab = 'text' | 'figures' | 'pdf' | 'page';

/** The reader: one paper's parsed text and figures, its PDF and wiki page, beside the works related to it. */
export function PaperView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const { citekey = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const target = params.get('p') ?? '';
  const tab = (params.get('tab') as Tab | null) ?? 'text';
  const [figure, setFigure] = useState<string | null>(null);

  const paper = useQuery({ queryKey: ['paper', wiki.name, citekey], queryFn: ({ signal }) => api.paper(wiki.name, citekey, signal) });
  const passages = useQuery({
    queryKey: ['passages', wiki.name, citekey],
    queryFn: ({ signal }) => api.passages(wiki.name, citekey, signal),
  });

  const setTab = (next: Tab): void => {
    const p = new URLSearchParams(params);
    if (next === 'text') p.delete('tab');
    else p.set('tab', next);
    setParams(p, { replace: true });
  };

  // Bring the passage a link points at into view, once both the paper and its passages are on the page.
  const ready = paper.data !== undefined && passages.data !== undefined;
  useEffect(() => {
    if (!target || !ready) return;
    const el = document.getElementById(target);
    if (el) el.scrollIntoView({ block: 'center' });
  }, [target, ready, tab]);

  const byPid = useMemo(() => new Map((passages.data ?? []).map((p) => [p.pid, p])), [passages.data]);
  const figures = (passages.data ?? []).filter((p) => p.kind === 'figure' || p.kind === 'table');

  if (paper.isLoading) return <div className="page"><Spinner /></div>;
  if (paper.isError || !paper.data) return <div className="page"><ErrorNote error={paper.error ?? 'No such paper'} /></div>;
  const p = paper.data;

  return (
    <div className="reader">
      <div className="reader__main">
        <PaperHead wiki={wiki.name} citekey={citekey} paper={p} tab={tab} setTab={setTab} nFigures={figures.length} />
        {passages.isLoading ? <div className="article"><Spinner /></div> : null}
        {passages.isError ? <div className="article"><ErrorNote error={passages.error} /></div> : null}
        {tab === 'text' && passages.data ? (
          <Article wiki={wiki.name} passages={passages.data} target={target} cite={p.cite} onFigure={setFigure} />
        ) : null}
        {tab === 'figures' ? (
          <div className="article">
            {figures.length === 0 ? <p className="muted">No figure legends were parsed for this paper.</p> : null}
            {figures.map((f) => (
              <FigureCard key={f.pid} wiki={wiki.name} figure={f} target={f.pid === target} onOpen={() => setFigure(f.pid)} />
            ))}
          </div>
        ) : null}
        {tab === 'pdf' && p.pdf ? (
          <iframe className="pdfframe" style={{ height: 'calc(100vh - 230px)' }} title={`PDF of ${p.cite}`} src={api.pdf(wiki.name, citekey)} />
        ) : null}
        {tab === 'page' ? <WikiPage wiki={wiki.name} slug={citekey} /> : null}
      </div>
      <Splitter pane="reader" side="right" label="Width of the side panel" />
      <RelatedPanel wiki={wiki.name} workId={p.work} citekey={citekey} />
      {figure && byPid.get(figure) ? (
        <Lightbox wiki={wiki.name} figure={byPid.get(figure) as Passage} onClose={() => setFigure(null)} />
      ) : null}
    </div>
  );
}

function PaperHead({
  wiki,
  citekey,
  paper: p,
  tab,
  setTab,
  nFigures,
}: {
  wiki: string;
  citekey: string;
  paper: Paper;
  tab: Tab;
  setTab: (t: Tab) => void;
  nFigures: number;
}): JSX.Element {
  const facts = [...listField(p.species), ...listField(p.areas), ...listField(p.state_variables)];
  return (
    <header className="paperhead">
      <h1>{p.title}</h1>
      <div className="authors">{authorLine(p.authors)}</div>
      <div className="facts">
        <span>
          <i>{p.journal}</i> {p.year}
        </span>
        {p.doi ? (
          <a href={`https://doi.org/${p.doi}`} target="_blank" rel="noreferrer">
            {p.doi} <ExternalLink size={12} />
          </a>
        ) : null}
        <span className={`badge ${p.evidence_basis === 'full-text' ? 'ok' : 'warn'}`}>{p.evidence_basis || 'basis unknown'}</span>
        {facts.slice(0, 8).map((f) => (
          <span className="badge" key={f}>
            {f}
          </span>
        ))}
      </div>
      {p.pdf ? null : <GetPdf wiki={wiki} citekey={citekey} />}
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'text'} onClick={() => setTab('text')}>
          Text
        </button>
        <button type="button" role="tab" aria-selected={tab === 'figures'} onClick={() => setTab('figures')}>
          Figures<span className="n">{nFigures}</span>
        </button>
        {p.pdf ? (
          <button type="button" role="tab" aria-selected={tab === 'pdf'} onClick={() => setTab('pdf')}>
            PDF
          </button>
        ) : null}
        <button type="button" role="tab" aria-selected={tab === 'page'} onClick={() => setTab('page')}>
          Wiki page
        </button>
      </div>
    </header>
  );
}

/** A paper without its PDF on disk: where to get it (its publisher first), or that it is in raw/inbox, being filed. */
function GetPdf({ wiki, citekey }: { wiki: string; citekey: string }): JSX.Element | null {
  const need = useQuery({ queryKey: ['pdf', wiki, citekey], queryFn: ({ signal }) => pdfsApi.one(wiki, citekey, signal), retry: false });
  const n = need.data;
  if (!n || n.status === 'filed') return null;
  return (
    <div className="facts" style={{ marginTop: 6 }}>
      {n.status === 'waiting' ? (
        <span className="badge ok">PDF in raw/inbox/{n.want}, being filed</span>
      ) : n.status === 'extract' ? (
        <span className="badge accent">PDF filed; its figures are still to extract</span>
      ) : (
        <>
          <span className="badge warn">No PDF yet{n.figures === 'none' ? ', so no figure images' : ''}</span>
          {LINK_ORDER.filter((l) => n.links[l.key]).map((l) => (
            <a key={l.key} href={n.links[l.key]} target="_blank" rel="noreferrer" title={l.title}>
              {l.label} <ExternalLink size={12} />
            </a>
          ))}
          <Link to={`/${wiki}/library?pdf=missing`} className="muted" title="Every paper whose PDF is missing, and the browser extension">
            then save it with the litwik extension
          </Link>
        </>
      )}
    </div>
  );
}

function Article({
  wiki,
  passages,
  target,
  cite,
  onFigure,
}: {
  wiki: string;
  passages: Passage[];
  target: string;
  cite: string;
  onFigure: (pid: string) => void;
}): JSX.Element {
  // what the search leaves out of a paper's file (its peer review, its back matter) is shown after the paper's own
  // text, closed, and said to be so; a link by ID that leads into it opens it
  const { own, leftOut } = ownAndLeftOut(passages);
  const abstract = own.filter((p) => p.kind === 'abstract');
  const body = sections(own.filter((p) => p.kind !== 'abstract' && p.kind !== 'figure' && p.kind !== 'table'));
  return (
    <article className="article">
      {abstract.length ? (
        <div className="abstract">
          {abstract.map((p) => (
            <PassageBlock key={p.pid} wiki={wiki} passage={p} target={p.pid === target} cite={cite} onFigure={onFigure} />
          ))}
        </div>
      ) : null}
      {body.map((s, i) => {
        const Heading = s.level <= 1 ? 'h2' : s.level === 2 ? 'h3' : 'h4';
        return (
          <section key={`${i}-${s.title}`}>
            {s.title ? <Heading>{s.title}</Heading> : null}
            {s.passages.map((p) => (
              <PassageBlock key={p.pid} wiki={wiki} passage={p} target={p.pid === target} cite={cite} onFigure={onFigure} />
            ))}
          </section>
        );
      })}
      {leftOut.map((group) => (
        <details key={group.kind} className="leftout" open={group.passages.some((p) => p.pid === target) || undefined}>
          <summary>
            {group.title}: {plural(group.passages.length, 'passage')}, not searched
          </summary>
          {sections(group.passages).map((s, i) => (
            <section key={`${i}-${s.title}`}>
              {s.title ? <h4>{s.title}</h4> : null}
              {s.passages.map((p) => (
                <PassageBlock key={p.pid} wiki={wiki} passage={p} target={p.pid === target} cite={cite} onFigure={onFigure} />
              ))}
            </section>
          ))}
        </details>
      ))}
    </article>
  );
}

function PassageBlock({
  passage: p,
  target,
  cite,
  onFigure,
}: {
  wiki: string;
  passage: Passage;
  target: boolean;
  cite: string;
  onFigure: (pid: string) => void;
}): JSX.Element {
  const [copied, setCopied] = useState('');
  const copy = (what: string, text: string): void => {
    void navigator.clipboard.writeText(text).then(() => {
      setCopied(what);
      window.setTimeout(() => setCopied(''), 1200);
    });
  };
  return (
    <div className={`passage${target ? ' target' : ''}`} id={p.pid}>
      <p>{p.text}</p>
      {p.figures.length ? (
        <div className="figs">
          {p.figures.map((f) => (
            <button key={f} type="button" className="btn small" onClick={() => onFigure(f)}>
              {figureLabel(f)}
            </button>
          ))}
        </div>
      ) : null}
      <div className="tools">
        <button type="button" className="btn small" title="Copy the passage ID" onClick={() => copy('id', p.pid)}>
          <Copy size={12} /> {copied === 'id' ? 'Copied' : p.pid.split('#')[1]}
        </button>
        <button
          type="button"
          className="btn small"
          title="Copy the passage as a quotation with its source"
          onClick={() => copy('quote', `"${p.text}" (${cite}; ${p.pid})`)}
        >
          <Quote size={12} /> {copied === 'quote' ? 'Copied' : 'Quote'}
        </button>
      </div>
    </div>
  );
}

function FigureCard({ wiki, figure: f, target, onOpen }: { wiki: string; figure: Passage; target: boolean; onOpen: () => void }): JSX.Element {
  return (
    <figure className={`card figure${target ? ' passage target' : ''}`} id={f.pid} style={{ margin: '22px 0' }}>
      {f.has_image ? <img src={api.figureImage(wiki, f.pid, 1400)} alt={f.label || figureLabel(f.pid)} loading="lazy" onClick={onOpen} /> : null}
      <figcaption>
        <b>{f.label || figureLabel(f.pid)}</b>
        {f.has_image ? '' : ' (no image on disk)'}
        <br />
        {f.text}
      </figcaption>
    </figure>
  );
}

function Lightbox({ wiki, figure: f, onClose }: { wiki: string; figure: Passage; onClose: () => void }): JSX.Element {
  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="lightbox" role="dialog" aria-label={f.label || figureLabel(f.pid)} onClick={onClose}>
      <div className="img">
        {f.has_image ? (
          <img src={api.figureImage(wiki, f.pid)} alt={f.label || figureLabel(f.pid)} onClick={(e) => e.stopPropagation()} />
        ) : (
          <p style={{ color: '#fff' }}>No image on disk for this figure.</p>
        )}
      </div>
      <div className="cap" onClick={(e) => e.stopPropagation()}>
        <p style={{ marginTop: 0 }}>
          <b>{f.label || figureLabel(f.pid)}</b>{' '}
          <button type="button" className="btn small" style={{ float: 'right' }} onClick={onClose}>
            Close
          </button>
        </p>
        <p>{f.text}</p>
        <p className="muted" style={{ fontFamily: 'var(--font-ui)', fontSize: 12.5 }}>
          {f.pid}
        </p>
      </div>
    </div>
  );
}

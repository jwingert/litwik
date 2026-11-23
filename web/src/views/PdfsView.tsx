import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ExternalLink, FileDown, FolderInput, Inbox } from 'lucide-react';
import { type JSX, useState } from 'react';
import { Link, useOutletContext } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { Empty, ErrorNote, Spinner } from '../components/common';
import { plural } from '../lib/text';
import { type Filing, LINK_ORDER, type PdfNeed, pdfsApi } from '../pdfsApi';

/** The papers whose PDF the wiki still needs, most cited by the topic pages first, each with links to get it. */
export function PdfsView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const queryClient = useQueryClient();
  const [noFigures, setNoFigures] = useState(false);
  const [filing, setFiling] = useState<'idle' | 'running'>('idle');
  const [filed, setFiled] = useState<Filing | null>(null);
  const [fileError, setFileError] = useState<unknown>(null);
  const fileWaiting = async (): Promise<void> => {
    setFiling('running');
    setFileError(null);
    try {
      setFiled(await pdfsApi.file(wiki.name));
    } catch (error) {
      setFileError(error);
    } finally {
      setFiling('idle');
      await queryClient.invalidateQueries({ queryKey: ['pdfs', wiki.name] });
      await queryClient.invalidateQueries({ queryKey: ['pdf', wiki.name] });
    }
  };
  // a PDF saved with the extension shows up here as waiting: look again every few seconds while the view is open
  const needs = useQuery({ queryKey: ['pdfs', wiki.name], queryFn: ({ signal }) => pdfsApi.needs(wiki.name, signal), refetchInterval: 8_000 });

  if (needs.isLoading) return <div className="page"><Spinner /></div>;
  if (needs.isError || !needs.data) return <div className="page"><ErrorNote error={needs.error ?? 'No answer'} /></div>;
  const { counts, items, inbox_other: other, others_waiting: alsoWaiting = [], inbox_unmatched: unmatched = [] } = needs.data;
  const toGet = items.filter((p) => p.status === 'missing'); // ranked: their number stays when the filter hides some
  const missing = toGet.filter((p) => !noFigures || p.figures !== 'images');
  const waiting = items.filter((p) => p.status === 'waiting');
  const extract = items.filter((p) => p.status === 'extract');
  const toFile = waiting.length + alsoWaiting.filter((o) => o.kind !== 'published').length;

  return (
    <div className="page">
      <h1>PDFs to get</h1>
      <p className="sub">
        {plural(counts.missing, 'paper')} of {counts.sources} have no PDF yet, most cited by the topic pages first. Most have
        full text but no figure images, because their publishers refuse scripts; the PDF brings the figures.
      </p>
      <div className="callout callout--note" style={{ marginTop: 0 }}>
        <div className="callout__title">How to save one</div>
        <p>
          Open a paper at its publisher with your own access, then click the <b>litwik</b> button in Chrome and{' '}
          <b>Save PDF to wiki</b>. It saves the PDF as <code>raw/inbox/&lt;citekey&gt;.pdf</code>, and the paper moves to “Waiting”
          below. If the page has no PDF you can reach, open the PDF itself in the tab and click Save there. The extension is in
          the litwik repo’s <code>extension/</code> folder (its README says how to load it); you can also drop a PDF in{' '}
          <code>raw/inbox/</code> by hand, under any name: the wiki reads which paper it is from the DOI or title it prints.{' '}
          <b>File</b> then moves waiting PDFs to <code>raw/papers/</code> and makes their figure
          images; the paper’s re-read against its figures is the wiki session’s “process inbox”.
        </p>
      </div>

      {waiting.length || alsoWaiting.length ? (
        <>
          <div className="filters" style={{ marginTop: 22, alignItems: 'center' }}>
            <h2 style={{ fontSize: 16, margin: 0, flex: 1 }}>
              <Inbox size={15} /> Waiting in raw/inbox ({waiting.length + alsoWaiting.length})
            </h2>
            {toFile ? (
              <button
                type="button"
                className="btn primary"
                disabled={filing === 'running'}
                onClick={() => void fileWaiting()}
                title="Move each waiting PDF to raw/papers, make its figure images from the pages that hold them, raise its page's figures: value and update the checklist; supplements and preprints are filed under their own names. Nothing is overwritten; the agent's re-read of each paper comes after."
              >
                <FolderInput size={15} /> {filing === 'running' ? 'Filing…' : `File ${toFile === 1 ? 'it' : `these ${toFile}`}`}
              </button>
            ) : null}
          </div>
          {waiting.length ? (
            <div className="card rows">
              {waiting.map((p) => (
                <NeedRow key={p.citekey} wiki={wiki.name} paper={p} />
              ))}
            </div>
          ) : null}
          {alsoWaiting.map((o) => (
            <p key={o.file} className="muted" style={{ margin: '6px 0' }}>
              <span className="badge ok">raw/inbox/{o.file}</span>{' '}
              {o.kind === 'supplement'
                ? `a supplement of ${o.cite}`
                : o.kind === 'preprint'
                  ? `the preprint of ${o.cite}, whose page reads the published version: filed as its preprint`
                  : `the published PDF of ${o.cite}, whose page reads its preprint: the page's upgrade is the agent's (“process inbox”)`}
              {o.identified ? ` (known by ${o.identified})` : ''}
            </p>
          ))}
        </>
      ) : null}
      {fileError ? <ErrorNote error={fileError} /> : null}
      {filed ? <FilingResult result={filed} onClose={() => setFiled(null)} /> : null}

      <div className="filters" style={{ marginTop: 22, alignItems: 'center' }}>
        <h2 style={{ fontSize: 16, margin: 0, flex: 1 }}>
          <FileDown size={15} /> To get ({missing.length})
        </h2>
        <label className="muted" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
          <input type="checkbox" checked={noFigures} onChange={(e) => setNoFigures(e.target.checked)} />
          Only papers without figure images
        </label>
      </div>
      {missing.length ? (
        <div className="card rows">
          {missing.map((p) => (
            <NeedRow key={p.citekey} wiki={wiki.name} paper={p} rank={toGet.indexOf(p) + 1} />
          ))}
        </div>
      ) : (
        <Empty>{counts.missing ? 'Every paper left has its figures as images.' : 'Every paper of the wiki has its PDF.'}</Empty>
      )}

      {extract.length ? (
        <>
          <h2 style={{ fontSize: 16, marginTop: 22 }}>Filed, figures still to extract ({extract.length})</h2>
          <p className="muted">These PDFs are in raw/papers, but their pages still say figures: {extract[0]?.figures}. “process inbox” extracts them.</p>
          <div className="card rows">
            {extract.map((p) => (
              <NeedRow key={p.citekey} wiki={wiki.name} paper={p} />
            ))}
          </div>
        </>
      ) : null}

      {unmatched.length ? (
        <>
          <h2 style={{ fontSize: 16, marginTop: 22 }}>In raw/inbox for no paper ({unmatched.length})</h2>
          {unmatched.map((u) => (
            <p key={u.file} className="muted" style={{ margin: '6px 0' }}>
              <span className="badge warn">raw/inbox/{u.file}</span> {u.why}. File leaves it there.
            </p>
          ))}
        </>
      ) : null}
      {other.length ? (
        <p className="muted" style={{ marginTop: 18 }}>
          Other files in raw/inbox, not PDFs: {other.join(', ')}. “process inbox” reads them.
        </p>
      ) : null}
    </div>
  );
}

/** What the last filing did: each PDF filed with its figures, and each left in the inbox with the reason. */
function FilingResult({ result, onClose }: { result: Filing; onClose: () => void }): JSX.Element {
  return (
    <div className="callout callout--note" style={{ marginTop: 12 }}>
      <div className="callout__title" style={{ display: 'flex', justifyContent: 'space-between' }}>
        <span>
          Filed {plural(result.filed.length, 'PDF')}
          {result.not_filed.length ? `; ${plural(result.not_filed.length, 'PDF')} left in raw/inbox` : ''}
        </span>
        <button type="button" className="btn small" onClick={onClose}>
          Close
        </button>
      </div>
      {result.filed.map((r) => {
        const made = r.figures.filter((f) => f.made).length;
        const missing = r.figures.filter((f) => f.missing);
        return (
          <p key={r.inbox} style={{ margin: '6px 0' }}>
            <b>{r.cite}</b>
            {r.kind === 'supplement' ? ' (a supplement)' : r.kind === 'preprint' ? ' (its preprint)' : ''}: {r.file}
            {r.kind === 'supplement' ? '' : `, ${made ? plural(made, 'figure image') : 'no new figure images'} made`}
            {missing.length ? `, ${missing.length} not found (${missing.map((f) => f.label).join(', ')})` : ''}; {r.figures_value}.
            {r.error ? ` Stopped part way: ${r.error}.` : ''}
          </p>
        );
      })}
      {result.not_filed.map((r) => (
        <p key={r.inbox} style={{ margin: '6px 0' }}>
          <b>{r.cite}</b>: {r.inbox} stays in raw/inbox: {r.why}.
        </p>
      ))}
      {result.filed.length ? (
        <p className="muted" style={{ margin: '6px 0 0' }}>
          Each paper still needs its re-read against the figures (“process inbox”).
          {result.report ? ` The run's report: ${result.report}` : ''}
          {result.logged ? '; an entry was added to log.md.' : ''}
        </p>
      ) : null}
    </div>
  );
}

function NeedRow({ wiki, paper: p, rank }: { wiki: string; paper: PdfNeed; rank?: number }): JSX.Element {
  const cited = p.citations
    ? `cited ${plural(p.citations, 'time')} on ${plural(p.cited_on.length, 'topic page')}`
    : 'not cited on topic pages';
  return (
    <div className="row">
      <div>
        <Link className="title" to={`/${wiki}/paper/${encodeURIComponent(p.citekey)}`}>
          {rank ? <span className="muted">{rank}. </span> : null}
          {p.title || p.citekey}
        </Link>
        <div className="meta">
          {p.cite}
          {p.journal ? (
            <>
              , <i>{p.journal}</i>
            </>
          ) : null}{' '}
          · <span title={p.cited_on.join(', ')}>{cited}</span>
        </div>
        <div className="meta" style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 4 }}>
          {p.status === 'waiting' ? (
            <span className="badge ok" title={p.identified ? `Known by ${p.identified}; File moves it to raw/papers/${p.want}` : undefined}>
              raw/inbox/{p.waiting_file ?? p.want}
            </span>
          ) : null}
          {p.status === 'waiting' && p.identified ? <span className="badge">known by {p.identified}</span> : null}
          {p.status === 'extract' ? <span className="badge accent">PDF filed, figures to extract</span> : null}
          {p.status === 'missing' ? (
            p.figures === 'images' ? (
              <span className="badge">figure images filed</span>
            ) : (
              <span className="badge warn">no figure images</span>
            )
          ) : null}
          {p.preprint_pdf ? <span className="badge">preprint PDF filed</span> : null}
          {p.note ? <span className="badge">{p.note}</span> : null}
        </div>
      </div>
      {p.status === 'missing' ? (
        <div className="side" style={{ flexDirection: 'row', alignItems: 'flex-start', gap: 6 }}>
          {LINK_ORDER.filter((l) => p.links[l.key]).map((l) => (
            <a key={l.key} className="btn small" href={p.links[l.key]} target="_blank" rel="noreferrer" title={l.title}>
              {l.label} <ExternalLink size={12} />
            </a>
          ))}
        </div>
      ) : (
        <div className="side" />
      )}
    </div>
  );
}

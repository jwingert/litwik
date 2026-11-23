import { Check, ExternalLink, Puzzle } from 'lucide-react';
import { type JSX, useState } from 'react';
import { Link } from 'react-router-dom';

import { plural } from '../lib/text';
import { LINK_ORDER, type PdfLinks, type PdfNeeds } from '../pdfsApi';

/** Where to get one paper's PDF: its publisher first, then an open copy, then PMC. */
export function PdfLinkButtons({ links }: { links: PdfLinks }): JSX.Element {
  return (
    <span className="pdflinks">
      {LINK_ORDER.filter((l) => links[l.key]).map((l) => (
        <a key={l.key} className="btn small" href={links[l.key]} target="_blank" rel="noreferrer" title={l.title}>
          {l.label} <ExternalLink size={12} />
        </a>
      ))}
    </span>
  );
}

/** The way to the browser extension: a link to its page, where getting and installing it is described. While it
    has no page, a hint instead: the folder to load it from, copied with a click. */
function ExtensionLink({ url, folder }: { url: string; folder: string }): JSX.Element | null {
  const [copied, setCopied] = useState(false);
  if (url) {
    return (
      <a className="btn small" href={url} target="_blank" rel="noreferrer" title="The litwik browser extension: where to get it, and how to install it">
        <Puzzle size={13} /> Extension <ExternalLink size={11} />
      </a>
    );
  }
  if (!folder) return null;
  const copy = (): void => {
    void navigator.clipboard.writeText(folder).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <button
      type="button"
      className="btn small"
      onClick={copy}
      title={`The litwik browser extension: at chrome://extensions, click Load unpacked and choose ${folder}. A click here copies that path.`}
    >
      {copied ? <Check size={13} /> : <Puzzle size={13} />} {copied ? 'Path copied' : 'Extension'}
    </button>
  );
}

/** Under the Library's filters while "Missing PDFs" is on: how a PDF gets in, what was filed lately, and what lies
    in the inbox that could not be filed. */
export function MissingPdfs({ wiki, needs }: { wiki: string; needs: PdfNeeds }): JSX.Element {
  const { filing, extension, counts } = needs;
  const left = new Map<string, string>();
  for (const u of needs.inbox_unmatched) left.set(u.file, u.why);
  for (const o of needs.others_waiting) {
    if (o.kind === 'published') left.set(o.file, `it is the published PDF of ${o.cite}, whose page reads its preprint: the wiki session upgrades the page`);
  }
  for (const l of filing.left ?? []) left.set(l.file, l.why || 'it could not be filed');
  const recent = (filing.recent ?? []).slice(0, 4);

  return (
    <div className="pdfstrip">
      <div className="pdfstrip__line">
        <span>
          {filing.on
            ? 'A PDF saved with the litwik button in Chrome, or dropped in raw/inbox, is filed by itself.'
            : filing.elsewhere
              ? "Another litwik service on this computer is filing this wiki's inbox."
              : 'PDFs in raw/inbox are not being filed: this service was started without filing.'}
        </span>
        <ExtensionLink url={extension.url} folder={extension.folder} />
      </div>
      {counts.waiting ? <div className="pdfstrip__line">Filing {plural(counts.waiting, 'PDF')}…</div> : null}
      {recent.length ? (
        <div className="pdfstrip__line">
          <span>
            Filed:{' '}
            {recent.map((r, i) => (
              <span key={`${r.citekey}-${r.file}`}>
                {i ? ', ' : ''}
                <Link to={`/${wiki}/paper/${encodeURIComponent(r.citekey)}`}>{r.cite}</Link>
                {r.kind === 'supplement' ? ' (supplement)' : r.kind === 'preprint' ? ' (preprint)' : r.figures ? ` (${plural(r.figures, 'figure image')})` : ''}
              </span>
            ))}
          </span>
        </div>
      ) : null}
      {[...left.entries()].map(([file, why]) => (
        <div key={file} className="pdfstrip__line">
          <span>
            <span className="badge warn">raw/inbox/{file}</span> not filed: {why}.
          </span>
        </div>
      ))}
      {filing.error ? <div className="pdfstrip__line">The last look at the inbox failed: {filing.error}</div> : null}
    </div>
  );
}

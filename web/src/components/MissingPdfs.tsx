import { Check, Copy, Download, ExternalLink, Puzzle } from 'lucide-react';
import { type JSX, useState } from 'react';
import { Link } from 'react-router-dom';

import { plural } from '../lib/text';
import { EXTENSION_ZIP, LINK_ORDER, type PdfLinks, type PdfNeeds } from '../pdfsApi';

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

/** How to put the extension into the browser: three steps, the folder to choose, and the same folder as a download. */
function ExtensionHelp({ folder, used }: { folder: string; used: boolean }): JSX.Element {
  const [copied, setCopied] = useState(false);
  const copy = (): void => {
    void navigator.clipboard.writeText(folder).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <details className="exthelp">
      <summary className="btn small">
        <Puzzle size={13} /> {used ? 'Browser extension' : 'Install the browser extension'}
      </summary>
      <div className="exthelp__body card">
        <ol>
          <li>
            In Chrome, open <code>chrome://extensions</code> and turn on <b>Developer mode</b>.
          </li>
          <li>
            Click <b>Load unpacked</b> and choose{' '}
            {folder ? (
              <>
                <code>{folder}</code>{' '}
                <button type="button" className="btn small" onClick={copy} title="Copy the folder's path">
                  {copied ? <Check size={12} /> : <Copy size={12} />} {copied ? 'Copied' : 'Copy'}
                </button>
              </>
            ) : (
              'the folder you unpacked the download into'
            )}
            .
          </li>
          <li>
            Pin <b>litwik: save PDF to wiki</b> to the toolbar.
          </li>
        </ol>
        <a className="btn small" href={EXTENSION_ZIP} download>
          <Download size={12} /> Download it as a .zip
        </a>
      </div>
    </details>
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
            ? 'Open a paper and click the litwik button in Chrome: its PDF is filed here by itself. A PDF dropped in raw/inbox is filed too.'
            : filing.elsewhere
              ? "Another litwik service on this computer is filing this wiki's inbox."
              : 'PDFs in raw/inbox are not being filed: this service was started without filing.'}
        </span>
        <ExtensionHelp folder={extension.folder} used={extension.used} />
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

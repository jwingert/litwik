// litwik: save PDF to wiki. The popup: what this tab is, which paper of your wikis it is, and the Save button.
// It reads this one tab only when you open the popup (Chrome's activeTab), and saves only when you click Save.

const DEFAULT_SERVICE = 'http://127.0.0.1:8765';
const LOCAL = /^http:\/\/(127\.0\.0\.1|localhost)(:\d{1,5})?$/;
const DOI = /10\.\d{4,9}\/[^\s"'<>]+/;

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'class') node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child !== null && child !== undefined) node.append(child);
  return node;
}

async function serviceUrl() {
  const { service } = await chrome.storage.local.get('service');
  return LOCAL.test(service ?? '') ? service : DEFAULT_SERVICE;
}

// Runs inside the tab: the DOI and PDF link a publisher's page declares (the citation_* tags Google Scholar reads),
// or that the tab is itself a PDF. Must stay self-contained.
function inspectPage() {
  const values = (names) => {
    const out = [];
    for (const name of names) {
      for (const meta of document.querySelectorAll(`meta[name="${name}" i], meta[property="${name}" i]`)) {
        const v = (meta.getAttribute('content') || '').trim();
        if (v) out.push(v);
      }
    }
    return out;
  };
  const doiPattern = /10\.\d{4,9}\/[^\s"'<>]+/;
  const doi = values(['citation_doi', 'prism.doi', 'bepress_citation_doi', 'dc.identifier', 'dc.identifier.doi'])
    .map((v) => (decodeURIComponent(v).match(doiPattern) || [''])[0])
    .find(Boolean) || '';
  let pdfUrl = values(['citation_pdf_url', 'bepress_citation_pdf_url', 'eprints.document_url'])[0] || '';
  if (!pdfUrl) {
    const link = document.querySelector('link[rel="alternate"][type="application/pdf"][href]');
    pdfUrl = link ? link.getAttribute('href') : '';
  }
  try {
    pdfUrl = pdfUrl ? new URL(pdfUrl, location.href).href : '';
  } catch {
    pdfUrl = '';
  }
  return {
    isPdf: document.contentType === 'application/pdf',
    doi,
    pdfUrl,
    title: values(['citation_title', 'dc.title', 'og:title'])[0] || document.title || '',
  };
}

function doiInUrl(url) {
  try {
    return (decodeURIComponent(new URL(url).pathname + new URL(url).search).match(DOI) || [''])[0].replace(/[?#&].*$/, '');
  } catch {
    return '';
  }
}

function hint(text) {
  $('hint').hidden = !text;
  $('hint').textContent = text || '';
}

function showResult(result) {
  const box = $('result');
  box.replaceChildren();
  box.className = result.busy ? 'busy' : result.ok ? 'ok' : 'bad';
  if (result.busy) {
    box.append(result.busy);
    return;
  }
  if (result.ok) {
    for (const s of result.saved ?? []) {
      const mb = (s.bytes / 1024 / 1024).toFixed(1);
      const what = s.kind === 'supplement' ? `a supplement of ${s.cite}` : s.cite;
      box.append(el('div', {}, `Saved ${what} to ${s.path} (${mb} MB${s.pages ? `, ${s.pages} pages` : ''}) in ${s.wiki}. `));
    }
    box.append(el('div', {}, 'The app lists it as waiting. To file it, say “process inbox”.'));
    for (const s of result.skipped ?? []) box.append(el('div', { class: 'small' }, `${s.cite} (${s.wiki}): ${s.reason}.`));
  } else {
    box.append(el('div', {}, result.error || `The save failed (HTTP ${result.status ?? '?'}).`));
    for (const r of result.related ?? []) {
      const open = el('a', { href: r.wanted_link, target: '_blank', rel: 'noreferrer' }, 'Open the version the wiki wants');
      box.append(el('div', { class: 'small' }, open));
    }
  }
  if (result.warnings?.length) box.append(el('ul', {}, ...result.warnings.map((w) => el('li', {}, w))));
}

function paperCard(m) {
  const cited = m.citations ? `cited ${m.citations} times on ${m.cited_on.length} topic page${m.cited_on.length === 1 ? '' : 's'}` : 'not cited on topic pages yet';
  const state =
    m.status === 'missing'
      ? el('span', { class: 'state need' }, m.figures === 'none' ? 'No PDF yet, so no figure images' : 'No PDF yet')
      : m.status === 'waiting'
        ? el('span', { class: 'state done' }, `Already waiting in raw/inbox/${m.want}`)
        : el('span', { class: 'state done' }, `Already filed as raw/papers/${m.want}`);
  return el(
    'div',
    { class: 'paper' },
    el('div', { class: 'title' }, m.title || m.citekey),
    el('div', { class: 'meta' }, `${m.cite}${m.journal ? `, ${m.journal}` : ''} · ${m.wiki_title || m.wiki} · ${cited}`),
    state,
  );
}

async function main() {
  const service = await serviceUrl();
  $('service').value = service;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id || !/^https?:/.test(tab.url ?? '')) {
    $('tab').textContent = 'This tab is not a web page. Open a paper’s page or its PDF, then click the extension.';
    return;
  }

  let page = null;
  try {
    const [run] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: inspectPage });
    page = run?.result ?? null;
  } catch {
    page = null; // Chrome's PDF viewer and some pages refuse scripts: judge by the address
  }
  const looksPdf = page ? page.isPdf : /\.pdf($|[?#])|\/pdf(direct)?\/|showpdf|pdfft/i.test(tab.url);
  const doi = page?.doi || doiInUrl(tab.url);
  const pdfUrl = looksPdf ? tab.url : page?.pdfUrl || '';
  const host = new URL(tab.url).host;
  $('tab').textContent = looksPdf ? `A PDF on ${host}` : `${page?.title || tab.title || 'A page'} (${host})`;

  const last = (await chrome.storage.session.get(`last:${tab.id}`))[`last:${tab.id}`];
  if (last?.url === tab.url) showResult(last.result);

  let found;
  try {
    const response = await fetch(`${service}/api/pdfs/match${doi ? `?doi=${encodeURIComponent(doi)}` : ''}`);
    found = await response.json();
    if (!response.ok) throw new Error(found.error || `HTTP ${response.status}`);
  } catch (error) {
    hint(`The litwik service did not answer at ${service} (${error.message}). Start it with “litwik service”, then click the extension again.`);
    return;
  }

  const papers = $('papers');
  for (const m of found.matches) papers.append(paperCard(m));
  const needed = found.matches.some((m) => m.status === 'missing');
  if (found.matches.length && !needed) {
    if (!looksPdf) {
      hint('Nothing to save: the wiki has this paper’s PDF. To add a supplement, open the supplement’s PDF in this tab and click the extension there.');
      return;
    }
    hint('The wiki has this paper’s PDF. If this PDF is a supplement, Save files it as one; the wiki reads which it is from the file.');
  }
  if (!found.matches.length && found.related.length) {
    const r = found.related[0];
    papers.append(
      el(
        'div',
        { class: 'paper' },
        el('div', { class: 'title' }, r.title),
        el('div', { class: 'meta' }, `This page is the ${r.relation} of ${r.cite}. The wiki wants the PDF of ${r.wanted_doi}. `),
        el('a', { href: r.wanted_link, target: '_blank', rel: 'noreferrer' }, 'Open that version'),
      ),
    );
    return;
  }
  if (!pdfUrl) {
    hint(
      found.matches.length
        ? 'This page names no PDF link. Open the PDF in this tab (the publisher’s PDF button), then click the extension again.'
        : 'No paper DOI or PDF found on this page. Open a paper’s page or its PDF, then click the extension again.',
    );
    return;
  }
  if (!doi) hint('No DOI on this page: the wiki will look for the paper’s DOI, or its title, inside the PDF.');
  else if (!found.matches.length) hint(`No paper of your wikis has the DOI ${found.doi || doi}. Saving lets the wiki look for a DOI inside the PDF.`);

  const button = $('save');
  button.disabled = false;
  button.addEventListener('click', async () => {
    button.disabled = true;
    showResult({ busy: 'Fetching the PDF with your browser session…' });
    const result = await chrome.runtime.sendMessage({ type: 'save', tabId: tab.id, tabUrl: tab.url, pdfUrl, doi, service });
    showResult(result ?? { ok: false, error: 'The extension gave no answer.' });
    if (!result?.ok) button.disabled = false;
  });
}

$('keep').addEventListener('click', async () => {
  const value = $('service').value.trim().replace(/\/+$/, '');
  if (!LOCAL.test(value)) {
    $('service').setCustomValidity('Give http://127.0.0.1:<port> or http://localhost:<port>');
    $('service').reportValidity();
    return;
  }
  $('service').setCustomValidity('');
  await chrome.storage.local.set({ service: value });
  window.location.reload();
});

main().catch((error) => showResult({ ok: false, error: String(error?.message ?? error) }));

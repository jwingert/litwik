// litwik: save PDF to wiki. The service worker does the saving, so a save finishes even when the popup closes.
//
// It runs only when the popup asks, after you click "Save PDF to wiki": one paper, in the tab you are looking at.
// The PDF is fetched with your own browser session, first by the page itself (as the page's own link would be
// followed), then by the extension, and sent to the litwik service on this computer. Nothing runs in the background,
// nothing is fetched on its own, and no address other than the paper's PDF and the local service is ever requested.

const DEFAULT_SERVICE = 'http://127.0.0.1:8765';
const MAX_BYTES = 150 * 1024 * 1024; // the service's own cap
const IN_PAGE_MAX = 40 * 1024 * 1024; // a page hands its data back as text; larger files are fetched by the extension

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.type !== 'save' || sender.id !== chrome.runtime.id) return false;
  save(message).then(sendResponse, (error) => sendResponse({ ok: false, error: String(error?.message ?? error) }));
  return true; // the answer comes later
});

async function save({ tabId, tabUrl, pdfUrl, doi, service }) {
  await badge(tabId, '…', '#6b7280');
  let result;
  const got = await getPdf(tabId, pdfUrl);
  if (got.problem) {
    result = { ok: false, error: got.problem };
  } else {
    result = await post(service || DEFAULT_SERVICE, got, doi);
  }
  await chrome.storage.session.set({ [`last:${tabId}`]: { url: tabUrl, at: Date.now(), result } });
  await badge(tabId, result.ok ? '✓' : '!', result.ok ? '#2e7d32' : '#b3261e');
  return result;
}

async function badge(tabId, text, color) {
  try {
    await chrome.action.setBadgeBackgroundColor({ tabId, color });
    await chrome.action.setBadgeText({ tabId, text });
  } catch {
    /* the tab has closed */
  }
}

// ---------------------------------------------------------------- getting the PDF
function isPdf(bytes) {
  const head = bytes.subarray(0, 1024);
  for (let i = 0; i + 4 < head.length; i++) {
    if (head[i] === 0x25 && head[i + 1] === 0x50 && head[i + 2] === 0x44 && head[i + 3] === 0x46 && head[i + 4] === 0x2d) return true; // %PDF-
  }
  return false;
}

function fromBase64(text) {
  const binary = atob(text);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

// Runs inside the tab's page: the page's own request for its PDF, with the page's cookies. Must stay self-contained.
async function fetchInPage(url, max) {
  try {
    const response = await fetch(url, { credentials: 'include' });
    const type = response.headers.get('content-type') || '';
    if (Number(response.headers.get('content-length') || 0) > max) return { status: response.status, type, url: response.url, tooLarge: true };
    const buffer = await response.arrayBuffer();
    if (buffer.byteLength > max) return { status: response.status, type, url: response.url, tooLarge: true };
    const bytes = new Uint8Array(buffer);
    let binary = '';
    for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return { status: response.status, type, url: response.url, base64: btoa(binary) };
  } catch (error) {
    return { error: String((error && error.message) || error) };
  }
}

async function inPage(tabId, url) {
  try {
    const [run] = await chrome.scripting.executeScript({ target: { tabId }, func: fetchInPage, args: [url, IN_PAGE_MAX] });
    const r = run?.result ?? { error: 'the page gave nothing back' };
    return r.base64 !== undefined ? { ...r, bytes: fromBase64(r.base64), base64: undefined, by: 'page' } : { ...r, by: 'page' };
  } catch (error) {
    return { error: String(error?.message ?? error), by: 'page' };
  }
}

async function direct(url, credentials) {
  try {
    const response = await fetch(url, { credentials });
    const type = response.headers.get('content-type') || '';
    const buffer = await response.arrayBuffer();
    if (buffer.byteLength > MAX_BYTES) return { status: response.status, type, url: response.url, tooLarge: true, by: 'extension' };
    return { status: response.status, type, url: response.url, bytes: new Uint8Array(buffer), by: 'extension' };
  } catch (error) {
    return { error: String(error?.message ?? error), by: 'extension' };
  }
}

// A page that came back instead of the PDF may point at it: a refresh, a frame, a script's redirect.
function pdfLinkIn(bytes, base) {
  const html = new TextDecoder('utf-8', { fatal: false }).decode(bytes.subarray(0, 300_000));
  const patterns = [
    /<meta[^>]+http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["'][^"']*?url\s*=\s*'?([^"'>]+)/i,
    /<(?:iframe|embed)[^>]+src\s*=\s*["']([^"']*pdf[^"']*)["']/i,
    /<object[^>]+data\s*=\s*["']([^"']*pdf[^"']*)["']/i,
    /(?:window\.)?location(?:\.href)?\s*=\s*["']([^"']*pdf[^"']*)["']/i,
  ];
  for (const pattern of patterns) {
    const m = html.match(pattern);
    if (m) {
      try {
        const url = new URL(m[1].trim().replace(/&amp;/g, '&'), base).href;
        if (/^https?:/.test(url)) return url;
      } catch {
        /* not an address */
      }
    }
  }
  return '';
}

// Other addresses a publisher's PDF link stands for, on Atypon's sites (Science, PNAS, Wiley, physiology.org ...): the
// link opens a reader page (/doi/pdf/, /doi/epdf/), while the file itself is /doi/pdf/<doi>?download=true (Science) or
// /doi/pdfdirect/<doi> (Wiley). Tried in that order, only after the link itself, on the same click.
function variants(url) {
  const m = url.match(/^(https?:\/\/[^/]+)\/doi\/(?:e?pdf|pdfdirect)\/([^?#]+)/);
  if (!m) return [];
  return [`${m[1]}/doi/pdf/${m[2]}?download=true`, `${m[1]}/doi/pdfdirect/${m[2]}`].filter((u) => u !== url);
}

async function tryUrl(tabId, url, attempts) {
  for (const fetcher of [() => inPage(tabId, url), () => direct(url, 'include'), () => direct(url, 'omit')]) {
    const got = await fetcher();
    attempts.push({ ...got, tried: url, bytes: undefined, isHtml: got.bytes ? !isPdf(got.bytes) : false, size: got.bytes?.length });
    if (got.bytes && isPdf(got.bytes)) return got;
    if (got.bytes || got.status) return { ...got, answered: true }; // the server answered with something else: no need to ask again
  }
  return null;
}

async function getPdf(tabId, pdfUrl) {
  if (!pdfUrl) return { problem: 'This page names no PDF. Open the PDF in this tab (the publisher’s PDF button), then click Save again.' };
  const attempts = [];
  const queue = [pdfUrl, ...variants(pdfUrl)];
  const seen = new Set();
  let hopped = false;
  while (queue.length) {
    const url = queue.shift();
    if (seen.has(url)) continue;
    seen.add(url);
    const got = await tryUrl(tabId, url, attempts);
    if (got?.bytes && isPdf(got.bytes)) return { bytes: got.bytes, url: got.url || url, by: got.by };
    if (got?.bytes && !hopped) {
      const next = pdfLinkIn(got.bytes, got.url || url);
      if (next) {
        hopped = true; // one step only
        queue.unshift(next);
      }
    }
  }
  return { problem: explain(attempts) };
}

function explain(attempts) {
  const answered = attempts.filter((a) => a.status);
  const tooLarge = attempts.find((a) => a.tooLarge);
  const host = (url) => {
    try {
      return new URL(url).host;
    } catch {
      return 'the site';
    }
  };
  const openYourself = 'If you can open the PDF yourself, open it in this tab and click Save again.';
  if (tooLarge) return `The PDF is larger than ${MAX_BYTES / 1024 / 1024} MB, more than the wiki takes.`;
  const refused = answered.find((a) => a.status === 401 || a.status === 403);
  if (refused) {
    return `No PDF is accessible: ${host(refused.tried)} refused it (HTTP ${refused.status}). You may not have access from here ` +
      `(off campus? sign in through your library), or the site wants you to open it yourself. ${openYourself}`;
  }
  const page = answered.find((a) => a.isHtml);
  if (page) {
    return `No PDF is accessible: ${host(page.tried)} sent a web page instead of the file (HTTP ${page.status}), ` +
      `usually a paywall, a sign-in page or a browser check. ${openYourself}`;
  }
  const missing = answered.find((a) => a.status >= 400);
  if (missing) return `The PDF link did not work (HTTP ${missing.status} from ${host(missing.tried)}). ${openYourself}`;
  return `The PDF could not be fetched from ${host(attempts[0]?.tried ?? '')}: it is probably on another site this tab ` +
    `does not let the extension reach. Open the PDF in this tab (the publisher’s PDF button) and click Save again.`;
}

// ---------------------------------------------------------------- handing it to the wiki
async function post(service, got, doi) {
  const params = new URLSearchParams();
  if (doi) params.set('doi', doi);
  try {
    params.set('source', new URL(got.url).host); // the host only: an address can carry a session's token
  } catch {
    /* no address */
  }
  let response;
  try {
    response = await fetch(`${service}/api/pdfs/inbox?${params}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/pdf' },
      body: got.bytes,
    });
  } catch {
    return { ok: false, error: `The litwik service did not answer at ${service}. Start it (litwik service), then click Save again.` };
  }
  let body = {};
  try {
    body = await response.json();
  } catch {
    body = { error: `The service answered HTTP ${response.status} without a message.` };
  }
  return { ok: response.ok, status: response.status, bytes: got.bytes.length, fetchedBy: got.by, ...body };
}

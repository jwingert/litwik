/* Following what a document points to, from the page it is written on: a link's address, a citation's paper. In the
   writer a plain click puts the cursor, as in Word; held with Ctrl (the command key on a Mac) it follows. */

/** Where a link leads, as far as the app follows it: an address to open in a new tab, a place in the document itself,
    or nowhere. */
export type LinkTarget = { kind: 'url'; href: string } | { kind: 'anchor'; id: string } | null;

/**
 * What a link's address leads to. Web and mail addresses are opened, and so is a page of the app itself ("/ac/paper/…").
 * "#name" is a place in the document. Nothing else is followed: a file on the computer cannot be opened from a web
 * page, a relative address has nothing here it is relative to, and a script is never run.
 */
export function linkTarget(href: string): LinkTarget {
  const address = href.trim();
  if (!address) return null;
  if (address.startsWith('#')) {
    let id = address.slice(1);
    try {
      id = decodeURIComponent(id);
    } catch {
      /* not an encoded name: as written */
    }
    return id ? { kind: 'anchor', id } : null;
  }
  if (/^(https?:\/\/|mailto:)\S/i.test(address)) return { kind: 'url', href: address };
  if (address.startsWith('//')) return address.length > 2 ? { kind: 'url', href: `https:${address}` } : null;
  if (address.startsWith('/')) return { kind: 'url', href: address };
  // "www.example.org/paper": written without its scheme, as people do
  if (/^www\.[^\s/]+\.[^\s/]+/i.test(address)) return { kind: 'url', href: `https://${address}` };
  return null;
}

/**
 * Which of a citation's works a click fell on, from the citation as it reads and how far into it the click was.
 * "(Schneider et al. 2014; Zhou 2014)" names its works between semicolons; a numbered style ("[3, 4]", a raised
 * "3,4") between commas, which in a style with names stand inside one work's authors. A range ("[3–5]") and a
 * citation with one work give the first.
 */
export function citeAt(text: string, offset: number, count: number): number {
  if (count <= 1) return 0;
  const between = text.includes(';') ? ';' : /\p{L}/u.test(text) ? null : ',';
  if (!between) return 0;
  const before = text.slice(0, Math.max(0, offset)).split(between).length - 1;
  return Math.min(before, count - 1);
}

/**
 * The address a cited paper of the wiki's own opens at in the reader, at the cited passage when one is named. A
 * citation names its passage in short ("p7"); the reader takes it whole ("schneider-2014-corollary-discharge#p7").
 */
export function paperPath(wiki: string, key: string, pid: string | null): string {
  const passage = pid ? (pid.includes('#') ? pid : `${key}#${pid}`) : '';
  return `/${wiki}/paper/${encodeURIComponent(key)}${passage ? `?p=${encodeURIComponent(passage)}` : ''}`;
}

/** How following is done, in a few words: "Ctrl+Click to open". */
export function followHint(mac: boolean): string {
  return `${mac ? '⌘ Click' : 'Ctrl+Click'} to open`;
}

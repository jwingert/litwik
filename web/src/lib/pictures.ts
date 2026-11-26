/* Pictures that are not the document's own. A picture of a document is a file in the document's folder (or a data:
   picture, or an address of the app). A picture kept on another site is not: the Word export leaves it out, and the
   app shows no pictures from other sites (its page may load pictures from itself only). So such a picture is never
   shown as if it were in the document: pasted in, it becomes a note in the text; found in a draft, it is drawn as a
   box that says where the picture is. */

/** The site a picture's address is on, when that is not the app's own; null for a picture the app holds itself. */
export function remoteHost(src: string, origin: string): string | null {
  const address = src.trim();
  if (!/^(https?:)?\/\//i.test(address)) return null; // a file of the document, a path of the app, data:, blob:
  try {
    const url = new URL(address, origin);
    return url.origin === origin ? null : url.host || 'another site';
  } catch {
    return 'another site';
  }
}

/** What stands in the text where a picture from another site was pasted. */
export function remoteNote(host: string, alt = ''): string {
  const about = alt.trim();
  return `[picture on ${host} not brought in${about ? `: ${about}` : ''}]`;
}

/**
 * Pasted HTML without the pictures that are kept on another site: each becomes a note in the text (with its caption,
 * when it stood in a figure), since it would not show here and would not be in the Word file. HTML with no such
 * picture comes back as it was given.
 */
export function withoutRemotePictures(html: string, origin: string): string {
  if (!/<img\b/i.test(html)) return html;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  let changed = false;
  for (const img of [...doc.querySelectorAll('img')]) {
    const host = remoteHost(img.getAttribute('src') ?? '', origin);
    if (!host) continue;
    changed = true;
    const note = remoteNote(host, img.getAttribute('alt') ?? '');
    const figure = img.closest('figure');
    if (figure) {
      const line = doc.createElement('p');
      const caption = figure.querySelector('figcaption')?.textContent?.trim() ?? '';
      line.textContent = caption ? `${note} ${caption}` : note;
      figure.replaceWith(line);
    } else {
      img.replaceWith(doc.createTextNode(note));
    }
  }
  return changed ? doc.body.innerHTML : html;
}

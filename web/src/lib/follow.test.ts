import { describe, expect, it } from 'vitest';

import { citeAt, followHint, linkTarget, paperPath } from './follow';

describe('linkTarget', () => {
  it('opens web and mail addresses as they are written', () => {
    expect(linkTarget('https://doi.org/10.1038/nature13724')).toEqual({ kind: 'url', href: 'https://doi.org/10.1038/nature13724' });
    expect(linkTarget('  HTTP://example.org/a?b=1#c ')).toEqual({ kind: 'url', href: 'HTTP://example.org/a?b=1#c' });
    expect(linkTarget('mailto:someone@example.org')).toEqual({ kind: 'url', href: 'mailto:someone@example.org' });
  });

  it('gives an address written without its scheme one', () => {
    expect(linkTarget('//example.org/x')).toEqual({ kind: 'url', href: 'https://example.org/x' });
    expect(linkTarget('www.example.org/paper')).toEqual({ kind: 'url', href: 'https://www.example.org/paper' });
  });

  it("opens a page of the app's own", () => {
    expect(linkTarget('/ac/paper/schneider-2014-corollary-discharge?p=x')).toEqual({ kind: 'url', href: '/ac/paper/schneider-2014-corollary-discharge?p=x' });
  });

  it('takes "#name" for a place in the document', () => {
    expect(linkTarget('#methods')).toEqual({ kind: 'anchor', id: 'methods' });
    expect(linkTarget('#_Toc%20one')).toEqual({ kind: 'anchor', id: '_Toc one' });
    expect(linkTarget('#100%')).toEqual({ kind: 'anchor', id: '100%' });
    expect(linkTarget('#')).toBeNull();
  });

  it('follows nothing else: no script, no file of the computer, no relative address', () => {
    for (const href of ['', '   ', 'javascript:alert(1)', 'JavaScript:alert(1)', 'data:text/html,<p>x</p>', 'file:///C:/Users/me/paper.pdf', 'C:\\Users\\me\\paper.pdf', 'paper.pdf', '../supplement.docx', 'ftp://example.org/x', 'https://', 'mailto:', '//', 'www.example']) {
      expect(linkTarget(href), href).toBeNull();
    }
  });
});

describe('citeAt', () => {
  const two = '(Schneider et al. 2014; Zhou 2014)';

  it('finds the work a click fell on between semicolons', () => {
    expect(citeAt(two, 3, 2)).toBe(0);
    expect(citeAt(two, two.indexOf(';'), 2)).toBe(0);
    expect(citeAt(two, two.indexOf('Zhou'), 2)).toBe(1);
    expect(citeAt('(A 2001; B 2002; C 2003)', 20, 3)).toBe(2);
  });

  it('does not take the commas among a work\'s authors for the end of the work', () => {
    expect(citeAt('(Schneider, Nelson, and Mooney 2014)', 30, 1)).toBe(0);
    expect(citeAt('(Schneider, Nelson, and Mooney 2014, 2016)', 38, 2)).toBe(0);
  });

  it('counts commas in a numbered citation, where no names stand', () => {
    expect(citeAt('[3, 4]', 1, 2)).toBe(0);
    expect(citeAt('[3, 4]', 4, 2)).toBe(1);
    expect(citeAt('3,4,7', 5, 3)).toBe(2);
  });

  it('gives the first work of a range, and never a work that is not there', () => {
    expect(citeAt('[3–5]', 4, 3)).toBe(0);
    expect(citeAt('[3, 4, 5, 6]', 11, 2)).toBe(1);
    expect(citeAt(two, -4, 2)).toBe(0);
    expect(citeAt(two, 999, 2)).toBe(1);
  });
});

describe('paperPath', () => {
  it("is the reader's address of the paper, at the passage when there is one", () => {
    expect(paperPath('ac', 'schneider-2014-corollary-discharge', null)).toBe('/ac/paper/schneider-2014-corollary-discharge');
    const at = '/ac/paper/schneider-2014-corollary-discharge?p=schneider-2014-corollary-discharge%23p7';
    expect(paperPath('ac', 'schneider-2014-corollary-discharge', 'p7')).toBe(at); // as a citation names it
    expect(paperPath('ac', 'schneider-2014-corollary-discharge', 'schneider-2014-corollary-discharge#p7')).toBe(at);
    expect(paperPath('ac', 'schneider-2014-corollary-discharge', 'fig2')).toBe('/ac/paper/schneider-2014-corollary-discharge?p=schneider-2014-corollary-discharge%23fig2');
  });
});

describe('followHint', () => {
  it('names the key of the computer in use', () => {
    expect(followHint(false)).toBe('Ctrl+Click to open');
    expect(followHint(true)).toBe('⌘ Click to open');
  });
});

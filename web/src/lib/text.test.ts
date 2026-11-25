import { describe, expect, it } from 'vitest';

import type { Passage } from '../api';
import { authorLine, authorsShort, figureLabel, highlight, listField, ownAndLeftOut, plural, sections, shortCite, splitTag , wikiText } from './text';

const passage = (pid: string, section: string, kind = 'body'): Passage => ({
  pid,
  kind,
  section,
  label: '',
  text: pid,
  ord: 0,
  has_image: false,
  figures: [],
});

describe('text helpers', () => {
  it('splits a tag into its group and name', () => {
    expect(splitTag('state/arousal')).toEqual({ group: 'state', name: 'arousal' });
    expect(splitTag('untagged')).toEqual({ group: '', name: 'untagged' });
  });

  it('reads a frontmatter list', () => {
    expect(listField('[mouse, ferret]')).toEqual(['mouse', 'ferret']);
    expect(listField('"A1", MGB')).toEqual(['A1', 'MGB']);
    expect(listField('')).toEqual([]);
    expect(listField(null)).toEqual([]);
  });

  it('shortens a long author list and keeps a short one', () => {
    expect(authorLine('[McGinley MJ, David SV, McCormick DA]')).toBe('McGinley MJ, David SV, McCormick DA');
    expect(authorLine('A, B, C, D, E, F, G, H', 4)).toBe('A, B, C … H');
  });

  it("shows a work's authors in a row: all of a few, else the first two, the last and how many", () => {
    expect(authorsShort({ authors: ['Schneider DM', 'Nelson A', 'Mooney R'], n_authors: 3 })).toBe('Schneider DM, Nelson A, Mooney R');
    expect(authorsShort({ authors: ['A', 'B', 'C', 'D', 'E'], n_authors: 5 })).toBe('A, B … E (5)');
    // a long list arrives cut to its first nine and its last, with the count of all
    expect(authorsShort({ authors: ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'Z'], n_authors: 40 })).toBe('A, B … Z (40)');
    // the first author alone is already in the short citation; a service older than the app sends no list
    expect(authorsShort({ authors: ['Only A'], n_authors: 1 })).toBe('');
    expect(authorsShort({})).toBe('');
  });

  it('makes a short citation from either name order', () => {
    expect(shortCite({ first_author: 'Carsen Stringer', year: 2019 })).toBe('Stringer 2019');
    expect(shortCite({ first_author: 'Poulet JF', year: 2014 })).toBe('Poulet 2014');
    expect(shortCite({ first_author: null, year: 2001 })).toBe('2001');
    expect(shortCite({ first_author: 'Weinberger NM', year: null })).toBe('Weinberger');
  });

  it('groups passages into runs that share a heading', () => {
    const out = sections([
      passage('a', 'Results > Pupil'),
      passage('b', 'Results > Pupil'),
      passage('c', 'Results > Locomotion'),
      passage('d', 'Methods'),
      passage('e', ''),
    ]);
    expect(out.map((s) => [s.title, s.level, s.passages.length])).toEqual([
      ['Pupil', 2, 2],
      ['Locomotion', 2, 1],
      ['Methods', 1, 1],
      ['', 1, 1],
    ]);
  });

  it('names figures from their IDs', () => {
    expect(figureLabel('x-2014-y#fig2')).toBe('Fig. 2');
    expect(figureLabel('x#edfig3')).toBe('Ext. Data Fig. 3');
    expect(figureLabel('x#figS4')).toBe('Fig. S4');
    expect(figureLabel('x#fig1-supp2')).toBe('Fig. 1 supp. 2');
    expect(figureLabel('x#table1')).toBe('Table 1');
    expect(figureLabel('x#graphical-abstract')).toBe('graphical-abstract');
  });

  it('marks the query words in a passage, ignoring very short words and case', () => {
    const parts = highlight('Locomotion suppresses tone responses in A1.', 'tone locomotion in a1');
    expect(parts.filter((p) => p.hit).map((p) => p.text)).toEqual(['Locomotion', 'tone']);
    expect(parts.map((p) => p.text).join('')).toBe('Locomotion suppresses tone responses in A1.');
    expect(highlight('unchanged', 'a b')).toEqual([{ text: 'unchanged', hit: false }]);
    expect(highlight('1+1 (two)', '(two)').map((p) => p.text).join('')).toBe('1+1 (two)');
  });

  it('marks whole words only, with plurals, and skips common words', () => {
    const hits = (text: string, q: string): string[] => highlight(text, q).filter((p) => p.hit).map((p) => p.text);
    expect(hits('A random number of tones and a broadband noise', 'tone and band')).toEqual(['tones']);
    expect(hits('Pupil-linked arousal predicts detection.', 'pupil-linked arousal and tone detection')).toEqual([
      'Pupil-linked',
      'arousal',
      'detection',
    ]);
    expect(hits('the response and the responses', 'the response')).toEqual(['response', 'responses']);
  });

  it('counts with the right noun', () => {
    expect(plural(1, 'work')).toBe('1 work');
    expect(plural(7931, 'work')).toBe('7,931 works');
  });
});

describe('wikiText', () => {
  it('keeps what a link shows and drops the markup', () => {
    expect(wikiText('Cooling **A1** lowers gain ([[wang-2022-corticofugal|Wang 2022]], Fig. 2H) and see [[corticothalamic-feedback]].')).toBe(
      'Cooling A1 lowers gain (Wang 2022, Fig. 2H) and see corticothalamic-feedback.',
    );
  });
  it('flattens tables, callouts and embeds', () => {
    expect(wikiText('> [!warning] Contradiction\n> A and B differ.\n\n| Source | Finding |\n|---|---|\n| [[a\\|A 2010]] | strong |\n![[fig1.jpg]]')).toBe(
      'Contradiction A and B differ. Source Finding A 2010 strong',
    );
  });
});

describe('ownAndLeftOut', () => {
  const passage = (pid: string, kind: string) => ({ pid, kind, section: '', label: '', text: pid, ord: 0, has_image: false, figures: [] });

  it("keeps a paper's own text apart from what the search leaves out, kind by kind", () => {
    const all = [passage('k#a1', 'abstract'), passage('k#p1', 'body'), passage('k#p2', 'review'), passage('k#fig1', 'figure'),
      passage('k#p3', 'back'), passage('k#p4', 'review'), passage('k#s1', 'supplement')];
    const { own, leftOut } = ownAndLeftOut(all);
    expect(own.map((p) => p.pid)).toEqual(['k#a1', 'k#p1', 'k#fig1', 'k#s1']);
    expect(leftOut.map((g) => [g.kind, g.title, g.passages.map((p) => p.pid)])).toEqual([
      ['review', 'Peer review and replies', ['k#p2', 'k#p4']],
      ['back', 'Back matter', ['k#p3']],
    ]);
  });

  it('gives no group for a paper whose text is all its own, and takes no other word for a kind', () => {
    const { own, leftOut } = ownAndLeftOut([passage('k#p1', 'body'), passage('k#p2', 'toString'), passage('k#t1', 'table')]);
    expect(own).toHaveLength(3);
    expect(leftOut).toEqual([]);
  });
});

import { describe, expect, it } from 'vitest';

import { hitNote, identifierLabel } from './lookup';

describe('identifier hits', () => {
  it('names identifiers as they are usually written', () => {
    expect(identifierLabel('pmid', '36967108')).toBe('PMID 36967108');
    expect(identifierLabel('pmcid', 'PMC10267650')).toBe('PMC10267650');
    expect(identifierLabel('doi', '10.1093/cercor/bhad045')).toBe('DOI 10.1093/cercor/bhad045');
    expect(identifierLabel('openalex', 'W4360976106')).toBe('OpenAlex W4360976106');
  });
  it('says where the work stands and what can be done', () => {
    const base = { kind: 'pmid' as const, value: '36967108', via: null, reason: '' };
    expect(hitNote({ ...base, status: 'included' })).toBe('PMID 36967108: in scope, not read in full yet. Ingest first puts it at the head of the next weekly run.');
    expect(hitNote({ ...base, status: 'ingested' })).toBe('PMID 36967108: in the wiki, read in full.');
    expect(hitNote({ ...base, status: 'excluded', reason: 'no state variable' })).toBe(
      'PMID 36967108: screened out of scope (no state variable). Queued anyway, it is read in full and the reader decides.',
    );
    expect(hitNote({ ...base, status: 'unscreened' })).toContain('not screened yet');
    expect(hitNote({ ...base, status: 'not-found' })).toBe("PMID 36967108 is not among this wiki's candidates: discovery has not found it.");
    expect(hitNote({ ...base, kind: 'doi', value: '10.1101/2025.01.01.000001', status: 'included', via: { id: 'DOI:10.1101/2025.01.01.000001', relation: 'preprint' } })).toMatch(
      /^DOI 10\.1101\/2025\.01\.01\.000001 \(another record of this work, its preprint\): in scope/,
    );
  });
});

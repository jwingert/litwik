import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';

import { hitNote } from '../lib/lookup';
import { lookupApi } from '../lookupApi';
import { WorkRow } from './common';

/** The works named by identifiers in a search (a PMID, DOI, PMC id, OpenAlex id, or a link holding one), each with
    where it stands; a work not read yet has Ingest first on its row. Nothing is shown when the search holds no
    identifier. */
export function IdentifierHits({ wiki, text }: { wiki: string; text: string }): JSX.Element | null {
  const q = text.trim();
  const found = useQuery({
    queryKey: ['lookup', wiki, q],
    queryFn: ({ signal }) => lookupApi.find(wiki, q, signal),
    enabled: q !== '',
    staleTime: 30_000,
    retry: false,
  });
  const results = found.data?.results ?? [];
  if (!results.length) return null;
  return (
    <>
      {results.map((r) => (
        <div className="card rows" key={`${r.kind}:${r.value}`}>
          <div className="small" style={{ padding: '10px 16px 0', color: r.status === 'not-found' ? 'var(--text-3)' : 'var(--text-2)' }}>
            {hitNote(r)}
          </div>
          {r.work ? <WorkRow wiki={wiki} work={r.work} /> : <div style={{ height: 10 }} />}
        </div>
      ))}
    </>
  );
}

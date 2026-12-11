import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

import { builderApi } from '../builderApi';
import { draftProgress, lastTurn } from '../lib/build';
import { buildIntent, useBuildPhase } from '../lib/intent';
import { useSetupChat } from './ChatProvider';

/**
 * Carries a build from its draft into its first update, whichever page of the wiki is open: when the setup run that
 * Build started has ended and the setup is ready, the build begins; when it is not ready, Build says why. It shows
 * nothing itself.
 */
export function BuildRunner({ wiki }: { wiki: string }): null {
  const chat = useSetupChat();
  const queryClient = useQueryClient();
  const phase = useBuildPhase(wiki);
  const seen = useRef(false); // the draft's run was seen going: when it is no longer, it has ended
  const working = useRef(false);
  const { busy, blocks } = chat;

  useEffect(() => {
    if (phase !== 'draft') seen.current = false;
    else if (busy) seen.current = true;
    if (working.current || !(phase === 'begin' || (phase === 'draft' && seen.current && !busy))) return;
    working.current = true;
    void (async () => {
      try {
        const state = await queryClient.fetchQuery({ queryKey: ['start', wiki], queryFn: () => builderApi.startState(wiki), staleTime: 0 });
        if (!state.started) {
          // a run that was stopped, failed or never got its summary accepted leaves a draft that is not ready; a setup
          // the person wrote themself (auto-generate off) has no draft to wait for, and begins as it is
          if (phase === 'draft' && !state.ready) return buildIntent.fail(wiki, draftProgress(lastTurn(blocks)).failed || 'The draft did not finish.');
          await builderApi.begin(wiki);
        }
        buildIntent.clear(wiki);
        await queryClient.invalidateQueries(); // the wiki has a database now: the navigation and every count are out of date
      } catch (e) {
        buildIntent.fail(wiki, e instanceof Error ? e.message : String(e));
      } finally {
        working.current = false;
      }
    })();
  }, [phase, busy, blocks, queryClient, wiki]);
  return null;
}

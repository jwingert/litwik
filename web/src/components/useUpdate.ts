import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { aheadKey } from '../runsApi';
import { type UpdatesPage, updatesApi, updatesKey } from '../updatesApi';

export interface Update {
  data: UpdatesPage | undefined;
  loading: boolean;
  /** the page could not be read, or the last action was refused */
  error: unknown;
  running: boolean;
  busy: boolean;
  /** search: look for new papers now; resume: go on from the step it failed or stopped at; rebuild: index everything again first */
  start: (how?: { resume?: boolean; search?: boolean; rebuild?: boolean; confirmed?: boolean }) => Promise<void>;
  stop: () => Promise<void>;
  reload: () => Promise<void>;
}

/** A wiki's update, as Build, Manage and Wiki show it: where it stands (asked again every moment while it runs, and
    often while papers are read into the pages), and Start and Stop. */
export function useUpdate(wiki: string): Update {
  const queryClient = useQueryClient();
  const page = useQuery({
    queryKey: updatesKey(wiki),
    queryFn: ({ signal }) => updatesApi.get(wiki, signal),
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running ? 1500 : query.state.data?.schedule.pages?.job ? 4000 : 15_000),
  });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const running = page.data?.running ?? false;
  const reading = Boolean(page.data?.schedule.pages?.job);
  // when an update or a reading of papers ends, what the rest of the app shows of the wiki is out of date
  useEffect(() => {
    if (running || reading) return;
    for (const key of [['wikis'], ['start', wiki], ['runs', wiki], ['runs-queue', wiki], aheadKey(wiki), ['setup', wiki], ['pages', wiki], ['papers', wiki]]) void queryClient.invalidateQueries({ queryKey: key });
  }, [running, reading, queryClient, wiki]);

  const act = async (work: () => Promise<UpdatesPage>): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      queryClient.setQueryData(updatesKey(wiki), await work());
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return {
    data: page.data,
    loading: page.isLoading,
    error: error ?? (page.isError ? page.error : null),
    running,
    busy,
    start: (how = {}) => act(() => updatesApi.start(wiki, how)),
    stop: () => act(() => updatesApi.stop(wiki)),
    reload: () => queryClient.invalidateQueries({ queryKey: updatesKey(wiki) }),
  };
}

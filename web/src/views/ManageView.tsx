import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Navigate, useOutletContext } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { ErrorNote, Spinner } from '../components/common';
import { ActivityCard, MoreCard, NeedsCard, ProgressCard, QueueCard, SpendingCard, useAhead } from '../components/ManageCards';
import { LibraryRow, PagesRow } from '../components/ScheduleRow';
import { useUpdate } from '../components/useUpdate';
import { hasStarted, isRemote } from '../lib/layout';
import { runsApi } from '../runsApi';

/**
 * Manage: how far the wiki has come, when litwik updates it, what needs the person, what is read next, what may be
 * spent, and what was done. What belongs in the wiki is the scope, on Build. A lab server wiki shows its progress only.
 */
export function ManageView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const remote = isRemote(wiki);
  if (!hasStarted(wiki)) return <Navigate to={`/${wiki.name}/${remote ? 'library' : 'build'}`} replace />;
  return (
    <div className="page manage">
      <h1>Manage</h1>
      <ProgressCard wiki={wiki} />
      {remote ? null : <LocalCards key={wiki.name} name={wiki.name} />}
    </div>
  );
}

function LocalCards({ name }: { name: string }): JSX.Element {
  const u = useUpdate(name);
  const page = u.data;
  const runs = useQuery({ queryKey: ['runs', name], queryFn: ({ signal }) => runsApi.get(name, signal), staleTime: 0, refetchInterval: 60_000 });
  const builds = page?.builds_wiki ?? false;
  const ahead = useAhead(name, builds);
  if (!page)
    return u.error ? (
      <ErrorNote error={u.error} />
    ) : (
      <p className="lean__wait">
        <Spinner />
      </p>
    );
  return (
    <>
      {runs.data ? (
        <section className="card manage__card manage__scheds" aria-label="Schedules">
          <LibraryRow wiki={name} u={u} runs={runs.data} />
          {builds ? <PagesRow wiki={name} u={u} runs={runs.data} /> : null}
        </section>
      ) : runs.isError ? (
        <ErrorNote error={runs.error} />
      ) : null}
      <div className="manage__grid">
        <div>
          <NeedsCard wiki={name} page={page} runs={runs.data} ahead={ahead.data} reload={u.reload} />
          <SpendingCard wiki={name} page={page} runs={runs.data} reload={u.reload} />
        </div>
        {builds ? (
          <div>
            <QueueCard wiki={name} ahead={ahead.data} error={ahead.error} />
          </div>
        ) : null}
      </div>
      <ActivityCard wiki={name} updates={page.history ?? []} runs={runs.data} />
      <MoreCard wiki={name} u={u} page={page} runs={runs.data} />
    </>
  );
}

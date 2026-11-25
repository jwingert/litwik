import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';

import { api } from './api';
import { WikiChat } from './components/ChatProvider';
import { ErrorNote, Spinner } from './components/common';
import { Shell } from './components/Shell';
import { AgentsView } from './views/AgentsView';
import { BuildView } from './views/BuildView';
import { FirstWikiView } from './views/FirstWikiView';
import { HomeView } from './views/HomeView';
import { LibraryView } from './views/LibraryView';
import { PaperView } from './views/PaperView';
import { SearchView } from './views/SearchView';
import { StartView } from './views/StartView';
import { WikiView } from './views/WikiView';
import { WorkView } from './views/WorkView';
import { WriteView } from './views/WriteView';

/** Addresses: /<wiki> then start (a wiki not built yet: its draft, on one page), library (with ?pdf=missing: the papers whose PDF is still to get), search, paper/<citekey>, work/<id>, wiki/<page>, write/<document>, agents, build. */
export function App(): JSX.Element {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route
        path="/:wiki"
        element={
          <WikiChat>
            <Shell />
          </WikiChat>
        }
      >
        <Route index element={<HomeView />} />
        <Route path="library" element={<LibraryView />} />
        <Route path="search" element={<SearchView />} />
        <Route path="paper/:citekey" element={<PaperView />} />
        <Route path="work/:id" element={<WorkView />} />
        <Route path="wiki" element={<WikiView />} />
        <Route path="wiki/:slug" element={<WikiView />} />
        <Route path="write" element={<WriteView />} />
        <Route path="write/:doc" element={<WriteView />} />
        <Route path="pdfs" element={<Navigate to="../library?pdf=missing" replace />} />
        <Route path="agents" element={<AgentsView />} />
        <Route path="build" element={<BuildView />} />
        <Route path="start" element={<StartView />} />
      </Route>
    </Routes>
  );
}

function Landing(): JSX.Element {
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  if (wikis.isLoading)
    return (
      <div className="page">
        <Spinner label="Connecting to the litwik service" />
      </div>
    );
  if (wikis.isError)
    return (
      <div className="page">
        <h1>litwik</h1>
        <ErrorNote error={wikis.error} />
        <p className="muted">The app needs the local service: start it with `litwik service`.</p>
      </div>
    );
  const first = wikis.data?.[0];
  return first ? <Navigate to={`/${first.name}`} replace /> : <FirstWikiView />; // no wiki on this machine yet: make the first one
}

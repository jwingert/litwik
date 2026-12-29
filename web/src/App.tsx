import { useQuery } from '@tanstack/react-query';
import type { JSX } from 'react';
import { Navigate, Route, Routes, useOutletContext } from 'react-router-dom';

import { api, type WikiInfo } from './api';
import { WikiChat } from './components/ChatProvider';
import { ErrorNote, Spinner } from './components/common';
import { NEW_WIKI, SERVERS, Shell } from './components/Shell';
import { useRefused } from './lib/access';
import { homeOf } from './lib/layout';
import { AgentsView } from './views/AgentsView';
import { BuildView } from './views/BuildView';
import { FirstWikiView } from './views/FirstWikiView';
import { LabServersView } from './views/LabServersView';
import { LibraryView } from './views/LibraryView';
import { ManageView } from './views/ManageView';
import { PaperView } from './views/PaperView';
import { SearchView } from './views/SearchView';
import { WikiView } from './views/WikiView';
import { WorkView } from './views/WorkView';
import { WriteView } from './views/WriteView';

/**
 * Addresses: /<wiki> then library (with ?pdf=missing: the papers whose PDF is still to get), manage, wiki/<page>,
 * write/<document>, agents, servers, build; search (the top bar's results), paper/<citekey> and work/<id> have no item in the
 * navigation. /<wiki> alone opens the Library, or Build while nothing is built. /_new makes a wiki; /_servers connects a lab server wiki outside any wiki.
 */
export function App(): JSX.Element {
  // the service refused this browser (no token cookie, or the token changed): one line instead of broken views
  if (useRefused())
    return (
      <div className="page">
        <h1>litwik</h1>
        <p className="muted">
          Open litwik with <code>litwik open</code>.
        </p>
      </div>
    );
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path={NEW_WIKI} element={<FirstWikiView />} />
      <Route path={SERVERS} element={<LabServersView />} />
      <Route
        path="/:wiki"
        element={
          <WikiChat>
            <Shell />
          </WikiChat>
        }
      >
        <Route index element={<Home />} />
        <Route path="library" element={<LibraryView />} />
        <Route path="manage" element={<ManageView />} />
        <Route path="database" element={<Navigate to="../manage" replace />} />
        <Route path="search" element={<SearchView />} />
        <Route path="paper/:citekey" element={<PaperView />} />
        <Route path="work/:id" element={<WorkView />} />
        <Route path="wiki" element={<WikiView />} />
        <Route path="wiki/:slug" element={<WikiView />} />
        <Route path="write" element={<WriteView />} />
        <Route path="write/:doc" element={<WriteView />} />
        <Route path="pdfs" element={<Navigate to="../library?pdf=missing" replace />} />
        <Route path="agents" element={<AgentsView />} />
        <Route path="servers" element={<LabServersView />} />
        <Route path="build" element={<BuildView />} />
        <Route path="start" element={<Navigate to="../build" replace />} />
      </Route>
    </Routes>
  );
}

/** A wiki's own address: its Library, or Build while nothing is built yet. */
function Home(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  return <Navigate to={`/${wiki.name}/${homeOf(wiki)}`} replace />;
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

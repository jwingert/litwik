import { useQuery } from '@tanstack/react-query';
import { BookOpen, FileText, Hammer, Library, type LucideIcon, MessageSquare, PanelLeftClose, PanelLeftOpen, PenLine, Plug, Search, Server, SlidersHorizontal } from 'lucide-react';
import { type FormEvent, type JSX, useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useMatch, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { api } from '../api';
import { closeChat, currentSpot, isAway, showChat, useChatSpot } from '../lib/chatspot';
import { chosenPath, type NavItem, navItems } from '../lib/layout';
import { AgentPane } from './AgentPane';
import { BuildRunner } from './BuildRunner';
import { ErrorNote, Spinner } from './common';
import { Lamp } from './Flame';
import { FloatingChat } from './FloatingChat';
import { Logo } from './Logo';
import { Splitter } from './Splitter';
import { StopService } from './StopService';

/** Where the form that makes a wiki lives. No wiki can have this name: a wiki's name starts with a letter. */
export const NEW_WIKI = '/_new';

/** Where the Lab servers view lives outside a wiki (FirstWikiView links to it). No wiki can have this name. */
export const SERVERS = '/_servers';

const NAV: Record<NavItem, { label: string; icon: LucideIcon }> = {
  library: { label: 'Library', icon: Library },
  manage: { label: 'Manage', icon: SlidersHorizontal },
  wiki: { label: 'Wiki', icon: BookOpen },
  write: { label: 'Write', icon: PenLine },
  agents: { label: 'Agents', icon: Plug },
  servers: { label: 'Lab servers', icon: Server },
  build: { label: 'Build', icon: Hammer },
};

/** The frame around every view of one wiki: the rail (wiki, navigation, service state) and the top bar (the rail's
    switch, the search, the chat, the lamp that switches the lights). */
export function Shell(): JSX.Element {
  const { wiki = '' } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const health = useQuery({ queryKey: ['health'], queryFn: ({ signal }) => api.health(signal), refetchInterval: 15_000 });
  const onSearch = useMatch('/:wiki/search') !== null; // the bar shows the query only on the search view
  const onDocument = useMatch('/:wiki/write/:doc') !== null; // the writer shows the chat in its own side panel
  const shownQuery = onSearch ? (params.get('q') ?? '') : '';
  const [text, setText] = useState(shownQuery);
  const spot = useChatSpot();
  // the rail can be put away, to give the page the whole width
  const [railOpen, setRailOpen] = useState(() => localStorage.getItem('litwik.rail') !== '0');
  const toggleRail = (): void => {
    localStorage.setItem('litwik.rail', railOpen ? '0' : '1');
    setRailOpen(!railOpen);
  };
  useEffect(() => setText(shownQuery), [shownQuery]);
  // a request prepared elsewhere in the app (Ask on Manage) opens the chat, which takes the text; the other calls for it
  // come from an open document (and from the minimized tab), and open it here only when the writer does not hold it
  useEffect(() => {
    const onCall = (event: Event): void => {
      if (event.type === 'litwik:ask' || isAway(currentSpot())) showChat();
    };
    const calls = ['litwik:ask', 'litwik:chat', 'litwik:send'];
    calls.forEach((call) => window.addEventListener(call, onCall));
    return () => calls.forEach((call) => window.removeEventListener(call, onCall));
  }, []);

  const current = wikis.data?.find((w) => w.name === wiki);
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    const q = text.trim();
    if (!q) return;
    // asked from the search view, a new question keeps what the search is limited to: the filters live in the address
    const next = new URLSearchParams(onSearch ? params : undefined);
    next.set('q', q);
    navigate(`/${wiki}/search?${next.toString()}`);
  };
  const states = Object.values(health.data?.models ?? {});
  const ready = states.length > 0 && states.every((s) => s === 'loaded');
  // let go after a while without a search, to give the graphics card back: the next search loads them again
  const idle = !ready && states.length > 0 && states.every((s) => s === 'loaded' || s === 'idle');
  const failed = health.isError || states.some((s) => s.startsWith('failed'));
  // on the first start the models are downloaded (a few GB): the state says how far, as "downloading 1.2 GB of 2.3 GB"
  const downloading = states.find((s) => s.startsWith('downloading'));

  const chatShows = spot.open && !spot.minimized;
  const beside = chatShows && spot.place === 'docked' && !onDocument; // the chat's own column; with a document open the writer holds the docked chat
  return (
    <div className={`shell${beside ? ' shell--agent' : ''}${railOpen ? '' : ' shell--norail'}`}>
      <aside className="rail">
        <Link className="brand" to={`/${wiki}`} title="litwik">
          <Logo label="litwik" />
          <small>{health.data ? `v${health.data.version}` : ''}</small>
        </Link>
        {/* another wiki keeps the open document (or the document list, or Agents) and the chat; other views go to its home */}
        {/* local wikis first, then the lab server wikis in their own group; a server that did not answer is marked (offline)
            and can still be chosen: its Write works, and Library and Wiki show the server's error */}
        <select aria-label="Wiki" value={wiki} onChange={(e) => navigate(e.target.value === NEW_WIKI ? NEW_WIKI : chosenPath(location.pathname, e.target.value))}>
          {(wikis.data ?? [])
            .filter((w) => w.remote !== true)
            .map((w) => (
              <option key={w.name} value={w.name}>
                {w.title}
              </option>
            ))}
          {(wikis.data ?? []).some((w) => w.remote === true) ? (
            <optgroup label="Lab server">
              {(wikis.data ?? [])
                .filter((w) => w.remote === true)
                .map((w) => (
                  <option key={w.name} value={w.name}>
                    {w.offline === true ? `${w.title} (offline)` : w.title}
                  </option>
                ))}
            </optgroup>
          ) : null}
          <option value={NEW_WIKI}>New wiki…</option>
        </select>
        {current?.remote === true ? <span className="remote-badge">Lab server · {current.server}</span> : null}
        <nav>
          {navItems(current).map((item) => {
            const Icon = NAV[item].icon;
            return (
              <NavLink key={item} to={`/${wiki}/${item}`} title={NAV[item].label}>
                <Icon size={16} /> <span className="label">{NAV[item].label}</span>
                {item === 'library' ? <span className="count">{current?.works.included.toLocaleString('en-US') ?? ''}</span> : null}
              </NavLink>
            );
          })}
        </nav>
        <div className="foot">
          <span className={`dot ${failed ? 'bad' : ready || idle ? 'ok' : ''}`} />
          <span className="label">
            {failed
              ? 'Service problem'
              : ready
                ? 'Models loaded'
                : idle
                  ? 'Models idle (load on the next search)'
                  : downloading
                    ? `Downloading the search models${downloading.length > 11 ? ` (${downloading.slice(12)})` : ''}`
                    : 'Loading models'}
            {current ? (
              <div style={{ marginTop: 4 }}>
                <FileText size={11} /> {current.papers ?? 0} papers with full text
              </div>
            ) : null}
          </span>
          <StopService />
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button type="button" className="topbar__rail" aria-expanded={railOpen} aria-label={railOpen ? 'Hide the side bar' : 'Show the side bar'} title={railOpen ? 'Hide the side bar' : 'Show the side bar'} onClick={toggleRail}>
            {railOpen ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}
          </button>
          <form className="searchbox" onSubmit={submit} role="search">
            <Search size={15} />
            <input
              type="search"
              placeholder="Search full text and figure legends"
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-label="Search full text"
            />
          </form>
          {onDocument && !isAway(spot) ? (
            <button type="button" className="btn" title="Chat with an agent about this document: it is the Chat tab beside the page" onClick={() => window.dispatchEvent(new CustomEvent('litwik:chat', { detail: 'toggle' }))}>
              <MessageSquare size={15} /> <span className="label">Chat</span>
            </button>
          ) : (
            <button
              type="button"
              className={`btn${chatShows ? ' primary' : ''}`}
              aria-pressed={chatShows}
              title="Chat with an agent about this wiki, its papers and what you have open"
              onClick={chatShows ? closeChat : showChat}
            >
              <MessageSquare size={15} /> <span className="label">Chat</span>
            </button>
          )}
          <Lamp />
        </header>
        <main className="content">
          {wikis.isLoading ? (
            <div className="page">
              <Spinner />
            </div>
          ) : wikis.isError ? (
            <div className="page">
              <ErrorNote error={wikis.error} />
            </div>
          ) : !current ? (
            <div className="page">
              <ErrorNote error={`No wiki named "${wiki}" is being served.`} />
            </div>
          ) : (
            <Outlet context={current} />
          )}
        </main>
      </div>
      {beside && current ? <Splitter pane="chat" side="right" label="Width of the chat" /> : null}
      {beside && current ? <AgentPane onClose={closeChat} /> : null}
      {current ? <FloatingChat /> : null}
      {current ? <BuildRunner wiki={current.name} /> : null}
    </div>
  );
}

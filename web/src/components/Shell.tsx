import { useQuery } from '@tanstack/react-query';
import { BookOpen, FileText, Home, Library, MessageSquare, PenLine, Plug, Search, Settings2 } from 'lucide-react';
import { type FormEvent, type JSX, useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useMatch, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { api } from '../api';
import { AgentPane } from './AgentPane';
import { ErrorNote, Spinner } from './common';
import { Logo } from './Logo';

/** The frame around every view of one wiki: the rail (wiki, navigation, service state) and the search bar. */
export function Shell(): JSX.Element {
  const { wiki = '' } = useParams();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const health = useQuery({ queryKey: ['health'], queryFn: ({ signal }) => api.health(signal), refetchInterval: 15_000 });
  const onSearch = useMatch('/:wiki/search') !== null; // the bar shows the query only on the search view
  const onDocument = useMatch('/:wiki/write/:doc') !== null; // the writer shows the chat in its own side panel
  const shownQuery = onSearch ? (params.get('q') ?? '') : '';
  const [text, setText] = useState(shownQuery);
  const [agentOpen, setAgentOpen] = useState(() => localStorage.getItem('litwik.agent.open') === '1');
  const toggleAgent = (open: boolean): void => {
    setAgentOpen(open);
    localStorage.setItem('litwik.agent.open', open ? '1' : '0');
  };
  useEffect(() => setText(shownQuery), [shownQuery]);
  // a request prepared elsewhere in the app (the Build screen's agent stages) opens the chat pane; the chat takes the text
  useEffect(() => {
    const onAsk = (): void => {
      setAgentOpen(true);
      localStorage.setItem('litwik.agent.open', '1');
    };
    window.addEventListener('litwik:ask', onAsk);
    return () => window.removeEventListener('litwik:ask', onAsk);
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

  const beside = agentOpen && !onDocument; // the chat's own column; with a document open the writer holds the chat
  return (
    <div className={`shell${beside ? ' shell--agent' : ''}`}>
      <aside className="rail">
        <Link className="brand" to={`/${wiki}`} title="litwik: to this wiki's overview">
          <Logo label="litwik, overview" />
          <small>{health.data ? `v${health.data.version}` : ''}</small>
        </Link>
        <select aria-label="Wiki" value={wiki} onChange={(e) => navigate(`/${e.target.value}`)}>
          {(wikis.data ?? []).map((w) => (
            <option key={w.name} value={w.name}>
              {w.title}
            </option>
          ))}
        </select>
        <nav>
          <NavLink to={`/${wiki}`} end>
            <Home size={16} /> Overview
          </NavLink>
          <NavLink to={`/${wiki}/library`}>
            <Library size={16} /> Library
            <span className="count">{current?.works.included.toLocaleString('en-US') ?? ''}</span>
          </NavLink>
          <NavLink to={`/${wiki}/search`}>
            <Search size={16} /> Search
          </NavLink>
          {current?.has_wiki === false ? null : (
            <NavLink to={`/${wiki}/wiki`}>
              <BookOpen size={16} /> Wiki pages
            </NavLink>
          )}
          <NavLink to={`/${wiki}/write`}>
            <PenLine size={16} /> Write
          </NavLink>
          <NavLink to={`/${wiki}/agents`}>
            <Plug size={16} /> Agents
          </NavLink>
          <NavLink to={`/${wiki}/build`}>
            <Settings2 size={16} /> Build
          </NavLink>
        </nav>
        <div className="foot">
          <span className={`dot ${failed ? 'bad' : ready || idle ? 'ok' : ''}`} />
          {failed ? 'Service problem' : ready ? 'Models loaded' : idle ? 'Models idle (load on the next search)' : 'Loading models'}
          {current ? (
            <div style={{ marginTop: 4 }}>
              <FileText size={11} /> {current.papers ?? 0} papers with full text
            </div>
          ) : null}
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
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
          {onDocument ? (
            <button type="button" className="btn" title="Chat with an agent about this document: it is the Chat tab beside the page" onClick={() => window.dispatchEvent(new CustomEvent('litwik:chat', { detail: 'toggle' }))}>
              <MessageSquare size={15} /> Chat
            </button>
          ) : (
            <button
              type="button"
              className={`btn${agentOpen ? ' primary' : ''}`}
              aria-pressed={agentOpen}
              title="Chat with an agent about this wiki, its papers and what you have open"
              onClick={() => toggleAgent(!agentOpen)}
            >
              <MessageSquare size={15} /> Chat
            </button>
          )}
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
      {beside && current ? <AgentPane onClose={() => toggleAgent(false)} /> : null}
    </div>
  );
}

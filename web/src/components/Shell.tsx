import { useQuery } from '@tanstack/react-query';
import { BookOpen, Bot, FileText, Home, Library, PenLine, Search, Settings2 } from 'lucide-react';
import { type FormEvent, type JSX, useEffect, useState } from 'react';
import { NavLink, Outlet, useMatch, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { api } from '../api';
import { AgentPane } from './AgentPane';
import { ErrorNote, Spinner } from './common';

/** The frame around every view of one wiki: the rail (wiki, navigation, service state) and the search bar. */
export function Shell(): JSX.Element {
  const { wiki = '' } = useParams();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const health = useQuery({ queryKey: ['health'], queryFn: ({ signal }) => api.health(signal), refetchInterval: 15_000 });
  const onSearch = useMatch('/:wiki/search') !== null; // the bar shows the query only on the search view
  const shownQuery = onSearch ? (params.get('q') ?? '') : '';
  const [text, setText] = useState(shownQuery);
  const [agentOpen, setAgentOpen] = useState(() => localStorage.getItem('litwik.agent.open') === '1');
  const toggleAgent = (open: boolean): void => {
    setAgentOpen(open);
    localStorage.setItem('litwik.agent.open', open ? '1' : '0');
  };
  useEffect(() => setText(shownQuery), [shownQuery]);
  // a request prepared elsewhere in the app (the Build screen's agent stages) opens the Ask pane; the pane takes the text
  useEffect(() => {
    const onAsk = (event: Event): void => {
      const request = (event as CustomEvent<string>).detail;
      if (agentOpen) return;
      setAgentOpen(true);
      localStorage.setItem('litwik.agent.open', '1');
      window.setTimeout(() => window.dispatchEvent(new CustomEvent('litwik:ask', { detail: request })), 150); // once the pane is there to hear it
    };
    window.addEventListener('litwik:ask', onAsk);
    return () => window.removeEventListener('litwik:ask', onAsk);
  }, [agentOpen]);

  const current = wikis.data?.find((w) => w.name === wiki);
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    if (text.trim()) navigate(`/${wiki}/search?q=${encodeURIComponent(text.trim())}`);
  };
  const states = Object.values(health.data?.models ?? {});
  const ready = states.length > 0 && states.every((s) => s === 'loaded');
  const failed = health.isError || states.some((s) => s.startsWith('failed'));

  return (
    <div className={`shell${agentOpen ? ' shell--agent' : ''}`}>
      <aside className="rail">
        <div className="brand">
          litwik <small>{health.data ? `v${health.data.version}` : ''}</small>
        </div>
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
          <NavLink to={`/${wiki}/wiki`}>
            <BookOpen size={16} /> Wiki pages
          </NavLink>
          <NavLink to={`/${wiki}/write`}>
            <PenLine size={16} /> Write
          </NavLink>
          <NavLink to={`/${wiki}/build`}>
            <Settings2 size={16} /> Build
          </NavLink>
        </nav>
        <div className="foot">
          <span className={`dot ${failed ? 'bad' : ready ? 'ok' : ''}`} />
          {failed ? 'Service problem' : ready ? 'Models loaded' : 'Loading models'}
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
          <button type="button" className={`btn${agentOpen ? ' primary' : ''}`} aria-pressed={agentOpen} onClick={() => toggleAgent(!agentOpen)}>
            <Bot size={15} /> Ask
          </button>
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
      {agentOpen && current ? <AgentPane key={current.name} wiki={current.name} documentsDir={current.documents_dir} onClose={() => toggleAgent(false)} /> : null}
    </div>
  );
}

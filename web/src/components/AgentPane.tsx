import { useQuery } from '@tanstack/react-query';
import { Check, CircleAlert, Plus, Send, Square, Wrench, X } from 'lucide-react';
import { type JSX, type KeyboardEvent, type MouseEvent, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

import { api } from '../api';
import { agentApi, type AgentInfo } from '../agentApi';
import { bridge, changesDocuments } from '../lib/bridge';
import { answerPermission, applyEvent, type Block, KNOWLEDGE, knowledgeOf, toolName, toolSummary, viewContext } from '../lib/chat';
import { linkPassageIds, renderPage } from '../lib/markdown';
import { Spinner } from './common';

const REMEMBER = 'litwik.agent';

interface Choice {
  agent: string;
  model: string;
  mode: 'read' | 'edit';
  /** which knowledge system the next message is put to; it can change from one message to the next */
  knowledge: 'auto' | 'wiki' | 'papers';
}

function remembered(): Partial<Choice> {
  try {
    return JSON.parse(localStorage.getItem(REMEMBER) ?? '{}') as Partial<Choice>;
  } catch {
    return {};
  }
}

/** The chat pane: one conversation with the chosen agent about the open wiki. It stays open across views. */
export function AgentPane({ wiki, documentsDir, onClose }: { wiki: string; documentsDir: string; onClose: () => void }): JSX.Element {
  const location = useLocation();
  const agents = useQuery({ queryKey: ['agents'], queryFn: () => agentApi.list(), staleTime: 20_000 });
  const pages = useQuery({ queryKey: ['pages', wiki], queryFn: ({ signal }) => api.pages(wiki, signal), staleTime: 60_000 });
  const [choice, setChoice] = useState<Choice>(() => {
    const kept = remembered();
    return { agent: 'claude', model: '', mode: 'read', ...kept, knowledge: knowledgeOf(kept.knowledge) };
  });
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [chat, setChat] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState('');
  const [withView, setWithView] = useState(true);
  const scroller = useRef<HTMLDivElement>(null);

  const agent: AgentInfo | undefined = agents.data?.find((a) => a.id === choice.agent) ?? agents.data?.[0];
  const view = viewContext(location.pathname, location.search, documentsDir);
  const writing = /\/write\/[^/]+$/.test(location.pathname);

  useEffect(() => {
    try {
      localStorage.setItem(REMEMBER, JSON.stringify(choice));
    } catch {
      /* remembering the choice is a convenience only */
    }
  }, [choice]);
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [blocks]);
  // a request prepared elsewhere in the app arrives as an event and is put in the box, to be read and sent by hand
  useEffect(() => {
    const onAsk = (event: Event): void => setDraft(String((event as CustomEvent<string>).detail ?? ''));
    window.addEventListener('litwik:ask', onAsk);
    return () => window.removeEventListener('litwik:ask', onAsk);
  }, []);
  // a chat belongs to one wiki: leaving the wiki ends it
  useEffect(() => () => void (chat && agentApi.close(chat).catch(() => undefined)), [chat]);

  const reset = (next?: Partial<Choice>): void => {
    if (chat) void agentApi.close(chat).catch(() => undefined);
    setChat(null);
    setBlocks([]);
    setBusy(false);
    if (next) setChoice({ ...choice, ...next });
  };

  const send = async (): Promise<void> => {
    const text = draft.trim();
    if (!text || busy || !agent?.available) return;
    setDraft('');
    setBusy(true);
    const knowledge = choice.knowledge;
    setBlocks((b) => [...b, knowledge === 'auto' ? { kind: 'user', text } : { kind: 'user', text, asked: knowledge }]);
    try {
      let id = chat;
      if (!id) {
        const opened = await agentApi.open(wiki, agent.id, choice.model || agent.model, agent.edits ? choice.mode : 'read');
        id = opened.id;
        setChat(id);
      }
      await bridge.flush(); // what is typed in an open document is saved before the agent reads or changes it
      const seen = withView ? [view, bridge.context()].filter(Boolean).join(' Also: ') : '';
      const tools = new Map<string, string>();
      await agentApi.turn(
        id,
        seen ? `${text}\n\n[${seen}]` : text,
        (event) => {
          if (event.type === 'tool') tools.set(event.id, event.name);
          if ((event.type === 'tool_result' && changesDocuments(tools.get(event.id) ?? '')) || event.type === 'done') bridge.changed();
          setBlocks((b) => applyEvent(b, event));
        },
        undefined,
        knowledge,
      );
    } catch (error) {
      setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error) }]);
    } finally {
      setBusy(false);
    }
  };

  const decide = (requestId: string, allow: boolean): void => {
    if (!chat) return;
    setBlocks((b) => answerPermission(b, requestId, allow ? 'allow' : 'deny'));
    void agentApi.permission(chat, requestId, allow).catch(() => undefined);
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  const known = useMemo(() => new Set((pages.data ?? []).map((p) => p.slug)), [pages.data]);
  const models = agent?.models ?? [];

  return (
    <aside className="agent" aria-label="Agent">
      <header className="agent__head">
        <select
          className="input"
          aria-label="Agent"
          value={agent?.id ?? ''}
          onChange={(e) => reset({ agent: e.target.value, model: '' })}
        >
          {(agents.data ?? []).map((a) => (
            <option key={a.id} value={a.id}>
              {a.label}
              {a.available ? '' : ' (not ready)'}
            </option>
          ))}
        </select>
        <button type="button" className="btn small" title="Start a new chat" onClick={() => reset()}>
          <Plus size={13} /> New
        </button>
        <button type="button" className="btn small" title="Close the pane" onClick={onClose} aria-label="Close the agent pane">
          <X size={13} />
        </button>
      </header>
      {agent ? (
        <div className="agent__options">
          {agent.kind === 'claude-code' ? (
            <select className="input" aria-label="Model" value={choice.model} onChange={(e) => reset({ model: e.target.value })}>
              {models.map((m) => (
                <option key={m} value={m}>
                  {m || "Claude Code's default model"}
                </option>
              ))}
            </select>
          ) : (
            <>
              <input
                className="input"
                aria-label="Model"
                list="agent-models"
                placeholder="Model name"
                value={choice.model || agent.model}
                onChange={(e) => reset({ model: e.target.value })}
              />
              <datalist id="agent-models">
                {models.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
            </>
          )}
          {agent.edits ? (
            <select className="input" aria-label="What the agent may do" value={choice.mode} onChange={(e) => reset({ mode: e.target.value as Choice['mode'] })}>
              <option value="read">Read only</option>
              <option value="edit">May edit {agent.edit_scope || 'the wiki'} (asks first)</option>
            </select>
          ) : (
            <span className="badge">read only</span>
          )}
        </div>
      ) : null}
      {agent && !agent.available ? (
        <div className="agent__note warn">
          <CircleAlert size={14} /> {agent.note}
        </div>
      ) : agent && !agent.local ? (
        <div className="agent__note">What the agent reads here is sent to {agent.sends_to}.</div>
      ) : agent ? (
        <div className="agent__note">This agent runs on {agent.sends_to}.</div>
      ) : null}

      <div className="agent__log" ref={scroller}>
        {agents.isLoading ? <Spinner /> : null}
        {blocks.length === 0 && agent?.available ? (
          <p className="muted" style={{ margin: 0 }}>
            Ask about the papers, a claim you want to cite, or the page you have open. Answers quote passages with their IDs, which
            open in the reader.
          </p>
        ) : null}
        {blocks.map((block, i) => (
          <BlockView key={i} block={block} wiki={wiki} known={known} onDecide={decide} writing={writing && !busy} />
        ))}
        {busy ? <Spinner label="Working" /> : null}
      </div>

      <footer className="agent__compose">
        <div className="agent__ask" role="radiogroup" aria-label="Which knowledge to ask">
          <span className="muted">Ask</span>
          {KNOWLEDGE.map((k) => (
            <button
              key={k.id}
              type="button"
              role="radio"
              aria-checked={choice.knowledge === k.id}
              className={choice.knowledge === k.id ? 'on' : ''}
              title={k.about}
              onClick={() => setChoice({ ...choice, knowledge: k.id })}
            >
              {k.label}
            </button>
          ))}
        </div>
        <div className="agent__askhint muted">{KNOWLEDGE.find((k) => k.id === choice.knowledge)?.about}</div>
        <textarea
          className="input"
          rows={3}
          placeholder={agent?.available ? 'Ask the agent (Enter to send, Shift+Enter for a new line)' : 'This agent is not ready yet'}
          value={draft}
          disabled={!agent?.available}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKey}
          aria-label="Message"
        />
        <div className="agent__actions">
          <label className="muted" title={view || 'Nothing specific is open'}>
            <input type="checkbox" checked={withView && view !== ''} disabled={view === ''} onChange={(e) => setWithView(e.target.checked)} /> Tell it
            what I have open
          </label>
          {busy ? (
            <button type="button" className="btn" onClick={() => chat && void agentApi.stop(chat)}>
              <Square size={13} /> Stop
            </button>
          ) : (
            <button type="button" className="btn primary" disabled={!draft.trim() || !agent?.available} onClick={() => void send()}>
              <Send size={13} /> Send
            </button>
          )}
        </div>
      </footer>
    </aside>
  );
}

function BlockView({
  block,
  wiki,
  known,
  onDecide,
  writing,
}: {
  block: Block;
  wiki: string;
  known: Set<string>;
  onDecide: (requestId: string, allow: boolean) => void;
  writing: boolean;
}): JSX.Element | null {
  const navigate = useNavigate();
  const follow = (event: MouseEvent<HTMLDivElement>): void => {
    const anchor = (event.target as HTMLElement).closest('a');
    const href = anchor?.getAttribute('href') ?? '';
    if (anchor && href.startsWith('/') && !anchor.target) {
      event.preventDefault();
      navigate(href);
    } else if (anchor?.dataset.missing !== undefined) event.preventDefault();
  };

  if (block.kind === 'user')
    return (
      <div className="msg msg--user">
        {block.asked ? <span className="badge accent msg__asked">{block.asked === 'wiki' ? 'asked the wiki' : 'asked the papers'}</span> : null}
        {block.text}
      </div>
    );
  if (block.kind === 'text') {
    const html = renderPage(
      linkPassageIds(block.text, (citekey, pid) => `/${wiki}/paper/${citekey}?p=${pid}`),
      { link: (slug) => (known.has(slug) ? `/${wiki}/wiki/${slug}` : null), image: (name) => api.assetImage(wiki, name) },
    );
    return (
      <div>
        <div className="msg msg--agent" onClick={follow} dangerouslySetInnerHTML={{ __html: html }} />
        {writing ? (
          <button
            type="button"
            className="btn small"
            style={{ marginTop: 6 }}
            title="Put this text into the draft at the cursor"
            onClick={() => window.dispatchEvent(new CustomEvent('litwik:insert', { detail: block.text }))}
          >
            Insert into draft
          </button>
        ) : null}
      </div>
    );
  }
  if (block.kind === 'tool')
    return (
      <div className={`toolline${block.ok === false ? ' bad' : ''}`} title={block.summary ?? ''}>
        {block.ok === undefined ? <span className="spinner" /> : block.ok ? <Check size={13} /> : <CircleAlert size={13} />}
        <Wrench size={12} /> <b>{toolName(block.name)}</b> <span>{toolSummary(block.input)}</span>
      </div>
    );
  if (block.kind === 'permission')
    return (
      <div className="ask">
        {block.description ? (
          <div>
            <b>{block.title || `The agent wants to use ${toolName(block.tool)}`}</b>
            <div className="ask__what">{block.description}</div>
          </div>
        ) : (
          <div>
            The agent wants to use <b>{toolName(block.tool)}</b>
            {toolSummary(block.input) ? (
              <>
                : <code>{toolSummary(block.input)}</code>
              </>
            ) : null}
          </div>
        )}
        {block.answer ? (
          <span className={`badge ${block.answer === 'allow' ? 'ok' : 'bad'}`}>{block.answer === 'allow' ? 'allowed' : 'refused'}</span>
        ) : (
          <div className="agent__actions">
            <button type="button" className="btn small primary" onClick={() => onDecide(block.requestId, true)}>
              Allow once
            </button>
            <button type="button" className="btn small" onClick={() => onDecide(block.requestId, false)}>
              Refuse
            </button>
          </div>
        )}
      </div>
    );
  if (block.kind === 'error') return <div className="error" style={{ margin: 0 }}>{block.message}</div>;
  return block.note ? <div className="muted" style={{ fontSize: 12 }}>{block.note}</div> : null;
}

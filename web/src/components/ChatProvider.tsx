import { useQuery } from '@tanstack/react-query';
import { createContext, type JSX, type MutableRefObject, type ReactNode, useContext, useEffect, useRef, useState } from 'react';
import { useLocation, useParams } from 'react-router-dom';

import { type AgentInfo, agentApi } from '../agentApi';
import { api } from '../api';
import { bridge, changesDocuments } from '../lib/bridge';
import { answerPermission, applyEvent, type Block, knowledgeOf, viewContext } from '../lib/chat';

const REMEMBER = 'litwik.agent';

export interface Choice {
  agent: string;
  model: string;
  /** whether the agent may change things (it asks before each change); it can be switched between two messages */
  mode: 'read' | 'edit';
  /** which knowledge system the next message is put to; it can change from one message to the next */
  knowledge: 'auto' | 'wiki' | 'papers';
}

/** One conversation with an agent about the open wiki, wherever in the app its pane is shown. */
export interface Chat {
  wiki: string;
  agents: AgentInfo[] | undefined;
  loading: boolean;
  agent: AgentInfo | undefined;
  choice: Choice;
  /** change the choice; another agent or model starts a new chat, the other two hold from the next message */
  choose: (next: Partial<Choice>) => void;
  blocks: Block[];
  busy: boolean;
  draft: string;
  setDraft: (text: string) => void;
  withView: boolean;
  setWithView: (on: boolean) => void;
  /** what the user has open, as a sentence for the agent; '' when it is nothing specific */
  view: string;
  /** a document is open in the writer */
  writing: boolean;
  send: () => Promise<void>;
  stop: () => void;
  /** end this conversation and start with an empty pane */
  reset: () => void;
  decide: (requestId: string, allow: boolean) => void;
  /** counts the times something elsewhere in the app asked for the chat; the pane takes the cursor when it rises */
  attention: number;
  attended: MutableRefObject<number>;
}

const Context = createContext<Chat | null>(null);

export function useChat(): Chat {
  const chat = useContext(Context);
  if (!chat) throw new Error('useChat outside a ChatProvider');
  return chat;
}

function remembered(): Partial<Choice> {
  try {
    return JSON.parse(localStorage.getItem(REMEMBER) ?? '{}') as Partial<Choice>;
  } catch {
    return {};
  }
}

/**
 * Holds the conversation, so that it goes on while its pane moves: beside the page in most views, in the writer's own
 * side panel while a document is open, or closed. It belongs to one wiki and ends when the wiki is left.
 */
export function ChatProvider({ wiki, children }: { wiki: string; children: ReactNode }): JSX.Element {
  const location = useLocation();
  const agents = useQuery({ queryKey: ['agents'], queryFn: () => agentApi.list(), staleTime: 20_000 });
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const documentsDir = wikis.data?.find((w) => w.name === wiki)?.documents_dir ?? '';
  const [choice, setChoice] = useState<Choice>(() => {
    const kept = remembered();
    return { agent: 'claude', model: '', ...kept, mode: kept.mode === 'edit' ? 'edit' : 'read', knowledge: knowledgeOf(kept.knowledge) };
  });
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState('');
  const [withView, setWithView] = useState(true);
  const [attention, setAttention] = useState(0);
  const attended = useRef(0);
  const turn = useRef(0); // which conversation is current: an answer still streaming into one that was reset is dropped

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
  // a request prepared elsewhere in the app is put in the box, to be read and sent by hand; 'litwik:chat' only calls for the pane
  useEffect(() => {
    const onAsk = (event: Event): void => {
      setDraft(String((event as CustomEvent<string>).detail ?? ''));
      setAttention((n) => n + 1);
    };
    const onChat = (): void => setAttention((n) => n + 1);
    window.addEventListener('litwik:ask', onAsk);
    window.addEventListener('litwik:chat', onChat);
    return () => {
      window.removeEventListener('litwik:ask', onAsk);
      window.removeEventListener('litwik:chat', onChat);
    };
  }, []);
  // a chat belongs to one wiki: leaving the wiki ends it
  useEffect(() => () => void (session && agentApi.close(session).catch(() => undefined)), [session]);

  const reset = (): void => {
    turn.current += 1;
    if (session) void agentApi.close(session).catch(() => undefined);
    setSession(null);
    setBlocks([]);
    setBusy(false);
  };

  const choose = (next: Partial<Choice>): void => {
    const restart = (next.agent !== undefined && next.agent !== choice.agent) || (next.model !== undefined && next.model !== choice.model);
    if (restart) reset();
    setChoice({ ...choice, ...next });
  };

  const send = async (): Promise<void> => {
    const text = draft.trim();
    if (!text || busy || !agent?.available) return;
    const mine = turn.current;
    const current = (): boolean => turn.current === mine;
    setDraft('');
    setBusy(true);
    const knowledge = choice.knowledge;
    const mode = agent.edits ? choice.mode : 'read';
    setBlocks((b) => [...b, knowledge === 'auto' ? { kind: 'user', text } : { kind: 'user', text, asked: knowledge }]);
    try {
      let id = session;
      if (!id) {
        const opened = await agentApi.open(wiki, agent.id, choice.model || agent.model, mode);
        if (!current()) {
          void agentApi.close(opened.id).catch(() => undefined);
          return;
        }
        id = opened.id;
        setSession(id);
      }
      await bridge.flush(); // what is typed in an open document is saved before the agent reads or changes it
      const seen = withView ? [view, bridge.context()].filter(Boolean).join(' Also: ') : '';
      const tools = new Map<string, string>();
      await agentApi.turn(
        id,
        seen ? `${text}\n\n[${seen}]` : text,
        (event) => {
          if (!current()) return;
          if (event.type === 'tool') tools.set(event.id, event.name);
          if ((event.type === 'tool_result' && changesDocuments(tools.get(event.id) ?? '')) || event.type === 'done') bridge.changed();
          setBlocks((b) => applyEvent(b, event));
        },
        undefined,
        knowledge,
        mode,
      );
    } catch (error) {
      if (current()) setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error) }]);
    } finally {
      if (current()) setBusy(false);
    }
  };

  const decide = (requestId: string, allow: boolean): void => {
    if (!session) return;
    setBlocks((b) => answerPermission(b, requestId, allow ? 'allow' : 'deny'));
    void agentApi.permission(session, requestId, allow).catch(() => undefined);
  };

  const value: Chat = {
    wiki,
    agents: agents.data,
    loading: agents.isLoading,
    agent,
    choice,
    choose,
    blocks,
    busy,
    draft,
    setDraft,
    withView,
    setWithView,
    view,
    writing,
    send,
    stop: () => void (session && agentApi.stop(session).catch(() => undefined)),
    reset,
    decide,
    attention,
    attended,
  };
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** The chat of the wiki in the address, around that wiki's views: another wiki gets a chat of its own. */
export function WikiChat({ children }: { children: ReactNode }): JSX.Element {
  const { wiki = '' } = useParams();
  return (
    <ChatProvider key={wiki} wiki={wiki}>
      {children}
    </ChatProvider>
  );
}

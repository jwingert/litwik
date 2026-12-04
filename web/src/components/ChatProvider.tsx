import { useQuery } from '@tanstack/react-query';
import { createContext, type JSX, type MutableRefObject, type ReactNode, useContext, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';

import { type AgentInfo, agentApi, type Answers } from '../agentApi';
import { api, type WikiInfo } from '../api';
import { bridge, changesDocuments } from '../lib/bridge';
import { changesSetup } from '../lib/build';
import { answerPermission, answerQuestion, applyEvent, type Block, knowledgeOf, lastAnswer, switchPath, viewContext } from '../lib/chat';
import { chosenModel, sentEffort, sentMode } from '../lib/agentChoice';
import { chatMoves, isRemote } from '../lib/layout';

const REMEMBER = 'litwik.chat'; // what was chosen in the pane, and only that
const BEFORE = 'litwik.agent'; // earlier versions kept the whole choice here, chosen or not; its agent and model are not taken over

export interface Choice {
  agent: string;
  model: string;
  /** whether the agent may change things (it asks before each change, or in auto mode Claude Code's check decides); it can be switched between two messages */
  mode: 'read' | 'edit' | 'full' | 'auto';
  /** a Claude model's effort level ('' its default); it can change between two messages */
  effort: string;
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
  /**
   * send what is in the box, or `given` (a request made with one click elsewhere; it waits in the box when the agent cannot take it now).
   * `setup` makes it a setup run: the agent drafts the wiki's setup, saves without asking and asks nothing; `fresh` starts a new chat for it;
   * `agent` and `model` name who does it (Build's own choice), and the pane then shows that agent.
   */
  send: (given?: string, run?: { setup: true; fresh?: boolean; agent?: string; model?: string }) => Promise<void>;
  stop: () => void;
  /** end this conversation and start with an empty pane */
  reset: () => void;
  decide: (requestId: string, allow: boolean) => void;
  /** answer the agent's questions; null leaves them, and the agent asks in its reply instead */
  reply: (requestId: string, answers: Answers | null) => void;
  /** put the agent's last answer into the open document, at the cursor or in place of the selection; false when there is none to put in */
  accept: () => boolean;
  /** the block of the answer Alt+Enter already put in, so that a second press does not put it in twice; -1 for none */
  taken: number;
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

function stored(key: string): Partial<Choice> {
  try {
    return JSON.parse(localStorage.getItem(key) ?? '{}') as Partial<Choice>;
  } catch {
    return {};
  }
}

/** What was chosen in the pane before. An agent that was never chosen there is not in it: the wiki's chat seat decides then. */
function remembered(): Partial<Choice> {
  const before = stored(BEFORE);
  return { ...(before.mode ? { mode: before.mode } : {}), ...(before.knowledge ? { knowledge: before.knowledge } : {}), ...stored(REMEMBER) };
}

/** Each block keeps the wiki it was made on; a block that has one already keeps it. */
function stamped(blocks: Block[], wiki: string): Block[] {
  return blocks.some((b) => !b.wiki) ? blocks.map((b) => (b.wiki ? b : { ...b, wiki })) : blocks;
}

/**
 * Holds the conversation, so that it goes on while its pane moves: beside the page in most views, in the writer's own
 * side panel while a document is open, or closed. It goes on when another wiki is chosen: the next message first moves
 * the chat to the wiki in the address, and a move the agent makes (switch_wiki) takes the address with it.
 */
export function ChatProvider({ wiki, children }: { wiki: string; children: ReactNode }): JSX.Element {
  const location = useLocation();
  const navigate = useNavigate();
  const agents = useQuery({ queryKey: ['agents'], queryFn: () => agentApi.list(), staleTime: 20_000 });
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const documentsDir = wikis.data?.find((w) => w.name === wiki)?.documents_dir ?? '';
  const seat = wikis.data?.find((w) => w.name === wiki)?.chat; // the agent and model this wiki gives its chat (Build, Advanced, Models)
  const infoOf = (name: string | null): WikiInfo | undefined => (name === null ? undefined : wikis.data?.find((w) => w.name === name));
  const unchosen = useRef(typeof remembered().agent !== 'string'); // no agent was chosen in the pane yet: the seat decides
  const [choice, setChoice] = useState<Choice>(() => {
    const kept = remembered();
    const mode = kept.mode === 'edit' || kept.mode === 'full' || kept.mode === 'auto' ? kept.mode : 'read';
    return { agent: 'claude', model: '', ...kept, mode, effort: typeof kept.effort === 'string' ? kept.effort : '', knowledge: knowledgeOf(kept.knowledge) };
  });
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState('');
  const [withView, setWithView] = useState(true);
  const [attention, setAttention] = useState(0);
  const [taken, setTaken] = useState(-1);
  const attended = useRef(0);
  const turn = useRef(0); // which conversation is current: an answer still streaming into one that was reset is dropped
  const sender = useRef<(given?: string) => Promise<void>>(async () => undefined); // the latest `send`, for the listener below
  const accepter = useRef<() => boolean>(() => false); // and the latest `accept`
  const waiting = useRef<string | null>(null); // a one-click request made before the list of agents had arrived
  const onWiki = useRef<string | null>(null); // the wiki the open chat is on, as the service last said; null with no chat
  const moveAsked = useRef<string | null>(null); // the wiki a move was last asked to while the chat answers; null for none
  const address = useRef({ wiki, path: location.pathname }); // where the app is now, for an answer that is still streaming
  address.current = { wiki, path: location.pathname };

  const chosen: AgentInfo | undefined = agents.data?.find((a) => a.id === choice.agent) ?? agents.data?.[0];
  const agent = chosen;
  const view = viewContext(location.pathname, location.search, documentsDir);
  const writing = /\/write\/[^/]+$/.test(location.pathname);

  // until an agent is chosen in the pane, a chat that has not begun starts with the wiki's chat seat
  const begun = session !== null || blocks.length > 0;
  useEffect(() => {
    if (!unchosen.current || begun || !seat?.agent) return;
    setChoice((now) => ({ ...now, agent: seat.agent ?? now.agent, model: seat.model ?? '' }));
  }, [seat?.agent, seat?.model, begun]);
  // a request prepared elsewhere in the app is put in the box, to be read and sent by hand; 'litwik:chat' only calls for the pane
  useEffect(() => {
    const onAsk = (event: Event): void => {
      setDraft(String((event as CustomEvent<string>).detail ?? ''));
      setAttention((n) => n + 1);
    };
    const onChat = (): void => setAttention((n) => n + 1);
    // a request made with one click (the selection bubble's Reword) is sent at once
    const onSend = (event: Event): void => {
      setAttention((n) => n + 1);
      void sender.current(String((event as CustomEvent<string>).detail ?? ''));
    };
    window.addEventListener('litwik:ask', onAsk);
    window.addEventListener('litwik:chat', onChat);
    const onAccept = (): void => void accepter.current(); // Alt+Enter in the document
    window.addEventListener('litwik:send', onSend);
    window.addEventListener('litwik:accept', onAccept);
    return () => {
      window.removeEventListener('litwik:accept', onAccept);
      window.removeEventListener('litwik:ask', onAsk);
      window.removeEventListener('litwik:chat', onChat);
      window.removeEventListener('litwik:send', onSend);
    };
  }, []);
  // leaving the wiki's views (the app's first page, a new wiki's form) ends the chat
  useEffect(() => () => void (session && agentApi.close(session).catch(() => undefined)), [session]);

  /** A chat does not move to, from or between lab server wikis: the session is dropped, and the next message opens a
      new chat on the chosen wiki. What was said stays in the pane, under the line that says so. */
  const renew = (): void => {
    turn.current += 1;
    if (session) void agentApi.close(session).catch(() => undefined);
    const from = onWiki.current ?? wiki;
    setSession(null);
    onWiki.current = null;
    moveAsked.current = null;
    setBusy(false);
    setTaken(-1);
    setBlocks((b) => [...b, { kind: 'line', text: `New chat on ${infoOf(wiki)?.title ?? wiki}`, wiki: from }]);
  };

  const reset = (): void => {
    turn.current += 1;
    if (session) void agentApi.close(session).catch(() => undefined);
    setSession(null);
    onWiki.current = null;
    moveAsked.current = null;
    setBlocks([]);
    setBusy(false);
    setTaken(-1);
  };

  const choose = (next: Partial<Choice>): void => {
    const restart = (next.agent !== undefined && next.agent !== choice.agent) || (next.model !== undefined && next.model !== choice.model);
    if (restart) reset();
    setChoice({ ...choice, ...next });
    if (next.agent !== undefined || next.model !== undefined) unchosen.current = false;
    try {
      localStorage.setItem(REMEMBER, JSON.stringify({ ...stored(REMEMBER), ...next })); // only what is chosen here is remembered
    } catch {
      /* remembering the choice is a convenience only */
    }
  };

  const send = async (given?: string, run?: { setup: true; fresh?: boolean; agent?: string; model?: string }): Promise<void> => {
    const text = (given ?? draft).trim();
    if (!text) return;
    // a run that names its agent is done by that one, whatever the pane was last set to
    const agent = (run?.agent ? agents.data?.find((a) => a.id === run.agent) : undefined) ?? chosen;
    const model = run?.agent && agent?.id === run.agent ? (run.model ?? '') : choice.model;
    if (given !== undefined && !run && !agents.data && !agents.isError) {
      waiting.current = text; // the agents are still being listed (the service asks each one): it goes out when they are known
      return;
    }
    if (busy || !agent?.available) {
      if (given !== undefined && !run) setDraft(text); // it waits in the box: the pane says why the agent cannot take it
      return;
    }
    const fresh = run?.fresh === true; // a first draft is a chat of its own: what was said before plays no part in it
    // another wiki was chosen since the chat's last message: the chat moves to it first; when it cannot, the message is not sent
    let renewed = false; // (to, from or between lab server wikis: a new chat instead)
    if (!fresh && session && onWiki.current && onWiki.current !== wiki && chatMoves(infoOf(onWiki.current), infoOf(wiki)) === 'new') {
      renew();
      renewed = true;
    } else if (!fresh && session && onWiki.current && onWiki.current !== wiki) {
      const moving = turn.current;
      setBusy(true);
      try {
        const moved = await agentApi.switchWiki(session, wiki);
        if (turn.current !== moving) return;
        if (moved.pending) setBlocks((b) => [...b, { kind: 'line', text: `Moves to ${moved.title} after this answer`, wiki: onWiki.current ?? wiki }]);
        else onWiki.current = moved.wiki;
      } catch (error) {
        if (turn.current !== moving) return;
        setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error), wiki: onWiki.current ?? wiki }]);
        setBusy(false);
        if (given !== undefined && !run) setDraft(text); // it waits in the box, as a message the agent cannot take now does
        return;
      }
    }
    if (run?.agent && agent.id === run.agent && (choice.agent !== agent.id || choice.model !== model)) setChoice((now) => ({ ...now, agent: agent.id, model }));
    if (fresh) {
      turn.current += 1;
      if (session) void agentApi.close(session).catch(() => undefined);
      setSession(null);
      onWiki.current = null;
      setTaken(-1);
    }
    const mine = turn.current;
    const current = (): boolean => turn.current === mine;
    if (given === undefined) setDraft('');
    setBusy(true);
    const knowledge = choice.knowledge;
    // (full tools are Claude Code's own: another agent, chosen while the switch was on, may make changes and no more)
    // (a chat on a lab server wiki is read-only: the service opens it read and refuses any other mode for its turns)
    // (auto mode needs a model Claude Code opens it to: on another, full tools)
    const picked = chosenModel(agent, model || agent.model);
    const mode = sentMode(choice.mode, agent, picked, isRemote(infoOf(wiki)), Boolean(run));
    const effort = agent.kind === 'claude-code' ? sentEffort(picked, choice.effort) : undefined;
    const on = onWiki.current ?? wiki;
    const said: Block = knowledge === 'auto' || run ? { kind: 'user', text, wiki: on } : { kind: 'user', text, asked: knowledge, wiki: on };
    setBlocks((b) => (fresh ? [said] : [...b, said]));
    try {
      let id = fresh || renewed ? null : session;
      if (!id) {
        const opened = await agentApi.open(wiki, agent.id, model || agent.model, mode);
        if (!current()) {
          void agentApi.close(opened.id).catch(() => undefined);
          return;
        }
        id = opened.id;
        onWiki.current = opened.wiki || wiki;
        setSession(id);
      }
      await bridge.flush(); // what is typed in an open document is saved before the agent reads or changes it
      const seen = withView && !run ? [view, bridge.context()].filter(Boolean).join(' Also: ') : '';
      const tools = new Map<string, string>();
      await agentApi.turn(
        id,
        seen ? `${text}\n\n[${seen}]` : text,
        (event) => {
          if (!current()) return;
          if (event.type === 'tool') tools.set(event.id, event.name);
          if ((event.type === 'tool_result' && changesDocuments(tools.get(event.id) ?? '')) || event.type === 'done') bridge.changed();
          // the agent filled in part of the wiki's setup: an open Build tab shows it
          if (event.type === 'tool_result' && event.ok && changesSetup(tools.get(event.id) ?? '')) window.dispatchEvent(new CustomEvent('litwik:setup-changed'));
          if (event.type === 'wiki') {
            onWiki.current = event.wiki;
            moveAsked.current = null;
            // the agent moved the chat: the app goes with it, keeping the open document
            if (event.wiki !== address.current.wiki) navigate(switchPath(address.current.path, event.wiki));
          }
          const made = onWiki.current ?? wiki; // the wiki of this event, taken now: the update below may run after a later one
          setBlocks((b) => stamped(applyEvent(b, event), made));
        },
        undefined,
        run ? 'auto' : knowledge,
        mode,
        effort,
      );
    } catch (error) {
      if (current()) setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error), wiki: onWiki.current ?? wiki }]);
    } finally {
      if (current()) {
        moveAsked.current = null;
        setBusy(false);
      }
    }
  };

  sender.current = send;
  // another wiki was chosen while the chat answers: the move is asked for now, and the chat takes it when the answer ends
  useEffect(() => {
    if (!busy || !session || !onWiki.current || (moveAsked.current ?? onWiki.current) === wiki) return;
    const moving = turn.current;
    const from = onWiki.current;
    if (chatMoves(infoOf(from), infoOf(wiki)) === 'new') {
      renew(); // (to, from or between lab server wikis: the answer is dropped, and the next message opens a new chat)
      return;
    }
    moveAsked.current = wiki; // back to the chat's own wiki asks too: the service then drops the move it had waiting
    agentApi.switchWiki(session, wiki).then(
      (moved) => {
        if (turn.current !== moving) return;
        if (moved.pending) setBlocks((b) => [...b, { kind: 'line', text: `Moves to ${moved.title} after this answer`, wiki: from }]);
        else {
          onWiki.current = moved.wiki;
          if (moveAsked.current === moved.wiki) moveAsked.current = null;
        }
      },
      (error: unknown) => {
        if (turn.current !== moving) return;
        setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error), wiki: from }]);
      },
    );
  }, [wiki]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!agents.data || waiting.current === null) return;
    const text = waiting.current;
    waiting.current = null;
    void sender.current(text);
  }, [agents.data]);

  const accept = (): boolean => {
    const at = busy || !writing ? -1 : lastAnswer(blocks);
    const block = blocks[at];
    if (block?.kind !== 'text' || at === taken) return false;
    window.dispatchEvent(new CustomEvent('litwik:insert', { detail: block.text }));
    setTaken(at);
    return true;
  };
  accepter.current = accept;

  const decide = (requestId: string, allow: boolean): void => {
    if (!session) return;
    setBlocks((b) => answerPermission(b, requestId, allow ? 'allow' : 'deny'));
    void agentApi.permission(session, requestId, allow).catch(() => undefined);
  };

  const reply = (requestId: string, answers: Answers | null): void => {
    if (!session) return;
    setBlocks((b) => answerQuestion(b, requestId, answers));
    void agentApi.answer(session, requestId, answers).catch(() => undefined);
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
    reply,
    accept,
    taken,
    attention,
    attended,
  };
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** The chat around the wiki's views: choosing another wiki keeps it, and it moves to that wiki with the next message. */
export function WikiChat({ children }: { children: ReactNode }): JSX.Element {
  const { wiki = '' } = useParams();
  return (
    <ChatProvider wiki={wiki}>
      {children}
    </ChatProvider>
  );
}

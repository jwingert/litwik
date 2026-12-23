import { useQuery } from '@tanstack/react-query';
import { createContext, type JSX, type MutableRefObject, type ReactNode, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';

import { AgentError, type AgentEvent, type AgentInfo, agentApi, type Answers, type PastChat } from '../agentApi';
import { api, type WikiInfo } from '../api';
import { bridge, changesDocuments } from '../lib/bridge';
import { changesSetup } from '../lib/build';
import { answerPermission, answerQuestion, applyEvent, type Block, knowledgeOf, lastAnswer, pastBlocks, placeOf, switchPath, viewContext, watchesChat } from '../lib/chat';
import { chosenModel, keptMode, sentEffort, sentMode } from '../lib/agentChoice';
import { chatMoves, isRemote } from '../lib/layout';

const REMEMBER = 'litwik.chat'; // what was chosen in the pane, and only that
const BEFORE = 'litwik.agent'; // earlier versions kept the whole choice here, chosen or not; its agent and model are not taken over

export interface Choice {
  agent: string;
  model: string;
  /** how it works, with every tool either way: 'auto' (Claude Code's auto mode decides each action; the default) or
      'full' (Manual: it asks before each change and command); it can be switched between two messages */
  mode: 'full' | 'auto';
  /** a Claude model's effort level ('' its default); it can change between two messages */
  effort: string;
  /** which knowledge system the next message is put to; it can change from one message to the next */
  knowledge: 'auto' | 'wiki' | 'papers';
}

/** The pane's choice and wiki when a past chat was picked in it: the reopening goes by them. */
type PickedFrom = Choice & { wiki: string };

/** A picture waiting in the box to go with the next message: its media type, its base64 data and the whole data URL. */
export interface Picked {
  media: string;
  data: string;
  url: string;
}

const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
const IMAGE_BYTES = 5 * 1024 * 1024;
const IMAGES_MAX = 5;

/** Read one picture as a data URL; null when the reader fails or is stopped. */
function readImage(file: File): Promise<Picked | null> {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = typeof reader.result === 'string' ? reader.result : '';
      const comma = url.indexOf(',');
      resolve(comma < 0 ? null : { media: file.type, data: url.slice(comma + 1), url });
    };
    reader.onerror = () => resolve(null);
    reader.onabort = () => resolve(null);
    reader.readAsDataURL(file);
  });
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
  /** the pictures that go with the next message from the box (pasted or dropped screenshots) */
  images: Picked[];
  /** add pictures to the box; the reason the first one left out was refused, '' when all were taken */
  addImages: (files: File[]) => Promise<string>;
  /** why a picture was left out at this tab's latest add ('' for none): it stays until the tab's next add ends */
  refused: string;
  /** take the picture at `index` out of the box */
  dropImage: (index: number) => void;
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
  /** the tab has a chat open with the service (it has sent a message, or reopened a past chat) */
  ready: boolean;
  /** the service's id of that chat; null with none */
  session: string | null;
  /** go on with a past chat of the wiki in this tab, which is empty: what was said is shown, and the next message follows it */
  reopen: (past: PastChat) => Promise<void>;
  /** Remote Control's link to the chat in the Claude apps; '' when it is off */
  remoteUrl: string;
  /** turn Remote Control on or off for this tab's chat, named `litwik · <wiki title> · <tab title>` */
  setRemote: (on: boolean) => Promise<void>;
}

/** A tab of the chat pane, as its strip shows it. */
export interface TabInfo {
  id: string;
  title: string;
  busy: boolean;
  /** the agent waits for an answer: a permission or a question */
  attention: boolean;
  setup: boolean;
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
 * One chat: holds the conversation, so that it goes on while its pane moves: beside the page in most views, in the
 * writer's own side panel while a document is open, or closed. It goes on when another wiki is chosen: the next message
 * first moves the chat to the wiki in the address, and a move the agent makes (switch_wiki) takes the address with it
 * when its tab is shown. It shows nothing itself: it publishes its chat and its tab's state to the provider's store.
 */
function OneChat({
  id,
  wiki,
  shown,
  begin,
  publish,
}: {
  id: string;
  wiki: string;
  shown: boolean;
  /** a tab made for a past chat: it reopens the chat once, when it mounts, with the choice of the pane it was picked in */
  begin?: { past: PastChat; from: PickedFrom } | undefined;
  publish: (id: string, chat: Chat, info: Omit<TabInfo, 'id' | 'setup'>) => void;
}): null {
  const store = useContext(StoreContext);
  const showing = useRef(shown); // whether this tab is shown now, for an answer that is still streaming
  showing.current = shown;
  const location = useLocation();
  const navigate = useNavigate();
  const agents = useQuery({ queryKey: ['agents'], queryFn: () => agentApi.list(), staleTime: 20_000 });
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal) });
  const documentsDir = wikis.data?.find((w) => w.name === wiki)?.documents_dir ?? '';
  const seat = wikis.data?.find((w) => w.name === wiki)?.chat; // the agent and model this wiki gives its chat (Build, Advanced, Models)
  const infoOf = (name: string | null): WikiInfo | undefined => (name === null ? undefined : wikis.data?.find((w) => w.name === name));
  const unchosen = useRef(!begin && typeof remembered().agent !== 'string'); // no agent was chosen in the pane yet: the seat decides
  const [choice, setChoice] = useState<Choice>(() => {
    if (begin) {
      const { wiki: _, ...picked } = begin.from;
      return picked;
    }
    const kept = remembered();
    const mode = keptMode(kept.mode);
    return { agent: 'claude', model: '', ...kept, mode, effort: typeof kept.effort === 'string' ? kept.effort : '', knowledge: knowledgeOf(kept.knowledge) };
  });
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [session, setSession] = useState<string | null>(null);
  const opened = useRef<string | null>(null); // the session as last rendered, for an answer that ends after a change
  opened.current = session;
  const [busy, setBusy] = useState(Boolean(begin));
  const [remoteUrl, setRemoteUrl] = useState(''); // Remote Control's link ('' when off)
  const remoteOn = useRef(false); // Remote Control is on, also while Claude Code starts again with it
  const own = useRef(false); // the tab's own turn is running: the chat's state, read meanwhile, does not end `busy`
  const [draft, setDraft] = useState('');
  const [images, setImages] = useState<Picked[]>([]);
  const held = useRef<Picked[]>([]); // the pictures in the box as last set, for an add that ends after a later change
  held.current = images;
  const [refused, setRefused] = useState('');
  const latestAdd = useRef(0); // the number of this tab's latest add: only that one sets the refusal line
  const adds = useRef(0); // raised by every send taken (box or one-click), a reset and unmount: an add that started before is dropped
  const [attention, setAttention] = useState(0);
  const [taken, setTaken] = useState(-1);
  const attended = useRef(0);
  const turn = useRef(0); // which conversation is current: an answer still streaming into one that was reset is dropped
  const sender = useRef<(given?: string) => Promise<void>>(async () => undefined); // the latest `send`, for the listener below
  const handler = useRef<(event: AgentEvent, tools: Map<string, string>) => void>(() => undefined); // the latest `handle`, for the watch below
  const renewer = useRef<() => void>(() => undefined); // the latest `renew`, for the watch below
  // the last event of the chat's live view that the tab showed, and the running other-device turn's tool calls
  const seen = useRef({ session: '', n: 0, tools: new Map<string, string>() });
  const released = useRef<() => void>(() => undefined); // takes the other-device events held while the tab's own turn ran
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
  // (only the shown tab listens: a hidden tab takes no request from the app)
  useEffect(() => {
    if (!shown) return;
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
  }, [shown]);
  // leaving the wiki's views (the app's first page, a new wiki's form) ends the chat
  useEffect(() => () => void (session && agentApi.close(session).catch(() => undefined)), [session]);
  // a closed tab: a chat still being opened is closed when it opens (it is no longer current), and the tab leaves the store
  useEffect(
    () => () => {
      turn.current += 1;
      adds.current += 1;
      setRemoteUrl('');
      store?.drop(id);
    },
    [id, store],
  );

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
    own.current = false;
    setRemoteUrl('');
    setTaken(-1);
    setBlocks((b) => [...b, { kind: 'line', text: `New chat on ${infoOf(wiki)?.title ?? wiki}`, wiki: from }]);
  };

  renewer.current = renew;

  const reset = (): void => {
    turn.current += 1;
    adds.current += 1; // (the pictures in the box stay, as the typed text does)
    if (session) void agentApi.close(session).catch(() => undefined);
    setSession(null);
    onWiki.current = null;
    moveAsked.current = null;
    setBlocks([]);
    setBusy(false);
    own.current = false;
    setRemoteUrl('');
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

  const addImages = async (files: File[]): Promise<string> => {
    const n = (latestAdd.current += 1);
    const why = await takeImages(files);
    if (latestAdd.current === n) setRefused(why);
    return why;
  };

  const takeImages = async (files: File[]): Promise<string> => {
    const mine = adds.current;
    const why: string[] = []; // the reason each file is left out, by its place in `files`
    const room = IMAGES_MAX - held.current.length;
    const wanted: number[] = [];
    files.forEach((file, i) => {
      if (!IMAGE_TYPES.includes(file.type)) why[i] = 'Only png, jpeg, gif or webp';
      else if (file.size > IMAGE_BYTES) why[i] = 'At most 5 MB per image';
      else if (wanted.length >= room) why[i] = 'At most 5 images per message';
      else wanted.push(i);
    });
    const read = await Promise.all(wanted.map((i) => readImage(files[i] as File)));
    if (adds.current !== mine) return ''; // a message was sent, the chat reset or the tab closed while they were read
    const got: Picked[] = [];
    read.forEach((picked, k) => {
      const i = wanted[k] as number;
      if (!picked) why[i] = 'Could not read an image';
      else if (held.current.length + got.length >= IMAGES_MAX) why[i] = 'At most 5 images per message';
      else got.push(picked);
    });
    if (got.length) {
      held.current = [...held.current, ...got];
      setImages((now) => [...now, ...got].slice(0, IMAGES_MAX));
    }
    return why.find((w) => w) ?? '';
  };

  const dropImage = (index: number): void => {
    held.current = held.current.filter((_, i) => i !== index);
    setImages((now) => now.filter((_, i) => i !== index));
  };

  /** One event of a turn, the tab's own or one sent from another device, into the chat; `tools`: that turn's tool calls by id. */
  const handle = (event: AgentEvent, tools: Map<string, string>): void => {
    if (event.type === 'tool') tools.set(event.id, event.name);
    if ((event.type === 'tool_result' && changesDocuments(tools.get(event.id) ?? '')) || event.type === 'done') bridge.changed();
    // the agent filled in part of the wiki's setup: an open Build tab shows it
    if (event.type === 'tool_result' && event.ok && changesSetup(tools.get(event.id) ?? '')) window.dispatchEvent(new CustomEvent('litwik:setup-changed'));
    if (event.type === 'wiki') {
      onWiki.current = event.wiki;
      moveAsked.current = null;
      // the agent moved the chat: the app goes with it, keeping the open document (only from the shown tab)
      if (showing.current && event.wiki !== address.current.wiki) navigate(switchPath(address.current.path, event.wiki));
    }
    const made = onWiki.current ?? wiki; // the wiki of this event, taken now: the update below may run after a later one
    setBlocks((b) => stamped(applyEvent(b, event), made));
  };
  handler.current = handle;

  const send = async (given?: string, run?: { setup: true; fresh?: boolean; agent?: string; model?: string }): Promise<void> => {
    const text = (given ?? draft).trim();
    const pictures = given === undefined ? images : []; // the box's pictures go with the box's message only
    if (!text && !pictures.length) return;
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
    adds.current += 1; // every send taken drops an add that started before it, ahead of any wait below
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
      setRemoteUrl(''); // (the chat it was on is closed, Remote Control with it)
      setTaken(-1);
    }
    const mine = turn.current;
    const current = (): boolean => turn.current === mine;
    if (given === undefined) {
      setDraft('');
      if (pictures.length) {
        held.current = held.current.filter((p) => !pictures.includes(p));
        setImages((now) => now.filter((p) => !pictures.includes(p)));
      }
    }
    setBusy(true);
    own.current = true;
    const knowledge = choice.knowledge;
    // (full tools are Claude Code's own: another agent, chosen while the switch was on, may make changes and no more)
    // (a chat on a lab server wiki is read-only: the service opens it read and refuses any other mode for its turns)
    // (auto mode needs a model Claude Code opens it to: on another, full tools)
    const picked = chosenModel(agent, model || agent.model);
    const mode = sentMode(choice.mode, agent, picked, isRemote(infoOf(wiki)), Boolean(run));
    const effort = agent.kind === 'claude-code' ? sentEffort(picked, choice.effort) : undefined;
    const on = onWiki.current ?? wiki;
    const attached = pictures.length ? { images: pictures.map((i) => i.url) } : {};
    const said: Block = knowledge === 'auto' || run ? { kind: 'user', text, wiki: on, ...attached } : { kind: 'user', text, asked: knowledge, wiki: on, ...attached };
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
      const seen = !run ? [view, bridge.context()].filter(Boolean).join(' Also: ') : '';
      const tools = new Map<string, string>();
      await agentApi.turn(
        id,
        [text, seen ? `[${seen}]` : ''].filter(Boolean).join('\n\n'),
        (event) => {
          if (current()) handle(event, tools);
        },
        undefined,
        run ? 'auto' : knowledge,
        mode,
        effort,
        pictures.map(({ media, data }) => ({ media, data })),
      );
    } catch (error) {
      if (current()) setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error), wiki: onWiki.current ?? wiki }]);
    } finally {
      if (current()) {
        moveAsked.current = null;
        own.current = false;
        setBusy(false);
        released.current(); // a turn from another device that began while this answer still came in follows it
      }
    }
  };

  sender.current = send;

  const reopenFrom = async (past: PastChat, from: PickedFrom): Promise<void> => {
    turn.current += 1;
    const mine = turn.current;
    const current = (): boolean => turn.current === mine;
    setBusy(true);
    // a Claude chat goes on with the pane's Claude agent and model, or with `claude` when the pane has another agent; a
    // chat with another agent goes on with its own, whatever is asked for
    const listed = agents.data ?? [];
    const claude = listed.find((a) => a.id === from.agent && a.kind === 'claude-code');
    const asked = claude ? { agent: claude.id, model: from.model || claude.model } : { agent: 'claude', model: '' };
    const saved = listed.find((a) => a.id === past.agent && a.kind !== 'claude-code');
    const goesOn = saved ?? listed.find((a) => a.id === asked.agent);
    const model = saved ? past.model : asked.model;
    const mode = goesOn ? sentMode(from.mode, goesOn, chosenModel(goesOn, model || goesOn.model), isRemote(infoOf(from.wiki)), false) : 'read'; // (each message sends its own)
    try {
      const opened = await agentApi.reopen(from.wiki, past.id, asked.agent, asked.model, mode);
      if (!current()) {
        void agentApi.close(opened.id).catch(() => undefined);
        return;
      }
      onWiki.current = opened.wiki || from.wiki;
      setSession(opened.id);
      setBlocks(pastBlocks(opened.events, onWiki.current));
      // shown in the pane, not remembered; the pane's own Claude choice stays as it was picked
      const now = claude && opened.agent === claude.id ? { agent: claude.id, model: from.model } : { agent: opened.agent, model: opened.model };
      setChoice((c) => ({ ...c, ...now }));
    } catch (error) {
      if (current()) setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error), wiki: from.wiki }]);
    } finally {
      if (current()) setBusy(false);
    }
  };
  // (after a 0 ms wait that the cleanup ends: React's development mode mounts each tab twice, and the chat is reopened once)
  useEffect(() => {
    if (!begin) return;
    const timer = window.setTimeout(() => void reopenFrom(begin.past, begin.from));
    return () => window.clearTimeout(timer);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // A Claude Code chat's events outside the tab's own turns: its state, Remote Control's link, and each turn sent from
  // another device, live. A stream that ends without `closed` (the connection dropped) opens again after 2 s.
  // A hidden tab without Remote holds none; shown again, it reads the chat's state, then the events it has not shown.
  // (a message that starts Claude Code again takes Remote's link away until it is back: Remote counts as on meanwhile)
  remoteOn.current = remoteUrl !== '' || (remoteOn.current && busy);
  const watched = watchesChat(agent?.kind, shown, remoteOn.current);
  useEffect(() => {
    if (!session || !watched) return;
    const controller = new AbortController();
    let timer: number | undefined;
    if (seen.current.session !== session) seen.current = { session, n: 0, tools: new Map() };
    let other = false; // a turn sent from another device is running: its done ends `busy`
    let held: (AgentEvent & { n?: number })[] = []; // its events while the tab's own answer still comes in: they follow that answer
    let failed = false; // the last open failed (and said so); the next state says it is read again
    const take = (event: AgentEvent & { n?: number }): void => {
      seen.current.n = event.n ?? seen.current.n;
      if (event.type === 'start' && event.remote) {
        other = true;
        seen.current.tools = new Map();
        setBusy(true);
      } else if (event.type === 'done' && other) {
        other = false;
        setBusy(false);
      }
      handler.current(event, seen.current.tools);
    };
    released.current = () => {
      const now = held;
      held = [];
      now.forEach(take);
    };
    const open = (): void => {
      let closed = false;
      held = []; // (they were not shown: the service gives them again)
      agentApi
        .watch(
          session,
          seen.current.n,
          (event) => {
            if (controller.signal.aborted) return;
            if (event.type === 'closed') {
              // the service closed the chat (it stops, or closed it): no Remote Control, no link; the next message opens a new chat
              closed = true;
              handler.current(event, seen.current.tools);
              setBlocks((b) => [...b, { kind: 'error', message: 'The chat ended in the service', wiki: onWiki.current ?? wiki }]);
              renewer.current();
            } else if (event.type === 'state') {
              failed = false;
              // (busy on a stream opened again may be a turn from another device that began meanwhile: its done ends it;
              // the tab's own turn sends no done here, and its end clears busy itself)
              other = event.busy;
              setBusy(event.busy || own.current);
              setRemoteUrl(event.remote_url);
              handler.current(event, seen.current.tools);
            } else if (event.type === 'remote') {
              setRemoteUrl(event.url);
              handler.current(event, seen.current.tools);
            } else if (own.current || held.length) held.push(event); // (each turn's events stay together, in order)
            else take(event);
          },
          controller.signal,
        )
        .catch((error: unknown) => {
          if (controller.signal.aborted) return;
          const message = error instanceof Error ? error.message : String(error);
          if (error instanceof AgentError && error.status === 404) {
            // the service no longer has the chat (it was restarted): no Remote Control, no link; the next message opens a new chat
            closed = true;
            setBlocks((b) => [...b, { kind: 'error', message: `The chat ended in the service (${message})`, wiki: onWiki.current ?? wiki }]);
            renewer.current();
          } else if (!failed) {
            failed = true;
            setBlocks((b) => [
              ...b,
              { kind: 'error', message: `Lost the chat's live view (${message}); trying again.`, wiki: onWiki.current ?? wiki },
            ]);
          }
        })
        .finally(() => {
          if (!closed && !controller.signal.aborted) timer = window.setTimeout(open, 2000);
        });
    };
    open();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      released.current = () => undefined;
    };
  }, [session, watched]);

  const setRemote = async (on: boolean): Promise<void> => {
    if (!session) return;
    const mine = turn.current;
    const asked = session;
    const unchanged = (): boolean => turn.current === mine && opened.current === asked;
    const name = `litwik · ${infoOf(wiki)?.title || wiki} · ${titleOf(blocks)}`;
    try {
      const answer = await agentApi.remote(asked, on, name);
      if (unchanged()) setRemoteUrl(answer.url);
    } catch (error) {
      if (!unchanged()) return;
      setBlocks((b) => [...b, { kind: 'error', message: error instanceof Error ? error.message : String(error), wiki: onWiki.current ?? wiki }]);
      setRemoteUrl('');
      // no answer from the service (the request did not reach it, or its answer was lost): Remote Control may still be on,
      // so the chat is closed, as the service closes Claude Code when it answers with a failure (D15)
      if (!(error instanceof AgentError)) renew();
    }
  };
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
    images,
    addImages,
    refused,
    dropImage,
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
    ready: session !== null,
    session,
    reopen: (past) => reopenFrom(past, { ...choice, agent: agent?.id ?? choice.agent, wiki }),
    remoteUrl,
    setRemote,
  };
  // published on every render: the store hands each tab's latest chat to the views
  useLayoutEffect(() => {
    publish(id, value, { title: titleOf(blocks), busy, attention: waitsForAnswer(blocks) });
  });
  return null;
}

/** A tab's title: its first message, cut to 24 characters (a message of pictures alone: "Image"); a tab with none is a new chat. */
function titleOf(blocks: Block[]): string {
  const first = blocks.find((b) => b.kind === 'user');
  if (!first || first.kind !== 'user') return 'New chat';
  if (!first.text) return 'Image';
  return first.text.length > 24 ? `${first.text.slice(0, 24)}…` : first.text;
}

/** The agent waits for the person: a permission or a question with no answer yet. */
function waitsForAnswer(blocks: Block[]): boolean {
  return blocks.some((b) => (b.kind === 'permission' && b.answer === undefined) || (b.kind === 'question' && b.answers === undefined));
}

const SETUP = 'setup';
const FIRST = 'chat-1';

/** What a tab shows before its chat has published once. */
const PLACEHOLDER: Chat = {
  wiki: '',
  agents: undefined,
  loading: true,
  agent: undefined,
  choice: { agent: 'claude', model: '', mode: 'auto', effort: '', knowledge: 'auto' },
  choose: () => undefined,
  blocks: [],
  busy: false,
  draft: '',
  setDraft: () => undefined,
  images: [],
  addImages: async () => '',
  refused: '',
  dropImage: () => undefined,
  view: '',
  writing: false,
  send: async () => undefined,
  stop: () => undefined,
  reset: () => undefined,
  decide: () => undefined,
  reply: () => undefined,
  accept: () => false,
  taken: -1,
  attention: 0,
  attended: { current: 0 },
  ready: false,
  session: null,
  reopen: async () => undefined,
  remoteUrl: '',
  setRemote: async () => undefined,
};

interface Info {
  title: string;
  busy: boolean;
  attention: boolean;
  count: number;
}

interface Tabs {
  tabs: TabInfo[];
  shown: string;
  show: (id: string) => void;
  open: () => void;
  /** show the past chat in the tab that has it, else reopen it in the shown tab while that is empty, or in a new one;
      `from`: the pane's choice and wiki when it was picked */
  openPast: (past: PastChat, from: PickedFrom) => void;
  close: (id: string) => void;
}

/**
 * The tabs' chats, outside React state: a tab publishes into it on every render, and the hooks below read it with
 * useSyncExternalStore, so that a tab's change renders only what reads that tab and never the provider (whose render
 * would render every tab again).
 */
class TabStore {
  chats = new Map<string, Chat>();
  infos = new Map<string, Info>();
  listeners = new Set<() => void>();
  order: string[] = [FIRST];
  shown = FIRST;
  actions: Pick<Tabs, 'show' | 'open' | 'openPast' | 'close'> = { show: () => undefined, open: () => undefined, openPast: () => undefined, close: () => undefined };
  listed: { tabs: TabInfo[]; shown: string } = { tabs: [], shown: FIRST };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };

  private notify(): void {
    for (const listener of [...this.listeners]) listener();
  }

  /** The setup tab is listed while it has something to show or is working. */
  setupListed = (): boolean => {
    const info = this.infos.get(SETUP);
    return Boolean(info && (info.count > 0 || info.busy));
  };

  /** The tab the pane shows: the chosen one while it is listed, else the first. */
  visible(): string {
    return this.shown === SETUP && !this.setupListed() ? (this.order[0] ?? FIRST) : this.shown;
  }

  private relist(): void {
    const info = (id: string): TabInfo => {
      const i = this.infos.get(id);
      return { id, title: i?.title ?? (id === SETUP ? 'Build setup' : 'New chat'), busy: i?.busy ?? false, attention: i?.attention ?? false, setup: id === SETUP };
    };
    const ids = this.setupListed() ? [...this.order, SETUP] : this.order;
    this.listed = { tabs: ids.map(info), shown: this.visible() };
  }

  publish = (id: string, chat: Chat, given: Omit<TabInfo, 'id' | 'setup'>): void => {
    const before = this.infos.get(id);
    const info: Info = { ...given, title: id === SETUP ? 'Build setup' : given.title, count: chat.blocks.length };
    this.chats.set(id, chat);
    if (!before || before.title !== info.title || before.busy !== info.busy || before.attention !== info.attention || before.count !== info.count) {
      this.infos.set(id, info);
      this.relist();
    }
    this.notify();
  };

  drop = (id: string): void => {
    if (!this.chats.has(id) && !this.infos.has(id)) return;
    this.chats.delete(id);
    this.infos.delete(id);
    this.relist();
    this.notify();
  };

  /** The provider's tabs and the one it shows changed. */
  arrange(order: string[], shown: string): void {
    if (order.join('\n') === this.order.join('\n') && shown === this.shown) return;
    this.order = order;
    this.shown = shown;
    this.relist();
    this.notify();
  }

  chatOf = (id: string): Chat => this.chats.get(id) ?? PLACEHOLDER;
}

const StoreContext = createContext<TabStore | null>(null);

function useStore(): TabStore {
  const store = useContext(StoreContext);
  if (!store) throw new Error('useChat outside a ChatProvider');
  return store;
}

/** The chat of the tab the pane shows. */
export function useChat(): Chat {
  const store = useStore();
  return useSyncExternalStore(store.subscribe, () => store.chatOf(store.visible()));
}

/** The chat of the Build setup tab, whichever tab is shown. */
export function useSetupChat(): Chat {
  const store = useStore();
  return useSyncExternalStore(store.subscribe, () => store.chatOf(SETUP));
}

/** The chat pane's tabs: the ordinary ones in order, then the setup tab while it has something to show. */
export function useTabs(): Tabs {
  const store = useStore();
  const listed = useSyncExternalStore(store.subscribe, () => store.listed);
  return useMemo(
    () => ({
      ...listed,
      show: (id: string) => store.actions.show(id),
      open: () => store.actions.open(),
      openPast: (past: PastChat, from: PickedFrom) => store.actions.openPast(past, from),
      close: (id: string) => store.actions.close(id),
    }),
    [listed, store],
  );
}

/**
 * Holds the chats, one per tab, plus the Build setup run's own tab, so that several chats go on at once without
 * mixing: each turn writes into the tab that sent it, whichever tab is shown.
 */
export function ChatProvider({ wiki, children }: { wiki: string; children: ReactNode }): JSX.Element {
  const store = useRef<TabStore | null>(null);
  if (!store.current) store.current = new TabStore();
  const tabStore = store.current;
  const [tabs, setTabs] = useState<string[]>([FIRST]);
  const [shown, setShown] = useState(FIRST);
  const begins = useRef(new Map<string, { past: PastChat; from: PickedFrom }>()); // the past chats that tabs were made for
  const next = useRef(2); // the number of the next new tab
  // the setup tab leaves the list when it is emptied: the pane then shows the first tab
  const setupListed = useSyncExternalStore(tabStore.subscribe, tabStore.setupListed);
  const visible = shown === SETUP && !setupListed ? (tabs[0] ?? FIRST) : shown;
  useEffect(() => {
    if (visible !== shown) setShown(visible);
  }, [visible, shown]);
  useLayoutEffect(() => tabStore.arrange(tabs, visible), [tabStore, tabs, visible]);

  const newId = (): string => `chat-${next.current++}`;
  tabStore.actions = {
    show: (id) => {
      if (tabs.includes(id) || (id === SETUP && tabStore.setupListed())) setShown(id);
    },
    open: () => {
      const id = newId();
      setTabs([...tabs, id]);
      setShown(id);
    },
    openPast: (past, from) => {
      const held = [...tabs, SETUP].map((id) => {
        const { session, blocks, busy } = tabStore.chatOf(id);
        return { id, session, empty: session === null && !blocks.length && !busy, setup: id === SETUP };
      });
      const place = placeOf(past, held, visible);
      if ('show' in place) setShown(place.show);
      else if ('into' in place) void tabStore.chatOf(place.into).reopen(past);
      else {
        const id = newId();
        begins.current.set(id, { past, from });
        setTabs([...tabs, id]);
        setShown(id);
      }
    },
    close: (id) => {
      if (id === SETUP) {
        const setup = tabStore.chatOf(SETUP);
        setup.stop();
        setup.reset();
        if (visible === SETUP) setShown(tabs[0] ?? FIRST);
        return;
      }
      const at = tabs.indexOf(id);
      if (at < 0) return;
      begins.current.delete(id);
      const left = tabs.filter((t) => t !== id);
      if (!left.length) {
        const fresh = newId();
        setTabs([fresh]);
        setShown(fresh);
        return;
      }
      setTabs(left);
      if (visible === id) setShown(left[Math.max(0, at - 1)] ?? FIRST);
    },
  };

  return (
    <StoreContext.Provider value={tabStore}>
      {tabs.map((id) => (
        <OneChat key={id} id={id} wiki={wiki} shown={visible === id} begin={begins.current.get(id)} publish={tabStore.publish} />
      ))}
      <OneChat key={SETUP} id={SETUP} wiki={wiki} shown={visible === SETUP} publish={tabStore.publish} />
      {children}
    </StoreContext.Provider>
  );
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

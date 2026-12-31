import { useQueries, useQuery } from '@tanstack/react-query';
import { Check, CircleAlert, Plus, Quote, Send, Square, Wrench, X } from 'lucide-react';
import { type ClipboardEvent, type DragEvent, type JSX, type KeyboardEvent, type MouseEvent, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import type { Answers } from '../agentApi';
import { api } from '../api';
import { autoOpen, chosenModel, EFFORT_LABEL, modelChoices, sentEffort } from '../lib/agentChoice';
import { bridge, usePlace } from '../lib/bridge';
import { type Block, KNOWLEDGE, lastAnswer, questionAnswers, reportsChange, selectionNote, toolName, toolSummary } from '../lib/chat';
import { linkPassageIds, renderPage } from '../lib/markdown';
import { ChatMoves } from './ChatMoves';
import { useChat, useTabs } from './ChatProvider';
import { Spinner } from './common';
import { PastChats } from './PastChats';

/**
 * The chat pane: the conversation with the chosen agent about the open wiki (ChatProvider holds it). It stands beside
 * the page in most views (`onClose`), or inside another frame that has its own buttons (`embedded`): the writer's side
 * panel while a document is open, or the floating window. While a document is open it also shows what is selected in it
 * and offers the usual requests about it.
 */
export function AgentPane({ onClose, embedded = false }: { onClose?: () => void; embedded?: boolean }): JSX.Element {
  const chat = useChat();
  const tabs = useTabs();
  const place = usePlace();
  const { agent, choice, blocks, busy, wiki } = chat;
  const pages = useQuery({ queryKey: ['pages', wiki], queryFn: ({ signal }) => api.pages(wiki, signal), staleTime: 60_000 });
  // A search-only wiki has papers and no pages: there is nothing to choose between, so the choice is not shown, and a
  // "The wiki" left over from another wiki goes back to Auto (which then finds the papers).
  const wikis = useQuery({ queryKey: ['wikis'], queryFn: ({ signal }) => api.wikis(signal), staleTime: 30_000 });
  const hasWiki = wikis.data?.find((w) => w.name === wiki)?.has_wiki !== false;
  const askedOf = chat.choice.knowledge;
  const chooseKnowledge = chat.choose;
  useEffect(() => {
    if (!hasWiki && askedOf === 'wiki') chooseKnowledge({ knowledge: 'auto' });
  }, [hasWiki, askedOf, chooseKnowledge]);
  const scroller = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const refused = chat.refused; // kept by the tab's chat, so it outlives the pane being closed or hidden
  const sendable = Boolean(chat.draft.trim() || chat.images.length);
  const add = (files: File[]): void => void chat.addImages(files);
  const onPaste = (event: ClipboardEvent<HTMLTextAreaElement>): void => {
    const files = [...event.clipboardData.files];
    if (!files.some((f) => f.type.startsWith('image/'))) return; // text is pasted as usual
    event.preventDefault();
    add(files);
  };
  const onDrop = (event: DragEvent<HTMLElement>): void => {
    const files = [...event.dataTransfer.files];
    if (!files.length) return; // dropped text goes into the box as usual
    event.preventDefault();
    add(files);
  };

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [blocks]);
  // something elsewhere in the app called for the chat (a prepared request, "Ask the agent" on a selection): take the cursor, once
  useEffect(() => {
    if (chat.attention === chat.attended.current) return;
    chat.attended.current = chat.attention;
    box.current?.focus();
  }, [chat.attention, chat.attended]);

  // and at once when the pane is already showing, so that nothing typed right after the key is lost
  useEffect(() => {
    const take = (): void => box.current?.focus();
    window.addEventListener('litwik:chat', take);
    window.addEventListener('litwik:send', take);
    return () => {
      window.removeEventListener('litwik:chat', take);
      window.removeEventListener('litwik:send', take);
    };
  }, []);

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>): void => {
    if (event.key === 'Enter' && event.altKey) {
      event.preventDefault(); // Alt+Enter: the last answer goes into the page
      chat.accept();
    } else if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      if (sendable) void chat.send();
    }
  };

  const known = useMemo(() => new Set((pages.data ?? []).map((p) => p.slug)), [pages.data]);
  // an earlier answer made on another wiki links to that wiki's pages: each such wiki's page names are read too
  const elsewhere = useMemo(() => [...new Set(blocks.map((b) => b.wiki).filter((w): w is string => Boolean(w) && w !== wiki))], [blocks, wiki]);
  const otherPages = useQueries({
    queries: elsewhere.map((w) => ({ queryKey: ['pages', w], queryFn: ({ signal }: { signal: AbortSignal }) => api.pages(w, signal), staleTime: 60_000 })),
  });
  const knownOn = (on: string): Set<string> => {
    if (on === wiki) return known;
    const read = otherPages[elsewhere.indexOf(on)]?.data;
    return new Set((read ?? []).map((p) => p.slug));
  };
  const models = agent?.models ?? [];
  const choices = modelChoices(agent);
  const picked = chosenModel(agent, choice.model);
  const efforts = picked?.efforts ?? [];
  const reports = useMemo(() => reportsChange(blocks), [blocks]);
  const keyed = useMemo(() => lastAnswer(blocks), [blocks]); // the answer Alt+Enter puts into the page
  const told = chat.writing; // the agent is told which document is open and what is selected in it
  const selected = told ? (place?.selected ?? '') : '';
  // Remote Control: a Claude Code chat on any tab but the setup run's can be put in the Claude apps
  const remotable = agent?.kind === 'claude-code' && !tabs.tabs.find((t) => t.id === tabs.shown)?.setup;
  const remoteOn = Boolean(chat.remoteUrl);

  return (
    <aside className={`agent${embedded ? ' agent--embedded' : ''}`} aria-label="Chat with an agent">
      <header className="agent__head">
        <select
          className="input"
          aria-label="Agent"
          title={agent ? (agent.local ? `This agent runs on ${agent.sends_to}.` : `What the agent reads here is sent to ${agent.sends_to}.`) : ''}
          value={agent?.id ?? ''}
          onChange={(e) => chat.choose({ agent: e.target.value, model: '' })}
        >
          {(chat.agents ?? []).map((a) => (
            <option key={a.id} value={a.id}>
              {a.label}
              {a.available ? '' : ' (not ready)'}
            </option>
          ))}
        </select>
        {agent?.kind === 'claude-code' ? (
          <>
            <select className="input" aria-label="Model" title={picked?.about ?? ''} value={choice.model} onChange={(e) => chat.choose({ model: e.target.value })}>
              {choices
                .filter((c) => !c.more)
                .map((c) => (
                  <option key={c.value} value={c.value} title={c.about}>
                    {c.label}
                  </option>
                ))}
              {choices.some((c) => c.more) ? (
                <optgroup label="More models">
                  {choices
                    .filter((c) => c.more)
                    .map((c) => (
                      <option key={c.value} value={c.value} title={c.about}>
                        {c.label}
                      </option>
                    ))}
                </optgroup>
              ) : null}
            </select>
            {efforts.length ? (
              <select
                className="input agent__effort"
                aria-label="Effort"
                title="How long the model thinks before it answers. Higher takes longer and uses more of your plan or key. It can change between two messages."
                value={sentEffort(picked, choice.effort)}
                onChange={(e) => chat.choose({ effort: e.target.value })}
              >
                <option value="">Default effort</option>
                {efforts.map((e) => (
                  <option key={e} value={e}>
                    {EFFORT_LABEL[e] ?? e} effort
                  </option>
                ))}
              </select>
            ) : null}
          </>
        ) : agent ? (
          <>
            <input
              className="input"
              aria-label="Model"
              list="agent-models"
              placeholder="Model name"
              value={choice.model || agent.model}
              onChange={(e) => chat.choose({ model: e.target.value })}
            />
            <datalist id="agent-models">
              {models.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
          </>
        ) : null}
        {remotable ? (
          <button
            type="button"
            className={`agent__remote${remoteOn ? ' on' : ''}`}
            aria-pressed={remoteOn}
            disabled={!chat.ready || busy}
            title={!chat.ready ? 'Send a message first' : remoteOn ? 'Remote Control is on: turn it off' : 'Go on with this chat from another device (the Claude apps)'}
            onClick={() => void chat.setRemote(!remoteOn)}
          >
            Remote
          </button>
        ) : null}
        {remotable && remoteOn ? (
          <a className="agent__remotelink" href={chat.remoteUrl} target="_blank" rel="noreferrer">
            Open in Claude
          </a>
        ) : null}
        <PastChats key={wiki} wiki={wiki} disabled={chat.loading} onPick={(past) => tabs.openPast(past, { ...choice, agent: agent?.id ?? choice.agent, wiki })} />
        <button type="button" className="btn small" title="Open a new chat tab" onClick={() => tabs.open()}>
          <Plus size={13} /> New
        </button>
        {onClose ? (
          <span className="agent__moves">
            <ChatMoves />
            <button type="button" className="chatbtn" title="Close the pane (the conversation is kept)" onClick={onClose} aria-label="Close the chat pane">
              <X size={14} />
            </button>
          </span>
        ) : null}
      </header>
      <div className="agent__tabs" role="tablist" aria-label="Chats">
        {tabs.tabs.map((t) => (
          <span key={t.id} className={`agent__tab${t.id === tabs.shown ? ' on' : ''}`}>
            <button type="button" role="tab" aria-selected={t.id === tabs.shown} title={t.title} onClick={() => tabs.show(t.id)}>
              <span className="agent__tabtitle">{t.title}</span>
              {t.busy ? <span className="agent__tabbusy" aria-label="Working" /> : null}
              {t.attention ? <CircleAlert size={12} aria-label="Waits for you" /> : null}
            </button>
            <button type="button" className="agent__tabclose" aria-label={`Close ${t.title}`} title={`Close ${t.title}`} onClick={() => tabs.close(t.id)}>
              <X size={12} />
            </button>
          </span>
        ))}
      </div>
      {agent && !agent.available ? (
        <div className="agent__note warn">
          <CircleAlert size={14} /> {agent.note}
        </div>
      ) : null}

      <div className="agent__log" ref={scroller}>
        {chat.loading ? <Spinner /> : null}
        {blocks.map((block, i) => (
          <BlockView key={`${tabs.shown}-${i}`} block={block} wiki={block.wiki ?? wiki} known={knownOn(block.wiki ?? wiki)} onDecide={chat.decide} onReply={chat.reply} writing={chat.writing && !busy && !reports[i]} replaces={Boolean(place?.selected)} keyed={i === keyed && i !== chat.taken} />
        ))}
        {busy ? <Spinner label="Working" /> : null}
      </div>

      <footer className="agent__compose" onDragOver={(e) => e.preventDefault()} onDrop={onDrop}>
        <div className="agent__ask" role="radiogroup" aria-label="Which knowledge to ask" hidden={!hasWiki}>
          <span className="muted">Ask</span>
          {KNOWLEDGE.map((k) => (
            <button
              key={k.id}
              type="button"
              role="radio"
              aria-checked={choice.knowledge === k.id}
              className={choice.knowledge === k.id ? 'on' : ''}
              title={k.about}
              onClick={() => chat.choose({ knowledge: k.id })}
            >
              {k.label}
            </button>
          ))}
        </div>
        {embedded || !hasWiki ? null : <div className="agent__askhint muted">{KNOWLEDGE.find((k) => k.id === choice.knowledge)?.about}</div>}
        {selected ? (
          <div className="agent__selection" title={selected}>
            <Quote size={12} /> <span>{selectionNote(selected)}</span>
          </div>
        ) : null}
        {chat.images.length ? (
          <div className="agent__images" aria-label="Images to send">
            {chat.images.map((image, i) => (
              <span key={image.url.slice(-64) + String(i)} className="agent__image">
                <img src={image.url} alt={`Image ${i + 1}`} />
                <button type="button" aria-label={`Remove image ${i + 1}`} title="Remove" onClick={() => chat.dropImage(i)}>
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        ) : null}
        {refused ? <div className="muted agent__refused">{refused}</div> : null}
        <textarea
          ref={box}
          className="input"
          rows={3}
          placeholder={
            !agent?.available
              ? 'This agent is not ready yet'
              : chat.writing && selected
                ? 'Ask about the selected text, or to improve, shorten, expand or check its claims (Enter to send)'
                : chat.writing
                  ? 'Ask about your document, or to continue it, review it, outline it or check its claims (Enter to send)'
                  : 'Ask the agent (Enter to send, Shift+Enter for a new line)'
          }
          value={chat.draft}
          disabled={!agent?.available}
          onChange={(e) => chat.setDraft(e.target.value)}
          onKeyDown={onKey}
          onPaste={onPaste}
          onFocus={() => bridge.refresh()}
          aria-label="Message"
        />
        <div className="agent__actions">
          {agent?.edits && agent.full ? (
            <label
              className="agent__access muted"
              title={
                "Auto: Claude Code's auto mode decides each command, change and read outside the wiki's folders with its own safety check, and asks you only about a few. " +
                "Manual: it asks you before each of these. Either way it has every tool, can change the open document and the wiki, and keys, sign-in files and scheduled tasks stay closed. You can switch between two messages." +
                (autoOpen(agent, picked) ? '' : ' Claude Code does not offer auto mode for this model: it works in Manual.')
              }
            >
              Permissions{' '}
              <select className="input" value={choice.mode === 'auto' && autoOpen(agent, picked) ? 'auto' : 'full'} onChange={(e) => chat.choose({ mode: e.target.value === 'auto' ? 'auto' : 'full' })}>
                <option value="auto" disabled={!autoOpen(agent, picked)}>
                  Auto
                </option>
                <option value="full">Manual</option>
              </select>
            </label>
          ) : (
            <span />
          )}
          {busy ? (
            <button type="button" className="btn" onClick={chat.stop}>
              <Square size={13} /> Stop
            </button>
          ) : (
            <button type="button" className="btn primary" disabled={!sendable || !agent?.available} onClick={() => void chat.send()}>
              <Send size={13} /> Send
            </button>
          )}
        </div>
      </footer>
    </aside>
  );
}

/** Open a picture of the chat in a new tab: its data URL, shown in a page of its own (browsers do not open a data URL as a page). */
function openImage(url: string): void {
  const opened = window.open('', '_blank');
  if (!opened) return; // the browser blocked the new tab
  opened.opener = null;
  const page = opened.document;
  page.title = 'Image';
  page.body.style.margin = '0';
  const img = page.createElement('img');
  img.src = url;
  img.alt = 'Image';
  img.style.maxWidth = '100%';
  page.body.appendChild(img);
}

function BlockView({
  block,
  wiki,
  known,
  onDecide,
  onReply,
  writing,
  replaces,
  keyed,
}: {
  block: Block;
  wiki: string;
  known: Set<string>;
  onDecide: (requestId: string, allow: boolean) => void;
  onReply: (requestId: string, answers: Answers | null) => void;
  writing: boolean;
  /** text is selected in the open document, so text put into it takes the selection's place */
  replaces: boolean;
  /** this is the answer Alt+Enter puts into the page */
  keyed: boolean;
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
        {block.remote ? <span className="msg__remote">from another device</span> : null}
        {block.asked ? <span className="badge accent msg__asked">{block.asked === 'wiki' ? 'asked the wiki' : 'asked the papers'}</span> : null}
        {block.text}
        {block.images?.length ? (
          <div className="msg__images">
            {block.images.map((url, i) => (
              <button key={i} type="button" title="Open in a new tab" onClick={() => openImage(url)}>
                <img src={url} alt={`Image ${i + 1}`} />
              </button>
            ))}
          </div>
        ) : null}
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
            title={replaces ? 'Put this text in place of what is selected in the document' : 'Put this text into the document where the cursor is'}
            onClick={() => window.dispatchEvent(new CustomEvent('litwik:insert', { detail: block.text }))}
          >
            {replaces ? 'Replace the selection' : 'Insert at the cursor'}
            {keyed ? <kbd>Alt Enter</kbd> : null}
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
  if (block.kind === 'question') return <Questions key={block.requestId} block={block} onReply={onReply} />;
  if (block.kind === 'error') return <div className="error" style={{ margin: 0 }}>{block.message}</div>;
  if (block.kind === 'line') return <div className="muted" style={{ fontSize: 12 }}>{block.text}</div>;
  return block.note ? <div className="muted" style={{ fontSize: 12 }}>{block.note}</div> : null;
}

/** What is picked and typed for questions not answered yet, by request id: it outlives the pane, which goes away when the chat moves. */
const unanswered = new Map<string, { picked: Record<string, string[]>; typed: Record<string, string> }>();

/** The agent's questions to the person: options to pick, or their own words; answered together. */
function Questions({ block, onReply }: { block: Extract<Block, { kind: 'question' }>; onReply: (requestId: string, answers: Answers | null) => void }): JSX.Element {
  const [{ picked, typed }, setGiven] = useState(() => unanswered.get(block.requestId) ?? { picked: {}, typed: {} });
  if (block.answers !== undefined)
    return (
      <div className="ask askq">
        {block.questions.map((q) => {
          const given = block.answers?.[q.question];
          return (
            <div key={q.question} className="askq__one">
              <b>{q.question}</b>
              <div className="ask__what">{given === undefined ? 'Not answered here.' : Array.isArray(given) ? given.join(', ') : given}</div>
            </div>
          );
        })}
      </div>
    );
  const { answers, ready } = questionAnswers(block.questions, picked, typed);
  const give = (next: { picked: Record<string, string[]>; typed: Record<string, string> }): void => {
    unanswered.set(block.requestId, next);
    setGiven(next);
  };
  const pick = (question: string, label: string, many: boolean): void => {
    const now = picked[question] ?? [];
    give({
      picked: { ...picked, [question]: many ? (now.includes(label) ? now.filter((l) => l !== label) : [...now, label]) : [label] },
      typed: many ? typed : { ...typed, [question]: '' },
    });
  };
  const answer = (given: Answers | null): void => {
    unanswered.delete(block.requestId);
    onReply(block.requestId, given);
  };
  return (
    <div className="ask askq" aria-label="The agent's questions">
      {block.questions.map((q) => (
        <div key={q.question} className="askq__one">
          <b>{q.question}</b>
          <div className="askq__options" role={q.multiSelect ? 'group' : 'radiogroup'} aria-label={q.header || q.question}>
            {q.options.map((o) => {
              const on = (picked[q.question] ?? []).includes(o.label) && (q.multiSelect || !(typed[q.question] ?? '').trim());
              return (
                <button key={o.label} type="button" role={q.multiSelect ? 'checkbox' : 'radio'} aria-checked={on} className={on ? 'on' : ''} onClick={() => pick(q.question, o.label, q.multiSelect)}>
                  <span>{o.label}</span>
                  {o.description ? <small>{o.description}</small> : null}
                </button>
              );
            })}
          </div>
          <input
            className="input"
            aria-label={`${q.question}: in your own words`}
            placeholder={q.multiSelect ? 'Something else, in your own words' : 'Or in your own words'}
            value={typed[q.question] ?? ''}
            onChange={(e) => give({ picked, typed: { ...typed, [q.question]: e.target.value } })}
          />
        </div>
      ))}
      <div className="agent__actions">
        <button type="button" className="btn small primary" disabled={!ready} onClick={() => answer(answers)}>
          Answer
        </button>
        <button type="button" className="btn small" title="The agent then asks in its reply, and you answer in the message box" onClick={() => answer(null)}>
          Skip
        </button>
      </div>
    </div>
  );
}

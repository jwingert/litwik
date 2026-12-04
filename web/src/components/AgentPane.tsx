import { useQueries, useQuery } from '@tanstack/react-query';
import { Check, CircleAlert, Plus, Quote, Send, Square, Wrench, X } from 'lucide-react';
import { type JSX, type KeyboardEvent, type MouseEvent, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import type { Answers } from '../agentApi';
import { api } from '../api';
import { autoOpen, chosenModel, EFFORT_LABEL, modelChoices, sentEffort } from '../lib/agentChoice';
import { bridge, usePlace } from '../lib/bridge';
import { type Block, KNOWLEDGE, lastAnswer, questionAnswers, reportsChange, selectionNote, toolName, toolSummary, WRITING_ACTIONS } from '../lib/chat';
import { linkPassageIds, renderPage } from '../lib/markdown';
import { useChat } from './ChatProvider';
import { Spinner } from './common';

/**
 * The chat pane: the conversation with the chosen agent about the open wiki (ChatProvider holds it). It stands beside
 * the page in most views; while a document is open it is a tab of the writer's side panel (`embedded`), where it also
 * shows what is selected in the document and offers the usual requests about it.
 */
export function AgentPane({ onClose, embedded = false }: { onClose?: () => void; embedded?: boolean }): JSX.Element {
  const chat = useChat();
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
      void chat.send();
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
  const told = chat.writing && chat.withView; // the agent is told which document is open and what is selected in it
  const selected = told ? (place?.selected ?? '') : '';
  const actions = told ? WRITING_ACTIONS.filter((a) => a.selection === (selected !== '')) : [];

  return (
    <aside className={`agent${embedded ? ' agent--embedded' : ''}`} aria-label="Chat with an agent">
      <header className="agent__head">
        <select className="input" aria-label="Agent" value={agent?.id ?? ''} onChange={(e) => chat.choose({ agent: e.target.value, model: '' })}>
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
        <button type="button" className="btn small" title="Start a new chat" onClick={() => chat.reset()}>
          <Plus size={13} /> New
        </button>
        {onClose ? (
          <button type="button" className="btn small" title="Close the pane (the conversation is kept)" onClick={onClose} aria-label="Close the chat pane">
            <X size={13} />
          </button>
        ) : null}
      </header>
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
        {chat.loading ? <Spinner /> : null}
        {blocks.length === 0 && agent?.available ? (
          <p className="muted" style={{ margin: 0 }}>
            {chat.writing
              ? 'Ask for help with this document: draft or rewrite a passage, find support for a claim, check what you wrote, or just talk it through. The agent sees the document and what you have selected in it, and can put its text into the page.'
              : chat.view.startsWith('The user has Build open')
                ? 'Ask for help setting this wiki up: the scope rules, the searches of each source, the tags and their questions. The agent reads the setup, tries searches, and proposes; with the switch below on, it fills the forms in, asking before each change.'
                : 'Ask about the papers, a claim you want to cite, or the page you have open. Answers quote passages with their IDs, which open in the reader.'}
          </p>
        ) : null}
        {blocks.map((block, i) => (
          <BlockView key={i} block={block} wiki={block.wiki ?? wiki} known={knownOn(block.wiki ?? wiki)} onDecide={chat.decide} onReply={chat.reply} writing={chat.writing && !busy && !reports[i]} replaces={Boolean(place?.selected)} keyed={i === keyed && i !== chat.taken} />
        ))}
        {busy ? <Spinner label="Working" /> : null}
      </div>

      <footer className="agent__compose">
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
        {actions.length ? (
          <div className="agent__quick" aria-label="Requests about this document">
            {actions.map((a) => (
              <button
                key={a.id}
                type="button"
                title={a.prompt}
                disabled={!agent?.available}
                onClick={() => {
                  chat.setDraft(a.prompt);
                  box.current?.focus();
                }}
              >
                {a.label}
              </button>
            ))}
          </div>
        ) : null}
        <textarea
          ref={box}
          className="input"
          rows={3}
          placeholder={
            !agent?.available ? 'This agent is not ready yet' : chat.writing ? 'Ask about your document, or for a change to it (Enter to send)' : 'Ask the agent (Enter to send, Shift+Enter for a new line)'
          }
          value={chat.draft}
          disabled={!agent?.available}
          onChange={(e) => chat.setDraft(e.target.value)}
          onKeyDown={onKey}
          onFocus={() => bridge.refresh()}
          aria-label="Message"
        />
        {agent?.edits ? (
          <label className="agent__may" title="Off: the agent only reads, and answers in the chat. On: it may make changes itself, and each one is put to you first. You can switch between two messages.">
            <input
              type="checkbox"
              checked={choice.mode !== 'read'}
              disabled={(choice.mode === 'full' || choice.mode === 'auto') && agent.full === true}
              onChange={(e) => chat.choose({ mode: e.target.checked ? 'edit' : 'read' })}
            />{' '}
            Let it change {agent.edit_scope || 'your documents'} <span className="muted">(it asks before each change)</span>
          </label>
        ) : null}
        {agent?.edits && agent.full ? (
          <label
            className="agent__may"
            title="Off: the chat reads the wiki's folders and uses the wiki's tools. On: Claude also has its full set of tools in the wiki's folder, with commands, code, the web and agents of its own. It asks before a change to a file, reading outside the wiki's folders, and a command (a few harmless ones, such as a version check, run unasked), and never reads a key file. What a command you allow does is yours to judge. You can switch between two messages."
          >
            <input
              type="checkbox"
              checked={choice.mode === 'full' || choice.mode === 'auto'}
              onChange={(e) => chat.choose({ mode: e.target.checked ? 'full' : 'edit' })}
            />{' '}
            Full tools <span className="muted">(commands, code, the web; {choice.mode === 'auto' ? 'auto mode decides' : 'it asks first'})</span>
          </label>
        ) : null}
        {agent?.edits && agent.full && (choice.mode === 'full' || choice.mode === 'auto') ? (
          <label
            className="agent__may agent__may--sub"
            title={
              autoOpen(agent, picked)
                ? "Off: the chat asks you before each command, change to a file, and read outside the wiki's folders. On: Claude Code's auto mode decides each of these with its own safety check, and asks you only about a few. Keys, sign-in files and scheduled tasks stay closed either way. You can switch between two messages."
                : 'Claude Code does not offer auto mode for this model.'
            }
          >
            <input
              type="checkbox"
              checked={choice.mode === 'auto' && autoOpen(agent, picked)}
              disabled={!autoOpen(agent, picked)}
              onChange={(e) => chat.choose({ mode: e.target.checked ? 'auto' : 'full' })}
            />{' '}
            Auto mode <span className="muted">(Claude Code's safety check decides instead of asking you)</span>
          </label>
        ) : null}
        <div className="agent__actions">
          <label className="muted" title={chat.view || 'Nothing specific is open'}>
            <input type="checkbox" checked={chat.withView && chat.view !== ''} disabled={chat.view === ''} onChange={(e) => chat.setWithView(e.target.checked)} /> Tell it what I
            have open
          </label>
          {busy ? (
            <button type="button" className="btn" onClick={chat.stop}>
              <Square size={13} /> Stop
            </button>
          ) : (
            <button type="button" className="btn primary" disabled={!chat.draft.trim() || !agent?.available} onClick={() => void chat.send()}>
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
  if (block.kind === 'question') return <Questions block={block} onReply={onReply} />;
  if (block.kind === 'error') return <div className="error" style={{ margin: 0 }}>{block.message}</div>;
  if (block.kind === 'line') return <div className="muted" style={{ fontSize: 12 }}>{block.text}</div>;
  return block.note ? <div className="muted" style={{ fontSize: 12 }}>{block.note}</div> : null;
}

/** The agent's questions to the person: options to pick, or their own words; answered together. */
function Questions({ block, onReply }: { block: Extract<Block, { kind: 'question' }>; onReply: (requestId: string, answers: Answers | null) => void }): JSX.Element {
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const [typed, setTyped] = useState<Record<string, string>>({});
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
  const pick = (question: string, label: string, many: boolean): void => {
    const now = picked[question] ?? [];
    setPicked({ ...picked, [question]: many ? (now.includes(label) ? now.filter((l) => l !== label) : [...now, label]) : [label] });
    if (!many) setTyped({ ...typed, [question]: '' });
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
            onChange={(e) => setTyped({ ...typed, [q.question]: e.target.value })}
          />
        </div>
      ))}
      <div className="agent__actions">
        <button type="button" className="btn small primary" disabled={!ready} onClick={() => onReply(block.requestId, answers)}>
          Answer
        </button>
        <button type="button" className="btn small" title="The agent then asks in its reply, and you answer in the message box" onClick={() => onReply(block.requestId, null)}>
          Skip
        </button>
      </div>
    </div>
  );
}

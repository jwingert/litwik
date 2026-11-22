import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, BookMarked, Download, FileCheck2, FileDiff, ImagePlus } from 'lucide-react';
import { type FormEvent, type JSX, type MouseEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useOutletContext, useParams } from 'react-router-dom';

import { api, type WikiInfo } from '../api';
import { Empty, ErrorNote, Spinner, StatusBadge } from '../components/common';
import { type CiteOption, DraftEditor, type DraftEditorHandle } from '../components/DraftEditor';
import { ReviewPanel } from '../components/ReviewPanel';
import { type CheckReport, type DocumentFull, documentsApi, type ExportResult } from '../documentsApi';
import { citationsIn, citationText, renderDraft, wordCount } from '../lib/draft';
import { figureLabel, plural, shortCite } from '../lib/text';

const STYLES = ['', 'nature', 'apa', 'elife', 'neuron', 'cell', 'the-journal-of-neuroscience', 'vancouver'];

/** Documents you write: a list, or one document open in the editor. */
export function WriteView(): JSX.Element {
  const wiki = useOutletContext<WikiInfo>();
  const { doc } = useParams();
  return doc ? <Editor key={doc} wiki={wiki} doc={doc} /> : <DocumentList wiki={wiki} />;
}

function DocumentList({ wiki }: { wiki: WikiInfo }): JSX.Element {
  const navigate = useNavigate();
  const list = useQuery({ queryKey: ['documents', wiki.name], queryFn: () => documentsApi.list(wiki.name), staleTime: 0 });
  const [title, setTitle] = useState('');
  const [error, setError] = useState<unknown>(null);
  const create = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    try {
      const made = await documentsApi.create(wiki.name, title);
      navigate(`/${wiki.name}/write/${made.id}`);
    } catch (e) {
      setError(e);
    }
  };
  return (
    <div className="page">
      <h1>Write</h1>
      <p className="sub">
        Documents that cite this wiki's corpus. Each is a folder of plain files{list.data ? ` in ${list.data.folder}` : ''}, exported to Word
        and PDF.
      </p>
      <form className="filters" onSubmit={(e) => void create(e)}>
        <input className="input" style={{ flex: 1, minWidth: 260 }} placeholder="Title of a new document" value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Title of a new document" />
        <button className="btn primary" type="submit" disabled={!title.trim()}>
          New document
        </button>
      </form>
      {error ? <ErrorNote error={error} /> : null}
      {list.isLoading ? <Spinner /> : null}
      {list.isError ? <ErrorNote error={list.error} /> : null}
      {list.data && list.data.documents.length === 0 ? <Empty>No documents yet. Give one a title above to start.</Empty> : null}
      {list.data && list.data.documents.length > 0 ? (
        <div className="card rows">
          {list.data.documents.map((d) => (
            <div className="row" key={d.id}>
              <div>
                <Link className="title" to={`/${wiki.name}/write/${d.id}`}>
                  {d.title}
                </Link>
                <div className="meta">
                  {plural(d.words, 'word')} · {plural(d.citations, 'citation')}
                </div>
              </div>
              <div className="side">changed {d.updated}</div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

type SaveState = 'saved' | 'unsaved' | 'saving' | 'conflict' | 'error';
type Panel = 'cite' | 'figures' | 'check' | 'review';

function Editor({ wiki, doc }: { wiki: WikiInfo; doc: string }): JSX.Element {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const editor = useRef<DraftEditorHandle>(null);
  const [loaded, setLoaded] = useState<DocumentFull | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [text, setText] = useState('');
  const [state, setState] = useState<SaveState>('saved');
  const [panel, setPanel] = useState<Panel>('cite');
  const [exported, setExported] = useState<ExportResult | null>(null);
  const [working, setWorking] = useState('');
  const [problem, setProblem] = useState<unknown>(null);
  const live = useRef({ text: '', stamp: '', state: 'saved' as SaveState });
  live.current.text = text;
  live.current.state = state;

  const papers = useQuery({ queryKey: ['papers', wiki.name], queryFn: ({ signal }) => api.papers(wiki.name, signal), staleTime: 60_000 });
  const rounds = useQuery({ queryKey: ['rounds', wiki.name, doc], queryFn: () => documentsApi.rounds(wiki.name, doc), staleTime: 0 });
  const toDecide = (rounds.data ?? []).reduce((sum, r) => sum + r.open, 0);

  const adopt = useCallback((d: DocumentFull): void => {
    setLoaded(d);
    setText(d.markdown);
    live.current.stamp = d.stamp;
    setState('saved');
  }, []);

  useEffect(() => {
    documentsApi.get(wiki.name, doc).then(adopt).catch(setLoadError);
  }, [wiki.name, doc, adopt]);

  const save = useCallback(
    async (changes: { title?: string; style?: string } = {}, force = false): Promise<void> => {
      setState('saving');
      try {
        const sent = live.current.text;
        const result = await documentsApi.save(wiki.name, doc, sent, force ? null : live.current.stamp, changes);
        if (result.conflict) {
          setState('conflict');
          return;
        }
        live.current.stamp = result.stamp;
        setLoaded((d) => (d ? { ...d, title: result.title, style: result.style } : d));
        setState(live.current.text === sent ? 'saved' : 'unsaved');
      } catch (e) {
        setProblem(e);
        setState('error');
      }
    },
    [wiki.name, doc],
  );

  // save a moment after the last keystroke
  useEffect(() => {
    if (state !== 'unsaved') return;
    const timer = window.setTimeout(() => void save(), 1200);
    return () => window.clearTimeout(timer);
  }, [state, text, save]);

  // pick up changes made on disk (by the agent, or in another window) while nothing here is unsaved
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (live.current.state !== 'saved') return;
      documentsApi
        .get(wiki.name, doc)
        .then((d) => {
          if (live.current.state === 'saved' && d.stamp !== live.current.stamp) adopt(d);
          else if (live.current.state === 'saved') setLoaded((old) => (old ? { ...old, refs: d.refs, figures: d.figures } : old));
        })
        .catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [wiki.name, doc, adopt]);

  // text offered by the chat pane ("Insert into draft")
  useEffect(() => {
    const onInsert = (event: Event): void => editor.current?.insert((event as CustomEvent<string>).detail);
    window.addEventListener('litwik:insert', onInsert);
    return () => window.removeEventListener('litwik:insert', onInsert);
  }, []);

  // leaving the page: write what is not saved yet
  useEffect(
    () => () => {
      if (live.current.state === 'unsaved') void documentsApi.save(wiki.name, doc, live.current.text, live.current.stamp).catch(() => undefined);
      void queryClient.invalidateQueries({ queryKey: ['documents', wiki.name] });
    },
    [wiki.name, doc, queryClient],
  );

  // the draft after a reviewer's change was merged into it on disk
  const adoptText = useCallback((markdown: string, stamp: string): void => {
    setText(markdown);
    live.current.text = markdown;
    live.current.stamp = stamp;
    setState('saved');
  }, []);

  const onChange = (value: string): void => {
    setText(value);
    setState((s) => (s === 'conflict' ? s : 'unsaved'));
  };

  const refresh = async (): Promise<void> => {
    const d = await documentsApi.get(wiki.name, doc);
    setLoaded((old) => (old ? { ...old, refs: d.refs, figures: d.figures } : d));
  };

  const corpus = useMemo(() => new Map((papers.data ?? []).map((p) => [p.citekey, p.cite])), [papers.data]);
  const refs = useMemo(() => new Map((loaded?.refs ?? []).map((r) => [r.key, r.label])), [loaded?.refs]);
  const cites: CiteOption[] = useMemo(
    () => [
      ...(loaded?.refs ?? []).map((r) => ({ key: r.key, detail: r.label })),
      ...[...corpus].filter(([key]) => !refs.has(key)).map(([key, cite]) => ({ key, detail: `${cite} (corpus)` })),
    ],
    [loaded?.refs, corpus, refs],
  );
  const html = useMemo(
    () =>
      renderDraft(text, {
        label: (key) => refs.get(key) ?? corpus.get(key) ?? null,
        link: (c) => (corpus.has(c.key) ? `/${wiki.name}/paper/${c.key}${c.pid ? `?p=${c.key}%23${c.pid}` : ''}` : null),
        file: (path) => documentsApi.fileUrl(wiki.name, doc, path),
      }),
    [text, refs, corpus, wiki.name, doc],
  );

  const follow = (event: MouseEvent<HTMLDivElement>): void => {
    const anchor = (event.target as HTMLElement).closest('a');
    const href = anchor?.getAttribute('href') ?? '';
    if (anchor && href.startsWith('/') && !anchor.target) {
      event.preventDefault();
      navigate(href);
    }
  };

  const runExport = async (format: 'docx' | 'pdf'): Promise<void> => {
    setWorking(format);
    setProblem(null);
    try {
      if (live.current.state === 'unsaved') await save();
      const result = await documentsApi.export(wiki.name, doc, format);
      setExported(result);
      const link = document.createElement('a');
      link.href = result.url;
      link.download = result.name;
      link.click();
      void refresh();
    } catch (e) {
      setProblem(e);
    } finally {
      setWorking('');
    }
  };

  if (loadError) return <div className="page"><ErrorNote error={loadError} /></div>;
  if (!loaded) return <div className="page"><Spinner /></div>;

  return (
    <div className="write">
      <header className="write__bar">
        <Link className="btn small" to={`/${wiki.name}/write`} title="All documents">
          <ArrowLeft size={13} />
        </Link>
        <input
          className="write__title"
          defaultValue={loaded.title}
          aria-label="Document title"
          onBlur={(e) => e.target.value.trim() && e.target.value !== loaded.title && void save({ title: e.target.value.trim() })}
        />
        <span className={`badge ${state === 'saved' ? 'ok' : state === 'conflict' || state === 'error' ? 'bad' : 'warn'}`}>
          {state === 'saved' ? 'saved' : state === 'saving' ? 'saving' : state === 'unsaved' ? 'not saved yet' : state === 'conflict' ? 'changed on disk' : 'not saved'}
        </span>
        <span className="muted">
          {plural(wordCount(text), 'word')} · {plural(citationsIn(text).length, 'citation')}
        </span>
        <span style={{ flex: 1 }} />
        <select className="input" aria-label="Citation style" value={loaded.style} onChange={(e) => void save({ style: e.target.value })} title="Citation style for the export">
          {STYLES.map((s) => (
            <option key={s} value={s}>
              {s ? s : 'Chicago author-date'}
            </option>
          ))}
        </select>
        <button type="button" className="btn" disabled={!loaded.can_export.docx || working !== ''} onClick={() => void runExport('docx')}>
          <Download size={14} /> {working === 'docx' ? 'Writing' : 'Word'}
        </button>
        <button type="button" className="btn" disabled={!loaded.can_export.pdf || working !== ''} onClick={() => void runExport('pdf')}>
          <Download size={14} /> {working === 'pdf' ? 'Writing' : 'PDF'}
        </button>
      </header>
      {state === 'conflict' ? (
        <div className="write__notice bad">
          The draft was changed on disk since you opened it (by the agent, or in another window).
          <button type="button" className="btn small" onClick={() => void documentsApi.get(wiki.name, doc).then(adopt)}>
            Load that version
          </button>
          <button type="button" className="btn small" onClick={() => void save({}, true)}>
            Keep mine
          </button>
        </div>
      ) : null}
      {problem ? (
        <div className="write__notice bad">{problem instanceof Error ? problem.message : String(problem)}</div>
      ) : exported ? (
        <div className="write__notice">
          Saved {exported.path}
          {exported.warnings.length ? ` · ${plural(exported.warnings.length, 'warning')}: ${exported.warnings.slice(0, 2).join(' ')}` : ''}
        </div>
      ) : !loaded.can_export.docx ? (
        <div className="write__notice bad">Export needs Pandoc, which was not found on this machine.</div>
      ) : null}
      <div className="write__body">
        <DraftEditor ref={editor} value={text} onChange={onChange} cites={cites} />
        <div className="write__preview prose" onClick={follow} dangerouslySetInnerHTML={{ __html: html }} />
        <aside className="reader__side write__side">
          <div className="sidehead">
            <div className="tabs" role="tablist">
              <button type="button" role="tab" aria-selected={panel === 'cite'} onClick={() => setPanel('cite')}>
                <BookMarked size={13} /> Cite
              </button>
              <button type="button" role="tab" aria-selected={panel === 'figures'} onClick={() => setPanel('figures')}>
                <ImagePlus size={13} /> Figures
              </button>
              <button type="button" role="tab" aria-selected={panel === 'check'} onClick={() => setPanel('check')}>
                <FileCheck2 size={13} /> Check
              </button>
              <button type="button" role="tab" aria-selected={panel === 'review'} onClick={() => setPanel('review')} title="Send to co-authors as a Word file, and merge what comes back">
                <FileDiff size={13} /> Review{toDecide ? <span className="count">{toDecide}</span> : null}
              </button>
            </div>
          </div>
          <div className="scroll">
            {panel === 'cite' ? (
              <CitePanel wiki={wiki.name} doc={doc} onInsert={(t) => editor.current?.insert(t)} onChanged={() => void refresh()} />
            ) : panel === 'figures' ? (
              <FigurePanel wiki={wiki.name} doc={doc} loaded={loaded} cited={[...new Set(citationsIn(text).map((c) => c.key))].filter((k) => corpus.has(k))} onInsert={(t) => editor.current?.insert(t)} onChanged={() => void refresh()} />
            ) : panel === 'check' ? (
              <CheckPanel wiki={wiki.name} doc={doc} beforeCheck={() => (live.current.state === 'unsaved' ? save() : Promise.resolve())} onReveal={(t) => editor.current?.reveal(t) ?? false} onInsert={(t) => editor.current?.insert(t)} onChanged={() => void refresh()} />
            ) : (
              <ReviewPanel
                wiki={wiki.name}
                doc={doc}
                canSend={loaded.can_export.docx}
                canTrack={loaded.can_export.pdf}
                beforeAct={() => (live.current.state === 'unsaved' ? save() : Promise.resolve())}
                onDraft={adoptText}
                onReveal={(t) => editor.current?.reveal(t) ?? false}
              />
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

function CitePanel({ wiki, doc, onInsert, onChanged }: { wiki: string; doc: string; onInsert: (text: string) => void; onChanged: () => void }): JSX.Element {
  const [draft, setDraft] = useState('');
  const [q, setQ] = useState('');
  const [doi, setDoi] = useState('');
  const [error, setError] = useState<unknown>(null);
  const passages = useQuery({ queryKey: ['search', wiki, q, 'cite'], queryFn: ({ signal }) => api.search(wiki, q, { k: 6, rerank: true }, signal), enabled: q !== '' });
  const works = useQuery({ queryKey: ['works', wiki, q, 'cite'], queryFn: ({ signal }) => api.works(wiki, { q, limit: 6 }, signal), enabled: q !== '' });

  const cite = async (source: { citekey?: string; work?: string; doi?: string }, pid?: string): Promise<void> => {
    setError(null);
    try {
      const entry = await documentsApi.cite(wiki, doc, source);
      onInsert(citationText(entry.key, pid));
      onChanged();
    } catch (e) {
      setError(e);
    }
  };

  return (
    <div className="panel">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setQ(draft.trim());
        }}
      >
        <input className="input" style={{ width: '100%' }} placeholder="The claim you want to support" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="The claim you want to support" />
      </form>
      <p className="muted small">Finds passages in the papers read in full text, and works in scope by abstract. Inserting adds the work to this document's reference list.</p>
      {error ? <ErrorNote error={error} /> : null}
      {passages.isFetching ? <Spinner label="Searching" /> : null}
      {passages.data?.hits.length ? <h4>Passages</h4> : null}
      {(passages.data?.hits ?? []).map((h) => (
        <div className="ref" key={h.pid}>
          <b>{h.cite}</b> <span className="muted">{h.kind === 'figure' ? figureLabel(h.pid) : h.section}</span>
          <div className="quote">{h.text.length > 320 ? `${h.text.slice(0, 320)}…` : h.text}</div>
          <button type="button" className="btn small" onClick={() => void cite({ citekey: h.pid.split('#')[0] ?? '' }, h.pid)}>
            Cite this passage
          </button>{' '}
          <Link className="small" to={`/${wiki}/paper/${h.pid.split('#')[0]}?p=${encodeURIComponent(h.pid)}`}>
            Read it
          </Link>
        </div>
      ))}
      {works.data?.items.length ? <h4>Works in scope</h4> : null}
      {(works.data?.items ?? []).map((w) => (
        <div className="ref" key={w.id}>
          {w.title}
          <div className="meta muted">
            {shortCite(w)} {w.venue ? `· ${w.venue}` : ''} <StatusBadge work={w} />
          </div>
          <button type="button" className="btn small" onClick={() => void cite(w.citekey ? { citekey: w.citekey } : { work: w.id })}>
            Cite
          </button>
        </div>
      ))}
      <h4>By DOI</h4>
      <form
        className="filters"
        style={{ margin: '0 16px 16px' }}
        onSubmit={(e) => {
          e.preventDefault();
          if (doi.trim()) void cite({ doi: doi.trim() });
        }}
      >
        <input className="input" style={{ flex: 1, minWidth: 0 }} placeholder="10.1038/…" value={doi} onChange={(e) => setDoi(e.target.value)} aria-label="DOI" />
        <button className="btn small" type="submit">
          Cite
        </button>
      </form>
    </div>
  );
}

function FigurePanel({ wiki, doc, loaded, cited, onInsert, onChanged }: { wiki: string; doc: string; loaded: DocumentFull; cited: string[]; onInsert: (text: string) => void; onChanged: () => void }): JSX.Element {
  const [error, setError] = useState<unknown>(null);
  const [paper, setPaper] = useState('');
  const chosen = paper || cited[0] || '';
  const figures = useQuery({ queryKey: ['paper', wiki, chosen], queryFn: ({ signal }) => api.paper(wiki, chosen, signal), enabled: chosen !== '' });

  const add = async (source: { figure?: string; name?: string; data?: string }): Promise<void> => {
    setError(null);
    try {
      const made = await documentsApi.addFigure(wiki, doc, source);
      onInsert(`\n\n${made.markdown}\n\n`);
      onChanged();
    } catch (e) {
      setError(e);
    }
  };
  const upload = (file: File | undefined): void => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => void add({ name: file.name, data: String(reader.result).split(',')[1] ?? '' });
    reader.readAsDataURL(file);
  };

  return (
    <div className="panel">
      {error ? <ErrorNote error={error} /> : null}
      <h4>Your own figure</h4>
      <p style={{ margin: '0 16px 12px' }}>
        <input type="file" accept="image/*" aria-label="Upload a figure" onChange={(e) => upload(e.target.files?.[0])} />
      </p>
      {loaded.figures.length ? <h4>In this document</h4> : null}
      {loaded.figures.map((name) => (
        <div className="ref" key={name}>
          <img className="thumb" src={documentsApi.fileUrl(wiki, doc, `figures/${name}`)} alt="" />
          <div className="meta">{name}</div>
          <button type="button" className="btn small" onClick={() => onInsert(`\n\n![Figure caption](figures/${name})\n\n`)}>
            Insert
          </button>
        </div>
      ))}
      <h4>From a paper you cite</h4>
      {cited.length === 0 ? (
        <p className="muted small">Cite a paper of the corpus first; its figures are then offered here.</p>
      ) : (
        <p style={{ margin: '0 16px 8px' }}>
          <select className="input" style={{ width: '100%' }} value={chosen} onChange={(e) => setPaper(e.target.value)} aria-label="Paper">
            {cited.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </p>
      )}
      {figures.isFetching ? <Spinner /> : null}
      {(figures.data?.figures ?? [])
        .filter((f) => f.has_image)
        .map((f) => (
          <div className="ref" key={f.id}>
            <img className="thumb" src={api.figureImage(wiki, f.id, 480)} alt="" loading="lazy" />
            <div className="meta">
              <b>{f.label || figureLabel(f.id)}</b> {f.legend_start}…
            </div>
            <button type="button" className="btn small" onClick={() => void add({ figure: f.id })}>
              Copy in and insert
            </button>
          </div>
        ))}
      <p className="muted small">A published figure can be reused outside your own notes only as its licence allows.</p>
    </div>
  );
}

function CheckPanel({ wiki, doc, beforeCheck, onReveal, onInsert, onChanged }: { wiki: string; doc: string; beforeCheck: () => Promise<void>; onReveal: (text: string) => boolean; onInsert: (text: string) => void; onChanged: () => void }): JSX.Element {
  const [report, setReport] = useState<CheckReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await beforeCheck();
      setReport(await documentsApi.check(wiki, doc));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const shown = (report?.sentences ?? []).filter((s) => s.flags.length || s.suggestion);
  return (
    <div className="panel">
      <p style={{ margin: '12px 16px' }}>
        <button type="button" className="btn primary" onClick={() => void run()} disabled={busy}>
          {busy ? 'Checking' : 'Check the draft against the corpus'}
        </button>
      </p>
      <p className="muted small">
        Scores each sentence against the passage or paper it cites, and finds a passage for uncited sentences the corpus covers. It retrieves
        and scores; whether a passage supports a sentence is yours to judge.
      </p>
      {error ? <ErrorNote error={error} /> : null}
      {report ? (
        <p className="small" style={{ margin: '0 16px 8px' }}>
          {plural(report.summary.sentences, 'sentence')}: {report.summary.cited} cited, <b>{report.summary.flagged} to look at</b>,{' '}
          {report.summary.could_cite} could cite a passage.
        </p>
      ) : null}
      {report && shown.length === 0 ? <Empty>Nothing to look at.</Empty> : null}
      {shown.map((s, i) => (
        <div className="ref" key={i}>
          <button type="button" className="linklike" title="Find this sentence in the draft" onClick={() => onReveal(s.sentence.slice(0, 40)) || onReveal(s.sentence.slice(0, 18))}>
            {s.sentence}
          </button>
          {s.flags.map((f) => (
            <div className="flag" key={f}>
              {f}
            </div>
          ))}
          {s.suggestion ? (
            <div className="suggest">
              Could cite <b>{s.suggestion.cite}</b> ({s.suggestion.pid.split('#')[1]}, relevance {s.suggestion.relevance.toFixed(2)}):
              <div className="quote">{s.suggestion.text}</div>
              <button
                type="button"
                className="btn small"
                onClick={() => {
                  const [citekey = ''] = s.suggestion?.pid.split('#') ?? [];
                  void documentsApi.cite(wiki, doc, { citekey }).then((entry) => {
                    onInsert(` ${citationText(entry.key, s.suggestion?.pid)}`);
                    onChanged();
                  });
                }}
              >
                Insert the citation at the cursor
              </button>{' '}
              <Link className="small" to={`/${wiki}/paper/${s.suggestion.pid.split('#')[0]}?p=${encodeURIComponent(s.suggestion.pid)}`}>
                Read it
              </Link>
            </div>
          ) : null}
        </div>
      ))}
    </div>
  );
}

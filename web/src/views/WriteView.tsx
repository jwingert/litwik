import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, BookMarked, Download, FileCheck2, FileDiff, FileCode2, FileText, FolderOpen, FolderPlus, History, ImagePlus, MessageSquare, Upload, X } from 'lucide-react';
import { type FormEvent, type JSX, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useOutletContext, useParams } from 'react-router-dom';

import { headersFor } from '../lib/request';
import { api, type WikiInfo } from '../api';
import { AgentPane } from '../components/AgentPane';
import { Empty, ErrorNote, Spinner, StatusBadge } from '../components/common';
import { ReviewBar } from '../components/ReviewBar';
import { ReviewMargin } from '../components/ReviewMargin';
import { ReviewPanel } from '../components/ReviewPanel';
import { RichEditor, type RichEditorHandle } from '../components/RichEditor';
import { Splitter } from '../components/Splitter';
import { useReview } from '../components/useReview';
import { type CheckReport, type DocumentFull, documentsApi, type ExportResult, type Imported, type LinkedFile, type LinkedFolder, type Support } from '../documentsApi';
import { connectDocument, setPlace } from '../lib/bridge';
import { placeContext, REWORD_REQUEST, VERIFY_REQUEST } from '../lib/chat';
import { citeLabel, citesIn, citeValue, citeValues, noteStats, type StyledCitations, sentenceVerdict, wordCount } from '../lib/draft';
import { paperPath } from '../lib/follow';
import type { PageSetup } from '../lib/page';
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
  const queryClient = useQueryClient();
  const [title, setTitle] = useState('');
  const [folder, setFolder] = useState<string | null>(null); // the field to change the folder, when open
  const [folderError, setFolderError] = useState<unknown>(null);
  const [folderSaving, setFolderSaving] = useState(false);
  const [notReloaded, setNotReloaded] = useState<string[]>([]); // wikis that kept their old folder at the last Save
  // The folder shows, and can be changed, even when the list of documents could not be read.
  const shownFolder = list.data?.folder ?? wiki.documents_dir;
  const saveFolder = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    if (folder === null) return;
    setFolderSaving(true);
    setFolderError(null);
    setNotReloaded([]);
    try {
      const answer = await documentsApi.setFolder(folder.trim());
      setFolder(null);
      setNotReloaded(answer.not_reloaded);
      void queryClient.invalidateQueries({ queryKey: ['documents'] });
      void queryClient.invalidateQueries({ queryKey: ['wikis'] });
    } catch (e) {
      setFolderError(e);
    } finally {
      setFolderSaving(false);
    }
  };
  const [error, setError] = useState<unknown>(null);
  const [importing, setImporting] = useState('');
  const picker = useRef<HTMLInputElement>(null);
  const create = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    try {
      const made = await documentsApi.create(wiki.name, title);
      navigate(`/${wiki.name}/write/${made.id}`);
    } catch (e) {
      setError(e);
    }
  };
  /** A Word file becomes a document of its own; what was not carried over is said once, on the document. */
  const importWord = (file: File | undefined): void => {
    if (!file) return;
    setError(null);
    setImporting(file.name);
    const reader = new FileReader();
    reader.onerror = () => {
      setImporting('');
      setError(new Error(`${file.name} could not be read`));
    };
    reader.onload = async () => {
      try {
        const made = await documentsApi.importWord(wiki.name, file.name, String(reader.result).split(',')[1] ?? '');
        try {
          sessionStorage.setItem(`${IMPORT_NOTE}${made.id}`, JSON.stringify(made.imported));
        } catch {
          // (no storage: the document opens without the note)
        }
        navigate(`/${wiki.name}/write/${made.id}`);
      } catch (e) {
        setError(e);
      } finally {
        setImporting('');
      }
    };
    reader.readAsDataURL(file);
  };
  return (
    <div className="page">
      <h1>Write</h1>
      <p className="sub">
        Documents that cite this wiki's corpus, written on a page as in Word and exported to Word and PDF. Each is a folder of files
        {list.data ? ` in ${list.data.folder}` : ''}.
      </p>
      {folder === null ? (
          <div className="filters">
            <span className="muted">
              Folder: <code>{shownFolder}</code>
            </span>
            <button className="btn small" type="button" title="The folder that holds the documents of every wiki" onClick={() => {
              setFolder(shownFolder);
              setFolderError(null);
              setNotReloaded([]);
            }}>
              <FolderOpen size={13} /> Change…
            </button>
          </div>
        ) : (
          <form className="filters" onSubmit={(e) => void saveFolder(e)}>
            <input
              className="input"
              style={{ flex: 1, minWidth: 260 }}
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              placeholder="The folder's full path, or empty for the default"
              aria-label="The documents folder's full path"
              spellCheck={false}
            />
            <button className="btn primary small" type="submit" disabled={folderSaving}>
              Save
            </button>
            <button className="btn small" type="button" disabled={folderSaving} onClick={() => setFolder(null)}>
              Cancel
            </button>
          </form>
        )}
      {folder !== null && folderError ? <ErrorNote error={folderError} /> : null}
      {folder === null && notReloaded.length > 0 ? (
        <ErrorNote
          error={`The folder is saved, but ${notReloaded.join(', ')} could not be read again: new documents made there still go to the old folder.`}
        />
      ) : null}
      <form className="filters" onSubmit={(e) => void create(e)}>
        <input className="input" style={{ flex: 1, minWidth: 260 }} placeholder="Title of a new document" value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Title of a new document" />
        <button className="btn primary" type="submit" disabled={!title.trim()}>
          New document
        </button>
        <button className="btn" type="button" disabled={importing !== ''} onClick={() => picker.current?.click()} title="Make a document from a Word file (.docx)">
          <Upload size={14} /> {importing ? 'Reading the file' : 'Import from Word'}
        </button>
        <input
          ref={picker}
          type="file"
          hidden
          accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          aria-label="A Word file to import"
          onChange={(e) => {
            importWord(e.target.files?.[0]);
            e.target.value = '';
          }}
        />
      </form>
      {error ? <ErrorNote error={error} /> : null}
      {list.isLoading ? <Spinner /> : null}
      {list.isError ? <ErrorNote error={list.error} /> : null}
      {list.data && list.data.documents.length === 0 ? <Empty>No documents yet. Give one a title above to start, or import a Word file.</Empty> : null}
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
/** Where the note of an import waits, by document, until the document is opened (this browser tab only). */
const IMPORT_NOTE = 'litwik.imported.';

/** What an import left for this document to say, read once. */
function importNote(doc: string): Imported | null {
  try {
    const kept = sessionStorage.getItem(`${IMPORT_NOTE}${doc}`);
    if (!kept) return null;
    sessionStorage.removeItem(`${IMPORT_NOTE}${doc}`);
    return JSON.parse(kept) as Imported;
  } catch {
    return null;
  }
}
/** A part of the draft to check: its blocks, the text selected in them ('' for whole blocks), and when it was asked for. */
interface CheckPart {
  blocks: string[];
  text: string;
  n: number;
}
/** The badge beside the Keep .docx switch, by the copy's state (docxcopy.state). */
const DOCX_COPY: Record<Exclude<DocumentFull['docx_copy_state'], 'off'>, { label: string; tone: 'ok' | 'warn' | 'bad' }> = {
  current: { label: 'copy current', tone: 'ok' },
  warnings: { label: 'copy has warnings', tone: 'warn' },
  waiting: { label: 'copy waiting', tone: 'warn' },
  open: { label: 'open in Word', tone: 'warn' },
  failed: { label: 'copy failed', tone: 'bad' },
};

type Panel = 'chat' | 'cite' | 'figures' | 'files' | 'check';
const PANELS: Panel[] = ['chat', 'cite', 'figures', 'files', 'check'];
const PANEL_KEPT = 'litwik.write.panel';

/** The side panel last used, or the chat. */
function keptPanel(): Panel {
  try {
    const kept = localStorage.getItem(PANEL_KEPT) as Panel | null;
    return kept && PANELS.includes(kept) ? kept : 'chat';
  } catch {
    return 'chat';
  }
}

function Editor({ wiki, doc }: { wiki: WikiInfo; doc: string }): JSX.Element {
  const queryClient = useQueryClient();
  const editor = useRef<RichEditorHandle>(null);
  const [loaded, setLoaded] = useState<DocumentFull | null>(null);
  const [imported, setImported] = useState<Imported | null>(() => importNote(doc));
  const [loadError, setLoadError] = useState<unknown>(null);
  const [text, setText] = useState('');
  const [state, showState] = useState<SaveState>('saved');
  const [panel, showPanel] = useState<Panel>(keptPanel);
  // in a narrow window the side panel slides over the page when it is called for, and is put away again
  const [drawer, setDrawer] = useState(false);
  // Share & review stands in the side panel's place while it is open; closing it brings back the tab that was there
  const [reviewing, setReviewing] = useState(false);
  const shown = useRef({ panel, drawer, reviewing });
  shown.current = { panel, drawer, reviewing };
  const setPanel = useCallback((next: Panel): void => {
    showPanel(next);
    setReviewing(false);
    setDrawer(true);
    try {
      localStorage.setItem(PANEL_KEPT, next);
    } catch {
      /* remembering the panel is a convenience only */
    }
  }, []);
  const [claim, setClaim] = useState({ text: '', n: 0 });
  // the part of the draft a check was asked for (Verify on a selection, or on the paragraph the cursor is in)
  const [part, setPart] = useState<CheckPart | null>(null);
  const [savedAt, setSavedAt] = useState('');
  const [exported, setExported] = useState<ExportResult | null>(null);
  const [working, setWorking] = useState('');
  const [problem, setProblem] = useState<unknown>(null);
  const live = useRef({ text: '', stamp: '', state: 'saved' as SaveState });
  live.current.text = text;
  /** The save state, for the page and at once for what asks before the page is drawn again. */
  const setState = useCallback((next: SaveState): void => {
    live.current.state = next;
    showState(next);
  }, []);
  // the stamp of the draft as last saved here, or as read: known at once, and to the page
  const [stamp, showStamp] = useState('');
  const setStamp = useCallback((next: string): void => {
    live.current.stamp = next;
    showStamp(next);
  }, []);
  const saving = useRef<Promise<void> | null>(null); // the save in flight
  const holds = useRef(0); // the decisions on review changes being taken into the draft
  /** Whether an answer asked for when the draft had the stamp `asked` can still be shown: nothing typed, saved or decided since. */
  const fresh = useCallback((asked: string): boolean => live.current.state === 'saved' && live.current.stamp === asked && holds.current === 0, []);

  const papers = useQuery({ queryKey: ['papers', wiki.name], queryFn: ({ signal }) => api.papers(wiki.name, signal), staleTime: 60_000 });
  const rounds = useQuery({ queryKey: ['rounds', wiki.name, doc], queryFn: () => documentsApi.rounds(wiki.name, doc), staleTime: 0 });
  const toDecide = (rounds.data ?? []).reduce((sum, r) => sum + r.open, 0);

  const adopt = useCallback((d: DocumentFull): void => {
    setLoaded(d);
    setText(d.html);
    live.current.text = d.html;
    setStamp(d.stamp);
    setState('saved');
  }, [setState, setStamp]);

  // loaded once per document: another wiki chosen in the switcher keeps the editor's text (the document is the same one)
  useEffect(() => {
    documentsApi.get(wiki.name, doc).then(adopt).catch(setLoadError);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc, adopt]);

  const write = useCallback(
    async (changes: { title?: string; style?: string; page?: PageSetup; docx_copy?: boolean } = {}, force = false): Promise<void> => {
      const settingsOnly = Object.keys(changes).length > 0 && live.current.state === 'saved';
      if (!settingsOnly) setState('saving');
      try {
        const sent = live.current.text;
        const result = await documentsApi.save(wiki.name, doc, settingsOnly ? null : sent, force ? null : live.current.stamp, changes);
        if (result.conflict) {
          setState('conflict');
          return;
        }
        setStamp(result.stamp);
        setLoaded((d) =>
          d
            ? {
                ...d,
                title: result.title,
                style: result.style,
                page: result.page,
                docx_copy: result.docx_copy,
                // the state until the next look of the 4 s poll
                docx_copy_state: changes.docx_copy === undefined ? d.docx_copy_state : result.docx_copy ? 'waiting' : 'off',
                docx_copy_warnings: changes.docx_copy === undefined ? d.docx_copy_warnings : [],
              }
            : d,
        );
        if (!settingsOnly) {
          setState(live.current.text === sent ? 'saved' : 'unsaved');
          setSavedAt(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
        }
      } catch (e) {
        setProblem(e);
        setState('error');
      }
    },
    [wiki.name, doc, setState, setStamp],
  );
  const save = useCallback(
    (...what: Parameters<typeof write>): Promise<void> => {
      const mine: Promise<void> = Promise.all([saving.current, write(...what)]).then(() => {
        if (saving.current === mine) saving.current = null;
      });
      saving.current = mine;
      return mine;
    },
    [write],
  );
  /** Wait until nothing is being saved or left to save; whether the draft on disk is then the one on screen. */
  const settle = useCallback(async (): Promise<boolean> => {
    while (saving.current || live.current.state === 'unsaved') await (saving.current ?? save());
    return live.current.state === 'saved';
  }, [save]);

  // autosave: a moment after the last change
  useEffect(() => {
    if (state !== 'unsaved') return;
    const timer = window.setTimeout(() => void save(), 1000);
    return () => window.clearTimeout(timer);
  }, [state, text, save]);

  // and at once when the window is hidden or closed, so nothing typed is lost
  useEffect(() => {
    const hidden = (): void => {
      if (document.visibilityState === 'hidden' && live.current.state === 'unsaved') void save();
    };
    const closing = (event: BeforeUnloadEvent): void => {
      if (live.current.state !== 'unsaved') return;
      const request = documentsApi.saveRequest(wiki.name, doc, live.current.text, live.current.stamp);
      if (request.body.length < 60_000) {
        // a request the browser finishes after the page is gone (it takes bodies up to about 64 kB)
        void fetch(request.url, { method: 'PUT', keepalive: true, headers: headersFor(request.body), body: request.body });
      } else {
        void save();
        event.preventDefault(); // a long document: ask the browser to wait for the save
      }
    };
    document.addEventListener('visibilitychange', hidden);
    window.addEventListener('beforeunload', closing);
    return () => {
      document.removeEventListener('visibilitychange', hidden);
      window.removeEventListener('beforeunload', closing);
    };
  }, [wiki.name, doc, save]);

  // pick up changes made on disk (by the agent, or in another window) while nothing here is unsaved
  useEffect(() => {
    const timer = window.setInterval(() => {
      const asked = live.current.stamp;
      if (!fresh(asked)) return;
      documentsApi
        .get(wiki.name, doc)
        .then((d) => {
          if (!fresh(asked)) return;
          if (d.stamp !== asked) adopt(d);
          else
            setLoaded((old) =>
              old
                ? {
                    ...old,
                    refs: d.refs,
                    figures: d.figures,
                    docx_copy: d.docx_copy,
                    docx_copy_state: d.docx_copy_state,
                    docx_copy_warnings: d.docx_copy_warnings,
                  }
                : old,
            );
        })
        .catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [wiki.name, doc, adopt, fresh]);

  // text offered by the chat (the button under an answer): it goes in at the cursor, or takes the selection's place
  useEffect(() => {
    const onInsert = (event: Event): void => editor.current?.insertText((event as CustomEvent<string>).detail);
    window.addEventListener('litwik:insert', onInsert);
    return () => window.removeEventListener('litwik:insert', onInsert);
  }, []);

  // the chat was called for (the Chat button, "Ask the agent" on a selection, a prepared request): bring its tab forward
  useEffect(() => {
    const onChat = (event: Event): void => {
      // the Chat button of the top bar puts the panel away again when the chat is already showing
      if ((event as CustomEvent<string>).detail === 'toggle' && shown.current.drawer && !shown.current.reviewing && shown.current.panel === 'chat') setDrawer(false);
      else setPanel('chat');
    };
    window.addEventListener('litwik:chat', onChat);
    window.addEventListener('litwik:ask', onChat);
    window.addEventListener('litwik:send', onChat);
    return () => {
      window.removeEventListener('litwik:chat', onChat);
      window.removeEventListener('litwik:ask', onChat);
      window.removeEventListener('litwik:send', onChat);
    };
  }, [setPanel]);

  // leaving the page: write what is not saved yet. A wiki switch keeps the page (the document is the same), so this
  // runs on a document change or on leaving only; it reads the wiki at that moment, and a switch leaves the text to the
  // autosave, which holds the stamp (a save here would change the file under that stamp: a false conflict).
  const wikiName = useRef(wiki.name);
  wikiName.current = wiki.name;
  useEffect(
    () => () => {
      if (live.current.state === 'unsaved') void documentsApi.save(wikiName.current, doc, live.current.text, live.current.stamp).catch(() => undefined);
      void queryClient.invalidateQueries({ queryKey: ['documents', wikiName.current] });
    },
    [doc, queryClient],
  );

  // the draft after a reviewer's change was merged into it on disk. With something unsaved here nothing is done: the
  // next save then finds the draft changed on disk, and says so.
  const adoptText = useCallback((html: string, stamp: string): void => {
    if (live.current.state !== 'saved') return;
    editor.current?.load(html);
    setText(html);
    live.current.text = html;
    setStamp(stamp);
  }, [setStamp]);
  const hold = useCallback((on: boolean): void => {
    holds.current += on ? 1 : -1;
    editor.current?.hold(holds.current > 0);
  }, []);

  // the returned copy that is reviewed over the draft
  const onDisk = useCallback((asked: string): boolean => live.current.state === 'saved' && live.current.stamp === asked, []);
  const review = useReview({ wiki: wiki.name, doc, editor, stamp, saved: state === 'saved', onDisk, draft: { hold, settle, adopt: adoptText } });

  const onChange = useCallback((value: string): void => {
    setText(value);
    live.current.text = value;
    if (live.current.state !== 'conflict') setState('unsaved');
  }, [setState]);

  const refresh = async (): Promise<void> => {
    const d = await documentsApi.get(wiki.name, doc);
    setLoaded((old) => (old ? { ...old, refs: d.refs, figures: d.figures, folders: d.folders } : d));
  };
  // the folders linked to this document, for the chat to be told of
  const linkedNames = useRef<string[]>([]);
  linkedNames.current = (loaded?.folders ?? []).filter((f) => f.exists).map((f) => f.name);

  const corpus = useMemo(() => new Map((papers.data ?? []).map((p) => [p.citekey, p.cite])), [papers.data]);
  const refs = useMemo(() => new Map((loaded?.refs ?? []).map((r) => [r.key, r.label])), [loaded?.refs]);
  const label = useCallback((cites: string): string => citeLabel(cites, (key) => refs.get(key) ?? corpus.get(key) ?? null), [refs, corpus]);
  const fileUrl = useCallback((src: string): string => (/^(https?:|data:|\/)/.test(src) ? src : documentsApi.fileUrl(wiki.name, doc, src)), [wiki.name, doc]);
  const cited = useMemo(() => citesIn(text), [text]);

  // The citations and the reference list as the document's citation style sets them, shown in the text while it is
  // written. Asked for again, a moment after the last change, whenever the citations, the style or the reference
  // entries change; until the answer comes the editor keeps what it shows.
  const [styledOn, setStyledOn] = useState(() => localStorage.getItem('litwik.write.styled') !== 'off');
  const [styled, setStyled] = useState<StyledCitations | null>(null);
  const [styleNote, setStyleNote] = useState('');
  const written = useMemo(() => citeValues(text), [text]);
  const asked = written.join('\n');
  const style = loaded?.style;
  const entries = loaded?.refs;
  useEffect(() => {
    if (!styledOn || style === undefined || !asked) {
      setStyled(null);
      setStyleNote('');
      return undefined;
    }
    let wanted = true;
    const timer = window.setTimeout(() => {
      documentsApi.citations(wiki.name, doc, asked.split('\n')).then(
        (made) => {
          if (!wanted) return;
          setStyled({ cites: made.cites, html: made.citations, bibliography: made.bibliography, title: made.title });
          setStyleNote(made.processor ? made.notes.join(' ') : 'Pandoc was not found on this computer, so citations are shown in a plain author-year form, not in the style.');
        },
        (error: unknown) => {
          if (!wanted) return;
          setStyled(null);
          setStyleNote(error instanceof Error ? error.message : String(error));
        },
      );
    }, 500);
    return () => {
      wanted = false;
      window.clearTimeout(timer);
    };
  }, [styledOn, asked, style, entries, wiki.name, doc]);
  const noted = useMemo(() => noteStats(text), [text]);

  // the chat pane's side of the document: save before an agent reads or changes it, load what it changed
  useEffect(
    () =>
      connectDocument({
        flush: () => (live.current.state === 'unsaved' ? save() : Promise.resolve()),
        changed: () => {
          if (live.current.state === 'unsaved') return; // typing wins; the notice about a change on disk follows
          const asked = live.current.stamp;
          void documentsApi
            .get(wiki.name, doc)
            .then((d) => fresh(asked) && d.stamp !== asked && adopt(d))
            .catch(() => undefined);
        },
        context: () => placeContext(doc, editor.current?.place() ?? null, linkedNames.current),
        refresh: () => setPlace(editor.current?.place() ?? { selected: '', blocks: [] }),
      }),
    [wiki.name, doc, save, adopt, fresh],
  );

  const addPicture = async (file: File): Promise<{ file: string; width?: number } | null> => {
    setProblem(null);
    try {
      const data = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '');
        reader.onerror = () => reject(new Error('the file could not be read'));
        reader.readAsDataURL(file);
      });
      const made = await documentsApi.addFigure(wiki.name, doc, { name: file.name || 'picture.png', data });
      void refresh();
      return { file: made.file, width: made.width };
    } catch (e) {
      setProblem(e);
      return null;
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
  const showReview = (open: boolean): void => {
    setReviewing(open);
    setDrawer(open);
  };
  const flush = (): Promise<void> => (live.current.state === 'unsaved' ? save() : Promise.resolve());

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
        <span
          className={`badge ${state === 'saved' ? 'ok' : state === 'conflict' || state === 'error' ? 'bad' : 'warn'}`}
          title={`Saved automatically a second after you stop typing${savedAt ? `; last saved at ${savedAt}` : ''}`}
        >
          {state === 'saved' ? 'saved' : state === 'saving' ? 'saving' : state === 'unsaved' ? 'not saved yet' : state === 'conflict' ? 'changed on disk' : 'not saved'}
        </span>
        <span className="muted" title="Words of the text. Footnotes are counted apart, as Word does unless asked to include them.">
          {plural(wordCount(text), 'word')} · {plural(cited.length, 'citation')}
          {noted.count ? ` · ${plural(noted.count, 'footnote')} (${plural(noted.words, 'word')}, counted apart)` : ''}
        </span>
        <span style={{ flex: 1 }} />
        <HistoryMenu wiki={wiki.name} doc={doc} onRestored={adopt} />
        <label
          className="write__styled"
          title={`Show each citation and the reference list as this style sets them, as the export will. Off: citations show as short labels and the list is left out.${styleNote ? `\n\n${styleNote}` : ''}`}
        >
          <input
            type="checkbox"
            checked={styledOn}
            onChange={(e) => {
              localStorage.setItem('litwik.write.styled', e.target.checked ? 'on' : 'off');
              setStyledOn(e.target.checked);
            }}
          />
          As in the style
          {styledOn && styleNote ? <span className="badge warn">note</span> : null}
        </label>
        <select className="input" aria-label="Citation style" value={loaded.style} onChange={(e) => void save({ style: e.target.value })} title="Citation style of the export, and of the citations on the page when they are shown as in the style">
          {STYLES.map((s) => (
            <option key={s} value={s}>
              {s ? s : 'Chicago author-date'}
            </option>
          ))}
        </select>
        <button type="button" className="btn" disabled={!loaded.can_export.docx || working !== ''} onClick={() => void runExport('docx')}>
          <Download size={14} /> {working === 'docx' ? 'Writing' : 'Word'}
        </button>
        {loaded.can_export.docx ? (
          <label
            className="write__styled"
            title={`Rebuild exports/${doc}.docx by itself once the draft has not changed for at least 30 s (checked every 10 s while litwik service runs); paused while Word or LibreOffice has it open`}
          >
            <input type="checkbox" checked={loaded.docx_copy} onChange={(e) => void save({ docx_copy: e.target.checked })} />
            Keep .docx
            {loaded.docx_copy && loaded.docx_copy_state !== 'off' ? (
              <span
                className={`badge ${DOCX_COPY[loaded.docx_copy_state].tone}`}
                title={loaded.docx_copy_warnings.length > 0 ? loaded.docx_copy_warnings.join('\n') : undefined}
              >
                {DOCX_COPY[loaded.docx_copy_state].label}
              </span>
            ) : null}
          </label>
        ) : null}
        <button type="button" className="btn" disabled={!loaded.can_export.pdf || working !== ''} onClick={() => void runExport('pdf')}>
          <Download size={14} /> {working === 'pdf' ? 'Writing' : 'PDF'}
        </button>
        <button
          type="button"
          className="btn toggle"
          aria-pressed={reviewing}
          title={`Make a Word copy to share, and bring the changes back${toDecide ? `; ${plural(toDecide, 'change')} to decide` : ''}`}
          onClick={() => showReview(!reviewing)}
        >
          <FileDiff size={14} /> Share &amp; review
          {toDecide ? <span className="badge warn">{toDecide}</span> : null}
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
      {imported ? (
        <div className="write__notice">
          <span>
            Made from {imported.file}; the Word file is kept in this document's folder, under imported.
            {imported.notes.length ? ` ${imported.notes.join(' ')}` : ' Everything in it was carried over.'}
          </span>
          <button type="button" className="btn small" onClick={() => setImported(null)} aria-label="Close this note">
            <X size={13} />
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
      ) : null}
      <div className={`write__body write__body--page${drawer ? ' write__body--drawer' : ''}${review.at ? ' write__body--marking' : ''}`}>
        <RichEditor
          ref={editor}
          value={text}
          page={loaded.page}
          onChange={onChange}
          onPage={(page) => void save({ page })}
          citeLabel={label}
          styled={styled}
          resolveFile={fileUrl}
          onFindCitation={(found) => {
            setPanel('cite');
            if (found) setClaim({ text: found, n: Date.now() });
          }}
          onWantFigure={() => setPanel('figures')}
          onPicture={addPicture}
          onPlace={setPlace}
          onVerify={(where) => {
            setPanel('check');
            setPart({ blocks: where.blocks, text: where.selected, n: Date.now() });
          }}
          onReword={() => window.dispatchEvent(new CustomEvent('litwik:send', { detail: REWORD_REQUEST }))}
          onOpenCite={(cite) => {
            // the cited paper opens in the reader of the wiki it was cited from, at the cited passage, in a tab of its own:
            // the document stays open. A work with no entry yet is looked for in this wiki.
            const ref = loaded.refs.find((r) => r.key === cite.key);
            const from = ref?.wiki || wiki.name;
            const citekey = ref?.citekey || cite.key;
            if (from === wiki.name && !corpus.has(citekey)) return false;
            window.open(paperPath(from, citekey, cite.pid), '_blank', 'noopener');
            return true;
          }}
          onPickMark={(id) => review.pick(id, 'mark')}
          bar={
            review.at ? (
              <ReviewBar
                key={`${review.at.n}-${review.at.returned}`}
                n={review.at.n}
                copy={review.copy}
                busy={review.busy}
                error={review.error}
                said={review.said}
                showDecided={review.showDecided}
                onShowDecided={review.setShowDecided}
                onStep={review.step}
                onAcceptAll={() => void review.acceptAll()}
                onClose={review.close}
              />
            ) : null
          }
          margin={
            review.copy ? (
              <ReviewMargin
                copy={review.copy}
                marks={review.marks}
                lost={review.lost}
                active={review.active}
                showDecided={review.showDecided}
                busy={review.busy}
                onPick={(id) => review.pick(id, 'card')}
                onDecide={(id, decision) => void review.decide(id, decision)}
                onOrder={review.setOrder}
              />
            ) : null
          }
        />
        <Splitter pane="write" side="right" label="Width of the side panel" />
        <aside className="reader__side write__side">
          {reviewing ? (
            <>
              <div className="sidehead sidehead--titled">
                <h3>Share &amp; review</h3>
                <button type="button" className="btn small" title="Close Share &amp; review" aria-label="Close Share &amp; review" onClick={() => showReview(false)}>
                  <X size={14} />
                </button>
              </div>
              <div className="scroll">
                <ReviewPanel
                  wiki={wiki.name}
                  doc={doc}
                  canSend={loaded.can_export.docx}
                  canTrack={loaded.can_export.pdf}
                  beforeAct={flush}
                  onOpen={(n, returned) => {
                    showReview(false); // the tab that was there comes back
                    review.open(n, returned);
                  }}
                />
              </div>
            </>
          ) : (
            <>
              <div className="sidehead">
                <div className="tabs" role="tablist">
                  <button type="button" role="tab" aria-selected={panel === 'chat'} onClick={() => setPanel('chat')} title="Chat with an agent about this document, or have it draft and change text">
                    <MessageSquare size={13} /> Chat
                  </button>
                  <button type="button" role="tab" aria-selected={panel === 'cite'} onClick={() => setPanel('cite')}>
                    <BookMarked size={13} /> Cite
                  </button>
                  <button type="button" role="tab" aria-selected={panel === 'figures'} onClick={() => setPanel('figures')}>
                    <ImagePlus size={13} /> Figures
                  </button>
                  <button type="button" role="tab" aria-selected={panel === 'files'} onClick={() => setPanel('files')} title="Folders of your own working files (figures, analysis code, notes) for this document and its chat">
                    <FolderOpen size={13} /> Files{loaded.folders.length ? <span className="count">{loaded.folders.length}</span> : null}
                  </button>
                  <button type="button" role="tab" aria-selected={panel === 'check'} onClick={() => setPanel('check')}>
                    <FileCheck2 size={13} /> Check
                  </button>
                  <button type="button" className="write__sideclose" title="Put the panel away" aria-label="Put the panel away" onClick={() => setDrawer(false)}>
                    <X size={14} />
                  </button>
                </div>
              </div>
              {panel === 'chat' ? <AgentPane embedded /> : null}
              <div className="scroll" hidden={panel === 'chat'}>
                {panel === 'chat' ? null : panel === 'cite' ? (
                  <CitePanel wiki={wiki.name} doc={doc} claim={claim} onCite={(cites) => editor.current?.cite(cites)} onChanged={() => void refresh()} />
                ) : panel === 'figures' ? (
                  <FigurePanel
                    wiki={wiki.name}
                    doc={doc}
                    loaded={loaded}
                    cited={[...new Set(cited.map((c) => c.key))].filter((k) => corpus.has(k))}
                    onInsert={(src, caption, width) => editor.current?.insertFigure(src, caption, width)}
                    onChanged={() => void refresh()}
                  />
                ) : panel === 'files' ? (
                  <FilesPanel
                    wiki={wiki.name}
                    doc={doc}
                    folders={loaded.folders}
                    onInsert={(src, caption, width) => editor.current?.insertFigure(src, caption, width)}
                    onChanged={() => void refresh()}
                  />
                ) : (
                  <CheckPanel
                    wiki={wiki.name}
                    doc={doc}
                    part={part}
                    beforeCheck={flush}
                    onReveal={(t) => editor.current?.reveal(t) ?? false}
                    onCiteAfter={(sentence, cites) => editor.current?.citeAfter(sentence, cites)}
                    onChanged={() => void refresh()}
                  />
                )}
              </div>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}

const FIT: Record<Support['passages'][number]['fit'], { label: string; tone: string }> = {
  strong: { label: 'Strong match', tone: 'ok' },
  plausible: { label: 'Plausible match', tone: 'warn' },
  weak: { label: 'Weak match', tone: 'bad' },
};

/** What could be cited for a claim: passages with how well each fits, picked singly or several at once. */
function CitePanel({ wiki, doc, claim, onCite, onChanged }: { wiki: string; doc: string; claim: { text: string; n: number }; onCite: (cites: string) => void; onChanged: () => void }): JSX.Element {
  const [draft, setDraft] = useState(claim.text);
  const [q, setQ] = useState(claim.text);
  const [doi, setDoi] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  // a new selection in the document is a new claim to look up
  useEffect(() => {
    if (!claim.text) return;
    setDraft(claim.text);
    setQ(claim.text);
    setPicked([]);
  }, [claim]);
  const support = useQuery({ queryKey: ['support', wiki, doc, q], queryFn: () => documentsApi.support(wiki, doc, q), enabled: q.trim().split(/\s+/).length >= 3, staleTime: 30_000 });

  const cite = async (pids: string[], source?: { work?: string; doi?: string }): Promise<void> => {
    setError(null);
    try {
      const values: string[] = [];
      for (const pid of pids) {
        const entry = await documentsApi.cite(wiki, doc, { citekey: pid.split('#')[0] ?? '' });
        values.push(citeValue(entry.key, pid));
      }
      if (source) values.push((await documentsApi.cite(wiki, doc, source)).key);
      onChanged();
      if (values.length) onCite(values.join(';'));
      setPicked([]);
    } catch (e) {
      setError(e);
    }
  };
  const toggle = (pid: string): void => setPicked((p) => (p.includes(pid) ? p.filter((x) => x !== pid) : [...p, pid]));
  const data = support.data;
  const best = data?.passages[0];

  return (
    <div className="panel">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setQ(draft.trim());
          setPicked([]);
        }}
      >
        <textarea
          className="input"
          rows={3}
          style={{ width: '100%', resize: 'vertical' }}
          placeholder="Select a claim in the document and choose Find a citation, or type the claim here"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              setQ(draft.trim());
              setPicked([]);
            }
          }}
          aria-label="The claim you want to support"
        />
        <button type="submit" className="btn small" style={{ marginTop: 6 }} disabled={draft.trim().split(/\s+/).length < 3}>
          Find passages for this claim
        </button>
      </form>
      {error ? <ErrorNote error={error} /> : null}
      {support.isError ? <ErrorNote error={support.error} /> : null}
      {support.isFetching ? <Spinner label="Searching and scoring" /> : null}
      {data && !support.isFetching ? (
        <p className="small" style={{ margin: '10px 16px 4px' }}>
          {best && best.fit !== 'weak' ? (
            <>
              Best fit: <b>{FIT[best.fit].label.toLowerCase()}</b> ({best.relevance.toFixed(2)}).
            </>
          ) : (
            <>
              <b>Nothing in the corpus clearly covers this claim</b>
              {best ? ` (best ${best.relevance.toFixed(2)}, and ${data.cutoff.toFixed(2)} is where coverage starts)` : ''}.
            </>
          )}{' '}
          <span className="muted">The score says how closely a passage is about the same thing; whether it supports the claim is yours to read.</span>
        </p>
      ) : null}
      {picked.length > 0 ? (
        <div className="citebar">
          <button type="button" className="btn primary small" onClick={() => void cite(picked)}>
            Cite the {picked.length} selected together
          </button>
          <button type="button" className="btn small" onClick={() => setPicked([])}>
            Clear
          </button>
        </div>
      ) : null}
      {data?.passages.length ? <h4>Passages</h4> : null}
      {(data?.passages ?? []).map((h) => (
        <div className={`ref support support--${h.fit}`} key={h.pid}>
          <label className="support__head">
            <input type="checkbox" checked={picked.includes(h.pid)} onChange={() => toggle(h.pid)} aria-label={`Select ${h.cite} ${h.pid}`} />
            <b>{h.cite}</b>
            <span className="muted">{h.kind === 'figure' ? figureLabel(h.pid) : h.section}</span>
          </label>
          <div className="fit" title={`Relevance ${h.relevance.toFixed(3)}; the corpus clearly covers a claim from ${data?.cutoff.toFixed(2)}`}>
            <span className="fit__bar">
              <span className={`fit__fill ${FIT[h.fit].tone}`} style={{ width: `${Math.round(h.relevance * 100)}%` }} />
              <span className="fit__cut" style={{ left: `${Math.round((data?.cutoff ?? 0.5) * 100)}%` }} />
            </span>
            <span className={`badge ${FIT[h.fit].tone}`}>
              {FIT[h.fit].label} {h.relevance.toFixed(2)}
            </span>
          </div>
          <div className="quote">{h.text.length > 420 ? `${h.text.slice(0, 420)}…` : h.text}</div>
          <button type="button" className="btn small" onClick={() => void cite([h.pid])}>
            Cite this passage
          </button>{' '}
          <Link className="small" to={`/${wiki}/paper/${h.citekey}?p=${encodeURIComponent(h.pid)}`}>
            Read it
          </Link>
          {h.in_bibliography ? <span className="muted small"> · already in the reference list</span> : null}
        </div>
      ))}
      {data?.works.length ? <h4>Works in scope, not read in full text</h4> : null}
      {(data?.works ?? []).map((w) => (
        <div className="ref" key={w.id}>
          {w.title}
          <div className="meta muted">
            {shortCite(w)} {w.venue ? `· ${w.venue}` : ''} <StatusBadge work={w} />
          </div>
          <div className="muted small">Close by its abstract. There is no passage to score it against.</div>
          <button type="button" className="btn small" onClick={() => void cite([], { work: w.id })}>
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
          if (doi.trim()) void cite([], { doi: doi.trim() });
        }}
      >
        <input className="input" style={{ flex: 1, minWidth: 0 }} placeholder="10.1038/…" value={doi} onChange={(e) => setDoi(e.target.value)} aria-label="DOI" />
        <button className="btn small" type="submit">
          Cite
        </button>
      </form>
      <p className="muted small">
        A citation goes at the end of the claim you selected, or at the cursor. With a citation selected in the document, the work is added to
        it.
      </p>
    </div>
  );
}

/** Earlier versions of the draft, kept while you write and before an agent or a review changes it. */
function HistoryMenu({ wiki, doc, onRestored }: { wiki: string; doc: string; onRestored: (d: DocumentFull) => void }): JSX.Element {
  const [open, setOpen] = useState(false);
  const [sure, setSure] = useState('');
  const [error, setError] = useState<unknown>(null);
  const versions = useQuery({ queryKey: ['history', wiki, doc], queryFn: () => documentsApi.history(wiki, doc), enabled: open, staleTime: 0 });
  const restore = async (name: string): Promise<void> => {
    if (sure !== name) return setSure(name);
    try {
      onRestored(await documentsApi.restore(wiki, doc, name));
      setOpen(false);
      setSure('');
    } catch (e) {
      setError(e);
    }
  };
  return (
    <span className="pop">
      <button type="button" className="btn" title="Earlier versions of this document" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <History size={14} /> Versions
      </button>
      {open ? (
        <div className="popover menu versions">
          {versions.isLoading ? <Spinner /> : null}
          {error ? <ErrorNote error={error} /> : null}
          {versions.data?.length === 0 ? <div className="muted small" style={{ padding: 8 }}>No earlier version has been kept yet. One is kept every ten minutes while you write, and before an agent or a review changes the draft.</div> : null}
          {(versions.data ?? []).map((v) => (
            <button type="button" key={v.name} onClick={() => void restore(v.name)}>
              <b>{v.at}</b> · {plural(v.words, 'word')}
              <div className="muted small">{sure === v.name ? 'Click again to go back to this version (the current one is kept)' : `kept ${v.why}`}</div>
            </button>
          ))}
        </div>
      ) : null}
    </span>
  );
}

const KIND_WORD: Record<LinkedFile['kind'], string> = { picture: 'picture', text: 'text', notebook: 'notebook', pdf: 'PDF', word: 'Word', other: 'data' };

function fileSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/**
 * Folders of the user's own working files linked to the document: a manuscript's figures, the code of its analysis,
 * notes. They are read where they are and never changed. From here a picture goes into the draft, and the chat is
 * asked about a file; the chat's agent can list, read and look at the same files itself.
 */
function FilesPanel({ wiki, doc, folders, onInsert, onChanged }: { wiki: string; doc: string; folders: LinkedFolder[]; onInsert: (src: string, caption: string, width?: number) => void; onChanged: () => void }): JSX.Element {
  const [error, setError] = useState<unknown>(null);
  const [path, setPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState('');
  const signature = folders.map((f) => `${f.name}|${f.path}|${f.exists}`).join(';');
  const listing = useQuery({ queryKey: ['linked', wiki, doc, signature], queryFn: () => documentsApi.linked(wiki, doc), enabled: folders.some((f) => f.exists), staleTime: 0 });

  const setFolders = async (next: { name?: string; path: string }[]): Promise<void> => {
    setError(null);
    setBusy(true);
    try {
      await documentsApi.save(wiki, doc, null, null, { folders: next });
      setPath('');
      onChanged();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const link = (added: string): Promise<void> => (added.trim() ? setFolders([...folders.map((f) => ({ name: f.name, path: f.path })), { path: added.trim() }]) : Promise.resolve());
  const choose = async (): Promise<void> => {
    setError(null);
    setBusy(true);
    try {
      const chosen = await documentsApi.chooseFolder(folders[folders.length - 1]?.path ?? '');
      setBusy(false);
      if (chosen.path) await link(chosen.path);
    } catch (e) {
      setBusy(false);
      setError(e);
    }
  };
  const insert = async (file: string): Promise<void> => {
    setError(null);
    try {
      const made = await documentsApi.addFigure(wiki, doc, { linked: file });
      onInsert(made.file, made.caption || 'Figure caption', made.width);
      onChanged();
    } catch (e) {
      setError(e);
    }
  };
  const ask = (file: string): void => {
    window.dispatchEvent(new CustomEvent('litwik:ask', { detail: `About the linked file "${file}": ` }));
  };

  const wanted = filter.trim().toLowerCase();
  const files = (listing.data?.files ?? []).filter((f) => !wanted || f.file.toLowerCase().includes(wanted));
  const shown = files.slice(0, 300);
  return (
    <div className="panel files">
      <h4>Linked folders</h4>
      <p className="muted small files__about">
        Folders of your own working files for this document: figures in progress, the code of the analysis, notes. They are read where they are and never changed. The chat can list them, read their text and code, look at
        their pictures and put a picture in the draft. What it reads goes to the model that runs the chat (Agents says where each sends).
      </p>
      {folders.map((f) => (
        <div className="files__folder" key={f.path}>
          <FolderOpen size={14} />
          <div className="files__name" title={f.path}>
            <b>{f.name}</b>
            <span className="muted small">{f.path}</span>
            {f.exists ? null : <span className="badge warn" title={f.refused ?? ''}>{f.refused ? 'not linked: unlink it' : 'not found now'}</span>}
          </div>
          <button type="button" className="btn small" disabled={busy} title="Stop linking this folder. Nothing in it is touched, and pictures already in the document stay." onClick={() => void setFolders(folders.filter((x) => x.path !== f.path).map((x) => ({ name: x.name, path: x.path })))}>
            Unlink
          </button>
        </div>
      ))}
      <form
        className="files__link"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          void link(path);
        }}
      >
        <button type="button" className="btn small" disabled={busy} onClick={() => void choose()} title="Choose a folder on this computer">
          <FolderPlus size={13} /> Choose a folder…
        </button>
        <input className="input" value={path} onChange={(e) => setPath(e.target.value)} placeholder="or paste a folder's full path" aria-label="A folder's full path" spellCheck={false} />
        <button type="submit" className="btn small" disabled={busy || !path.trim()}>
          Link
        </button>
      </form>
      {error ? <ErrorNote error={error} /> : null}
      {folders.length === 0 ? null : (
        <>
          <h4>
            Files{listing.data ? <span className="muted small"> · {plural(files.length, 'file')}</span> : null}
          </h4>
          <p style={{ margin: '0 16px 8px' }}>
            <input className="input" style={{ width: '100%' }} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by name" aria-label="Filter the files by name" spellCheck={false} />
          </p>
          {listing.isFetching && !listing.data ? <Spinner /> : null}
          {listing.error ? <ErrorNote error={listing.error} /> : null}
          {shown.map((f) => (
            <div className="ref files__file" key={f.file}>
              {f.kind === 'picture' ? (
                <img className="thumb" src={documentsApi.linkedUrl(wiki, doc, f.file, 320)} alt="" loading="lazy" />
              ) : (
                <span className="files__icon">{f.kind === 'text' || f.kind === 'notebook' ? <FileCode2 size={16} /> : <FileText size={16} />}</span>
              )}
              <div className="meta" title={f.file}>
                <b>{f.file.split('/').pop()}</b>
                <span className="muted small">
                  {f.file.split('/').slice(0, -1).join('/')} · {KIND_WORD[f.kind]} · {fileSize(f.size)}
                </span>
              </div>
              {f.kind === 'picture' ? (
                <button type="button" className="btn small" title="Copy this picture into the document and put it at the cursor" onClick={() => void insert(f.file)}>
                  Insert
                </button>
              ) : f.kind === 'pdf' ? (
                <button type="button" className="btn small" title="Put this PDF's first page into the document as a picture, at the cursor" onClick={() => void insert(f.file)}>
                  Insert page 1
                </button>
              ) : null}
              {f.kind === 'other' ? null : (
                <button type="button" className="btn small" title="Ask the chat about this file: it can read it (or look at it) itself" onClick={() => ask(f.file)}>
                  Ask
                </button>
              )}
            </div>
          ))}
          {files.length > shown.length ? <p className="muted small files__about">The first {shown.length} are shown. Filter by name to find the others.</p> : null}
          {listing.data?.more ? <p className="muted small files__about">These folders hold more files than are listed here; link a folder further down to see its files.</p> : null}
          {listing.data && files.length === 0 ? <p className="muted small files__about">{wanted ? 'No file of that name.' : 'No files in the linked folders.'}</p> : null}
        </>
      )}
    </div>
  );
}

function FigurePanel({ wiki, doc, loaded, cited, onInsert, onChanged }: { wiki: string; doc: string; loaded: DocumentFull; cited: string[]; onInsert: (src: string, caption: string, width?: number) => void; onChanged: () => void }): JSX.Element {
  const [error, setError] = useState<unknown>(null);
  const [paper, setPaper] = useState('');
  const chosen = paper || cited[0] || '';
  const figures = useQuery({ queryKey: ['paper', wiki, chosen], queryFn: ({ signal }) => api.paper(wiki, chosen, signal), enabled: chosen !== '' });

  const add = async (source: { figure?: string; name?: string; data?: string }): Promise<void> => {
    setError(null);
    try {
      const made = await documentsApi.addFigure(wiki, doc, source);
      onInsert(made.file, made.caption || 'Figure caption', made.width);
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
          <button type="button" className="btn small" onClick={() => onInsert(`figures/${name}`, 'Figure caption')}>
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

function CheckPanel({
  wiki,
  doc,
  part,
  beforeCheck,
  onReveal,
  onCiteAfter,
  onChanged,
}: {
  wiki: string;
  doc: string;
  /** a part to check at once (Verify in the document), or null */
  part: CheckPart | null;
  beforeCheck: () => Promise<void>;
  onReveal: (text: string) => boolean;
  onCiteAfter: (sentence: string, cites: string) => void;
  onChanged: () => void;
}): JSX.Element {
  const [report, setReport] = useState<CheckReport | null>(null);
  const [checked, setChecked] = useState<CheckPart | null>(null); // the part the report is about
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = async (only: CheckPart | null): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await beforeCheck();
      setReport(await documentsApi.check(wiki, doc, only ? { blocks: only.blocks, text: only.text } : undefined));
      setChecked(only);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  // Verify was asked for in the document: check that part now
  const asked = part?.n ?? 0;
  useEffect(() => {
    if (part) void run(part);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked]);
  const partial = report?.scope === 'selection';
  // of the whole draft, only what needs a look; of a part that was asked about, every sentence
  const shown = (report?.sentences ?? []).filter((s) => partial || s.flags.length || s.suggestion);
  // a sentence as the check saw it has its citations written out; the words before the first one are what the page shows
  const find = (sentence: string): boolean => {
    const plain = sentence.split('[@')[0]?.trim() ?? sentence;
    return onReveal(plain.slice(0, 60)) || onReveal(plain.slice(0, 30)) || onReveal(plain.slice(0, 16));
  };
  return (
    <div className="panel">
      <p style={{ margin: '12px 16px' }}>
        <button type="button" className="btn primary" onClick={() => void run(null)} disabled={busy}>
          {busy ? 'Checking' : 'Check the draft against the corpus'}
        </button>
      </p>
      <p className="muted small">
        For a part of it, select the text in the document and choose Verify (<kbd>Alt</kbd> <kbd>V</kbd>); with nothing selected, Alt V checks the
        paragraph the cursor is in.
      </p>
      <p className="muted small">
        Scores each sentence against the passage or paper it cites, and finds a passage for uncited sentences the corpus covers. It retrieves
        and scores; whether a passage supports a sentence is yours to judge.
      </p>
      {error ? <ErrorNote error={error} /> : null}
      {report ? (
        <p className="small" style={{ margin: '0 16px 8px' }}>
          {partial ? <b>{checked?.text ? 'The selected text only. ' : 'The paragraph the cursor was in only. '}</b> : null}
          {plural(report.summary.sentences, 'sentence')}: {report.summary.cited} cited, <b>{report.summary.flagged} to look at</b>,{' '}
          {report.summary.could_cite} could cite a passage.
        </p>
      ) : null}
      {partial && shown.length > 0 ? (
        <p style={{ margin: '0 16px 8px' }}>
          <button
            type="button"
            className="btn small"
            title="The check above retrieves and scores. This asks the chat agent to read the passages and say whether each claim is supported."
            onClick={() => window.dispatchEvent(new CustomEvent('litwik:send', { detail: VERIFY_REQUEST }))}
          >
            Have the agent read the passages and judge
          </button>
        </p>
      ) : null}
      {report && shown.length === 0 ? <Empty>{partial ? 'No sentence of five words or more there to check.' : 'Nothing to look at.'}</Empty> : null}
      {shown.map((s, i) => (
        <div className="ref" key={i}>
          <button type="button" className="linklike" title="Find this sentence in the draft" onClick={() => find(s.sentence)}>
            {s.sentence}
          </button>
          {s.flags.map((f) => (
            <div className="flag" key={f}>
              {f}
            </div>
          ))}
          {partial && report && !s.flags.length ? <div className={`verdict ${sentenceVerdict(s, report.cutoff).tone}`}>{sentenceVerdict(s, report.cutoff).text}</div> : null}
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
                    onChanged();
                    onCiteAfter(s.sentence, citeValue(entry.key, s.suggestion?.pid));
                  });
                }}
              >
                Cite it after this sentence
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

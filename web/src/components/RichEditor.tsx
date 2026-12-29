import { Image as ImageExtension } from '@tiptap/extension-image';
import Subscript from '@tiptap/extension-subscript';
import Superscript from '@tiptap/extension-superscript';
import { TableKit } from '@tiptap/extension-table';
import { TextAlign } from '@tiptap/extension-text-align';
import { TextStyleKit } from '@tiptap/extension-text-style';
import { Selection, type Transaction } from '@tiptap/pm/state';
import { EditorContent, useEditor } from '@tiptap/react';
import { BubbleMenu } from '@tiptap/react/menus';
import StarterKit from '@tiptap/starter-kit';
import { Bold, Bot, Italic, PenLine, ShieldCheck, TextSearch, Underline } from 'lucide-react';
import { type CSSProperties, forwardRef, type JSX, type MouseEvent as ReactMouseEvent, type ReactNode, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';

import { DropLine, dropTarget, figurePlace } from '../editor/dropline';
import { BlockId, Citation, Figure, findText, KeptSelection, MoveBlock, PageBreak, ParagraphFormat } from '../editor/extensions';
import { Footnote, type FootnoteView } from '../editor/footnote';
import { MathDisplay, MathInline, MathView } from '../editor/math';
import { Pages } from '../editor/pages';
import { References } from '../editor/references';
import { replaceDraft } from '../editor/replace';
import { type DrawnMark, reviewMarks, ReviewMarks } from '../editor/reviewmarks';
import { BoxedDocument, TextBox, type TextBoxAttrs } from '../editor/textbox';
import type { DocumentPlace } from '../lib/bridge';
import { hotkeyAction, type KeyAction } from '../lib/chat';
import { type Crop, cropValue, parseCrop, widthAfterCrop } from '../lib/crop';
import { type Cite, chatToHtml, parseCites, type StyledCitations } from '../lib/draft';
import { promptLatex, selectionText, toDisplay, toInline } from '../lib/equations';
import { citeAt, followHint, linkTarget } from '../lib/follow';
import { type Band, bandEdge, bandLine, bands, fontLineRules, naturalLine, pageBox, type PageSetup, PX, textHeight } from '../lib/page';
import { withoutRemotePictures } from '../lib/pictures';
import { CropDialog } from './CropDialog';
import { EditorToolbar } from './EditorToolbar';

export interface RichEditorHandle {
  /** text from elsewhere (a chat answer, a pasted note), read as simple Markdown, put at the cursor */
  insertText: (text: string) => void;
  /**
   * Put a citation in. `cites` is "key#p7;other-key". With a citation selected, the works are added to it; after
   * "find a citation" for a selection, it goes at the end of that claim; otherwise at the cursor. While a footnote
   * is being written in, it goes into that footnote.
   */
  cite: (cites: string) => void;
  /** put a citation at the end of this sentence of the text, before its full stop; at the cursor when the sentence is not found */
  citeAfter: (sentence: string, cites: string) => void;
  insertFigure: (src: string, caption: string, width?: number) => void;
  /** select this text and bring it into view, or go to the footnote that holds it; false when it is not in the document */
  reveal: (text: string) => boolean;
  /** the selected text, or '' */
  selection: () => string;
  /** the selected text and the ids of the blocks it is in, or of the one the cursor is in */
  place: () => DocumentPlace;
  /** show this text, a change that was decided on elsewhere: it is not reported by onChange, and Ctrl+Z does not take it back */
  load: (html: string) => void;
  /** keep the text and the toolbar from being used, or let them go; the text gets the focus back if it had it */
  hold: (on: boolean) => void;
  /** a returned copy's changes and comments, drawn over the text (editor/reviewmarks.ts); none of it is in the document */
  marks: { show: (drawn: DrawnMark[]) => string[]; drop: (ids: string[]) => void; activate: (id: string | null) => void };
}

interface Props {
  value: string;
  page: PageSetup;
  onChange: (html: string) => void;
  onPage: (page: PageSetup) => void;
  /** how a citation of these works reads in the text: "(Schneider et al. 2014)" */
  citeLabel: (cites: string) => string;
  /** the citations as the document's citation style sets them, and its reference list; null: citations show as labels */
  styled?: StyledCitations | null;
  /** the address an embedded file of the document is served at */
  resolveFile: (src: string) => string;
  /** the user asked what could be cited for this text */
  onFindCitation: (claim: string) => void;
  onWantFigure: () => void;
  /** an image file was chosen, pasted or dropped: store it and give back its place in the document's folder, and the
      share of the text width it takes at its own size */
  onPicture: (file: File) => Promise<{ file: string; width?: number } | null>;
  /** the selection or the cursor moved: where the user now is */
  onPlace?: (place: DocumentPlace) => void;
  /** the user asked for a check of what is selected, or of the paragraph the cursor is in */
  onVerify: (place: DocumentPlace) => void;
  /** the user asked the agent to reword what is selected */
  onReword: () => void;
  /** the user followed a citation (Ctrl+click) to this work: open it, and say whether there was something to open */
  onOpenCite?: (cite: Cite) => boolean;
  /** a drawn change or comment of a returned copy was clicked */
  onPickMark?: (id: string) => void;
  /** a strip between the toolbar and the page */
  bar?: ReactNode;
  /** a column beside the sheet, which scrolls with it */
  margin?: ReactNode;
}

/** the key that turns a click into following: the command key on a Mac, Ctrl elsewhere */
const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);
const follows = (event: { ctrlKey: boolean; metaKey: boolean }): boolean => (MAC ? event.metaKey : event.ctrlKey);

/** How far into an element's text the point (x, y) lies, in characters; 0 when the browser cannot say. */
function textOffsetAt(el: Element, x: number, y: number): number {
  const doc = el.ownerDocument as Document & { caretPositionFromPoint?: (x: number, y: number) => { offsetNode: Node; offset: number } | null };
  let node: Node | null = null;
  let offset = 0;
  const position = doc.caretPositionFromPoint?.(x, y);
  if (position) {
    node = position.offsetNode;
    offset = position.offset;
  } else {
    const range = doc.caretRangeFromPoint?.(x, y);
    if (range) {
      node = range.startContainer;
      offset = range.startOffset;
    }
  }
  if (!node || !el.contains(node)) return 0;
  const before = doc.createRange();
  before.selectNodeContents(el);
  before.setEnd(node, offset);
  return before.toString().length;
}

/** the blocks an agent's outline of the document lists by id (a table's cells and a list's items are paragraphs) */
const PLACED = new Set(['paragraph', 'heading', 'codeBlock', 'figure']);

const SENTENCE_END = /[.!?]$/;

/** the desk that shows between two sheets, in CSS pixels */
const BETWEEN = 14;

/** The document as pages: what you see is what is saved, and what Word will show. */
export const RichEditor = forwardRef<RichEditorHandle, Props>(function RichEditor(
  { value, page, onChange, onPage, citeLabel, styled, resolveFile, onFindCitation, onWantFigure, onPicture, onPlace, onVerify, onReword, onOpenCite, onPickMark, bar, margin },
  ref,
): JSX.Element {
  const written = useRef(value); // the HTML this editor last reported or was given
  const claim = useRef<{ from: number; to: number } | null>(null); // the text "find a citation" was asked for
  const picture = useRef(onPicture);
  picture.current = onPicture;
  // the document's own nodes draw with these from their first moment, and with the latest ones after
  const labelOf = useRef(citeLabel);
  labelOf.current = citeLabel;
  const fileOf = useRef(resolveFile);
  fileOf.current = resolveFile;
  const [zoom, setZoom] = useState(() => Number(localStorage.getItem('litwik.write.zoom')) || 1);
  const [pages, setPages] = useState(1);
  const writer = useRef<HTMLDivElement>(null);
  const sheet = useRef<HTMLDivElement>(null);
  const heldFocus = useRef<HTMLElement | null>(null); // what in the sheet had the focus when it was held
  const notes = useRef<HTMLDivElement>(null); // the notes area: each footnote puts its row here (editor/footnote.ts)
  const keys = useRef<(event: KeyboardEvent) => boolean>(() => false); // the bubble's actions by key (set below)
  const openCite = useRef(onOpenCite);
  openCite.current = onOpenCite;
  const pickMark = useRef(onPickMark);
  pickMark.current = onPickMark;

  const editor = useEditor({
    extensions: [
      // (the editor's own drop cursor is off: editor/dropline.ts draws the place of a drop)
      StarterKit.configure({ document: false, heading: { levels: [1, 2, 3] }, link: { openOnClick: false, autolink: true }, dropcursor: false }),
      // (the document is StarterKit's with a place for text boxes, at its top level only)
      BoxedDocument,
      TextStyleKit.configure({ lineHeight: false }),
      TextAlign.configure({ types: ['heading', 'paragraph'] }),
      Subscript,
      Superscript,
      TableKit.configure({ table: { resizable: true, cellMinWidth: 40, lastColumnResizable: false } }),
      ImageExtension.configure({ inline: true }),
      ParagraphFormat,
      BlockId,
      Citation.extend({ addStorage: () => ({ label: (cites: string) => labelOf.current(cites), listeners: new Set<() => void>(), styled: null as StyledCitations | null }) }),
      References,
      Figure.extend({ addStorage: () => ({ resolve: (src: string) => fileOf.current(src) }) }),
      PageBreak,
      MoveBlock,
      KeptSelection,
      MathInline,
      MathDisplay,
      TextBox,
      // a footnote's text can hold equations too
      Footnote.extend({ content: '(text | citation | mathInline)*' }),
      Pages,
      ReviewMarks,
      DropLine,
    ],
    content: value,
    editorProps: {
      attributes: { class: 'sheet__text', spellcheck: 'true' },
      // an image pasted or dropped from outside becomes a picture of the document
      handlePaste: (_view, event) => takeImages(event.clipboardData?.files),
      // a picture in pasted text that is kept on another site is not brought in: a note stands where it was
      transformPastedHTML: (pasted) => withoutRemotePictures(pasted, window.location.origin),
      // (a picture file dropped on the page goes to the break the drop line showed, not to where the cursor was)
      handleDrop: (view, event, _slice, moved) => !moved && takeImages((event as DragEvent).dataTransfer?.files, dropTarget(view, event as DragEvent)),
      handleKeyDown: (_view, event) => keys.current(event),
    },
    onUpdate: ({ editor: e }) => {
      written.current = e.getHTML();
      onChange(written.current);
    },
    onTransaction: ({ transaction }) => {
      if (claim.current && transaction.docChanged) {
        const from = transaction.mapping.map(claim.current.from);
        const to = transaction.mapping.map(claim.current.to, -1);
        claim.current = from < to ? { from, to } : null; // (null: its words are gone)
      }
    },
  });

  /** `at`: where the picture was dropped; without it the picture goes to the cursor */
  const addPicture = async (file: File, at?: number | null): Promise<void> => {
    const stored = await picture.current(file);
    if (!stored || !editor) return;
    const attrs = stored.width ? { src: stored.file, width: stored.width } : { src: stored.file };
    if (typeof at === 'number') editor.chain().focus().insertContentAt(figurePlace(editor.view, at), { type: 'figure', attrs }).run();
    else editor.chain().focus().insertFigure(stored.file, '', stored.width).run();
  };
  function takeImages(files: FileList | null | undefined, at?: number | null): boolean {
    const images = [...(files ?? [])].filter((f) => f.type.startsWith('image/'));
    images.forEach((file) => void addPicture(file, at));
    return images.length > 0;
  }

  // a citation's label changes when the reference list does: draw the ones on the page again
  useEffect(() => {
    editor?.storage.citation.listeners.forEach((draw) => draw());
  }, [editor, citeLabel]);

  // the citations as the document's style sets them, and the reference list after the text
  useEffect(() => {
    if (!editor) return;
    editor.storage.citation.styled = styled ?? null;
    editor.storage.citation.listeners.forEach((draw) => draw());
    editor.storage.references.show(styled?.title ?? 'References', styled?.bibliography ?? []);
  }, [editor, styled]);

  // text that changed on disk (the agent wrote it, an earlier version was restored): its changed part is replaced
  useEffect(() => {
    if (!editor || value === written.current) return;
    written.current = value;
    claim.current = null;
    replaceDraft(editor, value, true);
  }, [editor, value]);

  useEffect(() => {
    if (editor) editor.storage.reviewMarks.onPick = (id) => pickMark.current?.(id);
  }, [editor]);

  // the footnotes' rows go in the notes area at the foot of the sheet
  useEffect(() => {
    if (!editor) return;
    editor.storage.footnote.area = notes.current;
    editor.storage.footnote.layout();
    return () => {
      editor.storage.footnote.area = null;
    };
  }, [editor]);

  // the pages: how tall a page's text is and what stands in its header and footer (editor/pages.ts lays them out)
  useLayoutEffect(() => {
    if (!editor) return;
    const pager = editor.storage.pages;
    // What fits on a page was read off Word's own layout of exported test documents (Times New Roman 12 at 1, 1.5
    // and 2 lines, Arial 11 at 1.5, Calibri 11 and Georgia 10.5 at 1.15):
    // - the short rule above a page's footnotes is a paragraph of its own, one single-spaced line of the body font,
    //   and the page's last line stands above it whole, line spacing and space after included (lib/pages.ts);
    // - on a page without footnotes a line fits if its text does: the extra of a line spacing wider than single
    //   may hang below the text area.
    const single = page.font_size * naturalLine(page.font) * PX;
    pager.geometry = {
      text: textHeight(page) * PX,
      gap: (page.margins.bottom + page.margins.top) * PX + BETWEEN,
      rule: single,
      hang: Math.max(0, single * (page.line_spacing - 1)),
    };
    pager.bands = (index, count) => bands(page, index, count);
    pager.onPages = setPages;
    pager.refresh();
  }, [editor, page]);

  // a run of text in another font has that font's line height
  useEffect(() => {
    if (document.getElementById('litwik-font-lines')) return;
    const rules = document.createElement('style');
    rules.id = 'litwik-font-lines';
    rules.textContent = fontLineRules();
    document.head.appendChild(rules);
  }, []);

  /** the footnote being written in, if the cursor is in one */
  const note = (): FootnoteView | null => editor?.storage.footnote.active ?? null;
  const selected = (): string => {
    if (!editor) return '';
    const inNote = note();
    if (inNote) return inNote.selected();
    const { from, to } = editor.state.selection;
    return from === to ? '' : selectionText(editor.state.doc, from, to);
  };
  /** the selected text with each citation written as [@key#p7; @other] and each equation as $LATEX$ (or $$LATEX$$ on
      its own line), which is how an agent reads and writes them */
  const quoted = (): string => {
    if (!editor || note()) return selected();
    const { from, to } = editor.state.selection;
    if (from === to) return '';
    const cite = (leaf: { type: { name: string }; attrs: Record<string, unknown> }): string =>
      leaf.type.name === 'citation'
        ? `[${String(leaf.attrs.cites ?? '')
            .split(';')
            .filter(Boolean)
            .map((c) => `@${c}`)
            .join('; ')}]`
        : '';
    return selectionText(editor.state.doc, from, to, cite);
  };
  const place = (): DocumentPlace => {
    if (!editor) return { selected: '', blocks: [] };
    const inNote = note();
    if (inNote) return { selected: inNote.selected(), blocks: [String(inNote.node.attrs.id ?? '')].filter(Boolean) };
    const { from, to } = editor.state.selection;
    const blocks: string[] = [];
    editor.state.doc.nodesBetween(from, to, (node) => {
      if (!PLACED.has(node.type.name)) return true;
      if (node.attrs.id) blocks.push(String(node.attrs.id));
      return false;
    });
    const plain = selected();
    const source = quoted();
    return source === plain ? { selected: plain, blocks } : { selected: plain, source, blocks };
  };
  const placed = useRef(onPlace);
  placed.current = onPlace;
  const whereNow = useRef(place);
  whereNow.current = place;
  // tell the chat where the user is, a moment after the selection settles (typing moves it at every key)
  useEffect(() => {
    if (!editor) return;
    let timer = 0;
    const report = (): void => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => placed.current?.(whereNow.current()), 150);
    };
    report();
    editor.on('selectionUpdate', report);
    editor.on('focus', report);
    return () => {
      window.clearTimeout(timer);
      editor.off('selectionUpdate', report);
      editor.off('focus', report);
    };
  }, [editor]);
  const findCitation = (): void => {
    if (!editor) return;
    const { from, to } = editor.state.selection;
    const text = selected();
    if (!text) return;
    claim.current = note() ? null : { from, to }; // in a footnote, the citation goes where the selection there ends
    onFindCitation(text);
  };

  /** One of the bubble's actions, from its button or its key. False when there is nothing for it to act on. */
  const act = (what: KeyAction): boolean => {
    if (what === 'cite') {
      if (selected()) findCitation();
      else onFindCitation('');
    } else if (what === 'verify') onVerify(place());
    else if (what === 'reword') {
      if (!selected()) return false; // nothing to reword: the key is left alone
      editor?.commands.blur(); // the cursor goes to the chat: what is typed next must not land on the selection
      onReword();
    } else if (what === 'accept') window.dispatchEvent(new CustomEvent('litwik:accept'));
    else {
      editor?.commands.blur();
      window.dispatchEvent(new CustomEvent('litwik:chat'));
    }
    return true;
  };
  keys.current = (event) => {
    const what = hotkeyAction(event);
    return what ? act(what) : false;
  };

  useImperativeHandle(
    ref,
    () => ({
      insertText: (text) => {
        editor?.chain().focus().insertContent(chatToHtml(text)).run();
      },
      cite: (cites) => {
        if (!editor) return;
        const inNote = note();
        if (inNote) {
          inNote.cite(cites);
          return;
        }
        const node = (editor.state.selection as { node?: { type: { name: string } } }).node;
        const at = claim.current;
        if (node?.type.name === 'citation' || !at) {
          editor.chain().focus().insertCitation(cites).run();
          return;
        }
        // at the end of the claim, before its full stop, with a space before the citation
        const end = Math.min(at.to, editor.state.doc.content.size);
        const last = editor.state.doc.textBetween(Math.max(at.from, end - 1), end, ' ');
        const safe = SENTENCE_END.test(last) ? end - 1 : end;
        const before = editor.state.doc.textBetween(Math.max(0, safe - 1), safe, ' ');
        editor
          .chain()
          .focus()
          .insertContentAt(safe, [...(before && before !== ' ' ? [{ type: 'text', text: ' ' }] : []), { type: 'citation', attrs: { cites } }])
          .run();
        claim.current = null;
      },
      citeAfter: (sentence, cites) => {
        if (!editor) return;
        const plain = sentence.trim();
        const end = [48, 28, 14].map((n) => findText(editor.state.doc, plain.slice(-n))).find(Boolean);
        if (!end) {
          editor.chain().focus().insertCitation(cites).run();
          return;
        }
        const last = editor.state.doc.textBetween(end.to - 1, end.to, ' ');
        const at = SENTENCE_END.test(last) ? end.to - 1 : end.to;
        const before = editor.state.doc.textBetween(Math.max(0, at - 1), at, ' ');
        editor
          .chain()
          .focus()
          .insertContentAt(at, [...(before && before !== ' ' ? [{ type: 'text', text: ' ' }] : []), { type: 'citation', attrs: { cites } }])
          .scrollIntoView()
          .run();
      },
      insertFigure: (src, caption, width) => {
        editor?.chain().focus().insertFigure(src, caption, width).run();
      },
      reveal: (text) => {
        if (!editor) return false;
        const found = findText(editor.state.doc, text);
        if (found) {
          editor.chain().focus().setTextSelection(found).scrollIntoView().run();
          return true;
        }
        // not in the text: in a footnote, perhaps
        const wanted = text.trim();
        let inNote = '';
        if (wanted) {
          editor.state.doc.descendants((node) => {
            if (inNote) return false;
            if (node.type.name !== 'footnote') return true;
            if (node.textContent.includes(wanted)) inNote = String(node.attrs.id ?? '');
            return false;
          });
        }
        return inNote ? editor.storage.footnote.focus(inNote) : false;
      },
      selection: selected,
      place,
      load: (html) => {
        if (!editor) return;
        written.current = html;
        replaceDraft(editor, html, false);
      },
      hold: (on) => {
        const focused = document.activeElement;
        const inSheet = focused instanceof HTMLElement && Boolean(sheet.current?.contains(focused));
        if (on && inSheet) {
          heldFocus.current = focused;
          focused.blur(); // now, not when the browser sees the text is inert: an equation being written goes into the draft
        }
        for (const el of [writer.current?.querySelector<HTMLElement>('.ribbon'), sheet.current]) if (el) el.inert = on;
        if (on) return;
        const was = heldFocus.current;
        heldFocus.current = null;
        if (!was || !editor || (focused && focused !== document.body && !inSheet)) return; // (the user went elsewhere)
        const inNote = [...editor.storage.footnote.views].find((one) => one.inner.dom === was);
        if (inNote) inNote.inner.focus();
        else if (was !== editor.view.dom && was.isConnected) was.focus({ preventScroll: true });
        else editor.view.focus();
      },
      marks: {
        show: (drawn) => (editor ? reviewMarks(editor).show(drawn) : drawn.map((one) => one.id)),
        drop: (ids) => editor && reviewMarks(editor).drop(ids),
        activate: (id) => editor && reviewMarks(editor).activate(id),
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [editor],
  );

  // Following, as in Word: a plain click puts the cursor; with Ctrl (the command key on a Mac) it opens what a link or
  // a citation points to. While the key is held the pointer over them says so.
  useEffect(() => {
    const held = (event: KeyboardEvent): void => void sheet.current?.classList.toggle('sheet--follow', follows(event));
    const letGo = (): void => void sheet.current?.classList.remove('sheet--follow');
    window.addEventListener('keydown', held);
    window.addEventListener('keyup', held);
    window.addEventListener('blur', letGo);
    return () => {
      window.removeEventListener('keydown', held);
      window.removeEventListener('keyup', held);
      window.removeEventListener('blur', letGo);
    };
  }, []);
  /** What a click with the key held would open, as the act of opening it; null when there is nothing under it to follow. */
  const followOf = (target: EventTarget | null, x: number, y: number): (() => void) | null => {
    const el = target instanceof Element ? target : null;
    const link = el?.closest('a[href]');
    if (link) {
      const to = linkTarget(link.getAttribute('href') ?? '');
      if (to?.kind === 'url') return () => void window.open(to.href, '_blank', 'noopener,noreferrer');
      if (to?.kind === 'anchor') {
        const place = [...(sheet.current?.querySelectorAll('[id], [name], [data-id]') ?? [])].find((n) => [n.id, n.getAttribute('name'), n.getAttribute('data-id')].includes(to.id));
        return place ? () => place.scrollIntoView({ block: 'center', behavior: 'smooth' }) : null;
      }
      return null;
    }
    const chip = el?.closest('.cite[data-cite]');
    if (chip) {
      const cites = parseCites(chip.getAttribute('data-cite') ?? '');
      const cite = cites[citeAt(chip.textContent ?? '', textOffsetAt(chip, x, y), cites.length)];
      // (opened as it is asked for: a work the wiki does not hold has nothing to open, and the click stays the editor's)
      return cite && openCite.current?.(cite) ? () => undefined : null;
    }
    return null;
  };
  const followed = useRef(false);
  const onSheetDown = (event: ReactMouseEvent<HTMLDivElement>): void => {
    followed.current = false;
    if (event.button !== 0 || !follows(event)) return;
    const open = followOf(event.target, event.clientX, event.clientY);
    if (!open) return;
    // the editor does not take this click: no cursor is put and nothing is selected
    event.preventDefault();
    event.stopPropagation();
    followed.current = true;
    open();
  };
  const onSheetClick = (event: ReactMouseEvent<HTMLDivElement>): void => {
    if (!followed.current) return;
    followed.current = false;
    event.preventDefault();
    event.stopPropagation();
  };
  // a link says where it leads and how to go there, while the pointer is on it (the sheet's own tooltip: the link's
  // element is the editor's, and is not written on)
  const onSheetOver = (event: ReactMouseEvent<HTMLDivElement>): void => {
    const el = sheet.current;
    if (!el) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    const href = link?.getAttribute('href') ?? '';
    const tip = link && linkTarget(href) ? `${href}\n${followHint(MAC)}` : '';
    if (el.title !== tip) el.title = tip;
  };

  // A picture's own menu, on a right click: what the toolbar's Picture row holds, where the pointer is. Elsewhere on
  // the page the browser's menu stays (it has the spelling suggestions).
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const [cropping, setCropping] = useState<{ src: string; crop: Crop | null } | null>(null);
  // An equation's own menu, on a right click: in line or display, numbered, its LaTeX, delete. (In an open field the
  // field's own menu stays.)
  const [equationMenu, setEquationMenu] = useState<{ x: number; y: number; math: MathView } | null>(null);
  const onEquationMenu = (event: ReactMouseEvent<HTMLDivElement>): boolean => {
    const el = event.target instanceof Element ? event.target : null;
    if (!el || el.closest('math-field')) return false;
    const math = MathView.of(el.closest('.math'));
    if (!math || math.at() === undefined) return false;
    event.preventDefault();
    setMenu(null);
    setBoxMenu(null);
    setEquationMenu({ x: event.clientX, y: event.clientY, math });
    return true;
  };
  // A text box's own menu, on a right click on its handle, border or padding (in its text the browser's menu stays).
  const [boxMenu, setBoxMenu] = useState<{ x: number; y: number } | null>(null);
  const onBoxMenu = (event: ReactMouseEvent<HTMLDivElement>): boolean => {
    const el = event.target instanceof Element ? event.target : null;
    if (!el || !editor || !el.matches('.textbox, .textbox__handle, .textbox__body, .textbox__grip')) return false;
    const dom = el.closest('.textbox');
    let at = -1;
    editor.state.doc.forEach((n, pos) => {
      if (at < 0 && n.type.name === 'textBox' && editor.view.nodeDOM(pos) === dom) at = pos;
    });
    if (at < 0) return false;
    event.preventDefault();
    // the menu's commands act on the box the cursor is in: it goes to the start of the box's text
    const { state } = editor;
    editor.view.dispatch(state.tr.setSelection(Selection.near(state.doc.resolve(at + 1))));
    setMenu(null);
    setEquationMenu(null);
    setBoxMenu({ x: event.clientX, y: event.clientY });
    return true;
  };
  const onSheetMenu = (event: ReactMouseEvent<HTMLDivElement>): void => {
    if (onEquationMenu(event)) return;
    if (onBoxMenu(event)) return;
    const figure = event.target instanceof Element && event.target.closest('.figure__frame') ? event.target.closest('figure') : null;
    if (!figure || !editor) return;
    let at = -1;
    editor.state.doc.descendants((n, pos) => {
      if (at < 0 && n.type.name === 'figure' && String(n.attrs.id ?? '') === (figure.dataset.id ?? '') && editor.view.nodeDOM(pos) === figure) at = pos;
      return at < 0;
    });
    if (at < 0) return;
    event.preventDefault();
    editor.chain().setNodeSelection(at).run(); // the menu's commands act on the picture that is selected
    setEquationMenu(null);
    setBoxMenu(null);
    setMenu({ x: event.clientX, y: event.clientY });
  };
  const menuOpen = menu !== null || equationMenu !== null || boxMenu !== null;
  useEffect(() => {
    if (!menuOpen) return undefined;
    const away = (event: Event): void => {
      if (event instanceof KeyboardEvent && event.key !== 'Escape') return;
      if (event.type === 'mousedown' && event.target instanceof Element && event.target.closest('.contextmenu')) return;
      if (event.type === 'blur' && event.target !== window) return; // (the window itself lost the focus, not a field in it)
      setMenu(null);
      setEquationMenu(null);
      setBoxMenu(null);
    };
    for (const name of ['mousedown', 'keydown', 'wheel', 'resize', 'blur']) window.addEventListener(name, away, true);
    return () => {
      for (const name of ['mousedown', 'keydown', 'wheel', 'resize', 'blur']) window.removeEventListener(name, away, true);
    };
  }, [menuOpen]);
  // (asked of the editor when it is needed: this component is not drawn again for every move of the cursor)
  const figureAttrs = (): { src?: string; wrap?: string; crop?: string | null; width?: number; captionWidth?: number | null } | null => (editor?.isActive('figure') ? editor.getAttributes('figure') : null);
  const figureNow = menu ? figureAttrs() : null;
  const openCrop = (): void => {
    const figure = figureAttrs();
    if (figure?.src) setCropping({ src: fileOf.current(figure.src), crop: parseCrop(figure.crop) });
  };
  const menuDo = (act: () => void) => (): void => {
    setMenu(null);
    act();
  };
  const boxNow = boxMenu && editor?.isActive('textBox') ? (editor.getAttributes('textBox') as TextBoxAttrs) : null;
  const boxDo = (act: () => void) => (): void => {
    setBoxMenu(null);
    act();
  };
  /** One of the equation menu's commands, on the equation where it now is (in the document's editor or a footnote's).
      `change` gives the transaction, or null when it cannot be made there. */
  const equationDo =
    (math: MathView, change: (pos: number) => Transaction | null) =>
    (): void => {
      setEquationMenu(null);
      const pos = math.at();
      if (pos === undefined) return;
      const tr = change(pos);
      if (!tr) return;
      math.view.dispatch(tr.scrollIntoView());
      math.view.focus();
    };
  const equationNow = equationMenu && equationMenu.math.at() !== undefined ? equationMenu.math : null;
  const editLatex = (math: MathView): void => {
    setEquationMenu(null);
    const was = String(math.node.attrs.latex ?? '');
    const given = window.prompt('The equation in LaTeX (empty deletes it):', was);
    if (given === null) return;
    const latex = promptLatex(given);
    if (latex === null) {
      window.alert('Not changed: give one equation, without $ signs inside it (write \\$ for a dollar sign).');
      return;
    }
    const pos = math.at();
    if (pos === undefined) return;
    const { state } = math.view;
    const tr = latex === '' ? state.tr.delete(pos, pos + math.node.nodeSize) : state.tr.setNodeMarkup(pos, undefined, { ...math.node.attrs, latex });
    math.view.dispatch(tr);
    math.view.focus();
  };

  const box = pageBox(page);
  const band = (which: 'header' | 'footer', shown: Band): JSX.Element | null =>
    bandLine(shown) ? (
      <div
        className={`sheet__band sheet__band--${which}`}
        style={{ [which === 'header' ? 'top' : 'bottom']: `${bandEdge(page.margins[which === 'header' ? 'top' : 'bottom'])}pt`, left: `${page.margins.left}pt`, right: `${page.margins.right}pt` }}
        title={`The ${which} of ${which === 'header' ? 'the first' : 'the last'} page. Double-click to change it in Page setup.`}
        onDoubleClick={() => window.dispatchEvent(new CustomEvent('litwik:page-setup'))}
      >
        <span>{shown.left}</span>
        <span>{shown.center}</span>
        <span>{shown.right}</span>
      </div>
    ) : null;
  const style = {
    width: `${box.width}pt`,
    minHeight: `${box.height}pt`,
    padding: `${page.margins.top}pt ${page.margins.right}pt ${page.margins.bottom}pt ${page.margins.left}pt`,
    fontFamily: `'${page.font}', 'Times New Roman', serif`,
    fontSize: `${page.font_size}pt`,
    zoom,
    '--line': String(page.line_spacing),
    '--ratio': String(naturalLine(page.font)),
    '--after': `${page.space_after}pt`,
    '--page-top': `${page.margins.top}pt`,
    '--page-right': `${page.margins.right}pt`,
    '--page-bottom': `${page.margins.bottom}pt`,
    '--page-left': `${page.margins.left}pt`,
    '--page-text': `${textHeight(page)}pt`,
    '--edge-top': `${bandEdge(page.margins.top)}pt`,
    '--edge-bottom': `${bandEdge(page.margins.bottom)}pt`,
  } as CSSProperties;

  return (
    <div className="writer" ref={writer}>
      {editor ? (
        <EditorToolbar
          editor={editor}
          page={page}
          onPage={onPage}
          zoom={zoom}
          onZoom={(z) => {
            setZoom(z);
            localStorage.setItem('litwik.write.zoom', String(z));
          }}
          onCitation={() => (selected() ? findCitation() : onFindCitation(''))}
          onWantFigure={onWantFigure}
          onPicture={(file) => void addPicture(file)}
          onCrop={openCrop}
        />
      ) : null}
      {bar}
      <div className={`desk${margin ? ' desk--margin' : ''}`} onMouseDown={(e) => e.target === e.currentTarget && editor?.commands.focus('end')}>
        <div className="sheet" ref={sheet} style={style} onMouseDownCapture={onSheetDown} onClickCapture={onSheetClick} onMouseOver={onSheetOver} onContextMenu={onSheetMenu}>
          {band('header', bands(page, 0, pages).header)}
          <EditorContent editor={editor} />
          <div className="sheet__notes" ref={notes} aria-label="Footnotes" />
          <div className="sheet__rules" aria-hidden="true" />
          {band('footer', bands(page, pages - 1, pages).footer)}
        </div>
        {margin}
      </div>
      {editor ? (
        <BubbleMenu
          editor={editor}
          shouldShow={({ editor: e, state }) => !state.selection.empty && !e.isActive('figure') && !e.isActive('citation') && !(state.selection as { node?: unknown }).node}
        >
          <div className="bubble">
            <button type="button" className="tool" title="Bold" aria-pressed={editor.isActive('bold')} onMouseDown={(e) => e.preventDefault()} onClick={() => editor.chain().focus().toggleBold().run()}>
              <Bold size={14} />
            </button>
            <button type="button" className="tool" title="Italic" aria-pressed={editor.isActive('italic')} onMouseDown={(e) => e.preventDefault()} onClick={() => editor.chain().focus().toggleItalic().run()}>
              <Italic size={14} />
            </button>
            <button type="button" className="tool" title="Underline" aria-pressed={editor.isActive('underline')} onMouseDown={(e) => e.preventDefault()} onClick={() => editor.chain().focus().toggleUnderline().run()}>
              <Underline size={14} />
            </button>
            <span className="sep" />
            <button
              type="button"
              className="bubble__action"
              title="Find citations (Alt+C): search the corpus for passages that could be cited for the selected text, and see how well each fits"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => act('cite')}
            >
              <TextSearch size={14} /> Find citations <kbd>Alt C</kbd>
            </button>
            <button
              type="button"
              className="bubble__action"
              title="Verify (Alt+V): score each selected sentence against what it cites, and find a passage for a sentence that cites nothing"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => act('verify')}
            >
              <ShieldCheck size={14} /> Verify <kbd>Alt V</kbd>
            </button>
            <button
              type="button"
              className="bubble__action"
              title="Reword (Alt+R): the chat agent rewrites the selected text, and its answer takes the selection's place with one click"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => act('reword')}
            >
              <PenLine size={14} /> Reword <kbd>Alt R</kbd>
            </button>
            <button
              type="button"
              className="bubble__action"
              title="Ask (Alt+A): go to the chat to ask about the selected text, or for another change to it; the chat is told what is selected"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => act('ask')}
            >
              <Bot size={14} /> Ask <kbd>Alt A</kbd>
            </button>
          </div>
        </BubbleMenu>
      ) : null}
      {menu && editor && figureNow ? (
        <div className="popover menu contextmenu" role="menu" aria-label="Picture" style={{ left: Math.min(menu.x, window.innerWidth - 300), top: Math.min(menu.y, window.innerHeight - 320) }}>
          {(
            [
              ['none', 'Top and bottom'],
              ['left', 'Square: picture on the left'],
              ['right', 'Square: picture on the right'],
              ['both', 'Square: text on both sides (in Word only)'],
            ] as const
          ).map(([wrap, label]) => (
            <button key={wrap} type="button" role="menuitemradio" aria-checked={(figureNow.wrap ?? 'none') === wrap} onMouseDown={(e) => e.preventDefault()} onClick={menuDo(() => editor.chain().focus().setFigure({ wrap }).run())}>
              {label}
            </button>
          ))}
          <hr />
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={menuDo(openCrop)}>
            Crop
          </button>
          {figureNow.crop ? (
            <button
              type="button"
              role="menuitem"
              onMouseDown={(e) => e.preventDefault()}
              onClick={menuDo(() => editor.chain().focus().setFigure({ crop: null, width: widthAfterCrop(Number(figureNow.width) || 100, parseCrop(figureNow.crop), null) }).run())}
            >
              Whole picture
            </button>
          ) : null}
          <hr />
          <button
            type="button"
            role="menuitemcheckbox"
            aria-checked={figureNow.captionWidth == null}
            title="Locked: the caption is as wide as the picture. Unlocked: the caption has its own width, set with its own grip."
            onMouseDown={(e) => e.preventDefault()}
            onClick={menuDo(() =>
              editor
                .chain()
                .focus()
                .setFigure({ captionWidth: figureNow.captionWidth == null ? Number(figureNow.width) || 100 : null })
                .run(),
            )}
          >
            Caption width locked to picture
          </button>
          <hr />
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={menuDo(() => editor.chain().focus().moveBlock('up').run())}>
            Move up
          </button>
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={menuDo(() => editor.chain().focus().moveBlock('down').run())}>
            Move down
          </button>
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={menuDo(() => editor.chain().focus().deleteNode('figure').run())}>
            Delete
          </button>
        </div>
      ) : null}
      {boxMenu && editor && boxNow ? (
        <div className="popover menu contextmenu" role="menu" aria-label="Text box" style={{ left: Math.min(boxMenu.x, window.innerWidth - 300), top: Math.min(boxMenu.y, window.innerHeight - 380) }}>
          {(
            [
              ['Align left', 'left'],
              ['Centre', null],
              ['Align right', 'right'],
            ] as const
          ).map(([label, align]) => (
            <button
              key={label}
              type="button"
              role="menuitemradio"
              aria-checked={!boxNow.wrap && (boxNow.align ?? null) === align}
              disabled={Boolean(boxNow.wrap)}
              title={boxNow.wrap ? 'A wrapped box stands on the side the text flows past it: choose Top and bottom first' : undefined}
              onMouseDown={(e) => e.preventDefault()}
              onClick={boxDo(() => editor.chain().focus().setTextBox({ align }).run())}
            >
              {label}
            </button>
          ))}
          <hr />
          {(
            [
              [null, 'Top and bottom'],
              ['left', 'Square: box on the left'],
              ['right', 'Square: box on the right'],
              ['both', 'Square: text on both sides (in Word only)'],
            ] as const
          ).map(([wrap, label]) => (
            <button key={label} type="button" role="menuitemradio" aria-checked={(boxNow.wrap ?? null) === wrap} onMouseDown={(e) => e.preventDefault()} onClick={boxDo(() => editor.chain().focus().setTextBox({ wrap }).run())}>
              {label}
            </button>
          ))}
          <hr />
          <button type="button" role="menuitemcheckbox" aria-checked={boxNow.border !== false} onMouseDown={(e) => e.preventDefault()} onClick={boxDo(() => editor.chain().focus().setTextBox({ border: boxNow.border === false }).run())}>
            Border
          </button>
          <hr />
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={boxDo(() => editor.chain().focus().removeTextBox().run())}>
            Remove box, keep text
          </button>
          <hr />
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={boxDo(() => editor.chain().focus().moveBlock('up').run())}>
            Move up
          </button>
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={boxDo(() => editor.chain().focus().moveBlock('down').run())}>
            Move down
          </button>
          <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={boxDo(() => editor.chain().focus().deleteNode('textBox').run())}>
            Delete
          </button>
        </div>
      ) : null}
      {equationMenu && equationNow ? (
        <div className="popover menu contextmenu" role="menu" aria-label="Equation" style={{ left: Math.min(equationMenu.x, window.innerWidth - 260), top: Math.min(equationMenu.y, window.innerHeight - 240) }}>
          {(() => {
            const math = equationNow;
            const display = math.node.type.name === 'mathDisplay';
            const pos = math.at() ?? -1;
            const canDisplay = display || (pos >= 0 && toDisplay(math.view.state, pos) !== null);
            return (
              <>
                <button
                  type="button"
                  role="menuitemradio"
                  aria-checked={display}
                  disabled={!canDisplay}
                  title={canDisplay ? 'On its own line: the paragraph splits at the equation' : 'Not here: a display equation stands between paragraphs of the text'}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={equationDo(math, (at) => (display ? null : toDisplay(math.view.state, at)))}
                >
                  Display
                </button>
                <button
                  type="button"
                  role="menuitemradio"
                  aria-checked={!display}
                  title="In the sentence: at the end of the paragraph before it"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={equationDo(math, (at) => (display ? toInline(math.view.state, at) : null))}
                >
                  In line
                </button>
                <hr />
                <button
                  type="button"
                  role="menuitemcheckbox"
                  aria-checked={display && math.node.attrs.number !== 'none'}
                  disabled={!display}
                  title="A number (1), (2), … at the right of the line"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={equationDo(math, (at) => math.view.state.tr.setNodeMarkup(at, undefined, { ...math.node.attrs, number: math.node.attrs.number === 'none' ? 'auto' : 'none' }))}
                >
                  Numbered
                </button>
                <hr />
                <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={() => editLatex(math)}>
                  Edit LaTeX…
                </button>
                <button type="button" role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={equationDo(math, (at) => math.view.state.tr.delete(at, at + math.node.nodeSize))}>
                  Delete
                </button>
              </>
            );
          })()}
        </div>
      ) : null}
      {cropping && editor ? (
        <CropDialog
          src={cropping.src}
          crop={cropping.crop}
          onCancel={() => setCropping(null)}
          onDone={(crop) => {
            // the part that is kept stays the size it was on the page, as in Word: the picture's width follows the cut
            const was = Number(figureAttrs()?.width) || 100;
            setCropping(null);
            editor.chain().focus().setFigure({ crop: cropValue(crop) || null, width: widthAfterCrop(was, cropping.crop, crop) }).run();
          }}
        />
      ) : null}
    </div>
  );
});

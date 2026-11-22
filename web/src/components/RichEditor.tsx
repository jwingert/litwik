import { Image as ImageExtension } from '@tiptap/extension-image';
import Subscript from '@tiptap/extension-subscript';
import Superscript from '@tiptap/extension-superscript';
import { TableKit } from '@tiptap/extension-table';
import { TextAlign } from '@tiptap/extension-text-align';
import { TextStyleKit } from '@tiptap/extension-text-style';
import { EditorContent, useEditor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { type CSSProperties, forwardRef, type JSX, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';

import { BlockId, Citation, Figure, findText, PageBreak, ParagraphFormat } from '../editor/extensions';
import { chatToHtml } from '../lib/draft';
import { pageBox, type PageSetup, pageStarts } from '../lib/page';
import { EditorToolbar } from './EditorToolbar';

export interface RichEditorHandle {
  /** text from elsewhere (a chat answer, a pasted note), read as simple Markdown, put at the cursor */
  insertText: (text: string) => void;
  /** `cites` is "key#p7;other-key" */
  insertCitation: (cites: string) => void;
  insertFigure: (src: string, caption: string) => void;
  /** select this text and bring it into view; false when it is not in the document */
  reveal: (text: string) => boolean;
}

interface Props {
  value: string;
  page: PageSetup;
  onChange: (html: string) => void;
  onPage: (page: PageSetup) => void;
  /** how a citation of these works reads in the text: "(Schneider et al. 2014)" */
  citeLabel: (cites: string) => string;
  /** the address an embedded file of the document is served at */
  resolveFile: (src: string) => string;
  onWantCitation: () => void;
  onWantFigure: () => void;
}

/** The document as a page: what you see is what is saved, and what Word will show. */
export const RichEditor = forwardRef<RichEditorHandle, Props>(function RichEditor(
  { value, page, onChange, onPage, citeLabel, resolveFile, onWantCitation, onWantFigure },
  ref,
): JSX.Element {
  const written = useRef(value); // the HTML this editor last reported or was given
  const [zoom, setZoom] = useState(() => Number(localStorage.getItem('litwik.write.zoom')) || 1);
  const [guides, setGuides] = useState<number[]>([]);
  const sheet = useRef<HTMLDivElement>(null);

  const editor = useEditor({
    extensions: [
      StarterKit.configure({ heading: { levels: [1, 2, 3] }, link: { openOnClick: false, autolink: true } }),
      TextStyleKit.configure({ lineHeight: false }),
      TextAlign.configure({ types: ['heading', 'paragraph'] }),
      Subscript,
      Superscript,
      TableKit.configure({ table: { resizable: false } }),
      ImageExtension.configure({ inline: true }),
      ParagraphFormat,
      BlockId,
      Citation,
      Figure,
      PageBreak,
    ],
    content: value,
    editorProps: { attributes: { class: 'sheet__text', spellcheck: 'true' } },
    onUpdate: ({ editor: e }) => {
      written.current = e.getHTML();
      onChange(written.current);
    },
  });

  // labels and file addresses the document's own nodes draw with
  useEffect(() => {
    if (!editor) return;
    editor.storage.citation.label = citeLabel;
    editor.storage.citation.listeners.forEach((draw) => draw());
  }, [editor, citeLabel]);
  useEffect(() => {
    if (editor) editor.storage.figure.resolve = resolveFile;
  }, [editor, resolveFile]);

  // text that changed on disk (the agent wrote it, a review change was merged) replaces what is shown
  useEffect(() => {
    if (!editor || value === written.current) return;
    written.current = value;
    editor.commands.setContent(value, { emitUpdate: false });
  }, [editor, value]);

  // where the pages end, measured from the text as it is laid out
  useLayoutEffect(() => {
    const text = sheet.current?.querySelector<HTMLElement>('.sheet__text');
    if (!text) return;
    const measure = (): void => setGuides(pageStarts((text.offsetHeight * 72) / 96, page));
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(text);
    return () => watch.disconnect();
  }, [editor, page]);

  useImperativeHandle(
    ref,
    () => ({
      insertText: (text) => {
        editor?.chain().focus().insertContent(chatToHtml(text)).run();
      },
      insertCitation: (cites) => {
        editor?.chain().focus().insertCitation(cites).run();
      },
      insertFigure: (src, caption) => {
        editor?.chain().focus().insertFigure(src, caption).run();
      },
      reveal: (text) => {
        if (!editor) return false;
        const found = findText(editor.state.doc, text);
        if (!found) return false;
        editor.chain().focus().setTextSelection(found).scrollIntoView().run();
        return true;
      },
    }),
    [editor],
  );

  const box = pageBox(page);
  const style = {
    width: `${box.width}pt`,
    minHeight: `${box.height}pt`,
    padding: `${page.margins.top}pt ${page.margins.right}pt ${page.margins.bottom}pt ${page.margins.left}pt`,
    fontFamily: `'${page.font}', 'Times New Roman', serif`,
    fontSize: `${page.font_size}pt`,
    zoom,
    '--line': String(page.line_spacing),
    '--after': `${page.space_after}pt`,
  } as CSSProperties;

  return (
    <div className="writer">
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
          onWantCitation={onWantCitation}
          onWantFigure={onWantFigure}
        />
      ) : null}
      <div className="desk" onMouseDown={(e) => e.target === e.currentTarget && editor?.commands.focus('end')}>
        <div className="sheet" ref={sheet} style={style}>
          <EditorContent editor={editor} />
          {guides.map((y, i) => (
            <div className="pageguide" key={y} style={{ top: `${page.margins.top + y}pt` }} title="Where this page ends, approximately: Word decides the exact line">
              <span>page {i + 2}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
});

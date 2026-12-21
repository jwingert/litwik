import type { Editor } from '@tiptap/core';
import type { MathfieldElement } from 'mathlive';
import { useEditorState } from '@tiptap/react';
import {
  AlignCenter,
  AlignJustify,
  AlignLeft,
  AlignRight,
  ArrowDown,
  ArrowUp,
  Baseline,
  Bold,
  Crop as CropIcon,
  FileCog,
  Highlighter,
  Image as ImageIcon,
  ImageUp,
  IndentDecrease,
  IndentIncrease,
  Italic,
  Link2,
  List,
  ListOrdered,
  Pilcrow,
  Quote,
  Redo2,
  RemoveFormatting,
  SeparatorHorizontal,
  Sigma,
  SquareDashed,
  Strikethrough,
  Subscript as SubscriptIcon,
  Superscript as SuperscriptIcon,
  Table as TableIcon,
  Trash2,
  Underline,
  Undo2,
} from 'lucide-react';
import { type JSX, type ReactNode, useEffect, useRef, useState } from 'react';

import type { FigureAlign, FigureWrap, ParagraphAttrs } from '../editor/extensions';
import '../editor/footnote'; // the footnote command's types
import '../editor/math'; // the equation command's types
import palette from '../lib/equationPalette.json';
import { FONT_SIZES, FONTS, fromUnit, LINE_SPACINGS, MARGIN_PRESETS, type PageSetup, PAPER, type Slot, toUnit } from '../lib/page';

const STYLES: { id: string; label: string }[] = [
  { id: 'normal', label: 'Normal' },
  { id: 'title', label: 'Title' },
  { id: 'subtitle', label: 'Subtitle' },
  { id: 'h1', label: 'Heading 1' },
  { id: 'h2', label: 'Heading 2' },
  { id: 'h3', label: 'Heading 3' },
  { id: 'caption', label: 'Caption' },
];
const TEXT_COLOURS = ['#000000', '#444444', '#7f7f7f', '#c00000', '#e36c09', '#bf9000', '#2e7d32', '#1f4e79', '#2e5cb8', '#7030a0'];
const HIGHLIGHTS = ['#ffff00', '#b6f3a0', '#a0e7ff', '#ffc2e2', '#ffd591', '#d9d9d9'];
type Open = '' | 'colour' | 'highlight' | 'paragraph' | 'page' | 'link' | 'table';
const PALETTE = palette as { group: string; items: { label: string; latex: string }[] }[];

interface Props {
  editor: Editor;
  page: PageSetup;
  onPage: (page: PageSetup) => void;
  zoom: number;
  onZoom: (zoom: number) => void;
  /** find what could be cited for the selected text, or open the citation panel when nothing is selected */
  onCitation: () => void;
  onWantFigure: () => void;
  /** an image file chosen from this computer */
  onPicture: (file: File) => void;
  /** crop the picture the cursor is in */
  onCrop: () => void;
}

/** The formatting bar: what Word's Home, Insert and Layout tabs hold that a manuscript uses. */
export function EditorToolbar({ editor, page, onPage, zoom, onZoom, onCitation, onWantFigure, onPicture, onCrop }: Props): JSX.Element {
  const [open, setOpen] = useState<Open>('');
  const [grid, setGrid] = useState({ rows: 3, cols: 3 });
  const bar = useRef<HTMLDivElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const s = useEditorState({
    editor,
    selector: ({ editor: e }) => {
      const block = e.isActive('heading') ? e.getAttributes('heading') : e.getAttributes('paragraph');
      const text = e.getAttributes('textStyle');
      const level = e.isActive('heading') ? Number(e.getAttributes('heading').level) : 0;
      return {
        style: level ? `h${level}` : ((block.pstyle as string | null) ?? 'normal'),
        font: (text.fontFamily as string | null) ?? '',
        size: (text.fontSize as string | null) ?? '',
        bold: e.isActive('bold'),
        italic: e.isActive('italic'),
        underline: e.isActive('underline'),
        strike: e.isActive('strike'),
        sub: e.isActive('subscript'),
        sup: e.isActive('superscript'),
        align: (block.textAlign as string | null) ?? 'left',
        bullets: e.isActive('bulletList'),
        numbers: e.isActive('orderedList'),
        lineHeight: (block.lineHeight as number | null) ?? null,
        paragraph: block as ParagraphAttrs,
        inTable: e.isActive('table'),
        figure: e.isActive('figure') ? (e.getAttributes('figure') as { width?: number; wrap?: FigureWrap; align?: FigureAlign }) : null,
        canMerge: e.can().mergeCells(),
        canSplit: e.can().splitCell(),
        link: (e.getAttributes('link').href as string | undefined) ?? '',
        equation: e.can().insertEquation(),
        textBox: e.can().insertTextBox(),
        canUndo: e.can().undo(),
        canRedo: e.can().redo(),
      };
    },
  });

  // the equation field that has the cursor, if one has: the toolbar then shows the equation row for it
  const [field, setField] = useState<MathfieldElement | null>(null);
  const [group, setGroup] = useState(''); // the equation row's group that is open
  useEffect(() => {
    const now = (): void => {
      const active = document.activeElement;
      const next = active instanceof HTMLElement && active.tagName === 'MATH-FIELD' ? (active as MathfieldElement) : null;
      setField(next);
      if (!next) setGroup('');
    };
    let timer = 0;
    const later = (): void => {
      window.clearTimeout(timer);
      timer = window.setTimeout(now, 0); // (once the focus has gone where it goes)
    };
    document.addEventListener('focusin', now);
    document.addEventListener('focusout', later);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('focusin', now);
      document.removeEventListener('focusout', later);
    };
  }, []);

  // a double-click on the sheet's header or footer opens page setup
  useEffect(() => {
    const show = (): void => setOpen('page');
    window.addEventListener('litwik:page-setup', show);
    return () => window.removeEventListener('litwik:page-setup', show);
  }, []);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent): void => {
      if (bar.current && !bar.current.contains(event.target as Node)) setOpen('');
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);

  const run = (): ReturnType<Editor['chain']> => editor.chain().focus();
  const setStyle = (id: string): void => {
    if (id === 'h1' || id === 'h2' || id === 'h3') run().setHeading({ level: Number(id[1]) as 1 | 2 | 3 }).setParagraphFormat({ pstyle: null }).run();
    else run().setParagraph().setParagraphFormat({ pstyle: id === 'normal' ? null : id }).run();
  };
  const button = (label: string, icon: ReactNode, action: () => void, active = false, disabled = false): JSX.Element => (
    <button type="button" className="tool" title={label} aria-label={label} aria-pressed={active} disabled={disabled} onMouseDown={(e) => e.preventDefault()} onClick={action}>
      {icon}
    </button>
  );
  const toggle = (which: Open): void => setOpen((o) => (o === which ? '' : which));
  const size = s.size.endsWith('pt') ? s.size.slice(0, -2) : '';

  return (
    <div className="ribbon" ref={bar} role="toolbar" aria-label="Formatting">
      <div className="ribbon__row">
        {button('Undo (Ctrl+Z)', <Undo2 size={15} />, () => run().undo().run(), false, !s.canUndo)}
        {button('Redo (Ctrl+Y)', <Redo2 size={15} />, () => run().redo().run(), false, !s.canRedo)}
        <span className="sep" />
        <select className="input ribbon__style" aria-label="Paragraph style" title="Paragraph style" value={STYLES.some((x) => x.id === s.style) ? s.style : 'normal'} onChange={(e) => setStyle(e.target.value)}>
          {STYLES.map((x) => (
            <option key={x.id} value={x.id}>
              {x.label}
            </option>
          ))}
        </select>
        <select
          className="input ribbon__font"
          aria-label="Font"
          title="Font"
          value={s.font.replace(/['"]/g, '')}
          onChange={(e) => (e.target.value ? run().setFontFamily(e.target.value).run() : run().unsetFontFamily().run())}
        >
          <option value="">{page.font} (body)</option>
          {FONTS.filter((f) => f !== page.font).map((f) => (
            <option key={f} value={f} style={{ fontFamily: f }}>
              {f}
            </option>
          ))}
          {s.font && !FONTS.includes(s.font.replace(/['"]/g, '')) ? <option value={s.font.replace(/['"]/g, '')}>{s.font.replace(/['"]/g, '')}</option> : null}
        </select>
        <select className="input ribbon__size" aria-label="Font size" title="Font size (points)" value={size} onChange={(e) => (e.target.value ? run().setFontSize(`${e.target.value}pt`).run() : run().unsetFontSize().run())}>
          <option value="">{page.font_size}</option>
          {FONT_SIZES.filter((n) => n !== page.font_size).map((n) => (
            <option key={n} value={String(n)}>
              {n}
            </option>
          ))}
          {size && !FONT_SIZES.includes(Number(size)) ? <option value={size}>{size}</option> : null}
        </select>
        <span className="sep" />
        {button('Bold (Ctrl+B)', <Bold size={15} />, () => run().toggleBold().run(), s.bold)}
        {button('Italic (Ctrl+I)', <Italic size={15} />, () => run().toggleItalic().run(), s.italic)}
        {button('Underline (Ctrl+U)', <Underline size={15} />, () => run().toggleUnderline().run(), s.underline)}
        {button('Strikethrough', <Strikethrough size={15} />, () => run().toggleStrike().run(), s.strike)}
        {button('Subscript', <SubscriptIcon size={15} />, () => run().unsetSuperscript().toggleSubscript().run(), s.sub)}
        {button('Superscript', <SuperscriptIcon size={15} />, () => run().unsetSubscript().toggleSuperscript().run(), s.sup)}
        <span className="pop">
          {button('Text colour', <Baseline size={15} />, () => toggle('colour'), open === 'colour')}
          {open === 'colour' ? (
            <div className="popover swatches">
              {TEXT_COLOURS.map((c) => (
                <button type="button" key={c} className="swatch" style={{ background: c }} title={c} aria-label={`Text colour ${c}`} onClick={() => (run().setColor(c).run(), setOpen(''))} />
              ))}
              <button type="button" className="btn small" onClick={() => (run().unsetColor().run(), setOpen(''))}>
                Automatic
              </button>
            </div>
          ) : null}
        </span>
        <span className="pop">
          {button('Highlight', <Highlighter size={15} />, () => toggle('highlight'), open === 'highlight')}
          {open === 'highlight' ? (
            <div className="popover swatches">
              {HIGHLIGHTS.map((c) => (
                <button type="button" key={c} className="swatch" style={{ background: c }} title={c} aria-label={`Highlight ${c}`} onClick={() => (run().setBackgroundColor(c).run(), setOpen(''))} />
              ))}
              <button type="button" className="btn small" onClick={() => (run().unsetBackgroundColor().run(), setOpen(''))}>
                None
              </button>
            </div>
          ) : null}
        </span>
        {button('Clear formatting', <RemoveFormatting size={15} />, () => run().unsetAllMarks().setParagraphFormat({ indentLeft: null, indentRight: null, firstLine: null, spaceBefore: null, spaceAfter: null, lineHeight: null }).unsetTextAlign().run())}
      </div>
      <div className="ribbon__row">
        {button('Align left', <AlignLeft size={15} />, () => (s.figure ? run().setFigure({ align: 'left' }).run() : run().setTextAlign('left').run()), s.figure ? s.figure.align === 'left' : s.align === 'left')}
        {button('Centre', <AlignCenter size={15} />, () => (s.figure ? run().setFigure({ align: 'center' }).run() : run().setTextAlign('center').run()), s.figure ? (s.figure.align ?? 'center') === 'center' : s.align === 'center')}
        {button('Align right', <AlignRight size={15} />, () => (s.figure ? run().setFigure({ align: 'right' }).run() : run().setTextAlign('right').run()), s.figure ? s.figure.align === 'right' : s.align === 'right')}
        {button('Justify', <AlignJustify size={15} />, () => run().setTextAlign('justify').run(), !s.figure && s.align === 'justify', s.figure !== null)}
        <span className="sep" />
        {button('Bulleted list', <List size={15} />, () => run().toggleBulletList().run(), s.bullets)}
        {button('Numbered list', <ListOrdered size={15} />, () => run().toggleOrderedList().run(), s.numbers)}
        {button('Decrease indent', <IndentDecrease size={15} />, () => run().shiftIndent(-36).run())}
        {button('Increase indent', <IndentIncrease size={15} />, () => run().shiftIndent(36).run())}
        <select
          className="input ribbon__spacing"
          aria-label="Line spacing"
          title="Line spacing"
          value={s.lineHeight === null ? '' : String(s.lineHeight)}
          onChange={(e) => run().setParagraphFormat({ lineHeight: e.target.value ? Number(e.target.value) : null }).run()}
        >
          <option value="">{page.line_spacing} lines</option>
          {LINE_SPACINGS.filter((n) => n !== page.line_spacing).map((n) => (
            <option key={n} value={String(n)}>
              {n}
            </option>
          ))}
        </select>
        <span className="pop">
          {button('Paragraph: indents and spacing', <Pilcrow size={15} />, () => toggle('paragraph'), open === 'paragraph')}
          {open === 'paragraph' ? (
            <ParagraphBox key={JSON.stringify(s.paragraph)} unit={page.unit} now={s.paragraph} body={page} onApply={(attrs) => (run().setParagraphFormat(attrs).run(), setOpen(''))} />
          ) : null}
        </span>
        <span className="sep" />
        {button('Citation: find one for the selected text, or open the citation panel', <Quote size={15} />, onCitation)}
        {button(
          'Footnote (Ctrl+Alt+F): its number goes at the cursor, its text at the foot of the sheet',
          <span className="tool__glyph">
            ab<sup>1</sup>
          </span>,
          () => run().insertFootnote().run(),
        )}
        {button('Equation (Alt+=): on its own line in an empty paragraph, in the sentence in text', <Sigma size={15} />, () => editor.commands.insertEquation(), false, !s.equation)}
        <button
          type="button"
          className="tool tool--word"
          title="Text box: puts the selected paragraphs in a box, or adds an empty box"
          disabled={!s.textBox}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => run().insertTextBox().run()}
        >
          <SquareDashed size={15} />
          <span>Text box</span>
        </button>
        {button('Picture from this computer', <ImageUp size={15} />, () => file.current?.click())}
        <input
          ref={file}
          type="file"
          accept="image/*"
          hidden
          aria-label="Picture file"
          onChange={(e) => {
            const chosen = e.target.files?.[0];
            if (chosen) onPicture(chosen);
            e.target.value = '';
          }}
        />
        {button('Figure from a cited paper, or one already in this document', <ImageIcon size={15} />, onWantFigure)}
        <span className="pop">
          {button('Table', <TableIcon size={15} />, () => toggle('table'), open === 'table' || s.inTable)}
          {open === 'table' ? (
            <div className="popover menu">
              <div className="tablegrid" onMouseLeave={() => setGrid({ rows: 3, cols: 3 })} aria-label="Table size">
                {Array.from({ length: 6 }, (_r, r) =>
                  Array.from({ length: 8 }, (_c, c) => (
                    <button
                      type="button"
                      key={`${r}-${c}`}
                      className={r < grid.rows && c < grid.cols ? 'on' : ''}
                      aria-label={`${r + 1} rows by ${c + 1} columns`}
                      onMouseEnter={() => setGrid({ rows: r + 1, cols: c + 1 })}
                      onClick={() => (run().insertTable({ rows: r + 1, cols: c + 1, withHeaderRow: true }).run(), setOpen(''))}
                    />
                  )),
                )}
              </div>
              <div className="muted small" style={{ padding: '2px 10px 6px' }}>
                Insert a table: {grid.rows} × {grid.cols}
              </div>
              {s.inTable ? (
                <>
                  <button type="button" onClick={() => run().addRowBefore().run()}>
                    Add a row above
                  </button>
                  <button type="button" onClick={() => run().addRowAfter().run()}>
                    Add a row below
                  </button>
                  <button type="button" onClick={() => run().addColumnBefore().run()}>
                    Add a column to the left
                  </button>
                  <button type="button" onClick={() => run().addColumnAfter().run()}>
                    Add a column to the right
                  </button>
                  <button type="button" disabled={!s.canMerge} onClick={() => run().mergeCells().run()}>
                    Merge the selected cells
                  </button>
                  <button type="button" disabled={!s.canSplit} onClick={() => run().splitCell().run()}>
                    Split the cell
                  </button>
                  <button type="button" onClick={() => run().deleteRow().run()}>
                    Delete this row
                  </button>
                  <button type="button" onClick={() => run().deleteColumn().run()}>
                    Delete this column
                  </button>
                  <button type="button" onClick={() => run().toggleHeaderRow().run()}>
                    Header row on or off
                  </button>
                  <button type="button" onClick={() => (run().deleteTable().run(), setOpen(''))}>
                    Delete the table
                  </button>
                </>
              ) : null}
            </div>
          ) : null}
        </span>
        <span className="pop">
          {button('Link', <Link2 size={15} />, () => toggle('link'), open === 'link' || s.link !== '')}
          {open === 'link' ? (
            <LinkBox
              now={s.link}
              onApply={(href) => {
                if (href) run().extendMarkRange('link').setLink({ href }).run();
                else run().extendMarkRange('link').unsetLink().run();
                setOpen('');
              }}
            />
          ) : null}
        </span>
        {button('Page break (Ctrl+Enter)', <SeparatorHorizontal size={15} />, () => run().insertPageBreak().run())}
        <span className="sep" />
        <span className="pop">
          {button('Page setup: size, margins, body font, header, footer and page numbers', <FileCog size={15} />, () => toggle('page'), open === 'page')}
          {open === 'page' ? <PageBox key={JSON.stringify(page)} page={page} onApply={(p) => (onPage(p), setOpen(''))} /> : null}
        </span>
        <span style={{ flex: 1 }} />
        <select className="input ribbon__zoom" aria-label="Zoom" title="Zoom" value={String(zoom)} onChange={(e) => onZoom(Number(e.target.value))}>
          {[0.75, 0.9, 1, 1.1, 1.25, 1.5].map((z) => (
            <option key={z} value={String(z)}>
              {Math.round(z * 100)}%
            </option>
          ))}
        </select>
      </div>
      {field ? (
        // (nothing in this row takes the cursor: the field keeps it, and stays open)
        <div className="ribbon__row ribbon__row--context ribbon__row--equation" aria-label="Equation" onMouseDown={(e) => e.preventDefault()}>
          <b>Equation</b>
          {PALETTE.map((g) => (
            <span className="pop" key={g.group}>
              <button type="button" className="tool tool--menu" aria-haspopup="menu" aria-expanded={group === g.group} onClick={() => setGroup((o) => (o === g.group ? '' : g.group))}>
                {g.group} ▾
              </button>
              {group === g.group ? (
                <div className="popover menu eqpalette" role="menu" aria-label={g.group}>
                  {g.items.map((item) => (
                    <button
                      type="button"
                      role="menuitem"
                      key={item.label}
                      title={item.latex}
                      onClick={() => {
                        field.executeCommand(['insert', item.latex]);
                        setGroup('');
                      }}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              ) : null}
            </span>
          ))}
          <span className="muted small">Type as in Word: \frac, \sqrt, x^2, a_1, \alpha; Enter or Esc to finish. Right-click an equation for more.</span>
        </div>
      ) : null}
      {s.figure ? (
        <div className="ribbon__row ribbon__row--context">
          <b>Picture</b>
          <label>
            Wrap text
            <select className="input" aria-label="Text wrapping" value={s.figure.wrap ?? 'none'} onChange={(e) => run().setFigure({ wrap: e.target.value as FigureWrap }).run()}>
              <option value="none">Top and bottom</option>
              <option value="left">Square: picture on the left</option>
              <option value="right">Square: picture on the right</option>
              <option value="both">Square: text on both sides (in Word only)</option>
            </select>
          </label>
          <label>
            Width
            <input
              className="input ribbon__size"
              type="number"
              min={10}
              max={100}
              step={5}
              aria-label="Picture width, percent of the text width"
              value={s.figure.width ?? 100}
              onChange={(e) => run().setFigure({ width: Math.min(100, Math.max(10, Number(e.target.value) || 100)) }).run()}
            />
            % of the text width
          </label>
          {button('Crop', <CropIcon size={15} />, onCrop)}
          {button('Move up (Alt+Shift+Up)', <ArrowUp size={15} />, () => run().moveBlock('up').run())}
          {button('Move down (Alt+Shift+Down)', <ArrowDown size={15} />, () => run().moveBlock('down').run())}
          {button('Delete the picture', <Trash2 size={15} />, () => run().deleteNode('figure').run())}
          <span className="muted small">Drag the corner to resize, or drag the picture to move it. Right-click it for these as a menu.</span>
        </div>
      ) : null}
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }): JSX.Element {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}

function NumberInput({ value, onChange, step = 0.1, min, label }: { value: number; onChange: (n: number) => void; step?: number; min?: number; label: string }): JSX.Element {
  return <input className="input" type="number" step={step} min={min} aria-label={label} value={Number.isFinite(value) ? value : 0} onChange={(e) => onChange(Number(e.target.value))} />;
}

/** Indents and spacing of the paragraphs in the selection, with Word's own terms: left, right, first line or hanging. */
function ParagraphBox({ unit, now, body, onApply }: { unit: PageSetup['unit']; now: ParagraphAttrs; body: PageSetup; onApply: (attrs: ParagraphAttrs) => void }): JSX.Element {
  const first = Number(now.firstLine ?? 0);
  const [special, setSpecial] = useState<'none' | 'first' | 'hanging'>(first > 0 ? 'first' : first < 0 ? 'hanging' : 'none');
  const [by, setBy] = useState(toUnit(Math.abs(first) || 36, unit));
  const [left, setLeft] = useState(toUnit(Number(now.indentLeft ?? 0) + Math.min(first, 0), unit)); // as Word shows it: a hanging indent is not part of "left"
  const [right, setRight] = useState(toUnit(Number(now.indentRight ?? 0), unit));
  const [before, setBefore] = useState(Number(now.spaceBefore ?? 0));
  const [after, setAfter] = useState(Number(now.spaceAfter ?? body.space_after));
  const [line, setLine] = useState(Number(now.lineHeight ?? body.line_spacing));
  const apply = (): void => {
    const hang = special === 'hanging' ? fromUnit(by, unit) : 0;
    const l = fromUnit(left, unit) + hang;
    onApply({
      indentLeft: l || null,
      indentRight: fromUnit(right, unit) || null,
      firstLine: special === 'first' ? fromUnit(by, unit) : special === 'hanging' ? -hang : null,
      spaceBefore: before || null,
      spaceAfter: after === body.space_after ? null : after,
      lineHeight: line === body.line_spacing ? null : line,
    });
  };
  return (
    <div className="popover form">
      <h5>Indentation ({unit})</h5>
      <div className="grid2">
        <Field label="Left">
          <NumberInput label="Left indent" value={left} min={0} onChange={setLeft} />
        </Field>
        <Field label="Right">
          <NumberInput label="Right indent" value={right} min={0} onChange={setRight} />
        </Field>
        <Field label="Special">
          <select className="input" aria-label="Special indent" value={special} onChange={(e) => setSpecial(e.target.value as 'none' | 'first' | 'hanging')}>
            <option value="none">(none)</option>
            <option value="first">First line</option>
            <option value="hanging">Hanging</option>
          </select>
        </Field>
        <Field label="By">
          <NumberInput label="Special indent by" value={special === 'none' ? 0 : by} min={0} onChange={setBy} />
        </Field>
      </div>
      <h5>Spacing</h5>
      <div className="grid2">
        <Field label="Before (pt)">
          <NumberInput label="Space before" value={before} step={1} min={0} onChange={setBefore} />
        </Field>
        <Field label="After (pt)">
          <NumberInput label="Space after" value={after} step={1} min={0} onChange={setAfter} />
        </Field>
        <Field label="Line spacing">
          <select className="input" aria-label="Line spacing of the paragraph" value={String(line)} onChange={(e) => setLine(Number(e.target.value))}>
            {[...new Set([...LINE_SPACINGS, line])].sort((a, b) => a - b).map((n) => (
              <option key={n} value={String(n)}>
                {n === 1 ? 'Single' : n === 2 ? 'Double' : `${n} lines`}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="form__foot">
        <button type="button" className="btn primary small" onClick={apply}>
          Apply to the selection
        </button>
      </div>
    </div>
  );
}

/** Paper, orientation, margins, the body text every paragraph starts from, and what stands at the top and foot of each page. */
function PageBox({ page, onApply }: { page: PageSetup; onApply: (page: PageSetup) => void }): JSX.Element {
  const [draft, setDraft] = useState(page);
  const band = (which: 'header' | 'footer', slot: Slot, label: string): JSX.Element => (
    <Field label={label}>
      <input
        className="input"
        aria-label={`${which === 'header' ? 'Header' : 'Footer'}, ${label.toLowerCase()}`}
        maxLength={200}
        value={draft[which][slot]}
        onChange={(e) => setDraft({ ...draft, [which]: { ...draft[which], [slot]: e.target.value } })}
      />
    </Field>
  );
  const numbered = draft.page_number.place !== 'none';
  const margin = (side: keyof PageSetup['margins']): JSX.Element => (
    <Field label={side[0]?.toUpperCase() + side.slice(1)}>
      <NumberInput label={`${side} margin`} min={0} value={toUnit(draft.margins[side], draft.unit)} onChange={(n) => setDraft({ ...draft, margins: { ...draft.margins, [side]: fromUnit(n, draft.unit) } })} />
    </Field>
  );
  return (
    <div className="popover form form--wide">
      <h5>Page</h5>
      <div className="grid2">
        <Field label="Paper">
          <select className="input" aria-label="Paper size" value={draft.size} onChange={(e) => setDraft({ ...draft, size: e.target.value as PageSetup['size'] })}>
            {Object.entries(PAPER).map(([id, p]) => (
              <option key={id} value={id}>
                {p.label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Orientation">
          <select className="input" aria-label="Orientation" value={draft.orientation} onChange={(e) => setDraft({ ...draft, orientation: e.target.value as PageSetup['orientation'] })}>
            <option value="portrait">Portrait</option>
            <option value="landscape">Landscape</option>
          </select>
        </Field>
      </div>
      <h5>
        Margins ({draft.unit}){' '}
        <select className="input inline" aria-label="Unit" value={draft.unit} onChange={(e) => setDraft({ ...draft, unit: e.target.value as PageSetup['unit'] })}>
          <option value="in">inches</option>
          <option value="cm">centimetres</option>
        </select>
      </h5>
      <div className="grid2">
        {margin('top')}
        {margin('bottom')}
        {margin('left')}
        {margin('right')}
      </div>
      <select className="input" aria-label="Margin presets" value="" onChange={(e) => e.target.value && setDraft({ ...draft, margins: MARGIN_PRESETS[Number(e.target.value)]?.margins ?? draft.margins })}>
        <option value="">Preset margins…</option>
        {MARGIN_PRESETS.map((p, i) => (
          <option key={p.label} value={String(i)}>
            {p.label}
          </option>
        ))}
      </select>
      <h5>Body text</h5>
      <div className="grid2">
        <Field label="Font">
          <select className="input" aria-label="Body font" value={draft.font} onChange={(e) => setDraft({ ...draft, font: e.target.value })}>
            {[...new Set([...FONTS, draft.font])].map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Size (pt)">
          <NumberInput label="Body font size" step={0.5} min={6} value={draft.font_size} onChange={(n) => setDraft({ ...draft, font_size: n })} />
        </Field>
        <Field label="Line spacing">
          <NumberInput label="Body line spacing" step={0.05} min={0.8} value={draft.line_spacing} onChange={(n) => setDraft({ ...draft, line_spacing: n })} />
        </Field>
        <Field label="After paragraph (pt)">
          <NumberInput label="Space after each paragraph" step={1} min={0} value={draft.space_after} onChange={(n) => setDraft({ ...draft, space_after: n })} />
        </Field>
      </div>
      <h5>Header and footer</h5>
      <div className="muted small">Header: the line at the top of every page</div>
      <div className="grid3">
        {band('header', 'left', 'Left')}
        {band('header', 'center', 'Centre')}
        {band('header', 'right', 'Right')}
      </div>
      <div className="muted small">Footer: the line at the foot of every page</div>
      <div className="grid3">
        {band('footer', 'left', 'Left')}
        {band('footer', 'center', 'Centre')}
        {band('footer', 'right', 'Right')}
      </div>
      <div className="grid2">
        <Field label="Page numbers">
          <select
            className="input"
            aria-label="Page numbers"
            value={draft.page_number.place}
            onChange={(e) => setDraft({ ...draft, page_number: { ...draft.page_number, place: e.target.value as PageSetup['page_number']['place'] } })}
          >
            <option value="none">None</option>
            <option value="header">In the header</option>
            <option value="footer">In the footer</option>
          </select>
        </Field>
        <Field label="Position">
          <select
            className="input"
            aria-label="Page number position"
            disabled={!numbered}
            value={draft.page_number.align}
            onChange={(e) => setDraft({ ...draft, page_number: { ...draft.page_number, align: e.target.value as Slot } })}
          >
            <option value="left">Left</option>
            <option value="center">Centre</option>
            <option value="right">Right</option>
          </select>
        </Field>
        <Field label="Reads">
          <select
            className="input"
            aria-label="Page number format"
            disabled={!numbered}
            value={draft.page_number.format}
            onChange={(e) => setDraft({ ...draft, page_number: { ...draft.page_number, format: e.target.value as PageSetup['page_number']['format'] } })}
          >
            <option value="n">1</option>
            <option value="page">Page 1</option>
            <option value="of">1 of 9</option>
          </select>
        </Field>
        <Field label="First page is number">
          <input
            className="input"
            type="number"
            step={1}
            min={0}
            aria-label="Number of the first page"
            disabled={!numbered}
            value={draft.page_number.start}
            onChange={(e) => setDraft({ ...draft, page_number: { ...draft.page_number, start: Math.max(0, Math.round(Number(e.target.value) || 0)) } })}
          />
        </Field>
      </div>
      <label className="checkline">
        <input type="checkbox" checked={draft.first_page_different} onChange={(e) => setDraft({ ...draft, first_page_different: e.target.checked })} />
        Nothing on the first page (a title page)
      </label>
      <div className="muted small">
        The pages on screen follow Word's rules: lines break at the same words, line spacing is in lines of the font, no single line of a paragraph is left alone, a heading is kept with what follows, and
        footnotes stand at the foot of their page, and a note too long for the room there runs on at the foot of the next. A line that only just fits can still fall the other way in Word, so now and then a page ends a line apart from the export.
      </div>
      <div className="form__foot">
        <button type="button" className="btn primary small" onClick={() => onApply(draft)}>
          Apply to the document
        </button>
      </div>
    </div>
  );
}

function LinkBox({ now, onApply }: { now: string; onApply: (href: string) => void }): JSX.Element {
  const [href, setHref] = useState(now);
  return (
    <form
      className="popover form"
      onSubmit={(e) => {
        e.preventDefault();
        onApply(href.trim());
      }}
    >
      <Field label="Address">
        <input className="input" autoFocus placeholder="https://" value={href} onChange={(e) => setHref(e.target.value)} aria-label="Link address" />
      </Field>
      <div className="form__foot">
        {now ? (
          <button type="button" className="btn small" onClick={() => onApply('')}>
            Remove the link
          </button>
        ) : null}
        <button type="submit" className="btn primary small">
          Apply
        </button>
      </div>
    </form>
  );
}

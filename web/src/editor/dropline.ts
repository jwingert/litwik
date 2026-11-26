/* The drop line: while a picture, a block or text is dragged over the page, a line shows the exact break it will be
   put at. A block (a picture with its caption) goes between two blocks, and the line lies across the text at that
   break; text goes into a line, and a caret stands where it will go. The place is worked out as the editor works out
   the drop itself, so the line never says one place and the drop another.

   It takes the place of the editor's own drop cursor, which is a hairline in the text's colour, as wide as the block
   before it and not as the text, and which lies in the desk between two pages when the break is at a page's end. */

import { Extension } from '@tiptap/core';
import { Fragment, type Schema, Slice } from '@tiptap/pm/model';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { dropPoint } from '@tiptap/pm/transform';
import type { EditorView } from '@tiptap/pm/view';

import { type Box, lineBetween, onSheet } from '../lib/dropline';

/** A picture as it is dropped from outside (a file): the place for it is found as for a picture moved in the document. */
function figureSlice(schema: Schema): Slice | null {
  const figure = schema.nodes.figure;
  return figure ? new Slice(Fragment.from(figure.create()), 0, 0) : null;
}

/**
 * Where what is dragged will be put if it is let go at this point: the position the editor's own drop uses. A
 * picture file dragged in from outside is placed as a picture of the document would be.
 */
export function dropTarget(view: EditorView, event: { clientX: number; clientY: number; dataTransfer?: DataTransfer | null }): number | null {
  const at = view.posAtCoords({ left: event.clientX, top: event.clientY });
  if (!at) return null;
  const files = [...(event.dataTransfer?.types ?? [])].includes('Files');
  const slice = view.dragging?.slice ?? (files ? figureSlice(view.state.schema) : null);
  return slice ? (dropPoint(view.state.doc, at.pos, slice) ?? at.pos) : at.pos;
}

/** The place for a picture nearest to a position: between two blocks. */
export function figurePlace(view: EditorView, pos: number): number {
  const at = Math.max(0, Math.min(pos, view.state.doc.content.size));
  const slice = figureSlice(view.state.schema);
  return slice ? (dropPoint(view.state.doc, at, slice) ?? at) : at;
}

const boxOf = (node: Node | null | undefined): Box | null => (node instanceof HTMLElement ? node.getBoundingClientRect() : null);

class DropLineView {
  private mark: HTMLElement | null = null;
  private last: DragEvent | null = null;
  private timer = 0;
  private readonly handlers: [string, (event: Event) => void][];

  constructor(private readonly view: EditorView) {
    this.handlers = [
      ['dragover', (event) => this.over(event as DragEvent)],
      ['dragleave', (event) => this.leave(event as DragEvent)],
      ['drop', () => this.soon()],
      ['dragend', () => this.soon()],
    ];
    for (const [name, handler] of this.handlers) view.dom.addEventListener(name, handler);
  }

  /** the document changed under a drag (a page was laid out again): the line goes where the break now is */
  update(view: EditorView, prev: { doc: unknown }): void {
    if (this.mark && this.last && prev.doc !== view.state.doc) this.show(this.last);
  }

  destroy(): void {
    this.hide();
    for (const [name, handler] of this.handlers) this.view.dom.removeEventListener(name, handler);
  }

  private over(event: DragEvent): void {
    if (!this.view.editable) return;
    this.last = event;
    this.show(event);
    // (a drag that ends outside the window tells nobody)
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.hide(), 4000);
  }

  private leave(event: DragEvent): void {
    if (!(event.relatedTarget instanceof Node) || !this.view.dom.contains(event.relatedTarget)) this.hide();
  }

  private soon(): void {
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.hide(), 20);
  }

  private hide(): void {
    window.clearTimeout(this.timer);
    this.mark?.remove();
    this.mark = null;
    this.last = null;
  }

  private show(event: DragEvent): void {
    const view = this.view;
    const pos = dropTarget(view, event);
    const sheet = view.dom.offsetParent instanceof HTMLElement ? view.dom.offsetParent : null;
    if (pos === null || !sheet) return this.hide();
    const $pos = view.state.doc.resolve(pos);
    const frame = sheet.getBoundingClientRect();
    const zoom = Number(getComputedStyle(sheet).zoom) || 1;
    const x = (screen: number): string => `${onSheet(screen, frame.left, zoom)}px`;
    const y = (screen: number): string => `${onSheet(screen, frame.top, zoom)}px`;
    const mark = this.mark ?? sheet.appendChild(document.createElement('div'));
    this.mark = mark;
    mark.removeAttribute('style');

    if (!$pos.parent.inlineContent) {
      // between two blocks: a line across the text they stand in
      const before = $pos.nodeBefore ? boxOf(view.nodeDOM(pos - $pos.nodeBefore.nodeSize)) : null;
      const after = $pos.nodeAfter ? boxOf(view.nodeDOM(pos)) : null;
      const holder = $pos.depth === 0 ? view.dom : view.domAtPos(pos).node;
      const column = boxOf(holder instanceof HTMLElement ? holder : holder.parentElement) ?? view.dom.getBoundingClientRect();
      const line = lineBetween(column, before, after, event.clientY);
      if (!line) return this.hide();
      mark.className = 'dropline dropline--block';
      mark.style.left = x(line.left);
      mark.style.top = y(line.y);
      mark.style.width = `${(line.right - line.left) / zoom}px`;
    } else {
      // within a line: a caret where the text will go
      const at = view.coordsAtPos(pos);
      mark.className = 'dropline dropline--caret';
      mark.style.left = x(at.left);
      mark.style.top = y(at.top);
      mark.style.height = `${(at.bottom - at.top) / zoom}px`;
    }
  }
}

export const DropLine = Extension.create({
  name: 'dropLine',
  addProseMirrorPlugins() {
    return [new Plugin({ key: new PluginKey('dropLine'), view: (view) => new DropLineView(view) })];
  },
});

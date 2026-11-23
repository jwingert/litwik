/* The reference list, shown after the text as the export will set it.

   Nothing of it is in the document: the list is made by the citation processor from the citations and the document's
   citation style (documents.py), and drawn here as a widget after the last block: a "References" heading and one
   paragraph for each entry, in the same styles the Word file gets (Heading 1 and Bibliography). editor/pages.ts takes
   its paragraphs as blocks like any others, so the list is paged with the text and the pages on screen are the pages
   of the export. It cannot be written in: it follows the citations. */

import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

export interface ReferencesStorage {
  title: string;
  /** each entry as HTML: text with italics, bold, raised and lowered letters */
  entries: string[];
  /** show this list (none: take it away) */
  show: (title: string, entries: string[]) => void;
}

declare module '@tiptap/core' {
  interface Storage {
    references: ReferencesStorage;
  }
}

const KEY = new PluginKey<number>('references');

export const References = Extension.create<Record<string, never>, ReferencesStorage>({
  name: 'references',
  addStorage() {
    return { title: 'References', entries: [], show: () => undefined };
  },
  addProseMirrorPlugins() {
    const storage = this.storage;
    const editor = this.editor;
    let drawn: { version: number; dom: HTMLElement } | null = null;
    const build = (version: number): HTMLElement => {
      if (drawn?.version === version) return drawn.dom;
      const box = document.createElement('div');
      box.className = 'refs';
      box.contentEditable = 'false';
      box.title = 'The reference list, made from the citations in the document’s citation style. It is part of the export.';
      const head = document.createElement('h1');
      head.dataset.id = 'refs-title';
      head.textContent = storage.title;
      box.appendChild(head);
      storage.entries.forEach((html, i) => {
        const entry = document.createElement('p');
        entry.className = 'refs__entry';
        entry.dataset.id = `refs-${i}`;
        entry.innerHTML = html; // (made by the service from a short list of inline tags)
        // A numbered style gives the entry's number, a tab, and the entry: the number takes the width of the hanging
        // indent, so the entry stands at it, as after the tab in the Word file.
        const start = document.createElement('span');
        start.className = 'refs__start';
        const nodes = [...entry.childNodes];
        const tab = nodes.findIndex((n) => n.nodeType === Node.TEXT_NODE && (n.nodeValue ?? '').includes('\t'));
        let rest: ChildNode | null = entry.firstChild;
        if (tab >= 0) {
          const holder = nodes[tab] as ChildNode;
          const text = holder.nodeValue ?? '';
          const number = document.createElement('span');
          number.className = 'refs__n';
          nodes.slice(0, tab).forEach((n) => number.appendChild(n));
          number.appendChild(document.createTextNode(text.slice(0, text.indexOf('\t'))));
          holder.nodeValue = text.slice(text.indexOf('\t') + 1);
          start.appendChild(number);
          rest = holder;
        }
        // The entry's first words are kept together: alone, a first word narrower than the hanging indent finds room
        // beside the gap between two pages and is left behind there (see .pagegap in styles.css).
        const words = rest?.nodeType === Node.TEXT_NODE ? /^\s*\S+(?:\s+\S+){0,2}/.exec(rest.nodeValue ?? '') : null;
        if (rest && words) {
          start.appendChild(document.createTextNode(words[0]));
          rest.nodeValue = (rest.nodeValue ?? '').slice(words[0].length);
        }
        if (start.firstChild) entry.insertBefore(start, rest);
        box.appendChild(entry);
      });
      drawn = { version, dom: box };
      return box;
    };
    storage.show = (title, entries) => {
      if (title === storage.title && entries.length === storage.entries.length && entries.every((e, i) => e === storage.entries[i])) return;
      storage.title = title;
      storage.entries = entries;
      if (editor.isDestroyed) return;
      editor.view.dispatch(editor.state.tr.setMeta(KEY, true).setMeta('addToHistory', false));
    };
    return [
      new Plugin<number>({
        key: KEY,
        state: {
          init: () => 0,
          apply: (tr, version) => (tr.getMeta(KEY) ? version + 1 : version),
        },
        props: {
          decorations: (state) => {
            if (!storage.entries.length) return null;
            const version = KEY.getState(state) ?? 0;
            return DecorationSet.create(state.doc, [
              Decoration.widget(state.doc.content.size, () => build(version), { side: 1, key: `refs-${version}`, ignoreSelection: true }),
            ]);
          },
        },
      }),
    ];
  },
});

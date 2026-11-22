import { autocompletion, type CompletionContext, type CompletionResult } from '@codemirror/autocomplete';
import { markdown } from '@codemirror/lang-markdown';
import { EditorState } from '@codemirror/state';
import { basicSetup, EditorView } from 'codemirror';
import { forwardRef, type JSX, useEffect, useImperativeHandle, useRef } from 'react';

export interface DraftEditorHandle {
  /** Put text at the cursor, replacing any selection. */
  insert: (text: string) => void;
  /** Select the first place this text occurs and bring it into view. False when it does not occur. */
  reveal: (text: string) => boolean;
  focus: () => void;
}

export interface CiteOption {
  key: string;
  detail: string;
}

interface Props {
  value: string;
  onChange: (value: string) => void;
  /** Keys offered after typing '@': the bibliography and the corpus. */
  cites: CiteOption[];
}

const look = EditorView.theme({
  '&': { height: '100%', color: 'var(--text)', backgroundColor: 'var(--surface)', fontSize: '14.5px' },
  '.cm-scroller': { fontFamily: 'var(--font-mono)', lineHeight: '1.6' },
  '.cm-content': { padding: '16px 0', caretColor: 'var(--accent)' },
  '.cm-line': { padding: '0 18px' },
  '.cm-gutters': { backgroundColor: 'var(--surface-2)', color: 'var(--text-3)', border: 'none' },
  '.cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--accent) 6%, transparent)' },
  '.cm-activeLineGutter': { backgroundColor: 'transparent', color: 'var(--text)' },
  '&.cm-focused': { outline: 'none' },
  '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection': { backgroundColor: 'var(--accent-soft) !important' },
  '.cm-cursor': { borderLeftColor: 'var(--accent)' },
  '.cm-tooltip': { backgroundColor: 'var(--surface)', color: 'var(--text)', border: '1px solid var(--border-strong)' },
  '.cm-tooltip-autocomplete ul li[aria-selected]': { backgroundColor: 'var(--accent)', color: '#fff' },
});

/** The draft's Markdown source, with citation keys completed after '@'. */
export const DraftEditor = forwardRef<DraftEditorHandle, Props>(function DraftEditor({ value, onChange, cites }, ref): JSX.Element {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const latest = useRef({ onChange, cites });
  latest.current = { onChange, cites };

  useEffect(() => {
    if (!host.current) return;
    const complete = (context: CompletionContext): CompletionResult | null => {
      const word = context.matchBefore(/@[\w:.-]*/);
      if (!word || (word.from === word.to && !context.explicit)) return null;
      return {
        from: word.from + 1,
        options: latest.current.cites.map((c) => ({ label: c.key, detail: c.detail, type: 'text' })),
        validFor: /^[\w:.-]*$/,
      };
    };
    const editor = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: value,
        extensions: [
          basicSetup,
          markdown(),
          EditorView.lineWrapping,
          look,
          autocompletion({ override: [complete] }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) latest.current.onChange(update.state.doc.toString());
          }),
        ],
      }),
    });
    view.current = editor;
    return () => {
      editor.destroy();
      view.current = null;
    };
    // the editor is created once; later values arrive through the effect below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // a new text from outside (loaded from disk, or changed by the agent) replaces the editor's
  useEffect(() => {
    const editor = view.current;
    if (editor && value !== editor.state.doc.toString()) {
      editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value } });
    }
  }, [value]);

  useImperativeHandle(ref, () => ({
    insert: (text: string) => {
      const editor = view.current;
      if (!editor) return;
      const { from, to } = editor.state.selection.main;
      // a citation goes after a space, and before the full stop when the cursor sits just after one
      if (/^\[@/.test(text)) {
        const before = editor.state.sliceDoc(Math.max(0, from - 1), from);
        const at = before === '.' && from === to ? from - 1 : from;
        const lead = at > 0 && !/[\s([]/.test(editor.state.sliceDoc(at - 1, at)) ? ' ' : '';
        editor.dispatch({ changes: { from: at, to: at === from ? to : at, insert: lead + text }, selection: { anchor: at + lead.length + text.length + (at === from ? 0 : 1) }, scrollIntoView: true });
        editor.focus();
        return;
      }
      editor.dispatch({ changes: { from, to, insert: text }, selection: { anchor: from + text.length }, scrollIntoView: true });
      editor.focus();
    },
    reveal: (text: string) => {
      const editor = view.current;
      if (!editor || !text) return false;
      const at = editor.state.doc.toString().indexOf(text);
      if (at < 0) return false;
      editor.dispatch({ selection: { anchor: at, head: at + text.length }, scrollIntoView: true });
      editor.focus();
      return true;
    },
    focus: () => view.current?.focus(),
  }));

  return <div className="drafteditor" ref={host} />;
});

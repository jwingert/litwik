import { useQuery } from '@tanstack/react-query';
import { type FormEvent, type JSX, useState } from 'react';

import { builderApi, type WikiRow } from '../../builderApi';
import { documentsApi } from '../../documentsApi';
import { slug, WIKI_NAME } from '../../lib/build';
import { ErrorNote } from '../common';

/**
 * The form that makes a wiki. A title and a sentence on what it is about are enough: the short name follows the
 * title, and the folders have a usual place. What the person says about goal and coverage is kept with the scope,
 * for the rules, probes, searches and tags to be drafted from.
 */
export function NewWikiForm({ onMade }: { onMade: (row: WikiRow) => void | Promise<void> }): JSX.Element {
  const places = useQuery({ queryKey: ['builder-wikis'], queryFn: () => builderApi.wikis(), staleTime: 0 });
  const [form, setForm] = useState({ name: '', title: '', folder: '', topic: '', brief: '', kb_dir: '', wiki_layer: true });
  const [named, setNamed] = useState(false); // the name follows the title until it is typed by hand
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const root = places.data?.default_root ?? '';
  const sep = root.includes('\\') ? '\\' : '/';
  const usual = root ? `${root}${sep}${form.name || '<name>'}` : '';
  const ok = WIKI_NAME.test(form.name) && form.topic.trim().length >= 15;

  const create = (event: FormEvent): void => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    builderApi
      .create(form)
      .then(onMade)
      .catch(setError)
      .finally(() => setBusy(false));
  };
  const choose = async (): Promise<void> => {
    try {
      const chosen = await documentsApi.chooseFolder(root);
      // the wiki gets a folder of its own inside the one chosen
      if (chosen.path) setForm((f) => ({ ...f, folder: `${chosen.path.replace(/[\\/]+$/, '')}${sep}${f.name || 'wiki'}` }));
    } catch (e) {
      setError(e);
    }
  };

  return (
    <form className="card form-card" onSubmit={create}>
      {error ? (
        <div className="field wide">
          <ErrorNote error={error} />
        </div>
      ) : null}
      <label className="field wide">
        <span>Title</span>
        <input
          className="input"
          value={form.title}
          placeholder="Sleep and memory"
          onChange={(e) => setForm({ ...form, title: e.target.value, name: named ? form.name : slug(e.target.value) })}
        />
      </label>
      <label className="field wide">
        <span>What it is about, in a sentence or two</span>
        <textarea
          className="input"
          rows={2}
          value={form.topic}
          placeholder="How sleep stages and replay consolidate memories in the hippocampus and neocortex."
          onChange={(e) => setForm({ ...form, topic: e.target.value })}
        />
      </label>
      <label className="field wide">
        <span>Your goal, and what to cover and leave out (optional). The rules, searches and tags are drafted from this.</span>
        <textarea
          className="input"
          rows={3}
          value={form.brief}
          placeholder="For a review on consolidation. Rodents and humans; recordings, imaging and behaviour. No clinical sleep medicine. From 2000 on."
          onChange={(e) => setForm({ ...form, brief: e.target.value })}
        />
      </label>
      <div className="field wide">
        <span>What it builds (it can be changed later)</span>
        <div className="layers__mode" role="radiogroup" aria-label="What the new wiki builds">
          <button type="button" role="radio" aria-checked={form.wiki_layer} className={form.wiki_layer ? 'on' : ''} onClick={() => setForm({ ...form, wiki_layer: true })}>
            Search + wiki
          </button>
          <button type="button" role="radio" aria-checked={!form.wiki_layer} className={form.wiki_layer ? '' : 'on'} onClick={() => setForm({ ...form, wiki_layer: false })}>
            Search only
          </button>
          <span className="muted small">
            {form.wiki_layer ? 'Papers are found, made searchable, and read by an agent into pages.' : 'Papers are found and made searchable; no pages are written.'}
          </span>
        </div>
      </div>
      <details className="field wide more">
        <summary className="muted small">Name and folders {form.name ? `(${form.name}, in ${form.folder.trim() || usual})` : ''}</summary>
        <div className="form-card more__body">
          <label className="field wide">
            <span>Short name (lowercase, used in addresses and commands)</span>
            <input
              className="input"
              value={form.name}
              placeholder="sleep-memory"
              onChange={(e) => {
                setNamed(true);
                setForm({ ...form, name: e.target.value.toLowerCase() });
              }}
            />
          </label>
          <label className="field wide">
            <span>Folder to make it in (new or empty)</span>
            <div className="listform__row">
              <input className="input" value={form.folder} placeholder={usual} onChange={(e) => setForm({ ...form, folder: e.target.value })} />
              <button type="button" className="btn small" onClick={() => void choose()}>
                Choose…
              </button>
            </div>
          </label>
          <label className="field wide">
            <span>Folder for its search index and candidates (best kept outside a synced drive)</span>
            <input
              className="input"
              value={form.kb_dir}
              placeholder={places.data ? `${places.data.default_kb}${sep}${form.name || '<name>'}` : ''}
              onChange={(e) => setForm({ ...form, kb_dir: e.target.value })}
            />
          </label>
        </div>
      </details>
      <div className="form-card__foot">
        <span className="muted small">
          {form.name && !WIKI_NAME.test(form.name)
            ? 'The short name is 2 to 31 lowercase letters, digits or hyphens, starting with a letter.'
            : 'The agent then drafts its scope, searches and tags, and shows you one page to accept.'}
        </span>
        <button type="submit" className="btn primary" disabled={!ok || busy}>
          {busy ? 'Making it…' : 'Make the wiki'}
        </button>
      </div>
    </form>
  );
}

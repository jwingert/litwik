import { useQuery } from '@tanstack/react-query';
import { type FormEvent, type JSX, useState } from 'react';

import { builderApi, type WikiRow } from '../../builderApi';
import { documentsApi } from '../../documentsApi';
import { slug, WIKI_NAME } from '../../lib/build';
import { promptParts } from '../../lib/layout';
import { ErrorNote } from '../common';

/**
 * The form that makes a wiki: a title, what it is about, Database or Database + wiki, and Build. The short name
 * follows the title and the folders have a usual place. Of what the person writes, the first sentence becomes the
 * topic and the whole text the brief the setup is drafted from.
 */
export function NewWikiForm({ onMade }: { onMade: (row: WikiRow) => void | Promise<void> }): JSX.Element {
  const places = useQuery({ queryKey: ['builder-wikis'], queryFn: () => builderApi.wikis(), staleTime: 0 });
  const [form, setForm] = useState({ name: '', title: '', folder: '', about: '', kb_dir: '', wiki_layer: true });
  const [named, setNamed] = useState(false); // the name follows the title until it is typed by hand
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const root = places.data?.default_root ?? '';
  const sep = root.includes('\\') ? '\\' : '/';
  const usual = root ? `${root}${sep}${form.name || '<name>'}` : '';
  const parts = promptParts(form.about);
  const badName = form.name !== '' && !WIKI_NAME.test(form.name);
  const ok = WIKI_NAME.test(form.name) && parts.topic.length >= 15;

  const create = (event: FormEvent): void => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    builderApi
      .create({ name: form.name, title: form.title, folder: form.folder, topic: parts.topic, brief: parts.brief, kb_dir: form.kb_dir, wiki_layer: form.wiki_layer })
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
    <form className="lean__new" onSubmit={create}>
      {error ? <ErrorNote error={error} /> : null}
      <input
        className="input lean__title"
        aria-label="Title"
        placeholder="Title"
        value={form.title}
        onChange={(e) => setForm({ ...form, title: e.target.value, name: named ? form.name : slug(e.target.value) })}
      />
      <textarea
        className="input lean__prompt"
        rows={5}
        aria-label="What the wiki is about"
        placeholder="What is it about? Say what to cover and what to leave out."
        value={form.about}
        onChange={(e) => setForm({ ...form, about: e.target.value })}
      />
      <div className="lean__options">
        <div className="seg" role="radiogroup" aria-label="What it builds">
          <button type="button" role="radio" aria-checked={!form.wiki_layer} onClick={() => setForm({ ...form, wiki_layer: false })}>
            Database
          </button>
          <button type="button" role="radio" aria-checked={form.wiki_layer} onClick={() => setForm({ ...form, wiki_layer: true })}>
            Database + wiki
          </button>
        </div>
      </div>
      <details className="lean__more">
        <summary>{form.name ? `${form.name} · ${form.folder.trim() || usual}` : 'Name and folders'}</summary>
        <label className="field">
          <span>Short name</span>
          <input
            className="input"
            value={form.name}
            placeholder="sleep-memory"
            aria-invalid={badName ? true : undefined}
            onChange={(e) => {
              setNamed(true);
              setForm({ ...form, name: e.target.value.toLowerCase() });
            }}
          />
          {badName ? <span className="flag">2 to 31 lowercase letters, digits or hyphens, starting with a letter</span> : null}
        </label>
        <label className="field">
          <span>Folder</span>
          <div className="listform__row">
            <input className="input" value={form.folder} placeholder={usual} onChange={(e) => setForm({ ...form, folder: e.target.value })} />
            <button type="button" className="btn small" onClick={() => void choose()}>
              Choose…
            </button>
          </div>
        </label>
        <label className="field">
          <span>Folder for the database</span>
          <input
            className="input"
            value={form.kb_dir}
            placeholder={places.data ? `${places.data.default_kb}${sep}${form.name || '<name>'}` : ''}
            onChange={(e) => setForm({ ...form, kb_dir: e.target.value })}
          />
        </label>
      </details>
      <div className="lean__go">
        <button type="submit" className="btn primary lean__build" disabled={!ok || busy}>
          Build
        </button>
      </div>
    </form>
  );
}

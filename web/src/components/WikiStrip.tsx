import type { JSX } from 'react';
import { Link } from 'react-router-dom';

import type { WikiInfo } from '../api';
import { pagesText } from '../lib/layout';
import { useUpdate } from './useUpdate';

/** One line above the wiki's pages: how many papers are read, and when litwik reads the next. Manage has the rest. */
export function WikiStrip({ wiki }: { wiki: WikiInfo }): JSX.Element {
  const u = useUpdate(wiki.name);
  const read = wiki.works.stages?.wiki ?? wiki.works.ingested;
  const inScope = wiki.works.included;
  return (
    <div className="strip">
      <span className="strip__count" title="Papers read into the wiki, of those in scope">
        <b>{read.toLocaleString('en-US')}</b> / {inScope.toLocaleString('en-US')} read
      </span>
      <span className="meter">
        <i style={{ width: `${inScope ? Math.min(read / inScope, 1) * 100 : 0}%` }} />
      </span>
      <span className="muted">{pagesText(u.data?.schedule.pages)}</span>
      <Link to={`/${wiki.name}/manage`}>Manage</Link>
    </div>
  );
}

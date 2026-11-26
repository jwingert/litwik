import { useQuery } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { type JSX, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { api, type WorkFilters } from '../api';
import { BY_PICKED, BY_STAGE, colouring, type MapPoint, tagGroups, toScreen, type View, zoomAbout } from '../lib/map';
import { shortCite } from '../lib/text';
import { useTheme } from '../lib/theme';
import { ErrorNote, Spinner, StatusBadge, Tags, workPath } from './common';

const HOME: View = { k: 1, ox: 0, oy: 0 };
const REACH = 9; // how near the pointer must be to a point, in pixels

/**
 * The Library as a map: every work in scope that has a title-and-abstract embedding, placed so that close works sit
 * together (workmap.py). The Library's filters light up the works they keep and leave the others dim, so a filter shows
 * where its works lie among the rest. Coloured by the picked tags, the tags colour the works and do not dim any. A
 * work's nearest works are asked of the embedding itself, not read off the map.
 */
export function WorkMap({ wiki, filters, hasWiki }: { wiki: string; filters: WorkFilters; hasWiki: boolean }): JSX.Element {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState<[number, number]>([0, 0]);
  const [view, setView] = useState<View>(HOME);
  const [by, setBy] = useState(BY_STAGE);
  const [off, setOff] = useState<Set<string>>(new Set());
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const [picked, setPicked] = useState('');
  const drag = useRef<{ x: number; y: number; view: View; moved: boolean } | null>(null);
  const theme = useTheme(); // the points take their colours from the stylesheet: drawn again when the lights change

  const map = useQuery({
    queryKey: ['map', wiki],
    queryFn: ({ signal }) => api.workMap(wiki, signal),
    staleTime: 60_000,
    refetchInterval: (q) => (q.state.data?.state === 'making' ? 4_000 : false), // a layout is being made: ask again
  });
  const picked_ = useMemo(() => filters.tags ?? [], [filters.tags]);
  // coloured by the picked tags, the tags are the colours and not a filter
  const asked = useMemo(() => (by === BY_PICKED ? { ...filters, tags: [] } : filters), [by, filters]);
  const filtered = Boolean(asked.q?.trim() || asked.tags?.length || asked.kind || asked.pdf || asked.stage || asked.author || asked.year_from || asked.year_to);
  const match = useQuery({
    queryKey: ['map-match', wiki, JSON.stringify(asked)],
    queryFn: ({ signal }) => api.workMapMatch(wiki, asked, signal),
    enabled: filtered,
  });
  const points = useMemo(() => map.data?.points ?? [], [map.data]);
  const lit = useMemo(() => (filtered && match.data ? new Set(match.data.ids) : null), [filtered, match.data]);
  const colours = useMemo(() => colouring(points, by, hasWiki, picked_), [points, by, hasWiki, picked_]);
  const groups = useMemo(() => tagGroups(points), [points]);
  const index = useMemo(() => new Map(points.map((p, i) => [p.id, i])), [points]);
  const chosen = picked ? points[index.get(picked) ?? -1] : undefined;
  const near = useQuery({
    queryKey: ['similar', wiki, picked],
    queryFn: ({ signal }) => api.workSimilar(wiki, picked, 8, signal),
    enabled: Boolean(chosen),
  });
  useEffect(() => setOff(new Set()), [by, picked_]);
  // picking a first tag colours the map by the picked tags; with none left, by status again
  const anyPicked = picked_.length > 0;
  useEffect(() => setBy((was) => (anyPicked ? (was === BY_STAGE ? BY_PICKED : was) : was === BY_PICKED ? BY_STAGE : was)), [anyPicked]);

  // the canvas follows the size of its frame
  useEffect(() => {
    const el = canvas.current?.parentElement;
    if (!el) return;
    const watch = new ResizeObserver(() => setSize([el.clientWidth, el.clientHeight]));
    watch.observe(el);
    return () => watch.disconnect();
  }, [map.isSuccess]);

  // the wheel zooms about the pointer (a listener of its own: React's wheel events cannot stop the page scrolling)
  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const onWheel = (e: WheelEvent): void => {
      e.preventDefault();
      const box = el.getBoundingClientRect();
      setView((v) => zoomAbout(v, e.deltaY < 0 ? 1.25 : 0.8, e.clientX - box.left, e.clientY - box.top, box.width, box.height));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [map.isSuccess]);

  const shownAs = (i: number): boolean => !off.has(colours.of[i] ?? '') && (lit === null || lit.has(points[i]?.id ?? ''));

  useEffect(() => {
    const el = canvas.current;
    const [w, h] = size;
    if (!el || !w || !h) return;
    const ratio = window.devicePixelRatio || 1;
    el.width = w * ratio;
    el.height = h * ratio;
    const g = el.getContext('2d');
    if (!g) return;
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, w, h);
    const css = getComputedStyle(el);
    const colour = (c: string): string => (c.startsWith('--') ? css.getPropertyValue(c).trim() : c);
    const fill = new Map(colours.categories.map((c) => [c.key, colour(c.color)]));
    const text = colour('--text');
    const r = Math.min(1.6 * Math.sqrt(view.k), 5);
    // the works left dim first, then the others in the legend's order from last to first, so the first lie on top
    const order = [...colours.categories].reverse().map((c) => c.key);
    for (const pass of [false, true]) {
      for (const key of order) {
        g.fillStyle = fill.get(key) ?? text;
        g.globalAlpha = pass ? (lit ? 0.95 : 0.75) : 0.1;
        g.beginPath();
        points.forEach((p, i) => {
          if (colours.of[i] !== key || shownAs(i) !== pass) return;
          const [x, y] = toScreen(p.x, p.y, w, h, view);
          if (x < -5 || y < -5 || x > w + 5 || y > h + 5) return;
          const big = pass && (by !== BY_STAGE || p.stage === 'wiki' || lit !== null);
          g.moveTo(x + r, y);
          g.arc(x, y, big ? r * 1.35 : r, 0, 6.3);
        });
        g.fill();
      }
    }
    g.globalAlpha = 1;
    if (chosen) {
      const [x, y] = toScreen(chosen.x, chosen.y, w, h, view);
      g.strokeStyle = text;
      g.lineWidth = 1;
      g.globalAlpha = 0.5;
      for (const n of near.data ?? []) {
        const q = points[index.get(n.id) ?? -1];
        if (!q) continue;
        const [qx, qy] = toScreen(q.x, q.y, w, h, view);
        g.beginPath();
        g.moveTo(x, y);
        g.lineTo(qx, qy);
        g.stroke();
      }
      g.globalAlpha = 1;
      g.lineWidth = 2;
      g.beginPath();
      g.arc(x, y, r + 5, 0, 6.3);
      g.stroke();
    }
  }, [size, view, points, colours, off, lit, chosen, near.data, by, index, theme]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The work under a screen position, if one is shown there. */
  const under = (sx: number, sy: number): number => {
    const [w, h] = size;
    let best = -1;
    let d = REACH * REACH;
    points.forEach((p, i) => {
      if (!shownAs(i)) return;
      const [x, y] = toScreen(p.x, p.y, w, h, view);
      const dd = (x - sx) ** 2 + (y - sy) ** 2;
      if (dd < d) [best, d] = [i, dd];
    });
    return best;
  };
  const at = (e: { clientX: number; clientY: number }): [number, number] => {
    const box = canvas.current?.getBoundingClientRect();
    return [e.clientX - (box?.left ?? 0), e.clientY - (box?.top ?? 0)];
  };

  if (map.isLoading) return <Spinner />;
  if (map.isError) return <ErrorNote error={map.error} />;
  if (!map.data) return <Spinner />;
  if (!points.length) {
    if (map.data.state === 'making') return <Spinner label="Laying out the map" />;
    return map.data.state === 'failed' ? <ErrorNote error={`The map could not be laid out. ${map.data.error}`} /> : <p className="muted">No work has an embedding yet.</p>;
  }
  const over = hover ? points[hover.i]?.title : '';
  const toggle = (key: string, alone: boolean): void => {
    const all = colours.categories.map((c) => c.key);
    if (!alone) return setOff((s) => new Set(s.has(key) ? [...s].filter((k) => k !== key) : [...s, key]));
    const only = off.size === all.length - 1 && !off.has(key); // it is the only one on: show all again
    setOff(new Set(only ? [] : all.filter((k) => k !== key)));
  };

  return (
    <div className="workmap card">
      <div className="frame">
        <canvas
          ref={canvas}
          style={{ cursor: hover ? 'pointer' : drag.current ? 'grabbing' : 'grab' }}
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId);
            drag.current = { x: e.clientX, y: e.clientY, view, moved: false };
          }}
          onPointerMove={(e) => {
            const d = drag.current;
            if (d) {
              const [dx, dy] = [e.clientX - d.x, e.clientY - d.y];
              if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
              if (d.moved) setView({ ...d.view, ox: d.view.ox + dx, oy: d.view.oy + dy });
              return;
            }
            const [x, y] = at(e);
            const i = under(x, y);
            setHover(i >= 0 ? { i, x, y } : null);
          }}
          onPointerUp={(e) => {
            const d = drag.current;
            drag.current = null;
            if (d?.moved) return;
            setPicked(points[under(...at(e))]?.id ?? '');
          }}
          onPointerLeave={() => setHover(null)}
          onDoubleClick={() => setView(HOME)}
        />
        <div className="legend">
          <select className="input" value={by} onChange={(e) => setBy(e.target.value)} aria-label="Colour by">
            <option value={BY_STAGE}>Status</option>
            {anyPicked ? <option value={BY_PICKED}>Picked tags</option> : null}
            {groups.map((g) => (
              <option key={g} value={g}>
                {g}
              </option>
            ))}
          </select>
          {colours.categories.map((c) => (
            <button key={c.key} type="button" className={off.has(c.key) ? 'off' : ''} onClick={(e) => toggle(c.key, !e.shiftKey)} title="Show only these (Shift: hide or show these)">
              <i style={{ background: c.color.startsWith('--') ? `var(${c.color})` : c.color }} />
              {c.label} <span>{c.count.toLocaleString('en-US')}</span>
            </button>
          ))}
        </div>
        {hover && over ? (
          <div className="tip" style={{ left: hover.x + 14, top: hover.y + 12 }}>
            {over}
          </div>
        ) : null}
        <div className="note">
          {lit ? `${lit.size.toLocaleString('en-US')} of ` : ''}
          {points.length.toLocaleString('en-US')} works
          {map.data.state === 'making' ? (
            <>
              {' '}
              · placing {map.data.unplaced.toLocaleString('en-US')} more <span className="spinner" />
            </>
          ) : null}
          {map.data.state === 'failed' ? ` · ${map.data.unplaced.toLocaleString('en-US')} not placed: ${map.data.error}` : ''}
          {match.isFetching ? <span className="spinner" /> : null}
        </div>
      </div>
      {chosen ? <Picked wiki={wiki} work={chosen} near={near.data} loading={near.isLoading} pick={setPicked} close={() => setPicked('')} /> : null}
    </div>
  );
}

function Picked({
  wiki,
  work,
  near,
  loading,
  pick,
  close,
}: {
  wiki: string;
  work: MapPoint;
  near: { id: string; title: string; first_author: string | null; year: number | null; score?: number }[] | undefined;
  loading: boolean;
  pick: (id: string) => void;
  close: () => void;
}): JSX.Element {
  return (
    <aside className="picked">
      <button type="button" className="btn icon" onClick={close} aria-label="Close" style={{ float: 'right' }}>
        <X size={14} />
      </button>
      <Link className="title" to={workPath(wiki, work)}>
        {work.title || '(untitled)'}
      </Link>
      <div className="meta">
        {shortCite({ first_author: work.author, year: work.year })} <StatusBadge work={{ status: 'included', citekey: work.citekey, stage: work.stage }} />
      </div>
      <Tags tags={work.tags} max={12} />
      <h4>Closest works</h4>
      {loading ? <Spinner /> : null}
      <ol>
        {(near ?? []).map((n) => (
          <li key={n.id}>
            <button type="button" onClick={() => pick(n.id)}>
              {n.title || '(untitled)'}
            </button>
            <span className="meta">
              {shortCite(n)}
              {n.score !== undefined ? ` · ${n.score.toFixed(2)}` : ''}
            </span>
          </li>
        ))}
      </ol>
    </aside>
  );
}

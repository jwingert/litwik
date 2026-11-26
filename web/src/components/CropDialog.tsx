import { type JSX, type PointerEvent, useEffect, useRef, useState } from 'react';

import { type Crop, cropValue, dragCrop, type Hold } from '../lib/crop';

const NONE: Crop = { left: 0, top: 0, right: 0, bottom: 0 };
const HOLDS: Hold[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];

/**
 * Cropping a picture of the document: the whole picture, and over it a frame around the part that is kept. The
 * frame's sides and corners are dragged, and the frame itself is moved. The picture's file is not changed; the
 * document keeps the frame (lib/crop.ts), so the crop can be changed again or taken back.
 */
export function CropDialog({ src, crop, onDone, onCancel }: { src: string; crop: Crop | null; onDone: (crop: Crop | null) => void; onCancel: () => void }): JSX.Element {
  const [now, setNow] = useState<Crop>(crop ?? NONE);
  const picture = useRef<HTMLDivElement>(null);
  const held = useRef<{ hold: Hold; x: number; y: number; from: Crop } | null>(null);
  const latest = useRef(now);
  latest.current = now;

  useEffect(() => {
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') onCancel();
      else if (event.key === 'Enter') onDone(cropValue(latest.current) ? latest.current : null);
      else return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onCancel, onDone]);

  const take = (hold: Hold) => (event: PointerEvent<HTMLElement>): void => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    held.current = { hold, x: event.clientX, y: event.clientY, from: latest.current };
  };
  const move = (event: PointerEvent<HTMLElement>): void => {
    const h = held.current;
    const box = picture.current?.getBoundingClientRect();
    if (!h || !box?.width || !box.height) return;
    setNow(dragCrop(h.from, h.hold, ((event.clientX - h.x) / box.width) * 100, ((event.clientY - h.y) / box.height) * 100));
  };
  const drop = (event: PointerEvent<HTMLElement>): void => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    held.current = null;
  };
  const drag = (hold: Hold) => ({ onPointerDown: take(hold), onPointerMove: move, onPointerUp: drop, onPointerCancel: drop });

  return (
    <div className="cropper" role="dialog" aria-modal="true" aria-label="Crop the picture" onMouseDown={(event) => event.target === event.currentTarget && onCancel()}>
      <div className="cropper__box">
        <div className="cropper__picture" ref={picture}>
          <img src={src} alt="" draggable={false} />
          <div className="cropper__frame" style={{ left: `${now.left}%`, top: `${now.top}%`, right: `${now.right}%`, bottom: `${now.bottom}%` }} {...drag('move')}>
            {HOLDS.map((hold) => (
              <span key={hold} className={`cropper__hold cropper__hold--${hold}`} {...drag(hold)} />
            ))}
          </div>
        </div>
        <div className="cropper__foot">
          <button type="button" className="btn" onClick={() => setNow(NONE)} disabled={!cropValue(now)}>
            Whole picture
          </button>
          <span className="cropper__gap" />
          <button type="button" className="btn" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className="btn primary" onClick={() => onDone(cropValue(now) ? now : null)}>
            Crop
          </button>
        </div>
      </div>
    </div>
  );
}

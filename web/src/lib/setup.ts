import type { KeySlot, SetupItem, TrySearch } from '../builderApi';

export const STATE_LABEL: Record<SetupItem['state'], string> = {
  ok: 'ready',
  missing: 'missing',
  optional: 'not set up',
  unknown: 'unknown',
};

/** The checklist's items by group, in the order the groups first appear. */
export function groupItems(items: SetupItem[]): [string, SetupItem[]][] {
  const groups = new Map<string, SetupItem[]>();
  for (const item of items) groups.set(item.group, [...(groups.get(item.group) ?? []), item]);
  return [...groups.entries()];
}

/** Where a pasted key goes unless the person says otherwise: this wiki's own file when it has one, else the shared one. */
export function keyWhere(slot: Pick<KeySlot, 'own_file' | 'can_be_shared'>): 'shared' | 'wiki' {
  return slot.can_be_shared && !slot.own_file ? 'shared' : 'wiki';
}

/** One line saying what a trial search found and how much of it a run would take. */
export function trySummary(found: Pick<TrySearch, 'total' | 'would_take' | 'limit' | 'items'>): string {
  const n = (value: number): string => value.toLocaleString('en-US');
  if (found.total === null) return found.items.length ? 'The source does not say how many hits there are. The first few:' : 'No hits.';
  if (found.total === 0) return 'No hits.';
  const hits = `${n(found.total)} ${found.total === 1 ? 'hit' : 'hits'}`;
  if (found.would_take !== null && found.would_take < found.total) return `${hits}. A run would take the first ${n(found.would_take)} (the limit).`;
  return `${hits}. A run would take all of them.`;
}

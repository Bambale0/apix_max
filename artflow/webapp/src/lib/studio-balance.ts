/** In-memory bridge for independently mounted runner roots. App owns identity and balance. */
export interface StudioBalance {
  readonly actorId: number;
  readonly credits: number;
  readonly language: string;
  readonly open: boolean;
  readonly onOpen: () => void;
}

// Checkout identity also applies to the standard skin (without a balance sheet).
let actor: number | null = null;
const actorListeners = new Set<() => void>();
export const readStudioActor = () => actor;
export function subscribeStudioActor(listener: () => void) {
  actorListeners.add(listener);
  return () => { actorListeners.delete(listener); };
}
export function publishStudioActor(id: number | null) {
  if (actor === id) return;
  actor = id;
  actorListeners.forEach(listener => listener());
}

let topup: { actorId: number; onOpen: () => void } | null = null;
export function publishStudioTopup(value: typeof topup) {
  topup = value;
}
export function openStudioTopup(actorId: number) {
  if (actor === actorId && topup?.actorId === actorId) topup.onOpen();
}

let snapshot: StudioBalance | null = null;
const listeners = new Set<() => void>();
export const readStudioBalance = () => snapshot;
export function subscribeStudioBalance(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
export function publishStudioBalance(value: StudioBalance | null) {
  const published: StudioBalance | null = value ? Object.freeze({ ...value,
    onOpen: () => { if (snapshot === published) value.onOpen(); },
  }) : null;
  snapshot = published;
  listeners.forEach(listener => listener());
}

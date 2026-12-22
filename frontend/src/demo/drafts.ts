// Work a person typed or decided on screen but has not saved yet: an edited rule, a rejection reason, a text correction, the
// decisions on a twin mapping. It is kept here, in memory, while another rule, step or document is open, so leaving a page never
// throws it away, and the browser asks before the tab is closed while some of it is unsaved. Nothing here is sent anywhere.
import { useEffect, useSyncExternalStore } from "react";

const drafts = new Map<string, unknown>();
const listeners = new Set<() => void>();
let version = 0;

const changed = () => { version += 1; for (const notify of listeners) notify(); };
const subscribe = (notify: () => void) => { listeners.add(notify); return () => { listeners.delete(notify); }; };

export const readDraft = <T,>(key: string): T | null => (drafts.get(key) as T | undefined) ?? null;
/** Keeps a draft; `null` removes it (it was saved, cancelled or is empty). */
export function writeDraft(key: string, value: unknown | null): void {
  if (value === null ? !drafts.delete(key) : drafts.get(key) === value) return;
  if (value !== null) drafts.set(key, value);
  changed();
}
/** Forgets every draft whose key starts with `prefix`, except those in `keep`; returns the keys of the forgotten ones. */
export function clearDrafts(prefix = "", keep?: ReadonlySet<string>): string[] {
  const keys = [...drafts.keys()].filter((key) => key.startsWith(prefix) && !keep?.has(key));
  for (const key of keys) drafts.delete(key);
  if (keys.length) changed();
  return keys;
}

/** Re-renders when a draft appears or goes; the returned function tells whether one is kept under a key prefix. */
export function useDrafts(): (prefix: string) => boolean {
  useSyncExternalStore(subscribe, () => version, () => version);
  return (prefix) => { for (const key of drafts.keys()) if (key.startsWith(prefix)) return true; return false; };
}

/** While `unsaved`, or while any draft is kept, the browser asks before the page is closed or reloaded. */
export function useUnloadGuard(unsaved = false): void {
  useEffect(() => {
    const ask = (event: BeforeUnloadEvent) => { if (unsaved || drafts.size > 0) event.preventDefault(); };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [unsaved]);
}

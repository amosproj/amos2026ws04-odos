import { useCallback, useState } from "react";
import { DEFAULT_ROW_SPLIT, DEFAULT_SPLIT } from "../components/SplitDivider";
import { DEFAULT_LAYERS, type Layers } from "./coverage";

// The reader's layout choices for the Document View, kept in this browser only (nothing is sent anywhere): the width of the PDF panel,
// the tree/details split, whether the page thumbnails are open and which optional highlight layers are on.

export const PREFS_KEY = "odos.documentView.v2";
/** The first version's key: only its panel sizes are taken over (its other defaults changed). */
const OLD_KEY = "odos.documentView.v1";

export interface WorkspacePrefs { split: number; rowSplit: number; minimap: boolean; layers: Layers }
export const DEFAULT_PREFS: WorkspacePrefs = { split: DEFAULT_SPLIT, rowSplit: DEFAULT_ROW_SPLIT, minimap: false, layers: DEFAULT_LAYERS };

const fraction = (v: unknown, lo: number, hi: number, fallback: number) => (typeof v === "number" && Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : fallback);
const flag = (v: unknown, fallback: boolean) => (typeof v === "boolean" ? v : fallback);

/** Reads the stored choices; anything missing, unreadable or out of range falls back to its default. */
export function readPrefs(storage: Pick<Storage, "getItem"> | undefined = typeof window === "undefined" ? undefined : window.localStorage): WorkspacePrefs {
  let raw: unknown = null;
  try {
    const text = storage?.getItem(PREFS_KEY);
    if (text) raw = JSON.parse(text);
    else { const old = storage?.getItem(OLD_KEY); const o = old ? JSON.parse(old) : null; raw = o && typeof o === "object" ? { split: o.split, rowSplit: o.rowSplit } : null; }
  } catch { raw = null; }
  const o = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const l = o.layers && typeof o.layers === "object" ? (o.layers as Record<string, unknown>) : {};
  return {
    split: fraction(o.split, 0.1, 0.9, DEFAULT_PREFS.split),
    rowSplit: fraction(o.rowSplit, 0.2, 0.8, DEFAULT_PREFS.rowSplit),
    minimap: flag(o.minimap, DEFAULT_PREFS.minimap),
    layers: { rules: flag(l.rules, DEFAULT_LAYERS.rules), definitions: flag(l.definitions, DEFAULT_LAYERS.definitions), warnings: flag(l.warnings, DEFAULT_LAYERS.warnings) },
  };
}

export function writePrefs(prefs: WorkspacePrefs, storage: Pick<Storage, "setItem"> | undefined = typeof window === "undefined" ? undefined : window.localStorage): void {
  try { storage?.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* private mode or a full store: the choices last for this visit only */ }
}

export function useWorkspacePrefs() {
  const [prefs, setPrefs] = useState<WorkspacePrefs>(() => readPrefs());
  const update = useCallback((patch: Partial<WorkspacePrefs>) => setPrefs((p) => { const next = { ...p, ...patch }; writePrefs(next); return next; }), []);
  return [prefs, update] as const;
}

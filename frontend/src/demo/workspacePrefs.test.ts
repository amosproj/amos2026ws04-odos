import { describe, expect, it } from "vitest";
import { DEFAULT_PREFS, PREFS_KEY, readPrefs, writePrefs } from "./workspacePrefs";

const store = (value: string | null) => ({ getItem: (k: string) => (k === PREFS_KEY ? value : null) });

describe("layout preferences", () => {
  it("start with the defaults when nothing is stored or the store is unavailable", () => {
    expect(readPrefs(store(null))).toEqual(DEFAULT_PREFS);
    expect(readPrefs(undefined)).toEqual(DEFAULT_PREFS);
    expect(readPrefs({ getItem: () => { throw new Error("blocked"); } })).toEqual(DEFAULT_PREFS);
  });

  it("keep only what is valid", () => {
    expect(readPrefs(store("not json"))).toEqual(DEFAULT_PREFS);
    expect(readPrefs(store("[1,2]"))).toEqual(DEFAULT_PREFS);
    const read = readPrefs(store(JSON.stringify({ split: 5, rowSplit: -1, minimap: "yes", layers: { rules: true, warnings: "x" }, lens: "weird" })));
    expect(read.split).toBe(0.9);                 // limited, never trusted as it is
    expect(read.rowSplit).toBe(0.2);
    expect(read.minimap).toBe(DEFAULT_PREFS.minimap);
    expect(read.layers).toEqual({ ...DEFAULT_PREFS.layers, rules: true });
  });

  it("start with the page thumbnails closed and no extra highlights", () => {
    expect(DEFAULT_PREFS.minimap).toBe(false);
    expect(DEFAULT_PREFS.layers).toEqual({ rules: false, definitions: false, warnings: false });
  });

  it("take over only the panel sizes of the first version", () => {
    const old = { getItem: (k: string) => (k === "odos.documentView.v1" ? JSON.stringify({ split: 0.6, rowSplit: 0.3, minimap: true, layers: { rules: true }, lens: "off" }) : null) };
    expect(readPrefs(old)).toEqual({ ...DEFAULT_PREFS, split: 0.6, rowSplit: 0.3 });
  });

  it("round trip", () => {
    let kept = "";
    const prefs = { split: 0.62, rowSplit: 0.4, minimap: true, layers: { rules: true, definitions: true, warnings: true } };
    writePrefs(prefs, { setItem: (_k, v) => { kept = v; } });
    expect(readPrefs(store(kept))).toEqual(prefs);
  });

  it("do not fail when the store refuses to write", () => {
    expect(() => writePrefs(DEFAULT_PREFS, { setItem: () => { throw new Error("quota"); } })).not.toThrow();
  });
});

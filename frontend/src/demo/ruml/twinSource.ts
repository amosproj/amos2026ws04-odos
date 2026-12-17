// The original digital twin of a RUML run, for showing the twin objects and properties a value was read from. Only the
// file the run itself used is shown: its SHA-256 is recorded in the run (`run.inputs.twin.sha256`), and a candidate file
// (the one chosen in this session, or the document's stored copy) is used only when its bytes have exactly that hash.
// Nothing is reconstructed: when the file is not available, the evidence says so.
import { sha256Hex } from "../../sha256";
import type { TwinObject } from "./evidence";
import type { RumlRunResult } from "./rumlApi";

export interface TwinDoc { name: string; sha256: string; objects: ReadonlyMap<string, TwinObject> }
export type TwinLoad = { ok: true; twin: TwinDoc } | { ok: false; reason: string };
/** Supplies the run's twin: the file chosen in this session and, for a document's rules, the stored copy by its hash. */
export interface TwinCandidates { localFile?: File | null; fetchStored?: ((sha256: string) => Promise<Blob | null>) | null }

async function digest(bytes: ArrayBuffer): Promise<string> {
  const subtle = globalThis.crypto?.subtle;
  if (subtle) return [...new Uint8Array(await subtle.digest("SHA-256", bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");
  return sha256Hex(new TextDecoder().decode(bytes)); // same bytes for a UTF-8 file without a BOM
}

/** The twin objects by `@id` (the identifiers the binding records as sources). */
export function indexTwin(json: unknown): Map<string, TwinObject> | null {
  const list = Array.isArray(json) ? json : json && typeof json === "object" && Array.isArray((json as { "@graph"?: unknown })["@graph"]) ? (json as { "@graph": unknown[] })["@graph"] : null;
  if (!list) return null;
  const out = new Map<string, TwinObject>();
  for (const o of list) if (o && typeof o === "object" && typeof (o as TwinObject)["@id"] === "string") out.set((o as TwinObject)["@id"] as string, o as TwinObject);
  return out;
}

async function fromBlob(blob: Blob, name: string, expected: string): Promise<TwinLoad | null> {
  const bytes = await blob.arrayBuffer();
  if ((await digest(bytes)) !== expected) return null;
  let json: unknown;
  try { json = JSON.parse(new TextDecoder().decode(bytes)); } catch { return { ok: false, reason: "The twin file of this run is not valid JSON." }; }
  const objects = indexTwin(json);
  return objects ? { ok: true, twin: { name, sha256: expected, objects } } : { ok: false, reason: "The twin file of this run has no objects with an @id." };
}

const loads = new WeakMap<RumlRunResult, Promise<TwinLoad>>();

/** The run's own twin file, verified by its SHA-256; loaded once per result. */
export function loadRunTwin(result: RumlRunResult, from: TwinCandidates): Promise<TwinLoad> {
  let p = loads.get(result);
  if (!p) {
    p = (async (): Promise<TwinLoad> => {
      const twin = result.run.inputs?.twin;
      const expected = twin?.sha256 ?? (result.saved?.fingerprint?.twin as string | undefined);
      if (!expected) return { ok: false, reason: "This run did not record which twin file it used." };
      const name = twin?.name ?? "digital twin";
      if (from.localFile) {
        const hit = await fromBlob(from.localFile, from.localFile.name, expected);
        if (hit) return hit;
      }
      if (from.fetchStored) {
        let blob: Blob | null = null;
        try { blob = await from.fetchStored(expected); } catch { blob = null; }
        if (blob) {
          const hit = await fromBlob(blob, name, expected);
          if (hit) return hit;
          return { ok: false, reason: "The stored twin file does not match the file this run used (different SHA-256)." };
        }
      }
      return { ok: false, reason: "The original twin file of this run is not available here (it is stored only for runs of a document's rules)." };
    })();
    loads.set(result, p);
    void p.then((r) => { if (!r.ok) loads.delete(result); }); // try again next time
  }
  return p;
}

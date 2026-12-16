/** Syntax checks for uploaded JSON files (Rule JSON). */
export async function readJsonFile(file: File): Promise<unknown> {
  if (!/\.json$/i.test(file.name)) throw new Error("Choose a JSON file.");
  if (!file.size) throw new Error("This JSON file is empty.");
  const text = typeof file.text === "function" ? await file.text() : await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error("The file could not be read."));
    reader.readAsText(file);
  });
  let parsed: unknown;
  try { parsed = JSON.parse(text.replace(/^\uFEFF/, "")); }
  catch { throw new Error("This file does not contain valid JSON. Correct its syntax and choose it again."); }
  if (parsed === null || typeof parsed !== "object") throw new Error("Choose a JSON object or array, not a single value.");
  return parsed;
}

/** Syntax checks for uploaded Digital Twin files (.json, .jsonld, or .ttl). */
export async function readTwinFile(file: File): Promise<unknown> {
  if (!/\.(json|jsonld|ttl)$/i.test(file.name)) {
    throw new Error("Choose a JSON, JSON-LD, or Turtle (.ttl) file.");
  }
  if (!file.size) throw new Error("This Digital Twin file is empty.");
  if (/\.ttl$/i.test(file.name)) {
    const text = typeof file.text === "function" ? await file.text() : await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result ?? ""));
      reader.onerror = () => reject(new Error("The file could not be read."));
      reader.readAsText(file);
    });
    if (!text.trim()) throw new Error("This Turtle file is empty.");
    return text;
  }
  const text = typeof file.text === "function" ? await file.text() : await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error("The file could not be read."));
    reader.readAsText(file);
  });
  let parsed: unknown;
  try { parsed = JSON.parse(text.replace(/^\uFEFF/, "")); }
  catch { throw new Error("This file does not contain valid JSON. Correct its syntax and choose it again."); }
  if (parsed === null || typeof parsed !== "object") throw new Error("Choose a JSON object or array, not a single value.");
  return parsed;
}

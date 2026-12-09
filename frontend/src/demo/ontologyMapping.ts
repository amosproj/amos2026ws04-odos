import type { DefinitionsDocument } from "./definitions";
export interface Target { source?: unknown; id: string; iri: string; label: string; kind: "class" | "property"; owner?: string; description: string; type?: string }
export interface Mapping { id: string; definitionId: string; term: string; sourceElementId: string; text: string; citation: string | null; scope: unknown; uncertainty: string[]; targetId: string; relation: "approximate" | "target_broader" | "target_narrower" | "exact" | "unmapped"; status: "pending" | "accepted" | "rejected"; reason: string; comment: string; reviewer: string; reviewedAt: string | null }
export interface MappingRun { targets: Target[]; mappings: Mapping[]; definitions: DefinitionsDocument; legal: unknown; base: unknown; ontology: unknown; ontologyHash: string; legalHash: string; baseHash: string; createdAt: string }
type Obj = Record<string, unknown>;
const obj = (x: unknown): Obj => x !== null && typeof x === "object" && !Array.isArray(x) ? x as Obj : {};
const str = (x: unknown): string => typeof x === "string" ? x : "";
const normalize = (s: string) => s.replace(/([a-zäöü])([A-ZÄÖÜ])/g, "$1 $2").toLowerCase().replace(/ä/g,"ae").replace(/ö/g,"oe").replace(/ü/g,"ue").replace(/ß/g,"ss").replace(/[^a-z0-9 ]/g," ").split(/\s+/).filter(Boolean).map(w => w.replace(/(ern|en|er|es|e|s)$/,""));
function similarity(term: string, label: string): number { const a=normalize(term), b=normalize(label); if(a.join("")===b.join("")) return 1; const common=a.filter(w=>b.includes(w)).length; return common ? 2*common/(a.length+b.length) : 0; }
export function importOntology(input: unknown): Target[] {
 const out: Target[]=[];
 if(Array.isArray(input)) {
  const context=input.find(n=>obj(n)["@type"]==="@context"); const ns=str(obj(context)["@schema"]);
  if(!ns) throw new Error("TerminusDB schema needs an @context with @schema namespace.");
  for(const raw of input){const n=obj(raw); if(n["@type"]!=="Class") continue; const id=str(n["@id"]); if(!id) throw new Error("A class is missing @id.");
   const doc=obj(n["@documentation"]); out.push({source:n,id:ns+id,iri:ns+id,label:str(doc["@label"])||id,kind:"class",description:str(doc["@comment"])||"No class definition supplied."});
   for(const [key,value] of Object.entries(n)){if(key.startsWith("@"))continue; const v=obj(value);out.push({source:{ownerClass:id,property:key,definition:value},id:ns+id+"/"+key,iri:ns+key,label:key,kind:"property",owner:ns+id,description:str(obj(doc["@properties"])[key])||"Property on "+id+". Measurement meaning must be confirmed.",type:typeof value==="string"?value:JSON.stringify(v)});}
  }
 } else {const root=obj(input);if(!Array.isArray(root.classes))throw new Error("Expected TerminusDB Class array or a schema with classes[].");
  const schemaId=str(root.id);if(!schemaId)throw new Error("Custom schema needs an id."); const prefix="urn:odos:uploaded:"+encodeURIComponent(schemaId)+":";
  for(const raw of root.classes){const n=obj(raw),id=str(n.id);if(!id)throw new Error("Each class needs an id.");out.push({source:n,id:prefix+encodeURIComponent(id),iri:prefix+encodeURIComponent(id),label:str(n.name)||id,kind:"class",description:str(n.description)||"No description supplied."});
   if(n.properties!==undefined&&!Array.isArray(n.properties))throw new Error("Class properties must be an array.");
   for(const rawProp of (n.properties as unknown[]||[])){const v=obj(rawProp),key=str(v.id);if(!key)throw new Error("Each property needs an id.");out.push({source:{ownerClass:id,...v},id:prefix+encodeURIComponent(id)+"/"+encodeURIComponent(key),iri:prefix+encodeURIComponent(id)+"/"+encodeURIComponent(key),label:str(v.name)||key,kind:"property",owner:prefix+encodeURIComponent(id),description:str(v.description),type:str(v.type)});}
  }
 }
 if(!out.some(x=>x.kind==="class"))throw new Error("No supported ontology classes were found.");
 if(new Set(out.map(t=>t.id)).size!==out.length)throw new Error("Duplicate class or property identifiers in schema.");
 return out;
}
export function suggestMappings(definitions: DefinitionsDocument, targets: Target[]): Mapping[] {
 return definitions.definitions.map(d=>{const labels=[d.term.original,d.term.citationForm||"",...d.term.aliases].filter(Boolean);const ranked=targets.map(t=>({t,score:Math.max(...labels.map(l=>similarity(l,t.label)))})).filter(x=>x.score>=0.65).sort((a,b)=>b.score-a.score||a.t.id.localeCompare(b.t.id));const best=ranked[0]; const unique=best&&(!ranked[1]||best.score>ranked[1].score);
 return {id:d.id,definitionId:d.id,term:d.term.original,sourceElementId:d.provenance.anchorElementId,text:d.text,citation:d.provenance.citation,scope:d.scope,uncertainty:[...d.uncertainty,...d.validation.reasons],targetId:unique?best.t.id:"",relation:unique?"approximate":"unmapped",status:"pending",reason:unique?"Name similarity suggests this target; compare the legal definition, scope and target description before approval.":ranked.length?"Several equal candidates; select a target manually.":"No sufficiently close name match. Select a target manually or leave unmapped.",comment:"",reviewer:"",reviewedAt:null};});
}
export async function hashJson(value: unknown): Promise<string> { const canonical=(v:unknown):unknown=>Array.isArray(v)?v.map(canonical):v!==null&&typeof v==="object"?Object.fromEntries(Object.entries(v).sort(([a],[b])=>a<b?-1:a>b?1:0).map(([k,x])=>[k,canonical(x)])):v; const bytes=new TextEncoder().encode(JSON.stringify(canonical(value)));return [...new Uint8Array(await crypto.subtle.digest("SHA-256",bytes))].map(x=>x.toString(16).padStart(2,"0")).join(""); }
export function checkDefinitionSources(definitions: DefinitionsDocument, legal: unknown, base: unknown) {
 const index=(v:unknown,map=new Map<string,Obj>()):Map<string,Obj>=>{if(Array.isArray(v))v.forEach(x=>index(x,map));else if(v!==null&&typeof v==="object"){const n=obj(v);if(typeof n.id==="string")map.set(n.id,n);Object.values(n).forEach(x=>index(x,map));}return map;};const source=index(legal), reduced=index(base);
 for(const d of definitions.definitions)for(const part of d.parts){const n=source.get(part.elementId);if(!n)throw new Error("Definition source is missing from Legal JSON. Reopen or reprocess the document.");if(part.row===null){const value=str(n.text);if([...value].slice(part.start,part.end).join("")!==part.text)throw new Error("Definitions and legal text differ. Reload the current document before mapping.");const b=reduced.get(part.elementId);if(b&&b.text!==n.text)throw new Error("Reduced input differs from reviewed definitions. Reprocess the reduced input before exporting V3.");}}
}
export function mappingOutputs(run: MappingRun, mappings: Mapping[]=run.mappings) {
 const mappedDefinitions={artifactType:"odos-mapped-definitions",version:"1.0",method:"local-name-candidates+human-review",createdAt:run.createdAt,legalJsonSha256:run.legalHash,definitionsLegalJsonSha256:run.definitions.legalJsonSha256,ontologySha256:run.ontologyHash,ontology:run.ontology,definitions:run.definitions,mappings,targets:run.targets};
 const approved=mappings.filter(m=>m.status==="accepted"&&m.targetId&&m.relation!=="unmapped");
 return {mappedDefinitions,v3:{artifactType:"odos-mapped-llm-input",inputVersion:3,createdAt:run.createdAt,legalInput:run.base,baseInputSha256:run.baseHash,ontologyContext:{ontologySha256:run.ontologyHash,definitions:run.definitions.definitions.filter(d=>approved.some(m=>m.definitionId===d.id)),approvedMappings:approved.map(m=>({...m,target:run.targets.find(t=>t.id===m.targetId)})),unresolvedDefinitionIds:mappings.filter(m=>m.status!=="accepted"||!m.targetId).map(m=>m.definitionId)},integrationStatus:"download_only_not_used_by_rule_extraction"}};
}

"""Selected or random, reproducible groups of at most four actual articles/§ provisions and annexes (of a technical
standard, which has neither: its top-level clauses and annexes). In German legislation an annex too large for one target
is divided between its numbered headings ("1", "1.2"), each part a provision of its own, and a group of selected
provisions also stays within a size budget (EU acts and standards keep their annexes whole, as before)."""
import hashlib
import json
import random
from fastapi import HTTPException
from odos.llm.document_extraction import STANDARD_TARGET_TOKEN_BUDGET, Chunk, _target_scope
from odos.llm.rule_extraction import _walk, estimate_tokens, scope_document


ANNEX_TYPES=('annex','standard_annex')
# an annex (or annex heading) larger than this is divided between its numbered headings
ANNEX_PART_TOKEN_BUDGET=STANDARD_TARGET_TOKEN_BUDGET
# a group of selected provisions stays within this size (four average §§ fit; four large annex parts do not)
GROUP_TOKEN_BUDGET=10_000


def eligible_chunks(chunks, previous, reviews):
    """Skip a provision only when it has rules and all of its existing rules are protected (accepted or edited).

    This is a cost-saving restart policy, not proof of completeness. Mixed provisions
    may be processed again; their protected records are never replaced.
    """
    from odos.rule_json.model import primary_elements
    out, skipped = [], []
    protected = {key for key, e in reviews.get('rules', {}).items() if e['state'] == 'accepted' or e['edited']}
    for chunk in chunks:
        owned = {n['id'] for n in _walk(chunk.target['structure'])}
        prior = [rule for rule in previous.get('rules', []) if isinstance(rule, dict) and set(primary_elements(rule)) & owned]
        if prior and all(rule.get('id') in protected for rule in prior):
            skipped.append(chunk.id)
        else:
            out.append(chunk)
    return out, skipped


def _divides(scoped):
    """Whether large annexes are divided and groups packed by size: German legislation."""
    return scoped.get('legalSystem')=='de' or str(scoped.get('documentType','')).startswith('de_')


def _size(node):
    return estimate_tokens(json.dumps(node,ensure_ascii=False))


def _annex_parts(node):
    """The annex itself when it fits one target or has no numbered headings; else its children in document order: its
    headings (each divided further when it is too large) and its own other content (an introductory text, the Absätze
    before a sub-heading), so that every text of the annex is in exactly one part."""
    children=node.get('children') or []
    if not any(c.get('type')=='heading' for c in children) or _size(node)<=ANNEX_PART_TOKEN_BUDGET:
        return [node]
    return [part for c in children for part in (_annex_parts(c) if c.get('type')=='heading' else [c])]


def _label_title(node):
    """A provision's title; a part of a divided annex without one (its own text) is named by its opening words."""
    if node.get('title') or node.get('type') in ('section','article','annex','clause',*ANNEX_TYPES):
        return node.get('title') or ''
    return ' '.join(str(node.get('text') or '').split()[:12])


def _provisions(scoped):
    """The selectable provisions in document order: the articles (or numbered §§), with the document's annexes (an EU
    annex, an "Anlage"), each annex as one provision; of a technical standard, its top-level clauses and annexes."""
    nodes=list(_walk(scoped['structure']))
    provisions=[node for node in nodes if node.get('type')=='article'] or [
        node for node in nodes if node.get('type')=='section' and (node.get('number') is not None or '/par-' in node['id'])]
    if not provisions and any(node.get('type')=='clause' for node in scoped['structure']):
        return [node for node in scoped['structure'] if node.get('type') in ('clause',*ANNEX_TYPES)]
    if provisions:
        inner={n['id'] for a in nodes if a.get('type') in ANNEX_TYPES for n in _walk(a.get('children') or [])}
        chosen={id(n) for n in provisions}|{id(n) for n in nodes if n.get('type') in ANNEX_TYPES and n['id'] not in inner}
        provisions=[part for n in nodes if id(n) in chosen
                    for part in (_annex_parts(n) if n.get('type')=='annex' and _divides(scoped) else [n])]
    return provisions


def provision_candidates(scoped):
    provisions=_provisions(scoped)
    return [Chunk(n['id'],'provision',_target_scope(scoped,n),
                  [{k:n[k] for k in ('id','type','number','title') if k in n}]) for n in provisions]


def selected_groups(scoped, previous, reviews, selected_ids):
    candidates=provision_candidates(scoped)
    eligible,_=eligible_chunks(candidates,previous,reviews)
    allowed={c.id for c in eligible}
    labels=[]
    nodes={n['id']:n for n in _walk(scoped['structure'])}
    for c in candidates:
        root=nodes[c.id]
        labels.append({'id':c.id,'type':root['type'],'number':str(root.get('number') or ''),
                       'title':_label_title(root), 'eligible':c.id in allowed})
    if not selected_ids:
        return [],[c.id for c in candidates if c.id not in allowed],len(eligible),[],labels
    groups,skipped,total,chosen=sample_groups(scoped,previous,reviews,
                                            max(1,(len(selected_ids)+3)//4),selected_ids=selected_ids)
    for index,group in enumerate(groups):
        group.kind='selected_provisions'
        group.path[0]['title']=f'Selected provisions, group {index+1}'
    return groups,skipped,total,chosen,labels


def sample_groups(scoped, previous, reviews, count, seed=None, selected_ids=None):
    nodes=list(_walk(scoped['structure']))
    provisions=_provisions(scoped)
    candidates=[Chunk(n['id'],'provision',_target_scope(scoped,n),
                      [{k:n[k] for k in ('id','type','number','title') if k in n}]) for n in provisions]
    eligible,skipped=eligible_chunks(candidates,previous,reviews)
    by_id={c.id:c for c in eligible}
    if selected_ids is not None:
        if len(set(selected_ids))!=len(selected_ids) or len(selected_ids)>count*4:
            raise HTTPException(422,'A sample must contain unique provision IDs, at most four per group.')
        if any(identifier not in by_id for identifier in selected_ids):
            raise HTTPException(409,'The preview selection is no longer eligible. Reopen the preview before starting.')
        chosen=set(selected_ids)
    else:
        generator=random.Random(seed) if seed is not None else random.SystemRandom()
        chosen=set(generator.sample(list(by_id),min(count*4,len(by_id))))
    ordered=[c for c in eligible if c.id in chosen]
    sizes={n['id']:_size(n) for n in provisions}
    # the divided annex a part belongs to (None: a provision, or an annex given whole)
    part_of={n['id']:a['id'] for a in nodes if a.get('type') in ANNEX_TYPES for n in _walk(a.get('children') or [])}
    batches=[]
    for c in ordered:
        # at most four provisions; selected provisions also within the group budget, and the parts of a divided
        # annex never share a group with the §§ or another annex
        if not batches or len(batches[-1])==4 or (selected_ids is not None and _divides(scoped) and (
                sum(sizes[x.id] for x in batches[-1])+sizes[c.id]>GROUP_TOKEN_BUDGET
                or part_of.get(batches[-1][-1].id)!=part_of.get(c.id))):
            batches.append([])
        batches[-1].append(c)
    groups=[];labels=[]
    for batch in batches:
        ids=[c.id for c in batch]
        target=scope_document(scoped,ids)
        # Only descendants of selected provisions own legal text; ancestor labels
        # remain for structure, while ancestor prose/sentences are excluded.
        owned=set()
        for node in nodes:
            if node['id'] in chosen and node['id'] in ids:
                owned.update(n['id'] for n in _walk([node]))
        for node in _walk(target['structure']):
            if node['id'] not in owned:node.pop('text',None)
        target['sentences']=[s for s in target.get('sentences',[]) if all(r['elementId'] in owned for r in s.get('ranges',[]))]
        target['footnotes']=[f for f in target.get('footnotes',[]) if any(a in owned for a in f.get('anchorElementIds',[]))]
        identifier='sample-'+hashlib.sha256('\n'.join(ids).encode()).hexdigest()[:16]
        groups.append(Chunk(identifier,'random_sample',target,
                            [{'id':identifier,'type':'sample','title':f'Random sample {len(groups)+1}'}],ids))
        for c in batch:
            root=next(n for n in nodes if n['id']==c.id)
            labels.append({'id':c.id,'type':root['type'],'number':str(root.get('number') or ''),
                           'title':_label_title(root), 'group':len(groups)})
    return groups,skipped,len(eligible),labels

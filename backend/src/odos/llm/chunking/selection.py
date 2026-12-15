"""The selection mechanisms of rule extraction: checked provisions (`selected_groups`) and reproducible random samples
(`sample_groups`) of at most four provisions per sample. They only choose provisions (articles, §§, annexes, the
top-level clauses of a technical standard); `odos.llm.chunking.chunk_planner` plans what each request owns, like for a whole document:
small provisions share a target, a large one (an annex) is divided along its structure."""
import random

from fastapi import HTTPException

from odos.llm.chunking.chunk_planner import Budget, Index, Unit, plan_units, selectable_units, units

SAMPLE_SIZE = 4  # provisions per sample (`sampleChunks`)


def _protected(previous, reviews):
    from odos.rule_json.model import primary_elements
    protected = {key for key, e in reviews.get('rules', {}).items() if e['state'] == 'accepted' or e['edited']}
    rules = [(rule, set(primary_elements(rule))) for rule in previous.get('rules', []) if isinstance(rule, dict)]
    return protected, rules


def eligible_units(planned: list[Unit], previous, reviews) -> tuple[list[Unit], list[str]]:
    """Skip a provision only when it has rules and all of its existing rules are protected (accepted or edited), before
    the provisions are planned, so that a protected one is not packed with others.

    This is a cost-saving restart policy, not proof of completeness. Mixed provisions may be processed again; their
    protected records are never replaced."""
    protected, rules = _protected(previous, reviews)
    out, skipped = [], []
    for unit in planned:
        prior = [rule for rule, cited in rules if cited & unit.owned]
        if prior and all(rule.get('id') in protected for rule in prior):
            skipped.append(unit.id)
        else:
            out.append(unit)
    return out, skipped


def document_targets(scoped, element_ids, previous, reviews, budget: Budget | None = None):
    """The targets of a whole document (or of selected elements) without the provisions whose rules are all protected."""
    index = Index(scoped)
    eligible, skipped = eligible_units(units(index, element_ids), previous, reviews)
    return plan_units(index, eligible, budget or Budget.of()), skipped, len(eligible)


def _label_title(node):
    """A provision's title, else the opening words of its text."""
    if node.get('title') or node.get('type') in ('section', 'article', 'annex', 'clause', 'standard_annex'):
        return node.get('title') or ''
    return ' '.join(str(node.get('text') or '').split()[:12])


def selected_groups(scoped, previous, reviews, selected_ids, budget: Budget | None = None):
    index = Index(scoped)
    candidates = selectable_units(index)
    eligible, _ = eligible_units(candidates, previous, reviews)
    allowed = {u.id for u in eligible}
    labels = [{'id': u.id, 'type': index.nodes[u.id]['type'], 'number': str(index.nodes[u.id].get('number') or ''),
               'title': _label_title(index.nodes[u.id]), 'eligible': u.id in allowed} for u in candidates]
    if not selected_ids:
        return [], [u.id for u in candidates if u.id not in allowed], len(eligible), [], labels
    groups, skipped, total, chosen = sample_groups(scoped, previous, reviews, max(1, (len(selected_ids) + SAMPLE_SIZE - 1) // SAMPLE_SIZE),
                                                   selected_ids=selected_ids, budget=budget, kind='selected_provisions')
    return groups, skipped, total, chosen, labels


def sample_groups(scoped, previous, reviews, count, seed=None, selected_ids=None, budget: Budget | None = None,
                  kind='random_sample'):
    """`count` samples of at most four eligible provisions (or exactly `selected_ids`, the provisions a preview showed),
    planned by the planner. Returns the targets, the protected provisions skipped, the number eligible and the chosen
    provisions with the target (`group`, from 1) that holds each."""
    index = Index(scoped)
    eligible, skipped = eligible_units(selectable_units(index), previous, reviews)
    by_id = {u.id: u for u in eligible}
    if selected_ids is not None:
        if len(set(selected_ids)) != len(selected_ids) or len(selected_ids) > count * SAMPLE_SIZE:
            raise HTTPException(422, 'A sample must contain unique provision IDs, at most four per group.')
        if any(identifier not in by_id for identifier in selected_ids):
            raise HTTPException(409, 'The preview selection is no longer eligible. Reopen the preview before starting.')
        chosen = set(selected_ids)
    else:
        generator = random.Random(seed) if seed is not None else random.SystemRandom()
        chosen = set(generator.sample(list(by_id), min(count * SAMPLE_SIZE, len(by_id))))
    ordered = [u for u in eligible if u.id in chosen]
    groups = plan_units(index, ordered, budget or Budget.of(), group=kind)
    labels = []
    for unit in ordered:
        node = index.nodes[unit.id]
        group = next((number for number, chunk in enumerate(groups, start=1) if chunk.owns(unit.id)), None)
        labels.append({'id': unit.id, 'type': node['type'], 'number': str(node.get('number') or ''),
                       'title': _label_title(node), 'group': group})
    return groups, skipped, len(eligible), labels

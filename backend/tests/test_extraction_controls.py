"""Cooperative stops, small scopes and the restart policy of the Rule JSON 3.0 job runner. No paid calls.

Carried decisions and the merge with an earlier rule set are tested with the 3.0 revision tests (`rule_json_v3`)."""
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from pydantic import ValidationError
from odos import rule_extraction_jobs as rx
from odos.llm.bedrock import BedrockConfig, BedrockResponse
from odos.llm.extraction.request_context import plan_chunks
from odos.llm.chunking.chunk_planner import Index, units
from odos.llm.chunking.selection import eligible_units
from odos.llm.extraction.runner import extract_document
from test_v2_document_input import document


def rule(identifier, element, value=3):
    return {'id': identifier, 'type': 'requirement', 'modality': 'must', 'subject': 'building', 'src': [element],
            'text': 'Abstand mindestens 3 m.',
            'require': {'op': '>=', 'args': [{'fact': 'building.clearance'}, {'value': value, 'unit': 'm'}]}}


def answer(*rules):
    element = rules[0]['src'][0] if rules else 'doc/par-6'
    return {'entities': {'building': {'label': 'Gebäude', 'src': element}},
            'facts': {'building.clearance': {'label': 'Abstand', 'type': 'quantity', 'unit': 'm', 'src': element}},
            'rules': list(rules)}


def entry(original, state='pending', edited=None):
    from odos.rule_reviews import canonical_sha256
    return {'ruleSha256': canonical_sha256(original), 'state': state, 'edited': edited is not None,
            'effectiveRule': edited, 'at': datetime.now(timezone.utc).isoformat(), 'reviewer': 'Tester',
            'reason': 'Checked', 'lastEventId': 5}


class Model:
    config = BedrockConfig()
    def __init__(self, event=None, invalid=False): self.calls = 0; self.event = event; self.invalid = invalid
    def converse(self, system, user, **kwargs):
        self.calls += 1
        if self.event: self.event.set()
        target = json.loads(user.split('\n', 1)[1])['target']['structure'][0]['id']
        body = {'rules': [{'id': 'invalid'}]} if self.invalid else answer(rule(target.replace('/', '-'), target))
        return BedrockResponse(json.dumps(body), 'end_turn', 100, 50, 1, self.config.model_id)


# Keep an explicit exclusion here to exercise controls with filtered input.
@patch("odos.llm.inputs.applicability.MBO_SECTIONS", {"24"})
class ControlTests(unittest.TestCase):
    def test_sample_validation_and_preview_plan_match(self):
        for size in (1,3,None):
            request=rx.RuleExtractionRequest(sampleChunks=size)
            with patch.object(rx,'load_bedrock_env'),patch.object(rx.BedrockConfig,'from_env',return_value=BedrockConfig()):
                preview=rx.preview_request(document(),request)
            context=rx.plan_request(document(),request)
            self.assertEqual(preview['chunks'],len(context['chunks']))
            self.assertEqual(preview['chunks'],2 if size is None else 1)
        for size in (0,2,4,True,'1'):
            with self.assertRaises(ValidationError):rx.RuleExtractionRequest(sampleChunks=size)

    def test_stop_before_start_makes_zero_model_calls(self):
        event=threading.Event();event.set();model=Model()
        result=extract_document(document(),client=model,should_stop=event.is_set)
        self.assertEqual(model.calls,0)
        self.assertTrue(result.report['partial'])
        self.assertEqual(len(result.report['integration']['stoppedChunks']),2)

    def test_stop_keeps_completed_chunk_and_does_not_submit_the_next(self):
        event=threading.Event();model=Model(event)
        result=extract_document(document(),client=model,max_workers=1,should_stop=event.is_set)
        self.assertEqual(model.calls,1);self.assertEqual(len(result.rules),1)
        self.assertEqual(result.report['integration']['stoppedChunks'],['doc/par-7'])
        self.assertTrue(result.generation['modelOutput']['partial'])

    def test_stop_prevents_schema_corrections(self):
        event=threading.Event();model=Model(event,invalid=True)
        result=extract_document(document(),client=model,max_workers=1,max_model_calls=3,should_stop=event.is_set)
        self.assertEqual(model.calls,1);self.assertTrue(result.generation['workflow']['stopped'])
        self.assertEqual([r['id'] for r in result.rejected],['invalid'])

    def test_all_accepted_or_edited_provisions_are_skipped_but_mixed_are_not(self):
        scoped,_=plan_chunks(document());planned=units(Index(scoped))
        first=rule('a','doc/par-6');second=rule('b','doc/par-7')
        reviews={'rules':{'a':entry(first,'accepted'),'b':entry(second,edited=second)}}
        remaining,skipped=eligible_units(planned,{'rules':[first,second]},reviews)
        self.assertEqual(remaining,[]);self.assertEqual(len(skipped),2)
        pending=rule('c','doc/par-6')
        remaining,skipped=eligible_units(planned,{'rules':[first,second,pending]},reviews)
        self.assertEqual([u.id for u in remaining],['doc/par-6'])

    def test_sample_worker_saves_only_selected_chunks(self):
        from odos.artifact_names import LEGAL_JSON,RULE_JSON
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);(directory/LEGAL_JSON).write_text(json.dumps(document()))
            model=Model();request=rx.RuleExtractionRequest(sampleChunks=1)
            with patch.object(rx,'bedrock_client',return_value=model):
                state=rx.RuleExtraction.queued(request)
                result=rx.run(directory,request,state)
                self.assertFalse((directory/RULE_JSON).exists())
                rx.save_rules(result,directory)
            self.assertEqual(state.status,'completed');self.assertEqual(model.calls,1)
            self.assertTrue(state.modelOutput['partial'])
            self.assertEqual(len(json.loads((directory/RULE_JSON).read_text())['rules']),1)

    def test_parallel_stop_waits_for_inflight_but_starts_no_later_chunks(self):
        stop=threading.Event();barrier=threading.Barrier(2);lock=threading.Lock()
        class Parallel(Model):
            def converse(self,system,user,**kwargs):
                with lock:self.calls+=1
                barrier.wait(timeout=3);stop.set()
                target=json.loads(user.split('\n',1)[1])['target']['structure'][0]['id']
                return BedrockResponse(json.dumps(answer(rule(target.replace('/','-'),target))),
                    'end_turn',100,50,1,self.config.model_id)
        legal=document()
        for n in (8,9):
            legal['structure'].append({'id':f'doc/par-{n}','type':'section','number':str(n),'text':'Abstand mindestens 3 m.'})
        model=Parallel()
        result=extract_document(legal,client=model,max_workers=2,should_stop=stop.is_set)
        self.assertEqual(model.calls,2);self.assertEqual(len(result.rules),2)
        self.assertEqual(len(result.report['integration']['stoppedChunks']),2)

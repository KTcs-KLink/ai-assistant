"""Source-only API plumbing and immutable-input regression, without API calls."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('hr_api_pipeline_test',ROOT/'scripts/run_hr_api_960.py')
pipeline=importlib.util.module_from_spec(spec);spec.loader.exec_module(pipeline)


def test_frozen_retrieval_runtime_uses_no_encoder_and_no_gold_in_generation(tmp_path,monkeypatch):
    from server import hr_evidence,hr_source_scope,hr_answer,hr_vectors
    source=dict(id='S0',title='휴가규정',section='제1조',text='제1조 휴가는 15일이다.',
        sha256=hashlib.sha256('제1조 휴가는 15일이다.'.encode()).hexdigest(),employee_scope='직원')
    sources=[dict(source,id='S'+str(i)) for i in range(561)]
    cases=[dict(case_id='C'+str(i),question='휴가 질문 '+str(i)) for i in range(960)]
    questions=tmp_path/'questions.jsonl'
    questions.write_text('\n'.join(json.dumps(c) for c in cases),encoding='utf-8')
    monkeypatch.setattr(pipeline,'QUESTIONS',questions)
    (tmp_path/'runtime-sources.json').write_text(json.dumps(sources,ensure_ascii=False),encoding='utf-8')
    retrieval=[dict(case_id=c['case_id'],question_sha256=hashlib.sha256(c['question'].encode()).hexdigest(),top5=['S0']) for c in cases]
    (tmp_path/'retrieval.json').write_text(json.dumps(retrieval),encoding='utf-8')
    def forbidden(*args,**kwargs):raise AssertionError('No embedding, model or gold lookup is allowed')
    monkeypatch.setattr(hr_vectors,'get_index',forbidden)
    monkeypatch.setattr(hr_evidence,'ambiguous_versions',lambda *args:[])
    monkeypatch.setattr(hr_source_scope,'held_named_documents',lambda *args:[])
    monkeypatch.setattr(hr_answer,'finalize',lambda draft,*args:(draft,{}))
    observed=[]
    class Client:
        model='gpt-6-luna'
        def complete(self,system,payload,schema,**kwargs):
            observed.append((system,payload,schema,kwargs))
            return dict(status='answered',paragraphs=[dict(text='휴가는 15일입니다.',citations=['R1S0'])],missing_information=[]),dict(id='R1',request={'hidden':'request'},status='completed')
    runtime,adapter,_=pipeline.make_runtime(tmp_path,Client())
    adapter.case_id='C0'
    response=runtime.answer(cases[0]['question'])
    assert len(observed)==1
    _,payload,_,options=observed[0]
    assert set(payload)=={'sources','question'}
    assert payload['question']==cases[0]['question']
    assert payload['sources'][0]['source_spans'][0]['text']==source['text']
    assert options['max_tokens']==8192 and options['case_id']=='C0'
    assert response['paragraphs'][0]['citations'][0]['quote']==source['text']
    assert 'request' not in response['provider_calls'][0]


def test_import_verification_detects_old_and_copied_answer_changes(tmp_path,monkeypatch):
    workspace=tmp_path/'workspace';workspace.mkdir()
    old=workspace/'old';old.mkdir();out=workspace/'new';out.mkdir()
    monkeypatch.setattr(pipeline,'WORKSPACE',workspace);monkeypatch.setattr(pipeline,'OLD_RUN',old)
    (old/'answers').mkdir();(out/'answers').mkdir()
    original=old/'answers/C1.json';copy=out/'answers/C1.json'
    original.write_text('preserved',encoding='utf-8');copy.write_bytes(original.read_bytes())
    manifest=dict(frozen_inputs={},prior_local_answer_files={'answers/C1.json':pipeline.file_sha(original)},
        copied_files={'answers/C1.json':pipeline.file_sha(copy)})
    (out/'imports.json').write_text(json.dumps(manifest),encoding='utf-8')
    assert pipeline.verify_imports(out)==manifest
    copy.write_text('changed',encoding='utf-8')
    with pytest.raises(ValueError,match='IMPORTED_API_BASELINE_CHANGED'):pipeline.verify_imports(out)
    copy.write_bytes(original.read_bytes());original.write_text('changed',encoding='utf-8')
    with pytest.raises(ValueError,match='PRESERVED_LOCAL_ANSWER_CHANGED'):pipeline.verify_imports(out)

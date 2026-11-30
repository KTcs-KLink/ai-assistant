"""Resume saved mixed outcomes with local low-batch Ollama only."""
from __future__ import annotations
import argparse
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path
import sys
import time

REPO=Path(__file__).resolve().parents[1]
WORKSPACE=REPO.parent
LOCAL=WORKSPACE/'outputs/klink_hr_ollama_20261111'
OLD_RUN=LOCAL/'evaluation/local-v1'
API_RUN=WORKSPACE/'outputs/klink_hr_api_20261113'
OUTPUT=LOCAL/'evaluation/continuation-v2-20261113'
QUESTIONS=LOCAL/'golden/generation-questions.jsonl'
GOLD=WORKSPACE/'outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl'
SOURCE=LOCAL/'data/active-sources.jsonl'
MAPPING=LOCAL/'golden/current-case-coverage-final.jsonl'
ADDITIONS=LOCAL/'golden/essential-condition-checks.jsonl'
PROFILE='compact-body-refs-low-batch32-v1'
sys.path.insert(0,str(REPO));sys.path.insert(0,str(REPO/'scripts'))
import run_ollama_hr_960 as base
import run_ollama_hr_compact_judge as compact
import run_hr_api_960 as saved_api_driver
from server.hr_ollama_low_memory import LowMemoryOllamaClient,PROFILE as SERVING_PROFILE
from server.ollama_local import MODEL,DIGEST,TOKENIZER_SHA256,enforce_local_only
from server.hr_judge_contract import BODY_QUOTE_CONTRACT

read=base.read;rows=base.rows;file_sha=base.file_sha;value_sha=base.value_sha
write=saved_api_driver.write;freeze=saved_api_driver.freeze;copy_exact=saved_api_driver.copy_exact


def verify_imports(out):
    m=read(out/'imports.json')
    saved_api_driver.checked_hashes(m['frozen_inputs'])
    for relative,expected in m['prior_source_answer_files'].items():
        path=(API_RUN/relative).resolve()
        if not path.is_relative_to(API_RUN.resolve()) or file_sha(path)!=expected:raise ValueError('PRESERVED_API_OUTCOME_CHANGED')
    for relative,expected in m['original_local_answer_files'].items():
        path=(OLD_RUN/relative).resolve()
        if not path.is_relative_to(OLD_RUN.resolve()) or file_sha(path)!=expected:raise ValueError('PRESERVED_ORIGINAL_LOCAL_OUTCOME_CHANGED')
    for relative,expected in m['copied_files'].items():
        path=(out/relative).resolve()
        if not path.is_relative_to(out.resolve()) or file_sha(path)!=expected:raise ValueError('CONTINUATION_IMPORTED_FILE_CHANGED')
    return m


def generation_protocol(out):
    original=read(out/'imported-local/generation-protocol.json')
    return dict(schema='klink.hr.local-continuation.generation.v1',provider='ollama',model=MODEL,model_digest=DIGEST,
        endpoint='http://127.0.0.1:11536',serving_profile=SERVING_PROFILE,num_batch=32,num_gpu=0,
        host_prompt_cache_mib=0,context_tokens=16384,max_output_tokens=1400,temperature=0,seed=42,
        questions=960,questions_path=str(QUESTIONS),questions_sha256=file_sha(QUESTIONS),
        source_manifest=original['source_manifest'],imports_sha256=file_sha(out/'imports.json'),
        runtime_sources_sha256=file_sha(out/'runtime-sources.json'),retrieval_sha256=file_sha(out/'retrieval.json'),
        imported_local_outcomes=601,imported_openai_outcomes=118,new_ollama_outcomes=241,
        runtime_sha256=file_sha(REPO/'server/hr_ollama.py'),
        frozen_transport_sha256=file_sha(REPO/'server/ollama_local.py'),
        low_memory_transport_sha256=file_sha(REPO/'server/hr_ollama_low_memory.py'),
        generation_driver_sha256=file_sha(Path(__file__)),
        source_guard_sha256=file_sha(REPO/'server/hr_answer.py'),tokenizer_sha256=TOKENIZER_SHA256,
        retrieval=original['retrieval'],new_query_embeddings=0,new_document_embeddings=0,
        generation_input_contains_gold_answers=False,generation_input_contains_rubrics=False,
        input_truncated=False,new_openai_api_calls=0,cloud_fallback=False,
        human_approved=False,ktcs_applicable=False,external_database_writes=0,supabase_ingestion='HOLD')


def judge_protocol(out):
    return dict(schema='klink.hr.local-continuation.judge.v1',judge_driver_profile=PROFILE,
        provider='ollama',model=MODEL,model_digest=DIGEST,endpoint='http://127.0.0.1:11536',
        serving_profile=SERVING_PROFILE,num_batch=32,num_gpu=0,host_prompt_cache_mib=0,
        context_tokens=16384,max_output_tokens=768,generation_protocol_sha256=file_sha(out/'generation-protocol.json'),
        gold_path=str(GOLD),gold_sha256=file_sha(GOLD),coverage_mapping_path=str(MAPPING),coverage_mapping_sha256=file_sha(MAPPING),
        additions_path=str(ADDITIONS),additions_sha256=file_sha(ADDITIONS),source_sha256=file_sha(SOURCE),
        golden_freeze_manifest_sha256=file_sha(LOCAL/'golden/golden-freeze-manifest.json'),
        runtime_sources_sha256=file_sha(out/'runtime-sources.json'),
        judge_instructions_sha256=value_sha(compact.COMPACT_REQUEST_SYSTEM),
        judge_driver_code_sha256=file_sha(REPO/'scripts/run_ollama_hr_compact_judge.py'),
        judge_contract_code_sha256=file_sha(REPO/'server/hr_judge_contract.py'),judge_contract=BODY_QUOTE_CONTRACT,
        low_memory_transport_sha256=file_sha(REPO/'server/hr_ollama_low_memory.py'),
        continuation_driver_sha256=file_sha(Path(__file__)),
        candidate_citation_quotes_included=False,original_required_points=1842,original_prohibitions=2880,
        supplemental_conditions=130,augmented_drafts_scored_as_separate_review_only=True,
        source_based=True,independent_model=False,human_approved=False,ktcs_applicable=False,
        new_openai_api_calls=0,cloud_fallback=False,external_database_writes=0,supabase_ingestion='HOLD')


def prepare(out):
    if (out/'imports.json').exists():
        verify_imports(out);freeze(out/'generation-protocol.json',generation_protocol(out));return
    prior=saved_api_driver.verify_imports(API_RUN)
    if file_sha(GOLD)!=read(LOCAL/'golden/golden-freeze-manifest.json')['baseline_original_file_sha256']:
        raise ValueError('ORIGINAL_GOLD_CHANGED')
    questions={r['case_id']:r for r in rows(QUESTIONS)}
    paths={p.stem:p for p in (API_RUN/'answers').glob('*.json')}
    if len(paths)!=719 or len(questions)!=960 or set(paths)-set(questions):raise ValueError('EXPECTED_719_SAVED_OUTCOMES_REQUIRED')
    imports={};copied={}
    for cid,path in sorted(paths.items()):
        a=read(path)
        if (a.get('error') or a.get('question_sha256')!=hashlib.sha256(questions[cid]['question'].encode()).hexdigest()
            or a.get('response_sha256')!=value_sha(a.get('response'))):raise ValueError('SAVED_OUTCOME_IDENTITY_INVALID')
        destination=out/'answers'/path.name;copy_exact(path,destination)
        copied[destination.relative_to(out).as_posix()]=file_sha(path)
        imports[cid]=dict(source_path=str(path),sha256=file_sha(path),
            origin='ollama_imported' if cid in prior['successful_cases'] else 'openai_imported')
    for source_root,prefix in [(OLD_RUN,'imported-local'),(API_RUN,'imported-api')]:
        for source in sorted((source_root/'receipts').rglob('*.json')):
            destination=out/prefix/'receipts'/source.relative_to(source_root/'receipts')
            copy_exact(source,destination);copied[destination.relative_to(out).as_posix()]=file_sha(source)
        source=source_root/'generation-protocol.json';destination=out/prefix/source.name
        copy_exact(source,destination);copied[destination.relative_to(out).as_posix()]=file_sha(source)
    for name in ['runtime-sources.json','retrieval.json']:
        source=API_RUN/name;destination=out/name
        copy_exact(source,destination);copied[name]=file_sha(source)
    m=dict(schema='klink.hr.local-continuation.imports.v1',source_run=str(API_RUN),successful_cases=imports,
        imported_case_ids=sorted(imports),frozen_inputs=prior['frozen_inputs'],
        prior_source_answer_files={p.relative_to(API_RUN).as_posix():file_sha(p) for p in paths.values()},
        original_local_answer_files=prior['prior_local_answer_files'],copied_files=copied,
        saved_outcomes=719,original_local_outcomes=601,historical_openai_outcomes=118,new_ollama_outcomes=241,
        latest_user_instruction='ollama로 이어서 진행',api_worker_stopped=True,new_openai_api_calls=0,
        historical_api_unknown_usage_not_zero=True,human_approved=False,supabase_ingestion='HOLD')
    freeze(out/'imports.json',m);freeze(out/'generation-protocol.json',generation_protocol(out));verify_imports(out)


def guard_started(out):
    if any(read(p).get('status')=='request_started' for p in (out/'receipts').glob('*.json')):
        raise ValueError('UNRESOLVED_NEW_LOCAL_REQUEST_NO_DUPLICATE')


def generate(out,client,limit=None):
    prepare(out);guard_started(out);m=verify_imports(out)
    class OriginalBudget:
        model=client.model
        def complete(self,system,payload,schema,*,phase,max_tokens,case_id=None):
            return client.complete(system,payload,schema,phase=phase,max_tokens=1400)
    runtime,adapter,retrieval=saved_api_driver.make_runtime(out,OriginalBudget())
    top={r['case_id']:tuple(r['top5']) for r in retrieval}
    cases=sorted(rows(QUESTIONS),key=lambda c:(top[c['case_id']],c['case_id']))
    psha=file_sha(out/'generation-protocol.json');count=0
    for case in cases:
        cid=case['case_id'];path=out/'answers'/(cid+'.json')
        if cid in m['successful_cases']:continue
        if path.exists():
            a=read(path)
            if a.get('error') or a.get('protocol_sha256')!=psha or a.get('response_sha256')!=value_sha(a.get('response')):
                raise ValueError('LOCAL_CONTINUATION_CHECKPOINT_REQUIRES_REVIEW')
            continue
        previous=(client.last_receipt or {}).get('id');adapter.case_id=cid;adapter.payload=None;adapter.schema=None
        a=dict(case_id=cid,question=case['question'],question_sha256=hashlib.sha256(case['question'].encode()).hexdigest(),
            protocol_sha256=psha,generation_origin='ollama_low_batch32',error=None,human_approved=False)
        start=time.monotonic()
        try:
            a['response']=runtime.answer(case['question'])
            a['response'].update(provider='ollama',model=MODEL,model_digest=DIGEST,serving_profile=SERVING_PROFILE)
        except Exception as error:
            a.update(error=dict(type=type(error).__name__,code='LOCAL_EXECUTION_ERROR'),response=dict(status='execution_error',
                paragraphs=[],sources=[],missing_information=['로컬 실행 실패'],human_approved=False,ktcs_applicable=False,provider_calls=[]))
        latest=client.last_receipt;fresh=latest if latest and latest.get('id')!=previous else None
        if fresh and fresh['id'] not in {r.get('id') for r in a['response'].get('provider_calls',[])}:
            a['response'].setdefault('provider_calls',[]).append({k:v for k,v in fresh.items() if k not in {'response_text','wire_request'}})
        a.update(provider_receipt_ids=[fresh['id']] if fresh else [],model_called=bool(fresh),input_payload=adapter.payload,
            input_sha256=value_sha(adapter.payload) if adapter.payload is not None else None,
            schema_sha256=value_sha(adapter.schema) if adapter.schema is not None else None,
            response_sha256=value_sha(a['response']),seconds=round(time.monotonic()-start,3))
        write(path,a);count+=1
        write(out/'progress.json',dict(phase='answers',completed=len(list((out/'answers').glob('*.json'))),total=960,last_case=cid))
        print(json.dumps(dict(phase='answers',completed=len(list((out/'answers').glob('*.json'))),case_id=cid,error=a['error'])),flush=True)
        if a['error']:raise RuntimeError('LOW_MEMORY_LOCAL_TRANSPORT_STOPPED_WITH_CHECKPOINT')
        if limit and count>=limit:break
    verify_imports(out)


def judge_context(out,client):
    cases=rows(GOLD)
    if len(cases)!=960 or {p.stem for p in (out/'answers').glob('*.json')}!={c['case_id'] for c in cases}:
        raise ValueError('ALL_960_ANSWERS_REQUIRED')
    if sum(len(c['answer_rubric']['required_points']) for c in cases)!=1842 or sum(len(c['answer_rubric']['must_not_claim']) for c in cases)!=2880:
        raise ValueError('ORIGINAL_CRITERIA_CHANGED')
    source_rows=read(out/'runtime-sources.json')
    by_id={s['id']:{**s,'document_title':s['title'],'heading_path':s['section']} for s in source_rows}
    mapping={r['case_id']:r for r in rows(MAPPING)};additions=defaultdict(list)
    for row in rows(ADDITIONS):additions[row['case_id']].append(row)
    if sum(map(len,additions.values()))!=130:raise ValueError('SEPARATE_130_SUPPLEMENTS_REQUIRED')
    details=[];payloads={}
    for case in cases:
        cid=case['case_id'];a=read(out/'answers'/(cid+'.json'))
        if a.get('error'):raise ValueError('FAILED_DISPLAYED_ANSWER')
        d=a['response'];p=compact.build_compact_payload(case,d,mapping[cid]['mapped_unit_ids'],by_id,additions[cid]);payloads[cid]=p
        prompt=client.prompt(compact.COMPACT_REQUEST_SYSTEM,json.dumps(p,ensure_ascii=False,separators=(',',':')))
        tokens=len(client.tokenizer.encode(prompt,add_special_tokens=False).ids) if d.get('paragraphs') else 0
        bound=compact.output_bound(p,client.tokenizer)
        details.append(dict(case_id=cid,input_tokens=tokens,input_sha256=value_sha(p),output_bound=bound,
            answer_file_sha256=file_sha(out/'answers'/(cid+'.json')),over_limit=bool(tokens and tokens+768+32>16384)))
    packet=dict(state='PASSED' if all(not r['over_limit'] and r['output_bound']['within_budget'] for r in details) else 'FAILED',
        context_tokens=16384,max_output_tokens=768,actual_model_calls=0,input_truncated=False,cases=details)
    freeze(out/'judge-preflight.json',packet)
    if packet['state']!='PASSED':raise ValueError('FULL_JUDGE_INPUT_MUST_NOT_BE_CLIPPED')
    return cases,payloads,additions


def judge(out,client,limit=None):
    verify_imports(out);guard_started(out)
    cases,payloads,additions=judge_context(out,client)
    freeze(out/'judge-protocol.json',judge_protocol(out));psha=file_sha(out/'judge-protocol.json');count=0
    for case in cases:
        cid=case['case_id'];ap=out/'answers'/(cid+'.json');answer=read(ap);displayed=answer['response'];payload=payloads[cid]
        path=out/'judgments'/(cid+'.json')
        if path.exists():
            old=read(path)
            if old.get('error') or old.get('judge_protocol_sha256')!=psha or old.get('answer_file_sha256')!=file_sha(ap):
                raise ValueError('LOCAL_JUDGE_CHECKPOINT_REQUIRES_REVIEW')
            continue
        r=dict(case_id=cid,answer_sha256=value_sha(displayed),answer_file_sha256=file_sha(ap),judge_contract=BODY_QUOTE_CONTRACT,
            judge_driver_profile=PROFILE,judge_protocol_sha256=psha,input_payload=payload,input_sha256=value_sha(payload),
            receipt=None,model_called=False,human_approved=False,independent_model=False,error=None)
        began=time.monotonic()
        try:
            if displayed.get('paragraphs'):
                r['model_called']=True
                raw,receipt=client.complete(compact.COMPACT_REQUEST_SYSTEM,payload,compact.compact_schema(payload),phase='answer_judgment',max_tokens=768)
                judgment,proof=compact.expand_compact(raw,payload,displayed)
                r.update(raw_judgment=raw,receipt=receipt,compact_expansion_proof=proof)
            else:judgment=compact.empty_judgment(payload,displayed)
            r.update(judgment=judgment,judge_integrity_hold=judgment['judge_integrity_hold'])
        except Exception as error:
            r.update(judgment=None,error=dict(type=type(error).__name__,code='LOCAL_JUDGE_FAILED'))
            if getattr(error,'receipt',None):r['receipt']=error.receipt
        r['seconds']=round(time.monotonic()-began,3);write(path,r);count+=1
        write(out/'progress.json',dict(phase='judgments',completed=len(list((out/'judgments').glob('*.json'))),total=960,last_case=cid))
        print(json.dumps(dict(phase='judgments',completed=len(list((out/'judgments').glob('*.json'))),case_id=cid,error=r['error'])),flush=True)
        if r['error']:raise RuntimeError('LOCAL_JUDGE_TRANSPORT_STOPPED_WITH_CHECKPOINT')
        if limit and count>=limit:break
    verify_imports(out)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--phase',choices=['prepare','answers','judge','all'],required=True)
    p.add_argument('--out',type=Path,default=OUTPUT);p.add_argument('--limit',type=int);a=p.parse_args()
    if a.out.resolve()!=OUTPUT.resolve():raise ValueError('EXACT_LOCAL_CONTINUATION_OUTPUT_REQUIRED')
    enforce_local_only();prepare(a.out)
    if a.phase=='prepare':return
    client=LowMemoryOllamaClient(receipts=a.out/'receipts')
    if a.phase in {'answers','all'}:generate(a.out,client,a.limit)
    if a.phase in {'judge','all'}:judge(a.out,client,a.limit)
    if a.phase=='all' and a.limit is None:
        from verify_hr_ollama_continuation import audit
        result=audit(a.out);write(a.out/'verification/final.json',result);write(a.out/'summary.json',result)
        from hr_ollama_preservation import verify
        preservation=verify(read(LOCAL/'preservation-before.json'));write(a.out/'verification/original-preservation-final.json',preservation)
        from report_hr_ollama_continuation import build
        build(a.out)
        if not result.get('passed') or not result.get('full_960_complete') or not preservation.get('passed'):
            raise RuntimeError('LOCAL_CONTINUATION_FINAL_VERIFICATION_NOT_PASSED')


if __name__=='__main__':main()

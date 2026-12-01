"""Continue frozen HR answers with the authorized API, preserving local results."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time

REPO=Path(__file__).resolve().parents[1]
WORKSPACE=REPO.parent
LOCAL=WORKSPACE/'outputs/klink_hr_ollama_20261111'
OLD_RUN=LOCAL/'evaluation/local-v1'
OUTPUT=WORKSPACE/'outputs/klink_hr_api_20261113'
GOLD=WORKSPACE/'outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl'
QUESTIONS=LOCAL/'golden/generation-questions.jsonl'
SOURCE=LOCAL/'data/active-sources.jsonl'
MAPPING=LOCAL/'golden/current-case-coverage-final.jsonl'
ADDITIONS=LOCAL/'golden/essential-condition-checks.jsonl'
MAX_OUTPUT=8192
PROFILE='openai-verbose-body-quotes-v1'
sys.path.insert(0,str(REPO));sys.path.insert(0,str(REPO/'scripts'))
import run_ollama_hr_960 as base
from server.hr_judge_contract import BODY_QUOTE_CONTRACT,apply_answer_quote_checks

read=base.read
rows=base.rows
file_sha=base.file_sha
value_sha=base.value_sha


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temporary.replace(path)


def freeze(path,value):
    if path.exists():
        if read(path)!=value:raise ValueError('FROZEN_API_ARTIFACT_CHANGED:'+path.name)
    else:write(path,value)


def copy_exact(source,target):
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        if file_sha(source)!=file_sha(target):raise ValueError('IMPORTED_FILE_CHANGED:'+target.name)
    else:
        with target.open('xb') as stream:stream.write(source.read_bytes())


def checked_hashes(mapping):
    for name,expected in mapping.items():
        path=Path(name).resolve()
        if not path.is_relative_to(WORKSPACE.resolve()) or file_sha(path)!=expected:
            raise ValueError('FROZEN_INPUT_CHANGED:'+path.name)


def verify_imports(out):
    manifest=read(out/'imports.json')
    checked_hashes(manifest['frozen_inputs'])
    for relative,expected in manifest['prior_local_answer_files'].items():
        path=(OLD_RUN/relative).resolve()
        if not path.is_relative_to(OLD_RUN.resolve()) or file_sha(path)!=expected:
            raise ValueError('PRESERVED_LOCAL_ANSWER_CHANGED')
    for relative,expected in manifest['copied_files'].items():
        path=(out/relative).resolve()
        if not path.is_relative_to(out.resolve()) or file_sha(path)!=expected:
            raise ValueError('IMPORTED_API_BASELINE_CHANGED')
    return manifest


def generation_protocol(out,model=None):
    manifest=read(out/'imports.json')
    model=model or manifest['model']
    original=read(out/'imported-local/generation-protocol.json')
    return dict(schema='klink.hr.api-generation.v1',model=model,provider='openai',
        endpoint='https://api.openai.com/v1/responses',reasoning_effort='low',max_output_tokens=MAX_OUTPUT,
        questions=960,questions_path=str(QUESTIONS),questions_sha256=file_sha(QUESTIONS),
        source_manifest=original['source_manifest'],runtime_sources_sha256=file_sha(out/'runtime-sources.json'),
        retrieval_sha256=file_sha(out/'retrieval.json'),imports_sha256=file_sha(out/'imports.json'),
        imported_local_generation_protocol_sha256=file_sha(out/'imported-local/generation-protocol.json'),
        imported_successful_answers=601,remaining_generation_cases=359,
        retrieval=original['retrieval'],previous_openai_intent_stage_evaluated=False,
        new_document_embeddings=0,new_query_embeddings=0,generation_input_contains_gold_answers=False,
        generation_input_contains_rubrics=False,source_text_truncated=False,
        runtime_sha256=file_sha(REPO/'server/hr_ollama.py'),
        api_transport_sha256=file_sha(REPO/'server/hr_openai_evaluation.py'),
        runner_sha256=file_sha(Path(__file__)),
        source_guard_sha256=file_sha(REPO/'server/hr_answer.py'),
        authorization='USER_SELECTED_EXISTING_OPENAI_API_AFTER_LOCAL_MEMORY_FAILURE',
        human_approved=False,ktcs_applicable=False,external_database_writes=0,supabase_ingestion='HOLD')


def judge_protocol(out,model=None):
    model=model or read(out/'generation-protocol.json')['model']
    cases=rows(GOLD);additions=defaultdict(list)
    for row in rows(ADDITIONS):additions[row['case_id']].append(row)
    variants={case['case_id']:value_sha(base.judge_schema(len(case['answer_rubric']['required_points']),
        len(case['answer_rubric']['must_not_claim']),len(additions[case['case_id']]))) for case in cases}
    return dict(schema='klink.hr.api-judge.v1',judge_driver_profile=PROFILE,provider='openai',model=model,
        endpoint='https://api.openai.com/v1/responses',reasoning_effort='low',max_output_tokens=MAX_OUTPUT,
        gold_path=str(GOLD),gold_sha256=file_sha(GOLD),generation_protocol_sha256=file_sha(out/'generation-protocol.json'),
        coverage_mapping_path=str(MAPPING),coverage_mapping_sha256=file_sha(MAPPING),
        additions_path=str(ADDITIONS),additions_sha256=file_sha(ADDITIONS),
        golden_freeze_manifest_sha256=file_sha(LOCAL/'golden/golden-freeze-manifest.json'),
        source_sha256=file_sha(SOURCE),runtime_sources_sha256=file_sha(out/'runtime-sources.json'),
        judge_instructions_sha256=value_sha(base.JUDGE_REQUEST_SYSTEM),
        judge_schema_builder_sha256=file_sha(REPO/'scripts/run_ollama_hr_960.py'),
        judge_schema_variants_sha256=value_sha(variants),judge_contract=BODY_QUOTE_CONTRACT,
        judge_contract_code_sha256=file_sha(REPO/'server/hr_judge_contract.py'),
        api_transport_sha256=file_sha(REPO/'server/hr_openai_evaluation.py'),runner_sha256=file_sha(Path(__file__)),
        source_based=True,independent_model=False,human_approved=False,ktcs_applicable=False,
        criteria='preserved_original_required_points_and_prohibitions',
        augmented_drafts_scored_as_separate_review_only=True,candidate_citation_quotes_included=False,
        original_required_points=1842,original_prohibitions=2880,separate_supplemental_conditions=130,
        external_database_writes=0,supabase_ingestion='HOLD')


def prepare(out,model):
    original=read(OLD_RUN/'generation-protocol.json')
    gold_freeze=read(LOCAL/'golden/golden-freeze-manifest.json')
    if (file_sha(GOLD)!=gold_freeze['baseline_original_file_sha256'] or
        file_sha(QUESTIONS)!=original['questions_sha256'] or
        file_sha(SOURCE)!=original['source_manifest']['source_sha256']):
        raise ValueError('ORIGINAL_SOURCE_QUESTION_OR_GOLD_IDENTITY_CHANGED')
    questions=rows(QUESTIONS)
    if len(questions)!=960 or len({row['case_id'] for row in questions})!=960 or any(set(row)!={'case_id','question'} for row in questions):
        raise ValueError('EXACT_960_QUESTION_ONLY_INPUTS_REQUIRED')
    if (out/'imports.json').exists():
        verify_imports(out)
        freeze(out/'generation-protocol.json',generation_protocol(out,model));return
    for field,relative in [('runtime_sha256','server/hr_ollama.py'),('transport_sha256','server/ollama_local.py'),
                           ('runner_sha256','scripts/run_ollama_hr_960.py')]:
        if original[field]!=file_sha(REPO/relative):raise ValueError('ORIGINAL_GENERATION_CODE_CHANGED')
    ready=read(LOCAL/'data/ready-for-evaluation.json')
    if (ready['state']!='FROZEN_FOR_960' or ready['manifest_sha256']!=file_sha(LOCAL/'data/manifest.json')
            or ready['active_sources_sha256']!=file_sha(SOURCE)):raise ValueError('FROZEN_SOURCES_NOT_READY')
    frozen_inputs={str(path):file_sha(path) for path in [GOLD,QUESTIONS,SOURCE,MAPPING,ADDITIONS,
        LOCAL/'data/manifest.json',LOCAL/'data/ready-for-evaluation.json',LOCAL/'golden/golden-freeze-manifest.json',
        OLD_RUN/'generation-protocol.json',OLD_RUN/'retrieval.json',OLD_RUN/'runtime-sources.json']}
    for folder,manifest_name,key in [(LOCAL/'data','manifest.json','package_files'),
                                     (LOCAL/'golden','golden-freeze-manifest.json','files')]:
        manifest=read(folder/manifest_name)
        for relative,expected in manifest[key].items():
            path=(folder/relative).resolve()
            if not path.is_relative_to(folder.resolve()) or file_sha(path)!=expected:raise ValueError('SOURCE_OR_GOLD_FREEZE_CHANGED')
            frozen_inputs[str(path)]=expected
    preserved=read(LOCAL/'verification/host-restart-recovery-20261113-130638/observation.json')['saved_answer_files']
    if len(preserved)!=601:raise ValueError('EXACT_601_LOCAL_SUCCESSES_REQUIRED')
    successful={};copied={};local_receipts={}
    prior={p.relative_to(OLD_RUN).as_posix():file_sha(p) for p in (OLD_RUN/'answers').glob('*.json')}
    for cid,expected in preserved.items():
        source=OLD_RUN/'answers'/(cid+'.json');row=read(source)
        if file_sha(source)!=expected or row.get('error') or row['response']['status'] not in {'answered','needs_review'}:
            raise ValueError('ORIGINAL_LOCAL_SUCCESS_CHANGED')
        destination=out/'answers'/source.name;copy_exact(source,destination)
        copied[destination.relative_to(out).as_posix()]=expected
        successful[cid]=dict(source_path=str(source),sha256=expected)
    for source in sorted((OLD_RUN/'receipts').glob('*.json')):
        destination=out/'imported-local/receipts'/source.name;copy_exact(source,destination)
        copied[destination.relative_to(out).as_posix()]=file_sha(source)
        local_receipts[source.stem]=dict(source_path=str(source),sha256=file_sha(source))
    for source,destination in [(OLD_RUN/'generation-protocol.json',out/'imported-local/generation-protocol.json'),
        (OLD_RUN/'runtime-sources.json',out/'runtime-sources.json'),(OLD_RUN/'retrieval.json',out/'retrieval.json')]:
        copy_exact(source,destination);copied[destination.relative_to(out).as_posix()]=file_sha(source)
    manifest=dict(schema='klink.hr.api-imports.v1',model=model,source_run=str(OLD_RUN),
        successful_cases=successful,imported_case_ids=sorted(successful),local_receipts=local_receipts,
        frozen_inputs=frozen_inputs,prior_local_answer_files=prior,copied_files=copied,
        original_successful_answers=601,remaining_answers=359,all_evaluation_cases=960,
        human_approved=False,ktcs_applicable=False,supabase_ingestion='HOLD')
    freeze(out/'imports.json',manifest)
    freeze(out/'generation-protocol.json',generation_protocol(out,model))
    verify_imports(out)


def guard_started(out):
    for path in (out/'receipts').glob('*.json'):
        if read(path).get('status')=='request_started':raise ValueError('UNKNOWN_API_REQUEST_MUST_NOT_BE_DUPLICATED')


def make_runtime(out,client):
    from server import hr_evidence
    from server.hr_ollama import HRRuntime,configure
    configure()
    source_rows=read(out/'runtime-sources.json');lookup={s['id']:s for s in source_rows}
    questions={r['case_id']:r for r in rows(QUESTIONS)}
    retrieval=read(out/'retrieval.json');cache={}
    if len(questions)!=960 or len(retrieval)!=960 or len(lookup)!=561:raise ValueError('FROZEN_RUNTIME_SCOPE_INVALID')
    for row in retrieval:
        case=questions[row['case_id']]
        if row['question_sha256']!=hashlib.sha256(case['question'].encode()).hexdigest():raise ValueError('RETRIEVAL_QUESTION_CHANGED')
        cache[case['question']]=[lookup[identity] for identity in row['top5']]
    hr_evidence.corpus=lambda:(source_rows,[],Counter(),[],0)
    hr_evidence.search=lambda question,limit=5,**kwargs:cache[question][:limit]
    class Adapter:
        model=client.model
        model_digest=None
        case_id=None
        payload=None
        schema=None
        def complete(self,system,payload,schema,*,phase,max_tokens):
            self.payload=payload;self.schema=schema
            value,receipt=client.complete(system,payload,schema,phase=phase,max_tokens=MAX_OUTPUT,case_id=self.case_id)
            return value,{k:v for k,v in receipt.items() if k not in {'request','response_text','raw_response'}}
    adapter=Adapter();runtime=HRRuntime.__new__(HRRuntime);runtime.client=adapter
    return runtime,adapter,retrieval


def generate(out,client,limit=None):
    prepare(out,client.model);guard_started(out)
    manifest=verify_imports(out);imported=set(manifest['successful_cases'])
    runtime,adapter,retrieval=make_runtime(out,client)
    top={row['case_id']:tuple(row['top5']) for row in retrieval}
    cases=sorted(rows(QUESTIONS),key=lambda case:(top[case['case_id']],case['case_id']))
    protocol_sha=file_sha(out/'generation-protocol.json');executed=0
    for case in cases:
        cid=case['case_id'];path=out/'answers'/(cid+'.json')
        if cid in imported:continue
        if path.exists():
            prior=read(path)
            if (prior.get('protocol_sha256')!=protocol_sha or prior.get('question')!=case['question']
                or prior.get('response_sha256')!=value_sha(prior.get('response')) or prior.get('error')):
                raise ValueError('API_ANSWER_CHECKPOINT_REQUIRES_REVIEW:'+cid)
            continue
        adapter.case_id=cid;adapter.payload=None;adapter.schema=None
        previous=(client.last_receipt or {}).get('id');began=time.monotonic()
        record=dict(case_id=cid,question=case['question'],question_sha256=hashlib.sha256(case['question'].encode()).hexdigest(),
            protocol_sha256=protocol_sha,generation_origin='openai',error=None,human_approved=False)
        try:
            response=runtime.answer(case['question'])
            response.pop('model_digest',None)
            response.update(provider='openai',model=client.model)
            if response.get('answer_method'):response['answer_method']='OPENAI_SOURCE_SPAN_DRAFT_WITH_EXISTING_CODE_GUARDS'
            if response.get('validation')=='LOCAL_DRAFT_CODE_CHECKED_NOT_HUMAN_APPROVAL':
                response['validation']='API_DRAFT_CODE_CHECKED_NOT_HUMAN_APPROVAL'
            if response.get('validation')=='LOCAL_PROVIDER_OR_SCHEMA_ERROR':
                response['validation']='API_PROVIDER_OR_SCHEMA_ERROR'
            record['response']=response
        except Exception as error:
            record.update(error=dict(type=type(error).__name__,code=getattr(error,'code','API_EXECUTION_ERROR')),
                response=dict(status='execution_error',paragraphs=[],sources=[],missing_information=['API 실행 실패'],
                    human_approved=False,ktcs_applicable=False,employee_data_sent=False,provider_calls=[],provider='openai',model=client.model))
        latest=client.last_receipt
        fresh=latest if latest and latest.get('id')!=previous else None
        if fresh:
            safe={k:v for k,v in fresh.items() if k not in {'response_text','raw_response','request'}}
            calls=record['response'].setdefault('provider_calls',[])
            if fresh['id'] not in {call.get('id') for call in calls}:calls.append(safe)
            record['response']['model_reported']=fresh.get('model_reported')
        record.update(provider_receipt_ids=[fresh['id']] if fresh else [],model_called=bool(fresh),
            input_payload=adapter.payload,input_sha256=value_sha(adapter.payload) if adapter.payload is not None else None,
            schema_sha256=value_sha(adapter.schema) if adapter.schema is not None else None,
            response_sha256=value_sha(record['response']),seconds=round(time.monotonic()-began,3))
        write(path,record);executed+=1
        write(out/'progress.json',dict(phase='answers',completed=len(list((out/'answers').glob('*.json'))),total=960,last_case=cid))
        print(json.dumps(dict(phase='answers',case_id=cid,completed=len(list((out/'answers').glob('*.json'))),error=record['error'])),flush=True)
        if record['error']:raise RuntimeError('API_ANSWER_FAILED_CHECKPOINT_SAVED')
        if limit and executed>=limit:break
    verify_imports(out)


def judge(out,client,limit=None):
    guard_started(out);verify_imports(out)
    cases=rows(GOLD)
    if {p.stem for p in (out/'answers').glob('*.json')}!={case['case_id'] for case in cases}:
        raise ValueError('ALL_960_ANSWERS_REQUIRED_BEFORE_API_JUDGE')
    if sum(len(c['answer_rubric']['required_points']) for c in cases)!=1842 or sum(len(c['answer_rubric']['must_not_claim']) for c in cases)!=2880:
        raise ValueError('ORIGINAL_GOLD_FIELDS_CHANGED')
    freeze(out/'judge-protocol.json',judge_protocol(out,client.model));protocol_sha=file_sha(out/'judge-protocol.json')
    source_rows=read(out/'runtime-sources.json')
    by_id={s['id']:{**s,'document_title':s['title'],'heading_path':s['section']} for s in source_rows}
    mapping={r['case_id']:r for r in rows(MAPPING)};additions=defaultdict(list)
    for row in rows(ADDITIONS):additions[row['case_id']].append(row)
    if sum(map(len,additions.values()))!=130:raise ValueError('FROZEN_130_SUPPLEMENTS_REQUIRED')
    executed=0
    for case in cases:
        cid=case['case_id'];ap=out/'answers'/(cid+'.json');answer=read(ap);displayed=answer['response']
        if answer.get('error'):raise ValueError('FAILED_ANSWER_CANNOT_BE_SCORED_AS_COMPLETE')
        payload=base.build_judge_payload(case,displayed,mapping[cid]['mapped_unit_ids'],by_id,additions[cid])
        path=out/'judgments'/(cid+'.json')
        if path.exists():
            prior=read(path)
            if (prior.get('judge_protocol_sha256')!=protocol_sha or prior.get('answer_file_sha256')!=file_sha(ap)
                or prior.get('input_payload')!=payload or prior.get('error')):raise ValueError('API_JUDGE_CHECKPOINT_REQUIRES_REVIEW')
            continue
        pcount=len(payload['required_points']);fcount=len(payload['must_not_claim']);acount=len(additions[cid])
        schema=base.judge_schema(pcount,fcount,acount)
        record=dict(case_id=cid,answer_sha256=value_sha(displayed),answer_file_sha256=file_sha(ap),judge_contract=BODY_QUOTE_CONTRACT,
            judge_driver_profile=PROFILE,judge_protocol_sha256=protocol_sha,input_payload=payload,input_sha256=value_sha(payload),
            schema_sha256=value_sha(schema),human_approved=False,independent_model=False,receipt=None,model_called=False,error=None)
        began=time.monotonic()
        try:
            if displayed.get('paragraphs'):
                record['model_called']=True
                raw,receipt=client.complete(base.JUDGE_REQUEST_SYSTEM,payload,schema,phase='answer_judgment',max_tokens=MAX_OUTPUT,case_id=cid)
                record.update(raw_judgment=raw,receipt=receipt)
                judgment=base.normalize_judgment(raw,pcount,fcount,acount)
                judgment=apply_answer_quote_checks(judgment,displayed)
            else:
                from run_ollama_hr_compact_judge import empty_judgment
                judgment=empty_judgment(payload,displayed)
            record.update(judgment=judgment,judge_integrity_hold=judgment['judge_integrity_hold'])
        except Exception as error:
            record.update(judgment=None,error=dict(type=type(error).__name__,code=getattr(error,'code','API_JUDGE_ERROR')))
            if getattr(error,'receipt',None):record['receipt']=error.receipt
        record['seconds']=round(time.monotonic()-began,3);write(path,record);executed+=1
        write(out/'progress.json',dict(phase='judgments',completed=len(list((out/'judgments').glob('*.json'))),total=960,last_case=cid))
        print(json.dumps(dict(phase='judgments',case_id=cid,completed=len(list((out/'judgments').glob('*.json'))),error=record['error'])),flush=True)
        if record['error']:raise RuntimeError('API_JUDGE_FAILED_CHECKPOINT_SAVED')
        if limit and executed>=limit:break
    verify_imports(out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase',choices=['prepare','answers','judge','all'],required=True)
    parser.add_argument('--out',type=Path,default=OUTPUT)
    parser.add_argument('--limit',type=int)
    args=parser.parse_args()
    if args.out.resolve()!=OUTPUT.resolve():raise ValueError('API_OUTPUT_MUST_BE_THE_SEPARATE_KTCS_TASK_DIRECTORY')
    if args.limit is not None and args.limit<=0:raise ValueError('POSITIVE_LIMIT_REQUIRED')
    from server.hr_openai_evaluation import OpenAIClient
    client=OpenAIClient(receipts=args.out/'receipts')
    prepare(args.out,client.model)
    if args.phase in {'answers','all'}:generate(args.out,client,args.limit)
    if args.phase in {'judge','all'}:judge(args.out,client,args.limit)
    if args.phase=='all' and args.limit is None:
        from verify_hr_api_run import audit
        result=audit(args.out);write(args.out/'verification/final.json',result);write(args.out/'summary.json',result)
        from hr_ollama_preservation import verify as preservation_verify
        preservation=preservation_verify(read(LOCAL/'preservation-before.json'))
        write(args.out/'verification/original-preservation-final.json',preservation)
        from report_hr_api_run import build
        build(args.out)
        if not result.get('passed') or not result.get('full_960_complete') or not preservation.get('passed'):
            raise RuntimeError('API_FULL_EVALUATION_VERIFICATION_NOT_PASSED')


if __name__=='__main__':main()

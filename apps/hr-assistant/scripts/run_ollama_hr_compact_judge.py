"""Separate compact-output judge; frozen generation and scoring stay unchanged.

Import and preflight never construct a model client. Only pilot/judge may call
the pinned local provider, after all 960 actual answers and frozen inputs exist.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_ollama_hr_960 as base
from server.hr_judge_contract import (BODY_QUOTE_CONTRACT, MAX_ANSWER_QUOTE,
    apply_answer_quote_checks, displayed_body_only, contains_citation_text)
from server.ollama_local import (OUTPUT, MODEL, DIGEST, BASE, SERVING_PROFILE,
    TOKENIZER_SHA256, OllamaClient, enforce_local_only, write_json)

PROFILE = 'compact-body-refs-v1'
COMPACT_MAX_OUTPUT_TOKENS = 768
CONTEXT = 16384
REASONS = {'S': '표시 본문에 해당 기준의 내용이 있음', 'M': '표시 본문에 필요한 내용 또는 조건이 부족함',
    'E': '원문이 해당 주장을 뒷받침하지 않음', 'Q': '원문 또는 기준의 확인이 필요함',
    'N': '표시 본문에서 금지 주장을 하지 않음', 'V': '표시 본문에 금지 주장이 있음'}
# Remove only instructions prescribing the former verbose output representation.
_SEMANTIC_LINES = [line.replace('이며 answer_quote는 빈 문자열이다.', '이다.') for line in base.JUDGE_SYSTEM.splitlines()
    if not line.startswith(('각 point_checks와 addition_checks에는 answer_quote',
        'answer_quote는 하나의', 'unsupported_claims에는', '각 reason은'))]
COMPACT_REQUEST_SYSTEM = '\n'.join(_SEMANTIC_LINES) + """
출력은 공백 없는 압축 JSON만 반환한다. 긴 이유나 본문 문자열을 재생성하지 않는다.
키 v는 verdict, p는 원래 point_checks, f는 must_not_claim_checks, a는 별도 addition_checks다.
p/a의 r은 met/not_met, b는 body_catalog의 B번호 또는 NONE, c는 S(충족)/M(누락)/E(무근거)/Q(불확실)다.
met은 모든 원래 조건을 실제 표시 본문이 충족할 때만 사용하고 b는 그 내용을 담은 구간을 고른다. not_met이면 b=NONE이다.
f의 v는 violated, b는 실제 금지 주장을 담은 본문구간 또는 NONE, c는 N(금지주장없음)/V(금지위반)/Q(불확실)다.
fs=factual_support, cp=conditions_preserved, ws=wrong_scope_or_company, rv=rubric_valid이다.
u는 실제 무근거 주장이 있는 body_catalog B번호 배열이다. 해당 주장이 없으면 빈 배열이다.
body_catalog는 실제 표시 문단의 연속 구간만 가리킨다. 원문이나 인용문이 답변 본문을 대신하지 않는다.
본문의 필수조건 일부만 충족하면 not_met이다. 추가조건은 a에서만 별도로 판정하고 원래 p/f를 삭제·완화하지 않는다.
COMPLETE는 모든 p와 관련 조건이 충족되고 금지위반·무근거·범위오류가 없을 때만 가능하다.
이 자동 평가는 사람의 독립 승인이 아니다.
"""


def _occurrences(quote, bodies):
    found = []
    for index, body in enumerate(bodies):
        start = 0
        while True:
            offset = body.find(quote, start)
            if offset < 0:
                break
            found.append((index, offset))
            start = offset + 1
    return found


def body_catalog(displayed):
    """No synthesized evidence: unique <=240-character contiguous body spans."""
    bodies = [p.get('text', '') for p in displayed.get('paragraphs', [])]
    result = []
    for index, text in enumerate(bodies):
        for start in range(0, len(text), MAX_ANSWER_QUOTE):
            quote = text[start:start + MAX_ANSWER_QUOTE]
            if quote.strip() and _occurrences(quote, bodies) == [(index, start)]:
                result.append(dict(id='B' + str(len(result)), paragraph_index=index,
                    start=start, end=start + len(quote), prefix=quote[:24]))
    return result


def build_payload(case, displayed, mapped_ids, by_id, additions):
    payload = base.build_judge_payload(case, displayed, mapped_ids, by_id, additions)
    payload['body_catalog'] = body_catalog(displayed)
    return payload


build_compact_payload = build_payload


def compact_schema(payload):
    refs = [row['id'] for row in payload['body_catalog']]
    def slots(count, prefix, prohibition=False):
        properties = {'b': dict(type='string', enum=['NONE'] + refs),
            'c': dict(type='string', enum=list('NVQ' if prohibition else 'SMEQ'))}
        properties['v' if prohibition else 'r'] = (dict(type='boolean') if prohibition
            else dict(type='string', enum=['met', 'not_met']))
        item = dict(type='object', properties=properties, required=list(properties), additionalProperties=False)
        values = {prefix + str(i): item for i in range(count)}
        return dict(type='object', properties=values, required=list(values), additionalProperties=False)
    properties = dict(v=dict(type='string', enum=['COMPLETE', 'INCOMPLETE', 'INCORRECT', 'UNVERIFIABLE']),
        p=slots(len(payload['required_points']), 'p'),
        f=slots(len(payload['must_not_claim']), 'f', True),
        a=slots(len(payload['supplemental_condition_drafts']), 'a'),
        fs=dict(type='boolean'), cp=dict(type='boolean'), ws=dict(type='boolean'), rv=dict(type='boolean'),
        u=(dict(type='array', items=dict(type='string', enum=refs), uniqueItems=True, maxItems=len(refs))
            if refs else dict(type='array', const=[], maxItems=0)))
    return dict(type='object', properties=properties, required=list(properties), additionalProperties=False)


def output_bound(payload, tokenizer):
    """Exact pinned count plus conservative canonical-ASCII byte/BPE bound.

    The canonical JSON has no unbounded free text. Bytes bound BPE primitive
    symbols; merges cannot increase that bound. Arbitrary JSON whitespace is
    not schema-bounded, so minified output is instructed and pilot completion
    remains a separate mandatory gate.
    """
    refs = [r['id'] for r in payload['body_catalog']]
    longest = max(['NONE'] + refs, key=len)
    raw = dict(v='UNVERIFIABLE', p={f'p{i}': dict(r='not_met', b=longest, c='M') for i in range(len(payload['required_points']))},
        f={f'f{i}': dict(v=False, b=longest, c='N') for i in range(len(payload['must_not_claim']))},
        a={f'a{i}': dict(r='not_met', b=longest, c='M') for i in range(len(payload['supplemental_condition_drafts']))},
        fs=False, cp=False, ws=False, rv=False, u=refs)
    text = base.canonical(raw)
    if not text.isascii():
        raise ValueError('COMPACT_OUTPUT_MUST_BE_FINITE_ASCII')
    primitive_width = max(len(tokenizer.encode(char, add_special_tokens=False).ids) for char in set(text))
    upper_bound = len(text.encode('ascii')) * primitive_width
    return dict(canonical_ascii_byte_upper_bound=len(text.encode('ascii')),
        ascii_primitive_token_width_max=primitive_width, canonical_token_upper_bound=upper_bound,
        exact_pinned_tokenizer_count_of_max_length_canonical_output=len(tokenizer.encode(text, add_special_tokens=False).ids),
        max_output_tokens=COMPACT_MAX_OUTPUT_TOKENS,
        within_budget=upper_bound <= COMPACT_MAX_OUTPUT_TOKENS,
        method='canonical_ASCII_byte_BPE_upper_bound_plus_exact_pinned_count',
        arbitrary_JSON_whitespace_not_bounded=True, semantic_correctness_guaranteed=False)


def expand_compact(raw, payload, displayed):
    from jsonschema import Draft202012Validator
    Draft202012Validator(compact_schema(payload)).validate(raw)
    if payload['body_catalog'] != body_catalog(displayed):
        raise ValueError('BODY_CATALOG_DIFFERS_FROM_DISPLAYED_BODY')
    refs = {r['id']: r for r in payload['body_catalog']}
    issues = []
    def issue(group, index, code):
        issues.append(dict(group=group, index=index, code=code))
    def quote(ref):
        if ref not in refs:
            return ''
        row = refs[ref]
        return displayed['paragraphs'][row['paragraph_index']]['text'][row['start']:row['end']]
    groups = {}
    for key, name, index_key in [('p', 'point_checks', 'point_index'), ('a', 'addition_checks', 'addition_index')]:
        values = []
        for i in range(len(raw[key])):
            row = raw[key][key + str(i)]
            if row['r'] == 'met' and (row['b'] == 'NONE' or row['c'] != 'S'):
                issue(name, i, 'COMPACT_MET_SUPPORT_CONFLICT')
            if row['r'] == 'not_met' and row['c'] == 'S':
                issue(name, i, 'COMPACT_NOT_MET_REASON_CONFLICT')
            values.append({index_key: i, 'result': row['r'], 'reason': REASONS[row['c']],
                'answer_quote': quote(row['b']), 'compact_body_ref': row['b'], 'compact_reason_code': row['c']})
        groups[name] = values
    forbidden = []
    for i in range(len(raw['f'])):
        row = raw['f']['f' + str(i)]
        if row['v'] and (row['b'] == 'NONE' or row['c'] != 'V'):
            issue('must_not_claim_checks', i, 'COMPACT_VIOLATION_SUPPORT_CONFLICT')
        if not row['v'] and row['c'] == 'V':
            issue('must_not_claim_checks', i, 'COMPACT_NO_VIOLATION_REASON_CONFLICT')
        forbidden.append(dict(constraint_index=i, violated=row['v'], reason=REASONS[row['c']],
            answer_quote=quote(row['b']), compact_body_ref=row['b'], compact_reason_code=row['c']))
    judgment = dict(verdict=raw['v'], **groups, must_not_claim_checks=forbidden,
        factual_support=raw['fs'], conditions_preserved=raw['cp'], wrong_scope_or_company=raw['ws'],
        rubric_valid=raw['rv'], unsupported_claims=[quote(r) for r in raw['u']],
        rationale='고정 코드·실제 표시 본문 구간으로 확장한 로컬 자동판정; 독립 사람 승인 아님')
    if raw['fs'] and raw['u']:
        issue('flags', None, 'COMPACT_FACTUAL_SUPPORT_WITH_UNSUPPORTED_BODY')
    if raw['v'] == 'COMPLETE' and any(row['c'] == 'Q' for row in raw['f'].values()):
        issue('flags', None, 'COMPACT_COMPLETE_WITH_UNCERTAIN_ORIGINAL_PROHIBITION')
    if raw['v'] == 'COMPLETE' and (any(r['result'] != 'met' for r in groups['point_checks'])
            or any(r['violated'] for r in forbidden) or not raw['fs'] or not raw['cp'] or raw['ws'] or not raw['rv'] or raw['u']):
        issue('flags', None, 'COMPACT_COMPLETE_FLAGS_CONFLICT')
    judgment = apply_answer_quote_checks(judgment, displayed)
    judgment['judge_integrity_issues'] += issues
    judgment['judge_integrity_hold'] = bool(judgment['judge_integrity_issues'])
    proof = dict(profile=PROFILE, raw_sha256=base.value_sha(raw), catalog_sha256=base.value_sha(payload['body_catalog']),
        displayed_body_sha256=base.value_sha(displayed_body_only(displayed)),
        refs=[dict(row, answer_quote=quote(row['id']), text_sha256=hashlib.sha256(quote(row['id']).encode()).hexdigest()) for row in payload['body_catalog']],
        counts=dict(points=len(raw['p']), forbidden=len(raw['f']), additions=len(raw['a'])),
        normalized_judgment_sha256=base.value_sha(judgment), compact_integrity_issues=issues)
    return judgment, proof


def empty_judgment(payload, displayed):
    judgment = dict(verdict='INCOMPLETE',
        point_checks=[dict(point_index=i, result='not_met', reason='표시 답변 없음', answer_quote='') for i in range(len(payload['required_points']))],
        must_not_claim_checks=[dict(constraint_index=i, violated=False, reason='표시 주장 없음') for i in range(len(payload['must_not_claim']))],
        addition_checks=[dict(addition_index=i, result='not_met', reason='표시 답변 없음', answer_quote='') for i in range(len(payload['supplemental_condition_drafts']))],
        factual_support=False, conditions_preserved=False, wrong_scope_or_company=False, unsupported_claims=[], rubric_valid=False,
        rationale='실제 표시 답변이 없어 완전답변 점수에 포함하지 않음; 보류 적절성은 별도 검토')
    return apply_answer_quote_checks(judgment, displayed)


def verify_compact_record(record, displayed, case, *, expected_payload=None, provider_receipt=None):
    """Pure recomputation; caller also authenticates receipt and frozen sources.

    Callers may supply case['_compact_expected_additions'] with the frozen
    essential-condition records for exact supplement provenance validation.
    """
    errors = []
    payload = record.get('input_payload') or {}
    try:
        if expected_payload is None:
            errors.append('COMPACT_EXPECTED_PAYLOAD_REQUIRED')
        elif payload != expected_payload:
            errors.append('COMPACT_FULL_EXPECTED_PAYLOAD_MISMATCH')
        expected = dict(question=case['question'], required_points=case['answer_rubric']['required_points'],
            must_not_claim=case['answer_rubric']['must_not_claim'], expected_action=case['expected_action'],
            original_evidence=[{k:e.get(k) for k in ('evidence_id','document_title','citation_label','quote')} for e in case['evidence']],
            candidate_displayed=displayed_body_only(displayed), body_catalog=body_catalog(displayed))
        for key, value in expected.items():
            if payload.get(key) != value:
                errors.append('COMPACT_INPUT_' + key.upper() + '_MISMATCH')
        if contains_citation_text(payload.get('candidate_displayed')):
            errors.append('COMPACT_CANDIDATE_CITATION_LEAK')
        if '_compact_expected_additions' in case:
            additions = [dict(addition_index=i, candidate_id=a['candidate_id'], text=a['text'], source_support=a['source_support'], supplement_only=True, human_approved=False) for i,a in enumerate(case['_compact_expected_additions'])]
            if payload.get('supplemental_condition_drafts') != additions:
                errors.append('COMPACT_ADDITIONS_MISMATCH')
        if record.get('answer_sha256') != base.value_sha(displayed) or record.get('input_sha256') != base.value_sha(payload):
            errors.append('COMPACT_CHECKPOINT_HASH_MISMATCH')
        if record.get('judge_driver_profile') != PROFILE:
            errors.append('COMPACT_PROFILE_MISMATCH')
        if displayed.get('paragraphs'):
            if record.get('model_called') is not True:
                errors.append('COMPACT_NONEMPTY_BODY_NOT_MODEL_GRADED')
            if provider_receipt is None:
                errors.append('COMPACT_PRIMARY_RECEIPT_REQUIRED')
            else:
                embedded = record.get('receipt') or {}
                if (not embedded.get('id') or provider_receipt.get('id') != embedded.get('id')
                        or provider_receipt.get('status') != 'completed' or provider_receipt.get('phase') != 'answer_judgment'):
                    errors.append('COMPACT_PRIMARY_RECEIPT_COMPLETION_MISMATCH')
                if any(provider_receipt.get(k) != v for k,v in embedded.items()) or 'response_text' in embedded:
                    errors.append('COMPACT_EMBEDDED_RECEIPT_MISMATCH')
                if record['raw_judgment'] != json.loads(provider_receipt.get('response_text', 'null')):
                    errors.append('COMPACT_RAW_PROVIDER_RECEIPT_MISMATCH')
                prompt = OllamaClient.prompt(COMPACT_REQUEST_SYSTEM, json.dumps(payload, ensure_ascii=False, separators=(',',':')))
                expected_request = hashlib.sha256(prompt.encode()).hexdigest()
                expected_schema = hashlib.sha256(json.dumps(compact_schema(payload), sort_keys=True).encode()).hexdigest()
                if provider_receipt.get('request_sha256') != expected_request or provider_receipt.get('schema_sha256') != expected_schema:
                    errors.append('COMPACT_REQUEST_OR_SCHEMA_HASH_MISMATCH')
            judgment, proof = expand_compact(record['raw_judgment'], payload, displayed)
            if record.get('compact_expansion_proof') != proof:
                errors.append('COMPACT_EXPANSION_PROOF_MISMATCH')
        else:
            if record.get('model_called') is not False or record.get('receipt') is not None:
                errors.append('COMPACT_EMPTY_BODY_MODEL_CALLED')
            judgment = empty_judgment(payload, displayed)
        if record.get('judgment') != judgment or record.get('judge_integrity_hold') != judgment['judge_integrity_hold']:
            errors.append('COMPACT_NORMALIZED_JUDGMENT_MISMATCH')
    except Exception as error:
        errors.append('COMPACT_RECOMPUTATION_' + type(error).__name__)
    return errors


def _checked_files(directory, entries):
    for name, expected in entries.items():
        path = (directory / name).resolve()
        if not path.is_relative_to(directory.resolve()) or base.file_sha(path) != expected:
            raise ValueError('FROZEN_COMPACT_INPUT_CHANGED:' + name)


def load_context(args):
    """All input integrity and exact token accounting, with no model client."""
    from tokenizers import Tokenizer
    cases = base.rows(args.gold)
    ids = [c['case_id'] for c in cases]
    if len(ids) != 960 or len(set(ids)) != 960:
        raise ValueError('EXACTLY_960_UNIQUE_CASES_REQUIRED')
    answer_paths = {p.stem:p for p in (args.out / 'answers').glob('*.json')}
    if set(answer_paths) != set(ids):
        raise ValueError('ALL_960_FINAL_ANSWERS_REQUIRED')
    if sum(len(c['answer_rubric']['required_points']) for c in cases) != 1842 or sum(len(c['answer_rubric']['must_not_claim']) for c in cases) != 2880:
        raise ValueError('ORIGINAL_1842_POINTS_AND_2880_PROHIBITIONS_REQUIRED')
    gold_dir = OUTPUT / 'golden'
    gold_manifest_path = gold_dir / 'golden-freeze-manifest.json'
    gold_manifest = base.read(gold_manifest_path)
    if gold_manifest.get('human_approved') is not False or gold_manifest.get('supabase_ingestion') != 'HOLD':
        raise ValueError('FROZEN_GOLD_APPROVAL_BOUNDARY_CHANGED')
    _checked_files(gold_dir, gold_manifest['files'])
    if base.file_sha(args.gold) != gold_manifest['baseline_original_file_sha256']:
        raise ValueError('ORIGINAL_GOLD_CHANGED')
    mapping, mapping_path = base.evaluation_mapping()
    if mapping_path.name != 'current-case-coverage-final.jsonl' or set(mapping) != set(ids):
        raise ValueError('FINAL_960_COVERAGE_REQUIRED')
    source_path = OUTPUT / 'data/active-sources.jsonl'
    data_manifest_path = source_path.parent / 'manifest.json'
    ready = base.read(source_path.parent / 'ready-for-evaluation.json')
    data_manifest = base.read(data_manifest_path)
    if (ready.get('state') != 'FROZEN_FOR_960' or data_manifest.get('human_approved') is not False
            or data_manifest.get('ktcs_applicable') is not False or data_manifest.get('supabase_ingestion') != 'HOLD'):
        raise ValueError('FROZEN_SOURCE_APPROVAL_BOUNDARY_CHANGED')
    _checked_files(source_path.parent, data_manifest['package_files'])
    for path, expected in data_manifest.get('input_hashes', {}).items():
        if base.file_sha(path) != expected:
            raise ValueError('FROZEN_PROTECTED_SOURCE_OR_INDEX_CHANGED')
    if ready['manifest_sha256'] != base.file_sha(data_manifest_path) or ready['active_sources_sha256'] != base.file_sha(source_path):
        raise ValueError('FROZEN_SOURCE_READY_HASH_MISMATCH')
    active = {s['id']:s for s in base.rows(source_path)}
    protocol_path = args.out / 'generation-protocol.json'
    original = base.read(protocol_path)
    if (original['source_manifest']['source_sha256'] != base.file_sha(source_path)
            or original['source_manifest']['manifest_sha256'] != base.file_sha(data_manifest_path)):
        raise ValueError('GENERATION_SOURCE_IDENTITY_CHANGED')
    for key,path in [('runner_sha256', REPO/'scripts/run_ollama_hr_960.py'), ('transport_sha256',REPO/'server/ollama_local.py'), ('runtime_sha256',REPO/'server/hr_ollama.py')]:
        if original[key] != base.file_sha(path):
            raise ValueError('FROZEN_GENERATION_CODE_CHANGED')
    needed = {sid for m in mapping.values() for sid in m['mapped_unit_ids']}
    canonical_path = REPO.parent / 'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'
    by_id = {r['id']:r for r in base.iter_rows(canonical_path) if r['id'] in needed}
    if needed - set(by_id):
        raise ValueError('CANONICAL_DESIGNATED_SOURCE_MISSING')
    additions_path = gold_dir / 'essential-condition-checks.jsonl'
    additions = defaultdict(list)
    for row in base.rows(additions_path):
        additions[row['case_id']].append(row)
    if sum(map(len, additions.values())) != 130 or set(additions) - set(ids):
        raise ValueError('FROZEN_130_SEPARATE_SUPPLEMENTAL_CONDITIONS_REQUIRED')
    tokenizer_path = OUTPUT / 'runtime/tokenizer/tokenizer.json'
    if base.file_sha(tokenizer_path) != TOKENIZER_SHA256:
        raise ValueError('PINNED_TOKENIZER_CHANGED')
    if base.read(tokenizer_path)['model']['type'] != 'BPE':
        raise ValueError('COMPACT_OUTPUT_BOUND_REQUIRES_PINNED_BYTE_BPE')
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    payloads, answers, details = {}, {}, []
    for case in cases:
        cid = case['case_id']; answer = base.read(answer_paths[cid]); displayed = answer['response']
        if (answer['case_id'] != cid or answer.get('question') != case['question'] or answer['question_sha256'] != hashlib.sha256(case['question'].encode()).hexdigest()
                or answer['protocol_sha256'] != base.file_sha(protocol_path) or answer['response_sha256'] != base.value_sha(displayed)):
            raise ValueError('ANSWER_FROZEN_IDENTITY_MISMATCH:' + cid)
        for source in displayed.get('sources', []):
            current = active.get(source['id'])
            if current is None or any(source.get(k) != current.get(k) for k in ('text','sha256','source_file_sha256','version','title','section','employee_scope','company','human_approved','ktcs_applicable','answer_eligible','review_only')):
                raise ValueError('DISPLAYED_SOURCE_CHANGED:' + cid)
        payload = build_payload(case, displayed, mapping[cid]['mapped_unit_ids'], by_id, additions[cid])
        bound = output_bound(payload, tokenizer)
        prompt = OllamaClient.prompt(COMPACT_REQUEST_SYSTEM, json.dumps(payload, ensure_ascii=False, separators=(',',':')))
        count = len(tokenizer.encode(prompt, add_special_tokens=False).ids) if displayed.get('paragraphs') else 0
        core_payload = {k:v for k,v in payload.items() if k != 'body_catalog'}
        core_text = json.dumps(core_payload, ensure_ascii=False, separators=(',',':'))
        same_system_without_catalog = len(tokenizer.encode(OllamaClient.prompt(COMPACT_REQUEST_SYSTEM, core_text), add_special_tokens=False).ids) if count else 0
        legacy_count = len(tokenizer.encode(OllamaClient.prompt(base.JUDGE_REQUEST_SYSTEM, core_text), add_special_tokens=False).ids) if count else 0
        row = dict(case_id=cid, answer_file_sha256=base.file_sha(answer_paths[cid]), input_sha256=base.value_sha(payload),
            schema_sha256=base.value_sha(compact_schema(payload)), input_tokens=count,
            legacy_input_tokens=legacy_count, input_delta_from_legacy_tokens=count-legacy_count,
            catalog_input_overhead_tokens=count-same_system_without_catalog,
            model_required=bool(displayed.get('paragraphs')), slots=sum(len(payload[k]) for k in ('required_points','must_not_claim','supplemental_condition_drafts')),
            over_context_limit=bool(count and count + COMPACT_MAX_OUTPUT_TOKENS + 32 > CONTEXT), output_bound=bound)
        payloads[cid] = payload; answers[cid] = answer; details.append(row)
    provenance = dict(generation_protocol_sha256=base.file_sha(protocol_path),
        answer_snapshot_sha256=base.value_sha({r['case_id']:r['answer_file_sha256'] for r in details}),
        gold_sha256=base.file_sha(args.gold), frozen_golden_manifest_sha256=base.file_sha(gold_manifest_path),
        coverage_mapping_sha256=base.file_sha(mapping_path), additions_sha256=base.file_sha(additions_path),
        coverage_mapping_path=str(mapping_path.resolve()), additions_path=str(additions_path.resolve()),
        source_sha256=base.file_sha(source_path), data_manifest_sha256=base.file_sha(data_manifest_path),
        runtime_sources_sha256=base.file_sha(args.out/'runtime-sources.json'), tokenizer_sha256=TOKENIZER_SHA256,
        judge_driver_code_sha256=base.file_sha(Path(__file__)), judge_instructions_sha256=base.value_sha(COMPACT_REQUEST_SYSTEM),
        schema_variants_sha256=base.value_sha({r['case_id']:r['schema_sha256'] for r in details}),
        judge_contract_code_sha256=base.file_sha(REPO/'server/hr_judge_contract.py'),
        judge_runner_code_sha256=base.file_sha(REPO/'scripts/run_ollama_hr_960.py'),
        transport_code_sha256=base.file_sha(REPO/'server/ollama_local.py'))
    return dict(cases=cases, answers=answers, payloads=payloads, details=details, provenance=provenance, additions=additions)


def preflight(args, context=None):
    context = context or load_context(args)
    details = context['details']
    failed = [r['case_id'] for r in details if r['over_context_limit'] or not r['output_bound']['within_budget']]
    def percentile(key, percent):
        values = sorted(r[key] for r in details if r['model_required'])
        return values[max(0,(len(values)*percent+99)//100-1)] if values else 0
    packet = dict(summary=dict(state='PASSED' if not failed else 'STOPPED_FULL_INPUT_OR_OUTPUT_BOUND',
        judge_driver_profile=PROFILE, total_cases=960, model_candidates=sum(r['model_required'] for r in details),
        original_required_points=1842, original_prohibitions=2880, supplemental_conditions=130,
        context_tokens=CONTEXT, max_output_tokens=COMPACT_MAX_OUTPUT_TOKENS, failed_case_ids=failed,
        max_input_tokens=max(r['input_tokens'] for r in details),
        input_overhead=dict(max_catalog_tokens=max(r['catalog_input_overhead_tokens'] for r in details),
            total_catalog_tokens=sum(r['catalog_input_overhead_tokens'] for r in details),
            p50_catalog_tokens=percentile('catalog_input_overhead_tokens',50),
            p95_catalog_tokens=percentile('catalog_input_overhead_tokens',95),
            max_delta_from_legacy=max(r['input_delta_from_legacy_tokens'] for r in details),
            p50_delta_from_legacy=percentile('input_delta_from_legacy_tokens',50),
            p95_delta_from_legacy=percentile('input_delta_from_legacy_tokens',95),
            total_delta_from_legacy=sum(r['input_delta_from_legacy_tokens'] for r in details)),
        max_canonical_output_byte_bound=max(r['output_bound']['canonical_ascii_byte_upper_bound'] for r in details),
        actual_model_or_network_calls=0, input_truncated=False, human_approved=False),
        provenance=context['provenance'], cases=details)
    base.freeze(args.out/'compact-judge-preflight.json', packet)
    return packet


def select_pilot(context):
    rows = [r for r in context['details'] if r['model_required']]
    if len(rows) < 3:
        raise ValueError('THREE_NONEMPTY_ACTUAL_ANSWERS_REQUIRED')
    choices = []
    for ordered in [sorted(rows,key=lambda r:(-r['slots'],r['case_id'])),
            sorted(rows,key=lambda r:(-r['input_tokens'],r['case_id'])), sorted(rows,key=lambda r:r['case_id'])]:
        choices.append(next(r['case_id'] for r in ordered if r['case_id'] not in choices))
    return choices


def judge_protocol(args, context):
    return dict(schema='klink-ollama-960-compact-judge-v1', judge_driver_profile=PROFILE,
        judge_driver_path='scripts/run_ollama_hr_compact_judge.py', **context['provenance'],
        gold_path=str(args.gold.resolve()),
        model=MODEL, model_digest=DIGEST, endpoint=BASE, serving_profile=SERVING_PROFILE, num_gpu=0, host_prompt_cache_mib=0,
        context_tokens=CONTEXT, max_output_tokens=COMPACT_MAX_OUTPUT_TOKENS, source_based=True, independent_model=False,
        human_approved=False, openai_api_calls=0, supabase_ingestion='HOLD', judge_contract=BODY_QUOTE_CONTRACT,
        candidate_citation_quotes_included=False, criteria='preserved_original_required_points_and_prohibitions',
        augmented_drafts_scored_as_separate_review_only=True,
        judge_schema='finite_compact_slots_body_refs_expanded_by_application',
        judge_reason_max_characters=80, judge_rationale_max_characters=160, judge_answer_quote_max_characters=240,
        met_point_answer_quotes_checked_against_displayed_body=True, recovery_policy=base.RECOVERY_POLICY)


def _copy_exact(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if base.file_sha(source) != base.file_sha(destination):
            raise ValueError('PILOT_COPY_CHANGED')
    else:
        with destination.open('xb') as stream:
            stream.write(source.read_bytes())


def grade(args, context, selected):
    base.guard_unresolved_local_requests(args.out)
    base.freeze(args.out/'judge-protocol.json', judge_protocol(args, context))
    protocol_sha = base.file_sha(args.out/'judge-protocol.json')
    client = None
    for case in context['cases']:
        cid = case['case_id']
        if cid not in selected:
            continue
        path = args.out/'judgments'/(cid+'.json'); answer = context['answers'][cid]; displayed = answer['response']
        payload = context['payloads'][cid]
        check_case = dict(case, _compact_expected_additions=context['additions'][cid])
        base.guard_interrupted_recovery(args.out, 'judge', cid, path)
        recovery = None
        if path.exists():
            previous = base.read(path)
            if (previous.get('judge_protocol_sha256') != protocol_sha or previous.get('input_payload') != payload
                    or previous.get('input_sha256') != base.value_sha(payload)
                    or previous.get('answer_file_sha256') != base.file_sha(args.out/'answers'/(cid+'.json'))
                    or previous.get('answer_sha256') != base.value_sha(displayed)):
                raise ValueError('COMPACT_RESUME_IDENTITY_MISMATCH')
            recovery = base.prepare_transport_recovery(args, 'judge', cid, path, previous)
            if recovery is None:
                # Preserve semantic/schema/context failures; do not retry or
                # replace them with grades, while other cases may still resume.
                if previous.get('error'):
                    continue
                physical = base.read(args.out/'receipts'/(previous['receipt']['id']+'.json')) if previous.get('receipt') else None
                if verify_compact_record(previous, displayed, check_case, expected_payload=payload, provider_receipt=physical):
                    raise ValueError('COMPACT_INVALID_OR_SEMANTIC_CHECKPOINT_NOT_RETRIED')
                continue
        record = dict(case_id=cid, answer_sha256=base.value_sha(displayed),
            answer_file_sha256=base.file_sha(args.out/'answers'/(cid+'.json')), judge_contract=BODY_QUOTE_CONTRACT,
            judge_driver_profile=PROFILE, judge_protocol_sha256=protocol_sha, input_payload=payload,
            input_sha256=base.value_sha(payload), human_approved=False, independent_model=False, receipt=None, model_called=False)
        if recovery is not None:
            record['transport_recovery'] = recovery
        if displayed.get('paragraphs') and client is None:
            # Identity failure stops the phase; never cascade it into960 grades.
            client = OllamaClient(receipts=args.out/'receipts')
        previous_receipt = (getattr(client, 'last_receipt', None) or {}).get('id') if client else None
        began = time.monotonic()
        try:
            if displayed.get('paragraphs'):
                record['model_called'] = True
                raw, receipt = client.complete(COMPACT_REQUEST_SYSTEM, payload, compact_schema(payload), phase='answer_judgment', max_tokens=COMPACT_MAX_OUTPUT_TOKENS)
                record.update(raw_judgment=raw, receipt=receipt)
                judgment, proof = expand_compact(raw, payload, displayed)
                record['compact_expansion_proof'] = proof
            else:
                judgment = empty_judgment(payload, displayed)
            record.update(judgment=judgment, judge_integrity_hold=judgment['judge_integrity_hold'], error=None)
        except Exception as error:
            record.update(judgment=None, error=dict(type=type(error).__name__, code='LOCAL_JUDGE_FAILED'))
            if getattr(error, 'receipt', None):
                record['receipt'] = error.receipt
            elif client and getattr(client, 'last_receipt', None) and client.last_receipt.get('id') != previous_receipt:
                record['receipt'] = {k:v for k,v in client.last_receipt.items() if k != 'response_text'}
        record['seconds'] = round(time.monotonic()-began, 3)
        write_json(path, record)
        base.finish_transport_recovery(args, recovery, path, record)
        write_json(args.out/'compact-judge-progress.json', dict(phase='judgments', completed=len(list((args.out/'judgments').glob('*.json'))),
            total=len(selected), last_case=cid, judge_driver_profile=PROFILE, openai_api_calls=0))
        if base.transport_receipts(record, 'judge', recoverable_only=False):
            raise RuntimeError('LOCAL_COMPACT_JUDGE_TRANSPORT_FAILED_CHECKPOINT_SAVED')


def pilot(args, context):
    selected = select_pilot(context)
    pilot_out = args.pilot_out
    if pilot_out.resolve().is_relative_to(args.out.resolve()) or args.out.resolve().is_relative_to(pilot_out.resolve()):
        raise ValueError('PILOT_REQUIRES_SEPARATE_NEW_DIRECTORY')
    if pilot_out.exists() and any(pilot_out.iterdir()) and not (pilot_out/'compact-pilot-provenance.json').is_file():
        raise ValueError('EXISTING_LEGACY_PILOT_CANNOT_BE_CHANGED')
    provenance = dict(profile=PROFILE, main_run=str(args.out.resolve()), selection='max_slots_then_max_input_then_lexical_nonempty_unique-v1',
        selected_case_ids=selected, main_provenance=context['provenance'])
    base.freeze(pilot_out/'compact-pilot-provenance.json', provenance)
    for name in ['generation-protocol.json', 'runtime-sources.json', 'retrieval.json']:
        _copy_exact(args.out/name, pilot_out/name)
    for cid in selected:
        _copy_exact(args.out/'answers'/(cid+'.json'), pilot_out/'answers'/(cid+'.json'))
        for rid in context['answers'][cid].get('provider_receipt_ids', []):
            _copy_exact(args.out/'receipts'/(rid+'.json'), pilot_out/'receipts'/(rid+'.json'))
    pilot_args = argparse.Namespace(**vars(args)); pilot_args.out = pilot_out; pilot_args.recover_transport_once = False
    marker_path = pilot_out/'compact-pilot-verification.json'
    if not marker_path.exists():
        grade(pilot_args, context, selected)
    errors = []; completed_receipts = 0; invalid_effective_met = 0; token_measurements = []
    receipt_hashes = {}; citation_leaks = 0
    for case in context['cases']:
        cid = case['case_id']
        if cid not in selected:
            continue
        row = base.read(pilot_out/'judgments'/(cid+'.json'))
        if row.get('error'):
            errors.append(cid+':EXECUTION_ERROR'); continue
        receipt = row.get('receipt') or {}
        primary = base.read(pilot_out/'receipts'/(receipt['id']+'.json')) if receipt.get('id') else {}
        errors += [cid+':'+e for e in verify_compact_record(row, context['answers'][cid]['response'], dict(case, _compact_expected_additions=context['additions'][cid]), expected_payload=context['payloads'][cid], provider_receipt=primary)]
        if row.get('model_called') and primary.get('status') == 'completed' and row.get('raw_judgment') == json.loads(primary.get('response_text', 'null')):
            completed_receipts += 1
        else:
            errors.append(cid+':MODEL_COMPLETION_OR_RAW_RECEIPT_MISMATCH')
        required_receipt = dict(provider='ollama', model=MODEL, model_digest=DIGEST,
            endpoint=BASE+'/api/generate', serving_profile=SERVING_PROFILE, num_gpu=0, host_prompt_cache_mib=0,
            context_tokens=CONTEXT, max_output_tokens=COMPACT_MAX_OUTPUT_TOKENS, temperature=0, seed=42,
            done=True, done_reason='stop', input_complete=True, input_truncated=False,
            tokenizer_count_verified=True, token_usage_known=True, token_usage_unknown=False)
        if any(primary.get(key) != value for key,value in required_receipt.items()):
            errors.append(cid+':PINNED_RECEIPT_OR_TOKEN_VALIDATION_MISMATCH')
        token_measurements.append(dict(case_id=cid, **{key:primary.get(key) for key in
            ('preflight_input_tokens','prompt_eval_count','eval_count','seconds','max_output_tokens','tokenizer_count_verified')}))
        if receipt.get('id'):
            receipt_hashes[receipt['id']] = base.file_sha(pilot_out/'receipts'/(receipt['id']+'.json'))
        citation_leaks += int(contains_citation_text(row['input_payload']['candidate_displayed']))
        if row.get('judge_integrity_hold'):
            errors.append(cid+':REFERENCE_OR_FLAGS_INTEGRITY_HOLD')
        invalid_effective_met += sum(p.get('effective_result')=='met' and p.get('answer_quote_verified') is not True
            for key in ['point_checks','addition_checks'] for p in row['judgment'][key])
    marker = dict(state='PASSED' if not errors and completed_receipts==3 and not invalid_effective_met else 'FAILED',
        judge_driver_profile=PROFILE, functional_only_not_answer_accuracy=True, selected_case_ids=selected,
        completed_model_judgment_receipts=completed_receipts, actual_model_calls_required=3,
        effective_met_invalid=invalid_effective_met, errors=errors, human_approved=False,
        candidate_citation_leaks=citation_leaks, pilot_token_measurements=token_measurements,
        pilot_receipt_sha256=receipt_hashes,
        main_provenance=context['provenance'], pilot_judgment_sha256={cid:base.file_sha(pilot_out/'judgments'/(cid+'.json')) for cid in selected})
    base.freeze(marker_path, marker)
    return marker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--phase', choices=['preflight','pilot','judge'], required=True)
    parser.add_argument('--out', type=Path, default=OUTPUT/'evaluation/local-v1')
    parser.add_argument('--pilot-out', type=Path, default=OUTPUT/'pilot-compact-body-refs-v1')
    parser.add_argument('--gold', type=Path, default=REPO.parent/'outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl')
    parser.add_argument('--recover-transport-once', action='store_true')
    args = parser.parse_args()
    for path in [args.out, args.pilot_out]:
        if not path.resolve().is_relative_to(OUTPUT.resolve()):
            raise SystemExit('NEW_TASK_OUTPUT_ONLY')
    if args.recover_transport_once and args.phase != 'judge':
        raise SystemExit('TRANSPORT_RECOVERY_ONLY_EXPLICIT_FULL_JUDGE_RESUME')
    if args.recover_transport_once and not args.out.resolve().is_relative_to((OUTPUT/'evaluation').resolve()):
        raise SystemExit('TRANSPORT_RECOVERY_ONLY_NEW_FULL_EVALUATION_OUTPUT')
    base.guard_unresolved_local_requests(args.out)
    if args.phase != 'preflight':
        base.guard_unresolved_local_requests(args.pilot_out)
    enforce_local_only()
    context = load_context(args)
    checked = preflight(args, context)
    if checked['summary']['state'] != 'PASSED':
        raise SystemExit(2)
    if args.phase == 'preflight':
        return
    marker = pilot(args, context) if args.phase == 'pilot' else base.read(args.pilot_out/'compact-pilot-verification.json')
    if marker.get('state') != 'PASSED' or marker.get('main_provenance') != context['provenance']:
        raise SystemExit(2)
    if args.phase == 'judge':
        # Recompute immutable pilot proof rather than trusting a hand-edited PASS.
        if pilot(args, context) != marker:
            raise ValueError('COMPACT_PILOT_GATE_CHANGED')
        grade(args, context, set(context['answers']))


if __name__ == '__main__':
    main()

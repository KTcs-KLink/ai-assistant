"""Count all final judge inputs offline before any full-run model judging.

Uses the same payload builder, framing and pinned tokenizer as the judge.
Never clips evidence, instantiates a model client, or makes a network request.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO))
from run_ollama_hr_960 import (JUDGE_REQUEST_SYSTEM, JUDGE_MAX_OUTPUT_TOKENS,
    build_judge_payload, evaluation_mapping,
    file_sha, iter_rows, read, rows, value_sha)
from server.ollama_local import (OUTPUT, TOKENIZER_SHA256, OllamaClient,
    enforce_local_only, write_json)


def audit(args):
    from tokenizers import Tokenizer
    if not args.run.resolve().is_relative_to(OUTPUT.resolve()):
        raise ValueError('PREFLIGHT_RUN_MUST_BE_NEW_TASK_OUTPUT')
    if not args.output.resolve().is_relative_to(OUTPUT.resolve()) or args.output.exists():
        raise ValueError('PREFLIGHT_OUTPUT_MUST_BE_NEW_TASK_FILE')
    tokenizer_path=OUTPUT/'runtime/tokenizer/tokenizer.json'
    if file_sha(tokenizer_path)!=TOKENIZER_SHA256:
        raise ValueError('PINNED_TOKENIZER_CHANGED')
    tokenizer=Tokenizer.from_file(str(tokenizer_path))
    cases=rows(args.gold)
    expected={case['case_id'] for case in cases}
    if len(cases)!=960 or len(expected)!=960:
        raise ValueError('EXACTLY_960_UNIQUE_GOLD_CASES_REQUIRED')
    answer_paths={p.stem:p for p in (args.run/'answers').glob('KEPCO-HR-*.json')}
    if set(answer_paths)!=expected:
        raise ValueError('ALL_960_FINAL_ANSWERS_REQUIRED_BEFORE_JUDGE_PREFLIGHT')
    mapping,mapping_path=evaluation_mapping()
    frozen_gold=OUTPUT/'golden/golden-freeze-manifest.json'
    if mapping_path.name!='current-case-coverage-final.jsonl' or not frozen_gold.is_file():
        raise ValueError('FINAL_FROZEN_REBASED_GOLD_REQUIRED')
    needed={sid for row in mapping.values() for sid in row['mapped_unit_ids']}
    by_id={r['id']:r for r in iter_rows(REPO.parent/'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl') if r['id'] in needed}
    if needed-set(by_id):
        raise ValueError('CANONICAL_DESIGNATED_SOURCE_MISSING_BEFORE_PREFLIGHT')
    additions_path=OUTPUT/'golden/essential-condition-checks.jsonl'
    additions=defaultdict(list)
    if additions_path.is_file():
        for row in rows(additions_path):additions[row['case_id']].append(row)
    details=[]
    for case in cases:
        path=answer_paths[case['case_id']]
        answer=read(path)
        if answer.get('case_id')!=case['case_id']:
            raise ValueError('ANSWER_CASE_ID_MISMATCH')
        displayed=answer['response']
        row=dict(case_id=case['case_id'],answer_file_sha256=file_sha(path),
            answer_sha256=value_sha(displayed),model_judgment_required=bool(displayed.get('paragraphs')))
        if displayed.get('paragraphs'):
            payload=build_judge_payload(case,displayed,mapping[case['case_id']]['mapped_unit_ids'],by_id,additions[case['case_id']])
            text=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
            prompt=OllamaClient.prompt(JUDGE_REQUEST_SYSTEM,text)
            count=len(tokenizer.encode(prompt,add_special_tokens=False).ids)
            row.update(input_sha256=value_sha(payload),preflight_input_tokens=count,
                required_context_tokens=count+JUDGE_MAX_OUTPUT_TOKENS+32,
                over_context_limit=count+JUDGE_MAX_OUTPUT_TOKENS+32>args.context)
        else:
            row.update(preflight_input_tokens=0,required_context_tokens=0,over_context_limit=False,
                reason='EMPTY_DISPLAY_USES_CODE_GRADE_NO_JUDGE_REQUEST')
        details.append(row)
    model_rows=[r for r in details if r['model_judgment_required']]
    over=[r for r in model_rows if r['over_context_limit']]
    summary=dict(state='PASSED' if not over else 'STOPPED_INPUT_LIMIT_FULL_TEXT_PRESERVED',
        at=datetime.now(timezone.utc).isoformat(),total_cases=960,
        model_judgment_candidates=len(model_rows),deterministic_empty_display_cases=960-len(model_rows),
        context_tokens=args.context,max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS,reserved_tokens=32,
        max_input_tokens=max((r['preflight_input_tokens'] for r in model_rows),default=0),
        over_context_cases=len(over),over_context_case_ids=[r['case_id'] for r in over],
        input_truncated=False,actual_model_or_network_calls=0,openai_api_calls=0,
        supabase_ingestion='HOLD',does_not_guarantee_output_completion_or_semantic_correctness=True)
    provenance=dict(generation_protocol_sha256=file_sha(args.run/'generation-protocol.json'),
        runtime_sources_sha256=file_sha(args.run/'runtime-sources.json'),
        gold_sha256=file_sha(args.gold),coverage_mapping_sha256=file_sha(mapping_path),
        frozen_golden_manifest_sha256=file_sha(frozen_gold),
        additions_sha256=file_sha(additions_path) if additions_path.is_file() else None,
        tokenizer_sha256=TOKENIZER_SHA256,
        judge_runner_code_sha256=file_sha(REPO/'scripts/run_ollama_hr_960.py'),
        transport_code_sha256=file_sha(REPO/'server/ollama_local.py'))
    write_json(args.output,dict(summary=summary,provenance=provenance,cases=details))
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return not over


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--run',type=Path,default=OUTPUT/'evaluation/local-v1')
    parser.add_argument('--gold',type=Path,default=REPO.parent/'outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl')
    parser.add_argument('--context',type=int,default=16384,choices=[16384])
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--no-handoff',action='store_true',help='Continue the selected legacy fallback without another controller handoff')
    args=parser.parse_args()
    enforce_local_only()
    plan=OUTPUT/'pipeline/judge-profile-plan.json'
    if not args.no_handoff and plan.is_file():
        from ollama_hr_pipeline import launch_controlled_handoff
        record=launch_controlled_handoff(plan,args.run)
        print(json.dumps(dict(state='CONTROLLED_POST_GENERATION_HANDOFF',record=str(record),exit_code=75,
            model_calls=0,old_controller_stop_requested=False)),flush=True)
        raise SystemExit(75)
    if not audit(args):raise SystemExit(2)


if __name__=='__main__':main()

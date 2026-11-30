"""Compare preserved and integrated search, without GPT or live query encoding.

Frozen query vectors and gold IDs are evaluation-only. This is a search-layer
regression, not an evaluation of live GPT intent interpretation or final answers.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

os.environ.setdefault('OPENBLAS_NUM_THREADS','2')
import numpy as np

REPO=Path(__file__).resolve().parents[1]
WORKSPACE=REPO.parent


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):h.update(block)
    return h.hexdigest()


def rows(path):
    with path.open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--arm',choices=['baseline','unified'],required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if args.out.exists():raise SystemExit('Preserve previous evaluation output; choose a new directory.')
    source=WORKSPACE/'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'
    gold=WORKSPACE/'outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl'
    index_root=WORKSPACE/'outputs/kepco_hr_full_eval_960_20261102/indexes'
    repo=WORKSPACE/'klink-demo-ui' if args.arm=='baseline' else REPO
    sys.path.insert(0,str(repo))
    os.environ.update(KLINK_LOCAL_REVIEWED_UNITS=str(source),KLINK_HR_RETRIEVAL='hybrid',
        KLINK_HR_SOURCE_SCOPE='expanded',KLINK_HR_SCOPE_PROFILE='expanded',KLINK_HR_INTENT_MODE='off',
        KLINK_HR_UNIFIED='0' if args.arm=='baseline' else '1')
    from server import hr_evidence,hr_vectors
    cases=rows(gold)
    mapping={r['case_id']:r for r in rows(WORKSPACE/'outputs/kepco_hr_full_eval_960_20261102/data/gold_map.jsonl')}
    meta=json.loads((index_root/'queries_vectors.json').read_text(encoding='utf-8'))
    if (meta['model']!=hr_vectors.MODEL or meta['revision']!=hr_vectors.REVISION or
            meta['ids']!=[r['case_id'] for r in cases] or meta['questions']!=[r['question'] for r in cases] or
            meta['vectors_sha256']!=sha(index_root/'queries.npy') or meta['golden_set_sha256']!=sha(gold)):
        raise ValueError('Frozen evaluation vector identity differs')
    vectors=np.load(index_root/'queries.npy',allow_pickle=False)
    if vectors.shape!=(960,1024) or not np.isfinite(vectors).all():raise ValueError('Invalid evaluation vectors')
    frozen_corpus=hr_evidence.corpus()
    sources=frozen_corpus[0]
    # Inputs were verified above. Pin this offline snapshot to avoid repeating
    # filesystem metadata scans for every query; live code remains unchanged.
    hr_evidence.corpus=lambda:frozen_corpus
    allowed={s['id'] for s in sources}
    index=hr_vectors.VectorIndex(sources,source)
    current=[None]
    index.query=lambda question:current[0]
    hr_vectors.get_index=lambda *args:index
    output=[]
    started=time.monotonic()
    for case,vector in zip(cases,vectors):
        current[0]=vector
        designated=set(mapping[case['case_id']]['mapped_unit_ids'])
        eligible=bool(designated) and designated.issubset(allowed)
        hits=hr_evidence.search(case['question'],limit=5)
        ids=[s['id'] for s in hits]
        output.append(dict(case_id=case['case_id'],eligible=eligible,top5=ids,
                           all_designated_at5=eligible and designated.issubset(ids),
                           any_designated_at5=bool(designated.intersection(ids))))
    eligible=[r for r in output if r['eligible']]
    summary=dict(arm=args.arm,total=len(cases),answer_source_units=len(sources),reused_vector_windows=len(index.ids),
        eligible_questions=len(eligible),out_of_scope_questions=len(cases)-len(eligible),
        all_designated_top5=sum(r['all_designated_at5'] for r in eligible),
        any_designated_top5=sum(r['any_designated_at5'] for r in eligible),
        seconds=round(time.monotonic()-started,2),gold_sha256=sha(gold),source_sha256=sha(source),
        new_embeddings=0,new_gpt_calls=0,question_interpretation_evaluated=False,
        final_answer_quality_evaluated=False,human_approved=False,supabase_ingestion='HOLD')
    args.out.mkdir(parents=True)
    (args.out/'retrieval.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in output),encoding='utf-8')
    (args.out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=True))


if __name__=='__main__':main()

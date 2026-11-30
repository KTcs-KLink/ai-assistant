"""Expose newly held sources for review without authorizing generation."""
import hashlib
import json
from . import hr_unified_data


def merge(question, category, prior, limit=5):
    if category not in {'hr_candidates','needs_review','all'}:
        return prior
    from . import hr_evidence
    package=hr_unified_data.load_verified_package()
    candidates=set(package.get('candidate_ids',package['allowed_ids']))
    held=candidates-set(package['allowed_ids'])
    reasons={r['id']:r for r in hr_unified_data.read_jsonl(package['source_view'].parent/'held-sources.jsonl')}
    terms=set(hr_evidence.tokens(question))-hr_evidence.STOPWORDS
    results=[]
    for row in hr_unified_data.read_jsonl(package['source_view']):
        if row['id'] not in held:continue
        text=row['text']
        if hashlib.sha256(text.encode()).hexdigest()!=row['text_sha256']:
            raise ValueError('보류 원문의 본문이 변경됐어요.')
        score=sum(3*(row['document_title']+' '+row['heading_path']).count(term)+min(text.count(term),5) for term in terms)
        if not score:continue
        excerpt=text[:1600]
        item=reasons.get(row['id'],{})
        holds=item.get('held_reasons') or item.get('issues') or ['인사 업무 범위 또는 직접 인용의 추가 확인 필요']
        results.append(dict(id=row['id'],title=row['document_title'],section=row['heading_path'],text=excerpt,
            score=score,window_id='unified-review:'+row['id'],source_range=[0,len(excerpt)],
            domain_label='REVIEW_REQUIRED',domain_method='UNIFIED_SCOPE_REVIEW_HOLD',company='KEPCO',
            human_approved=False,ktcs_applicable=False,answer_eligible=False,review_only=True,
            source_mapping_verified=True,excerpt_only=True,needs_layout_review=False,
            source_scope_decision='REVIEW_REQUIRED',hold_reasons=holds))
    results.sort(key=lambda r:(-r['score'],r['id']))
    # Prefer freshly held material, then fill from the preserved review index.
    merged=[];seen=set()
    for row in results+prior:
        if row['id'] not in seen:
            merged.append(row);seen.add(row['id'])
    return merged[:max(1,min(limit,5))]

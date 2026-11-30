"""Exercise the new release through the running HR service, saving every reply."""
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,sys,time
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from server import hr_review_expansion as connection
import verify_hr_domain_connection as http
OUT=connection.OUT/'verification';OUT.mkdir(exist_ok=True);http.OUT=OUT
request=http.request;save=http.save;HR=http.HR
CASES=[
 ('C01','사원증을 분실했을 때 재발급은 어디로 신청해야 하나요?',['HF-ec912166f9f6771555505cb8506b']),
 ('C02','징계처분에 항고하려면 언제까지, 어디에 제출해야 하나요? 인사관리규정 기준으로 설명해줘.',['HF-bac513f7dfeaa96058c132b64267']),
 ('C03','직원이 견책을 받았다면 징계기록은 언제 말소되나요? 인사관리규정의 말소 방법과 예외도 알려줘.',['HF-cffc80947d71977fe148d9d5648f']),
 ('C04','당직근무가 끝나면 언제까지 휴무해야 하나요? 숙직과 일직 차이도 알려줘.',['HF-9548269d0bc07f68242b5dcfd52b']),
 ('C05','청원경찰이 정직 처분을 받으면 기간과 보수는 어떻게 되나요?',['HF-1798b1a7eaab6567e7cca9abbe64']),
 ('C06','사내 봉사단 활동을 근무시간에 하면 근무로 인정되나요? 외출 신청을 생략할 수 있는 조건도 알려줘.',['HF-70c28ad3d244fcc07c44ae95c685']),
 ('C07','인사관리지침상 포상은 수여 예정일 며칠 전까지 어떤 서류를 제출해야 하나요?',['HF-7fa05f5ed0d9f098f1361a50882f']),
 ('C08','5직급 직원 채용은 공개경쟁시험이 원칙인가요? 응시 제한과 가족 우대에 관한 기준도 알려줘.',['HF-81c3a87fd60ec736d61f61fdd9a9']),
 ('C09','감사활동보조비의 지급대상과 파견·휴직 시 지급 제한을 알려줘.',['HF-30b9776b6b2bebbca27f953cf27d','HF-f016f147b70fdfae015c68376812']),
 ('C10','총무규정상 당직이란 어떤 근무를 말하나요?',['HF-6c59cff262bbf9907bc4b8be2b24']),
 ('B01','정기 급여 지급일은 언제인가요?',['HF-494011cc5429922fc8d467d27746']),
]

def main():
    health=request('/api/unified/health')['body'];assert health['ready'] and health['profile']==connection.PROFILE
    save('runtime.json',health)
    assert request('/api/benefits/session/demo','POST',{})['status']==200
    catalog=request(HR+'/domain-connection');assert catalog['status']==200
    assert len(catalog['body']['results'])==796 and catalog['body']['summary']['active_sources']==705
    save('catalog.json',catalog['body'])
    active=connection.previous.rows(connection.DATA/'active-sources.jsonl');allowed={r['id'] for r in active}
    checks=[]
    for expected in connection.previous.rows(connection.DATA/'new-sources.jsonl'):
        r=request(HR+'/sources/'+expected['id']);body=r['body']
        ok=r['status']==200 and all(body.get(k)==expected[k] for k in ['id','text','version','source_file_sha256','sha256']) and hashlib.sha256(body['text'].encode()).hexdigest()==expected['sha256']
        checks.append(dict(id=expected['id'],ok=ok))
    save('source-http.json',checks);assert len(checks)==105 and all(r['ok'] for r in checks)
    review=request(HR+'/review-evidence?q=%EB%AA%85%EC%98%88%ED%87%B4%EC%A7%81%EA%B8%88')
    assert review['status']==200 and review['body']['results']
    assert all(r['id'] not in allowed and r['answer_eligible'] is False for r in review['body']['results'])
    held=review['body']['results'][0]['id'];assert request(HR+'/sources/'+held)['status']==404
    save('review-boundary.json',dict(held_source_status=404,review=review))
    assert request(HR+'/assistant-route','POST',{'question':'내 연차 몇개 남았어?'})['status']==403
    rules={kind:request('/api/calculators/'+kind+'/rules')['body'] for kind in ['leave','work-allowance']}
    assert all(r['revision']=='c4a18e40c6e519510a05d24783acb24cab22f8ab42b580f858e4905270085dad' for r in rules.values())
    save('rules.json',rules)
    save('cases.json',[dict(id=i,question=q,expected_sources=ss) for i,q,ss in CASES])
    results=[];last=0
    for cid,question,expected in CASES:
        destination=OUT/(cid+'.json')
        if destination.exists():results.append(json.loads(destination.read_text(encoding='utf-8')));continue
        delay=max(0,21-(time.monotonic()-last))
        if delay:time.sleep(delay)
        route=request(HR+'/assistant-route','POST',dict(question=question));reply=None
        if route['status']==200 and route['body'].get('action')=='rag':
            last=time.monotonic();reply=request(HR+'/answer','POST',dict(question=question))
            for key in ['conversation_id','conversation_memory','conversation_context']:reply['body'].pop(key,None)
        body=(reply or {}).get('body',{});sources={r['id']:r for r in body.get('sources',[])}
        citations=[c for p in body.get('paragraphs',[]) for c in p.get('citations',[])];cited={c['source_id'] for c in citations}
        ok=bool(reply and reply['status']==200 and body.get('paragraphs') and set(expected)<=cited and set(sources)<=allowed
                and all(c['source_id'] in sources and c['quote'] in sources[c['source_id']]['text'] for c in citations))
        result=dict(id=cid,question=question,expected_sources=expected,route=route,answer=reply,source_checks_passed=ok,
                    expected_sources_cited=set(expected)<=cited,checked_at=datetime.now(timezone.utc).isoformat())
        save(cid+'.json',result);results.append(result)
        print(json.dumps(dict(id=cid,status=body.get('status'),source_checks=ok,missing=body.get('missing_information')),ensure_ascii=False),flush=True)
    final=dict(cases=len(results),source_checks_passed=sum(r['source_checks_passed'] for r in results),
        source_http_checks=105,review_boundary_passed=True,guest_private_db_denied=True,calculation_rule_revision_preserved=True,
        semantic_quality_requires_source_comparison=True)
    save('http-summary.json',final);print(json.dumps(final,ensure_ascii=False),flush=True)

if __name__=='__main__':main()

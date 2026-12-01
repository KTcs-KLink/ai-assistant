"""Exercise the connected source pool through the same API as the service UI."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib,http.cookiejar,json,time,urllib.request,urllib.error,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from server import hr_domain_connection as connection
OUT=connection.OUT/'verification';OUT.mkdir(exist_ok=True)
BASE='http://127.0.0.1:8870';HR='/api/benefits/hr'
opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def request(path,method='GET',body=None):
    req=urllib.request.Request(BASE+path,method=method,
        data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,
        headers={'Origin':BASE,'Content-Type':'application/json'})
    start=time.monotonic()
    try:response=opener.open(req,timeout=240)
    except urllib.error.HTTPError as error:response=error
    with response:return dict(status=response.status,body=json.loads(response.read().decode()),seconds=round(time.monotonic()-start,3))
def save(name,value):(OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
def main():
    health=request('/api/unified/health')['body'];assert health['ready'] and health['profile']==connection.PROFILE
    save('runtime.json',health)
    assert request('/api/benefits/session/demo','POST',{})['status']==200
    catalog=request(HR+'/domain-connection');assert catalog['status']==200
    body=catalog['body'];assert len(body['results'])==796 and body['summary']['active_sources']==600
    save('catalog.json',body)
    active=connection.rows(connection.DATA/'active-sources.jsonl');allowed={r['id'] for r in active}
    new=connection.rows(connection.DATA/'new-sources.jsonl')
    source_checks=[]
    for expected in new:
        r=request(HR+'/sources/'+expected['id']);s=r['body']
        ok=r['status']==200 and s.get('id')==expected['id'] and s.get('text')==expected['text'] and s.get('version')==expected['version'] and s.get('sha256')==hashlib.sha256(s['text'].encode()).hexdigest()==expected['sha256']
        source_checks.append(dict(id=expected['id'],ok=ok))
    assert all(r['ok'] for r in source_checks);save('new-source-http.json',source_checks)
    review=request(HR+'/review-evidence?q=%EC%8B%A0%EC%9B%90%EC%A1%B0%EC%82%AC');assert review['status']==200 and review['body']['results']
    assert all(r['id'] not in allowed and r['answer_eligible'] is False and r['review_only'] is True for r in review['body']['results'])
    held=review['body']['results'][0]['id'];assert request(HR+'/sources/'+held)['status']==404
    save('review-boundary.json',dict(response=review,held_source_get_status=404))
    assert request(HR+'/assistant-route','POST',{'question':'내 연차 몇개 남았어?'})['status']==403
    rules={kind:request('/api/calculators/'+kind+'/rules')['body'] for kind in ['leave','work-allowance']}
    assert all(r['revision']=='c4a18e40c6e519510a05d24783acb24cab22f8ab42b580f858e4905270085dad' and r['source_mode']=='VERIFIED_CHUNKS' and r['status']=='VERIFIED' for r in rules.values())
    save('calculation-rules.json',rules)
    cases=[
      ('N01','인사기록사항이 바뀌면 증빙을 어디에 제출하나요? 생년월일 정정 시 정년퇴직예정일도 바뀌는지 규정으로 알려줘.','HF-cbf5a416d5cd6820f5e64151f114'),
      ('N02','직장 내 괴롭힘 발생 사실을 알면 누가 신고할 수 있고 회사는 어떤 조치를 해야 하나요? 취업규칙 기준으로 알려줘.','HF-096a5061034b2d0d20cab9e9da4d'),
      ('N03','고충처리 규정상 구두로 신고해도 되나요? 직원에게 처리결과를 통보하는 기한도 알려줘.','HF-e6948a8291b264de3b2e79f7969e'),
      ('N04','인사관리지침의 포상 규정에서 교육우등상도 상금을 지급하나요?','HF-e6c6af5c952f7386a45aba14b0b6'),
      ('N05','취업규칙의 징계 종류와 정직 중 임금 지급 여부를 알려줘.','HF-cb4094abc4dfbb7f7987ffd56beb'),
      ('N06','상임임원의 근무일·근무시간과 유연근무제 사용 조건을 복무규정 기준으로 설명해줘.','HF-e097c3cbd2ebd8feaed745821805'),
      ('N07','인사관리규정상 금전·물품 직접취급자의 신원보증보험 기간과 보험료 부담 주체를 알려줘.','HF-771347c04a5aeb443b41695a13b6'),
      ('B01','휴가는 미리 허가받아야 하나요?','HF-2a0c3b321d98b0d1cceaf889b70a'),
      ('B02','정기 급여 지급일은 언제인가요?','HF-494011cc5429922fc8d467d27746'),
      ('B03','병가 때 진단서는 언제 제출해야 하나요?','HF-e8a98aa6c73d32ca427c18551e4e')]
    save('live-cases.json',[dict(id=i,question=q,expected_source=s) for i,q,s in cases])
    results=[];last=0
    for cid,question,expected in cases:
        destination=OUT/(cid+'.json')
        if destination.exists():
            results.append(json.loads(destination.read_text(encoding='utf-8')));continue
        delay=max(0,21-(time.monotonic()-last))
        if delay:time.sleep(delay)
        route=request(HR+'/assistant-route','POST',dict(question=question))
        reply=None
        if route['status']==200 and route['body'].get('action')=='rag':
            last=time.monotonic();reply=request(HR+'/answer','POST',dict(question=question))
            for key in ['conversation_id','conversation_memory','conversation_context']:reply['body'].pop(key,None)
        a=(reply or {}).get('body',{});ids={s['id'] for s in a.get('sources',[])}
        citations=[c for p in a.get('paragraphs',[]) for c in p.get('citations',[])];lookup={s['id']:s for s in a.get('sources',[])}
        cited={c['source_id'] for c in citations}
        ok=bool(reply and reply['status']==200 and a.get('paragraphs') and expected in cited and ids<=allowed
                and all(c['source_id'] in lookup and c['quote'] in lookup[c['source_id']]['text'] for c in citations))
        result=dict(id=cid,question=question,expected_source=expected,route=route,answer=reply,
            expected_source_cited=expected in cited,only_allowed_sources=ids<=allowed,source_checks_passed=ok,
            checked_at=datetime.now(timezone.utc).isoformat())
        save(cid+'.json',result);results.append(result)
        print(json.dumps(dict(id=cid,status=a.get('status'),source_cited=expected in cited,valid=ok,method=a.get('answer_method')),ensure_ascii=False),flush=True)
    final=dict(tested_cases=len(results),source_connection_passed=sum(r['source_checks_passed'] for r in results),
        new_cases=7,baseline_cases=3,source_http_checks=39,review_boundary_passed=True,guest_private_db_denied=True,
        calculation_rule_revision_preserved=True,semantic_correctness_requires_separate_review=True)
    save('http-summary.json',final);print(json.dumps(final,ensure_ascii=False),flush=True)

if __name__=='__main__':main()

"""Live local authentication/ownership smoke check. Credentials never leave private files/logs."""
from pathlib import Path
import json
import sys
import httpx

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'outputs/klink_hr_personal_tools_20261117'
credentials=json.loads((ROOT/'.demo-logs/unified/personal/demo-access.json').read_text(encoding='utf-8'))
BASE='http://127.0.0.1:8870'


def login(client,name):
    value=next(r for r in credentials if r['username']==name)
    result=client.post('/api/benefits/session/personal-login',json={k:value[k] for k in ['username','password']})
    assert result.status_code==200,(name,result.status_code,result.json())
    return result.json()


def run():
    results=[]
    with httpx.Client(base_url=BASE,timeout=30,trust_env=False,headers={'Origin':BASE}) as a,httpx.Client(base_url=BASE,timeout=30,trust_env=False,headers={'Origin':BASE}) as b:
        for client,name,days in [(a,'hr.a',10),(b,'hr.b',10.5)]:
            session=login(client,name)
            response=client.post('/api/benefits/hr/assistant-route',json={'question':'연차 몇개 남았어?'})
            body=response.json();value=body['result'];totals=value['totals']
            assert session['account_id']==name and session['data_scope']=='SELF'
            assert response.status_code==200 and value['provider']=='LOCAL_PERSONAL_SYNTHETIC'
            assert totals['remaining_minutes']/totals['standard_day_minutes']==days
            results.append(dict(account=name,remaining_days=days,provider=value['provider'],access_scope=value['access_scope']))
        query=dict(kind='leave',scenario='complete',period='2026-11',include_cash=False)
        wrong=b.post('/api/benefits/hr/leave-balance',json=dict(question='연차 몇개 남았어?',data_query=query))
        assert wrong.status_code==403
        wrong=b.post('/api/benefits/hr/calculation-chat',json=dict(kind='leave',messages=['연차 계산해줘'],data_query=query))
        assert wrong.status_code==403
        assert b.post('/api/benefits/hr/assistant-route',json=dict(question='연차 몇개 남았어?',employee_id='DEMO-E001')).status_code==422
        assert b.get('/api/benefits/hr/calculation-data/catalog').json()['scenarios']==[]
        assert a.get('/.demo-logs/unified/personal/demo-access.json').status_code==404
        ambiguity=a.post('/api/benefits/hr/assistant-route',json=dict(question='연차수당 얼마야?')).json()
        assert ambiguity['action']=='clarification'
        old_cookies=dict(a.cookies)
        assert a.delete('/api/benefits/session').status_code==204
        with httpx.Client(base_url=BASE,timeout=15,trust_env=False,cookies=old_cookies) as replay:
            assert replay.get('/api/benefits/session').status_code==401
        output=dict(passed=True,accounts=results,forged_employee_id=422,other_scenario_balance=403,
            other_scenario_calculation=403,employee_selector_removed=True,private_file_http=404,
            ambiguous_request='clarification',logged_out_cookie_replay=401)
        (OUT/'http-check.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':run()

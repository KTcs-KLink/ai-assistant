"""Check the isolated, original-source welfare flow without creating fictional data.

Never targets shared ports. Local credentials stay in memory. No employee
conditions, attachments, applications, provider calls or external writes are made.
"""
import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
WORK = '/api/benefits/hr/work'
ROUTE = '/api/benefits/hr/assistant-route'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:8907')
    parser.add_argument('--output', type=Path, default=ROOT.parent / 'outputs/klink_hr_d01_07_expansion_20261125/http-verification.json')
    args = parser.parse_args()
    address = urlparse(args.url)
    if address.hostname not in {'127.0.0.1', 'localhost'} or address.port != 8907:
        raise SystemExit('Only this isolated local service on port 8907 is allowed.')
    credentials = json.loads((ROOT / '.demo-logs/unified/personal/demo-access.json').read_text(encoding='utf-8'))
    checks, examples, clients = [], {}, []
    completed = False

    def check(name, condition):
        checks.append(dict(name=name, passed=bool(condition)))
        if not condition:
            raise AssertionError(name)

    def request(client, method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        return response.json()

    def ask(client, question):
        return request(client, 'POST', ROUTE, json={'question': question})

    try:
        for username in ('hr.a', 'hr.c'):
            client = httpx.Client(base_url=args.url, headers={'Origin': args.url}, timeout=120, trust_env=False)
            account = next(row for row in credentials if row['username'] == username)
            request(client, 'POST', '/api/benefits/session/personal-login',
                    json={key: account[key] for key in ('username', 'password')})
            clients.append(client)
        owner, other = clients
        health = request(owner, 'GET', '/api/unified/health')
        expected = hashlib.sha256(str(ROOT.resolve()).encode()).hexdigest()[:20]
        check('isolated service identity', health['instance'] == expected)
        check('preserved reviewed source profile ready', health['ready'] and health['supabase_ingestion'] == 'HOLD')
        catalog = request(owner, 'GET', '/api/benefits/hr/catalog')
        legacy = request(owner, 'GET', '/api/benefits/recommendations')
        check('one actual original-source catalog for both APIs', {c['id'] for c in catalog['cards']} == {c['id'] for c in legacy['cards']})
        check('ten source-backed programs, no synthetic catalog', len(catalog['cards']) == 10 and catalog['synthetic'] is False and catalog['company'] == 'KEPCO')
        check('eight non-overlapping groups', catalog['benefit_group_count']==8 and len(catalog['groups'])==8)
        check('no verified eligibility or actual submission claimed', catalog['counts']['eligible'] == 0 and not catalog['actual_submission_enabled'])
        current = request(owner, 'GET', WORK + '/welfare-profile')
        check('no fictional employee conditions', current['source'] == 'NOT_CONNECTED' and all(value is None for value in current['facts'].values()))
        check('all missing facts remain unknown', all(c['state'] == 'unknown' for card in catalog['cards'] for c in card['checks']))
        check('example employee profile removed', owner.post('/api/benefits/profile/example').status_code == 410)
        reply = ask(owner, '내 복지혜택 추천해줘')['result']
        examples['recommendation'] = reply
        check('chat uses actual originals, no fictional personal facts', reply['synthetic'] is False and reply['data_source'] == 'KEPCO_ORIGINAL' and reply['welfare_profile'])
        check('no false personal record verification', not reply['personal_record_verified'] and '미연결' in reply['text'])
        other_reply = ask(other, '내 복지혜택 추천해줘')['result']
        check('different access accounts do not inject scenario employee data', reply['tables'] == other_reply['tables'])
        verified = {}
        for card in catalog['cards']:
            for reference in card['sources']:
                if reference['id'] in verified:
                    continue
                source = request(owner, 'GET', reference['path'])
                check('exact KEPCO source identity ' + reference['id'], source['company'] == 'KEPCO'
                      and source['sha256'] == reference['sha256'] == hashlib.sha256(source['text'].encode()).hexdigest()
                      and source['text'] == reference['quote'] and source['version'] == reference['version']
                      and source['source_file_sha256'] == reference['source_file_sha256'])
                verified[reference['id']] = {key: source.get(key) for key in
                    ('id', 'company', 'title', 'section', 'version', 'sha256', 'source_file_sha256', 'human_approved', 'ktcs_applicable')}
        examples['verified_originals'] = list(verified.values())
        check('full source exceptions retained', any('65%' in r['quote'] for c in catalog['cards'] for r in c['sources'])
              and any('$10,000' in r['quote'] for c in catalog['cards'] for r in c['sources']))
        check('long service abolished clause shown as excluded', any('장기근속격려금' in str(row) for row in reply['tables'][1]['rows']))
        check('regulation question keeps existing RAG route', ask(owner, '학자금 대부 조건 알려줘')['action'] == 'rag')
        check('other employee lookup denied', other.post(ROUTE, json={'question': 'hr.a 복지혜택 추천해줘'}).status_code == 403)
        rejected = ask(owner, '안경 구입 지원 복지 신청서 작성해줘')['result']
        check('unfounded old program has no form', not rejected.get('draft'))
        response = request(owner, 'POST', WORK + '/form-draft', data={'text': '대학교 학자금 대부 복지 신청서 작성해줘'})
        draft = response['result']['draft']
        values = {field['key']: field['value'] for field in draft['fields']}
        check('source-backed program selection only', response['result']['synthetic'] is False and values['program'] == '대학교 학자금 대부')
        check('no fictional personal form values', all(not value for key, value in values.items() if key != 'program'))
        check('no fictional approval line or unrelated official form', draft['approval_line'] == [] and draft['public_form'] is None)
        examples['blank_application'] = {key: draft[key] for key in ('template', 'fields', 'approval_line', 'public_form')}
        check('preparation cannot simulate submission', owner.post('/api/benefits/kepco-university/prepare').status_code == 409)
        check('old program preparation removed', owner.post('/api/benefits/childcare/prepare').status_code == 404)
        explanation = request(owner, 'POST', '/api/benefits/kepco-university/explanation')
        check('explanation is original text, no generation', explanation['synthetic'] is False and explanation['llm_calls'] == 0
              and explanation['explanation'] == '\n\n'.join(r['quote'] for r in explanation['sources']))
        for title, inquiry in [('선택적복지제도', True), ('후생시설 이용', True), ('업무용 피복 지급', False)]:
            result = request(owner, 'POST', WORK + '/form-draft', data={'text': title + (' 복지 문의서 작성해줘' if inquiry else ' 복지 신청서 작성해줘')})['result']
            form = result['draft']
            filled = {f['key']:f['value'] for f in form['fields']}
            check('actual blank draft ' + title, filled['program'] == title and all(not v for k,v in filled.items() if k != 'program'))
            check('inquiry versus application ' + title, ('문의서' in form['title']) == inquiry and not form['approval_line'])
        completed = True
    finally:
        for client in clients:
            client.close()
        report = dict(feature='D01-07', verified_at=datetime.now(timezone(timedelta(hours=9))).isoformat(),
                      isolated_url=args.url, passed=completed and bool(checks) and all(c['passed'] for c in checks),
                      checks=checks, examples=examples, model_calls=0, external_writes=0,
                      personal_data_created=False, fictional_attachment_or_application_created=False,
                      company='KEPCO', ktcs_applicable=False, human_approved=False,
                      new_embedding_or_evaluation=False)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(passed=report['passed'], checks=len(checks), report=str(args.output)), ensure_ascii=False))


if __name__ == '__main__':
    main()

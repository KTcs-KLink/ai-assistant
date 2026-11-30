"""Verify the D01 feature catalog and opt-in local-demo approval flows."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import time
from zoneinfo import ZoneInfo

import httpx


ROOT = Path(__file__).resolve().parents[1]
WORK = '/api/benefits/hr/work'
HR = '/api/benefits/hr'


def checked_request(client, method, path, **kwargs):
    for attempt in range(4):
        response = client.request(method, path, **kwargs)
        if response.status_code != 429:
            response.raise_for_status()
            return response
        if attempt < 3:
            time.sleep(min(60, max(1, int(response.headers.get('retry-after', '10')))))
    response.raise_for_status()


def approve(client, draft, values):
    preview = checked_request(client, 'POST', WORK+'/preview', json={
        **{key: draft[key] for key in ('id', 'template', 'revision', 'binding')},
        'values': values,
    }).json()
    assert preview['submittable'], preview['issues']
    path = WORK+'/items/'+draft['id']
    item = checked_request(client, 'POST', path+'/submit',
                           json={'revision': preview['item']['revision'], 'confirmed': True}).json()
    reviewed = checked_request(client, 'POST', '/api/control/admin/work-approvals/'+item['id'],
                               json={'revision': item['revision'], 'confirmed': True, 'decision': 'approved'}).json()
    assert reviewed['status'] == 'approved'
    return reviewed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8890')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--exercise-approvals', action='store_true')
    parser.add_argument('--generate-answers', action='store_true')
    args = parser.parse_args()
    origin = args.base_url.rstrip('/')
    if origin != 'http://127.0.0.1:8890':
        raise SystemExit('This verification targets the local 8890 demonstrator.')
    args.output.mkdir(parents=True, exist_ok=True)
    accounts = json.loads((ROOT/'.demo-logs/unified/personal/demo-access.json').read_text(encoding='utf-8'))
    own = next(row for row in accounts if row['username'] == 'hr.a')
    report = {
        'date': str(datetime.now(ZoneInfo('Asia/Seoul')).date()), 'base_url': origin,
        'scope': 'D01-local-demo', 'features': [], 'approvals': [], 'answers': [],
    }
    with httpx.Client(base_url=origin, headers={'Origin': origin}, trust_env=False, timeout=180) as client:
        checked_request(client, 'POST', '/api/benefits/session/personal-login',
                        json={key: own[key] for key in ('username', 'password')})
        report['runtime'] = checked_request(client, 'GET', '/api/unified/health').json()
        features = checked_request(client, 'GET', WORK+'/catalog').json()['features']
        assert len(features) == 56 and len({row['id'] for row in features}) == 56
        for feature in features:
            route = checked_request(client, 'POST', HR+'/assistant-route',
                                    json={'question': feature['example']}).json()
            steps = route.get('steps', [{'route': route}])
            actions = [step['route']['action'] for step in steps]
            expected = feature['execution']
            if expected == 'rag':
                assert all(action == 'rag' for action in actions), feature['id']
            elif expected == 'compound':
                assert len(steps) > 1 and actions[-1] == 'employee_work', feature['id']
            elif expected == 'calculation':
                assert actions == ['calculation'], feature['id']
            else:
                assert actions[0] in {'employee_work', 'leave_balance'}, feature['id']
            report['features'].append({**feature, 'actions': actions, 'passed': True})
            print(json.dumps({'feature': feature['id'], 'actions': actions}), flush=True)

        for question in ('이번 달 근무시간 확인하고 남은 연차도 알려줘.',
                         '지난달 급여 조회하고 그걸 기준으로 수당 계산해줘.'):
            route = checked_request(client, 'POST', HR+'/assistant-route', json={'question': question}).json()
            assert route['action'] == 'compound' and len(route['steps']) == 2
        report['compound_examples_passed'] = 2

        if args.exercise_approvals:
            denied = client.get('/api/control/admin/work-approvals')
            assert denied.status_code in (401, 403)
            checked_request(client, 'POST', '/api/control/session/demo', json={'role': 'hr_admin'})
            before = checked_request(client, 'POST', HR+'/assistant-route',
                                     json={'question': '내 연차 몇 개 남았어?'}).json()['result']['totals']['remaining_minutes']
            prepared = checked_request(client, 'POST', WORK+'/form-draft', data={
                'text': '12월 22일 오전 반차 신청서 작성해줘. 사유는 D01 기능 연결 확인',
            }).json()
            draft = prepared['result']['draft']
            values = {row['key']: row['value'] for row in draft['fields']}
            item = approve(client, draft, values)
            after = checked_request(client, 'POST', HR+'/assistant-route',
                                    json={'question': '내 연차 몇 개 남았어?'}).json()['result']['totals']['remaining_minutes']
            assert before-after == 240
            report['approvals'].append({'template': 'leave_request', 'id': item['id'],
                                       'status': item['status'], 'debit_minutes': before-after})
            prepared = checked_request(client, 'POST', WORK+'/form-draft',
                                       data={'text': '온보딩 체크리스트 작성해줘'}).json()
            draft = prepared['result']['draft']
            item = approve(client, draft, {row['key']: row['value'] for row in draft['fields']})
            tasks = checked_request(client, 'GET', '/api/control/admin/work-approvals/'+item['id']).json()['tasks']
            assert len(tasks) == 4
            report['approvals'].append({'template': 'onboarding', 'id': item['id'],
                                       'status': item['status'], 'department_tasks': tasks})

        if args.generate_answers:
            questions = [
                '병가 누계가 7일이 되는 날에는 어떤 증빙을 제출해야 하는지 설명해 주세요.',
                '정기 보수 지급일이 휴일이나 토요일과 겹치면 언제 지급하는지 알려 주세요.',
                '공개경쟁 채용의 전형 방법과 외부 면접위원 구성 기준을 함께 설명해 주세요.',
            ]
            for index, question in enumerate(questions, 1):
                answer = checked_request(client, 'POST', HR+'/answer', json={'question': question}).json()
                (args.output/f'answer-{index}.json').write_text(json.dumps(
                    {'question': question, 'answer': answer}, ensure_ascii=False, indent=2), encoding='utf-8')
                report['answers'].append({'question': question, 'status': answer.get('status'),
                                          'paragraphs': len(answer.get('paragraphs', [])),
                                          'sources': len(answer.get('sources', [])),
                                          'validation': answer.get('validation')})
                print(json.dumps({'answer': index, 'status': answer.get('status')}), flush=True)
    report['feature_routes_passed'] = sum(row['passed'] for row in report['features'])
    (args.output/'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'feature_routes_passed': report['feature_routes_passed'],
                      'approval_flows': len(report['approvals']), 'answers': report['answers']}), flush=True)


if __name__ == '__main__':
    main()

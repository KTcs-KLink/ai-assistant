import test from 'node:test';
import assert from 'node:assert/strict';
import { ADMIN_WORKSPACES, workspaceCommand, workspaceFromLink } from '../../web/src/hr/chatWorkspaceCommands.ts';

test('the administrator catalog opens each existing area within chat', () => {
  for (const [page, title] of ADMIN_WORKSPACES) {
    assert.deepEqual(workspaceCommand('관리자 ' + title + ' 보여줘'), {
      kind: 'admin', page, title, search: undefined,
    });
  }
  assert.equal(workspaceCommand('관리자 문의 자동 배정 열어줘').search, 'tab=routing');
  assert.equal(workspaceCommand('서류 사전검토 해줘'), null);
});

test('attendance close keeps employee prompts on the self-service route', () => {
  assert.equal(workspaceCommand('인사 담당자 근태 마감 현황 보여줘').page, 'attendance-close');
  assert.equal(workspaceCommand('관리자 이번 달 근태 마감 보여줘').page, 'attendance-close');
  assert.equal(workspaceCommand('근태 마감 보여줘'), null);
  assert.equal(workspaceFromLink('/hr/admin/attendance-close', '?period=2026-10').search, '?period=2026-10');
});

test('business commands choose a view without changing the personal HR work intent', () => {
  assert.equal(workspaceCommand('업무보고 보여줘').search, 'view=reports');
  assert.equal(workspaceCommand('보고 계획 만들어줘').start, 'plan');
  assert.equal(workspaceCommand('내 결재 차례 보여줘').start, 'todo');
  assert.equal(workspaceCommand('지출결의서 작성해줘').template, '지출결의서');
  assert.equal(workspaceCommand('출장신청서를 기안해줘').template, '출장신청서');
  assert.equal(workspaceCommand('연차 신청서 작성해줘'), null);
  assert.equal(workspaceCommand('내 업무 신청 상태 조회해줘'), null);
});

test('explicit source lookups and business links keep their selected tabs', () => {
  const command = workspaceCommand('병가 규정 원문 찾아줘');
  assert.equal(command.kind, 'library');
  assert.equal(new URLSearchParams(command.search).get('q'), '병가');
  assert.equal(workspaceCommand('병가 규정 알려줘'), null);
  assert.equal(workspaceFromLink('/hr/business', '?view=templates').search, '?view=templates');
  assert.equal(workspaceFromLink('/hr/requests', '?new=1'), '문의 등록해줘');
  assert.equal(workspaceFromLink('/api/control/admin/sources', ''), null);
});

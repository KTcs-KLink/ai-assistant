import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
import {checkedToolRoute} from '../../web/src/hr/employeeTools.ts';

const apiCode = stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/api.ts',import.meta.url),'utf8'),{mode:'transform'});
const apiURL = 'data:text/javascript;base64,' + Buffer.from(apiCode).toString('base64');
const code = stripTypeScriptTypes(readFileSync(new URL('../../web/src/hr/recruitmentReview.ts',import.meta.url),'utf8'),{mode:'transform'})
  .replace("'./api'", JSON.stringify(apiURL));
const {REVIEW,checkedApplication,checkedAssessment,checkedReviewCatalog,checkedTriage} = await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));
const id='a'.repeat(32), documentId='b'.repeat(32), sha='c'.repeat(64);
const criteria={notice_id:id,notice_revision:1,title:'시연 채용',criteria_sha256:sha,requirements:[{criterion_id:'career',text:'경력 2년 이상'}],
  required_documents:[{requirement_id:'D1',document_type:'경력증명서'}],documents_confirmed:true,documents_text:'경력증명서',
  source:'approved_notice_snapshot',approved_at:'2026-11-24',synthetic:true};
const application={application_id:id,candidate_reference:'지원자-A01',notice_id:id,notice_revision:1,criteria,
  latest_assessment_id:null,synthetic:true,access_scope:'assigned_recruitment_only',documents:[{document_id:documentId,requirement_id:'D1',
    filename:'서류.txt',source_file_sha256:sha,extraction_state:'readable',extraction_sha256:sha,masked:true,
    original_url:REVIEW+'/documents/'+documentId+'/original',pages:[{page:null,location:'텍스트 본문',text:'총 경력: 3년',text_sha256:sha,method:'text'}]}]};
const evidence={document_id:documentId,source_file_sha256:sha,page:null,location:'텍스트 본문',quote:'총 경력: 3년',quote_sha256:sha,text_sha256:sha,
  method:'text',masked:true,access_scope:'assigned_recruitment_only'};
const assessment={assessment_result:{assessment_id:id,application_id:id,notice_id:id,notice_revision:1,criteria_sha256:sha,document_sha256s:[sha],human_review_status:'pending',
  items:[{criterion_id:'career',text:'경력 2년 이상',state:'supported',reason:'표기한 경력을 비교합니다.',evidence:[evidence]}]},
  document_checks:[{requirement_id:'D1',document_type:'경력증명서',state:'received',reason:'접수됨',document_ids:[documentId]}],
  input_fingerprint:sha,freshness:'current',use_model:false,criteria,generation:{status:'not_requested',llm_calls:0},notice:'담당자 확인 필요',automatic_decision:false,synthetic:true,reviewed_at:null};

test('chat selects an assigned recruitment workflow without pretending it is SELF employee data',()=>{
  const result={kind:'recruitment_review',synthetic:true,access_scope:'assigned_recruitment_only',criteria:[criteria],applications:[]};
  assert.equal(checkedToolRoute({action:'recruitment_review',result}).action,'recruitment_review');
  assert.equal(checkedReviewCatalog(result).criteria[0].notice_revision,1);
  for (const change of [{access_scope:'ALL'},{synthetic:false},{kind:'execute_sql'}])
    assert.throws(()=>checkedToolRoute({action:'recruitment_review',result:{...result,...change}}));
});

test('submitted originals must use the same authenticated document route and approved revision',()=>{
  assert.equal(checkedApplication(application).documents[0].pages[0].page,null);
  for (const change of [a=>a.documents[0].original_url='https://evil.test/file',a=>a.notice_revision=2,
    a=>a.criteria.source='latest_draft',a=>a.access_scope='SELF',a=>a.documents[0].source_file_sha256='bad']) {
    const value=structuredClone(application);change(value);assert.throws(()=>checkedApplication(value));
  }
});

test('current assessment quotes must match an input document, page and approved criterion',()=>{
  assert.equal(checkedAssessment(assessment,application).assessment_result.human_review_status,'pending');
  for (const change of [a=>a.assessment_result.items[0].evidence[0].quote='총 경력: 99년',
    a=>a.assessment_result.items[0].evidence[0].page=1,a=>a.assessment_result.items[0].evidence[0].document_id='e'.repeat(32),
    a=>a.assessment_result.items[0].criterion_id='invented',a=>a.assessment_result.items[0].evidence=[],
    a=>a.assessment_result.notice_revision=2,a=>a.automatic_decision=true]) {
    const value=structuredClone(assessment);change(value);assert.throws(()=>checkedAssessment(value,application));
  }
});

test('retained older evidence is displayable only as a stale result',()=>{
  const changed=structuredClone(application);changed.documents=[];
  assert.throws(()=>checkedAssessment(assessment,changed));
  assert.equal(checkedAssessment({...assessment,freshness:'stale'},changed).freshness,'stale');
});

test('batch scores and queues remain bound to the approved notice document checks',()=>{
  const row={application_id:id,candidate_reference:'지원자-A01',queue:'reading_check',readiness_score:50,
    document_checks:[{requirement_id:'D1',state:'unreadable'}],criterion_checks:[{criterion_id:'career',state:'needs_review'}],
    qualification:{score:null,maximum_score:null,group:'needs_review',input_fingerprint:sha,weight_total:1,
      checks:[{rule_id:'Q1',state:'needs_review',reason:'판독 상태 확인',weight:1}]},
    review_status:'not_started',issue:null};
  const batch={kind:'recruitment_triage',criteria,rows:[row],scoring_method:'receipt_and_readability_v1',
    qualification_method:'approved_career_and_certificate_v1',
    qualification_rules:[{rule_id:'Q1',criterion_id:'career',kind:'career',text:criteria.requirements[0].text}],
    qualification_weights:{revision:0,rule_set_sha256:sha,points:null},
    checked_at:'2026-11-27T01:00:00Z',automatic_decision:false,synthetic:true,access_scope:'assigned_recruitment_only'};
  assert.equal(checkedTriage(batch,criteria).rows[0].queue,'reading_check');
  for (const change of [a=>a.rows[0].readiness_score=100,a=>a.rows[0].queue='ready_for_review',
    a=>a.rows[0].document_checks[0].requirement_id='D12',a=>a.criteria.notice_revision=2,
    a=>a.qualification_rules[0].text='공고에 없는 조건',a=>a.rows[0].qualification.score=100,
    a=>a.rows[0].qualification.group='matched',a=>a.rows[0].qualification.checks[0].rule_id='Q2',
    a=>a.automatic_decision=true,a=>a.rows.push(a.rows[0])]) {
    const value=structuredClone(batch);change(value);assert.throws(()=>checkedTriage(value,criteria));
  }
});

test('qualification scores and evidence weights honor the assigned notice points',()=>{
  const certificate={criterion_id:'requirements',text:'정보처리기사 자격증 보유'};
  const expected={...criteria,requirements:[...criteria.requirements,certificate]};
  const qualification={score:30,maximum_score:100,group:'needs_review',input_fingerprint:sha,weight_total:100,
    checks:[{rule_id:'Q1',state:'needs_review',reason:'경력 확인 대기',weight:70},
      {rule_id:'Q2',state:'supported',reason:'자격증 보유',weight:30}]};
  const row={application_id:id,candidate_reference:'지원자-A01',queue:'criteria_check',readiness_score:100,
    document_checks:[{requirement_id:'D1',state:'received'}],
    criterion_checks:[{criterion_id:'career',state:'needs_review'},{criterion_id:'requirements',state:'supported'}],
    qualification,review_status:'not_started',issue:null};
  const batch={kind:'recruitment_triage',criteria:expected,rows:[row],scoring_method:'receipt_and_readability_v1',
    qualification_method:'approved_career_and_certificate_v1',
    qualification_rules:[{rule_id:'Q1',criterion_id:'career',kind:'career',text:criteria.requirements[0].text},
      {rule_id:'Q2',kind:'certificate',...certificate}],
    qualification_weights:{revision:1,rule_set_sha256:sha,points:[{rule_id:'Q1',points:70},{rule_id:'Q2',points:30}]},
    checked_at:'2026-11-27T01:00:00Z',automatic_decision:false,synthetic:true,access_scope:'assigned_recruitment_only'};
  assert.equal(checkedTriage(batch,expected).rows[0].qualification.score,30);
  for (const change of [a=>a.rows[0].qualification.score=50,a=>a.rows[0].qualification.checks[0].weight=60,
    a=>a.rows[0].qualification.maximum_score=80,a=>a.qualification_weights.points[0].points=71,
    a=>a.qualification_weights.points.reverse()]) {
    const value=structuredClone(batch);change(value);assert.throws(()=>checkedTriage(value,expected));
  }
});

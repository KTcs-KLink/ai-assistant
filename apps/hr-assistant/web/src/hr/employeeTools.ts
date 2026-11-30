import type {CalculationDataQuery} from '../calculations/calculationData'
import type {LeaveBalanceReply} from '../calculations/leaveBalance'
import {checkedWorkReply,type WorkReply} from './employeeWork'
import type {RecruitmentReviewCatalog} from './recruitmentReview'
import {checkReferenceDraft,type ReferenceLeaveDraft} from './referenceLeave'

export interface EmployeeRecord {
  kind:'employee_record'; tool:'get_my_payroll'|'get_my_attendance';
  employee_label:string;period:string;text:string;source:string;note:string;
  fields:{label:string;value:string;detail:string}[];
  synthetic:true;access_scope:'SELF';llm_calls:0;
}
const OFFBOARDING_CHOICES = ['plan', 'handover', 'resignation', 'exit_mail', 'rules'] as const;
export type OffboardingChoice = { id: typeof OFFBOARDING_CHOICES[number]; label: string };

export type SingleToolRoute=
 | {action:'rag';tool:'search_hr_rules';execution_question?:string}
 | {action:'clarification';text:string;choices:string[];offboarding_choices?:OffboardingChoice[]}
 | {action:'leave_balance';result:LeaveBalanceReply}
 | {action:'employee_record';result:EmployeeRecord}
 | {action:'employee_work';result:WorkReply}
 | {action:'recruitment_review';result:RecruitmentReviewCatalog}
 | {action:'reference_leave';result:ReferenceLeaveDraft}
 | {action:'offboarding_mail';tool:'prepare_offboarding_mail'}
 | {action:'calculation';kind:'work'|'leave';query?:CalculationDataQuery;execution_question?:string}

export type ToolRoute=SingleToolRoute
 | {action:'compound';steps:{question:string;route:SingleToolRoute}[]}

export function checkedToolRoute(value:ToolRoute):ToolRoute {
  if(value?.action==='compound'){
    if(Array.isArray(value.steps) && value.steps.length>=2 && value.steps.length<=4
      && value.steps.every(step=>typeof step?.question==='string' && step.question.length>=2 && step.question.length<=500)){
      const steps=value.steps.map(step=>({question:step.question,route:checkedSingleRoute(step.route)}))
      if(steps.filter(step=>step.route.action==='calculation').length<=1)return {action:'compound',steps}
    }
    throw new Error('복합 업무 연결 응답을 확인하지 못했어요.')
  }
  return checkedSingleRoute(value)
}

export function toolStepLabel(route:SingleToolRoute){
  switch(route.action){
    case 'rag': return '규정 안내'
    case 'leave_balance': return '잔여 연차 조회'
    case 'employee_record': return route.result.tool==='get_my_payroll'?'급여 조회':'근태 조회'
    case 'employee_work': return route.result.title
    case 'recruitment_review': return '채용 제출서류 검토'
    case 'reference_leave': return route.result.title
    case 'offboarding_mail': return '퇴사 안내 메일 작성'
    case 'calculation': return route.kind==='leave'?'연차·연차수당 계산':'근무수당 계산'
    case 'clarification': return '요청 확인'
  }
}

function checkedSingleRoute(value:SingleToolRoute):SingleToolRoute {
  if(!value || typeof value!=='object')throw new Error('업무 연결 응답을 확인하지 못했어요.')
  if(value.action==='rag' && value.tool==='search_hr_rules'
    && (value.execution_question===undefined || (typeof value.execution_question==='string'
      && value.execution_question.length>=2 && value.execution_question.length<=500)))return value
  if(value.action==='recruitment_review' && value.result?.kind==='recruitment_review'
    && value.result.synthetic===true && value.result.access_scope==='assigned_recruitment_only'
    && Array.isArray(value.result.criteria) && Array.isArray(value.result.applications))return value
  if(value.action==='clarification' && typeof value.text==='string' && value.text.length<=500
    && Array.isArray(value.choices) && value.choices.length<=3 && value.choices.every(q=>typeof q==='string' && q.length<=100)
    && (value.offboarding_choices===undefined || (value.choices.length===0 && Array.isArray(value.offboarding_choices)
      && value.offboarding_choices.length>=2 && value.offboarding_choices.length<=3
      && new Set(value.offboarding_choices.map(choice=>choice?.id)).size===value.offboarding_choices.length
      && value.offboarding_choices.every(choice=>choice && OFFBOARDING_CHOICES.includes(choice.id)
        && typeof choice.label==='string' && choice.label.length>0 && choice.label.length<=50))))return value
  if(value.action==='leave_balance' && value.result?.kind==='leave_balance')return value
  if(value.action==='offboarding_mail' && value.tool==='prepare_offboarding_mail')return value
  if(value.action==='calculation' && ['leave','work'].includes(value.kind) && (value.query===undefined || value.query.kind===value.kind)
    && (value.execution_question===undefined || (value.kind==='work' && typeof value.execution_question==='string'
      && /^20\d{2}년 \d{1,2}월 \d{1,2}일 근무수당 계산해줘$/.test(value.execution_question))))return value
  if(value.action==='employee_work' && value.result?.kind==='employee_work')return {...value,result:checkedWorkReply(value.result)}
  if(value.action==='reference_leave')return {...value,result:checkReferenceDraft(value.result)}
  if(value.action==='employee_record'){
    const r=value.result
    if(r?.kind==='employee_record' && ['get_my_payroll','get_my_attendance'].includes(r.tool)
      && r.synthetic===true && r.access_scope==='SELF' && r.llm_calls===0
      && [r.employee_label,r.period,r.text,r.source,r.note].every(t=>typeof t==='string' && t.length<=1000)
      && Array.isArray(r.fields) && r.fields.length<=200
      && r.fields.every(f=>[f.label,f.value,f.detail].every(t=>typeof t==='string' && t.length<=300)))return value
  }
  throw new Error('업무 연결 응답을 확인하지 못했어요.')
}

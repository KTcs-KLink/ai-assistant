import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { forgetAssistantHistory, restoreAssistantHistory, saveAssistantHistory } from '../../web/src/hr/assistantHistory.ts';

const tab = new Map();
const store = {
  getItem:key => tab.get(key) ?? null,
  setItem:(key,value) => tab.set(key,value),
  removeItem:key => tab.delete(key),
};
const session = {chat_history_key:'a'.repeat(64),chat_history_expires_at:Date.now()/1000+3600};
const operatorKey = 'b'.repeat(64);
const noStaff = async () => null;
const question = n => ({id:String(n),question:'근무시간 질문 '+n,started:n,clarification:{text:'접수 '+n,choices:[]}});
function history(messages,input='') {
  return {messages,input,activeId:messages.at(-1)?.id ?? '',conversationId:'conversation-id',
    rememberedQuestions:['병가 증빙은 언제 내나요?'],calculationContext:{kind:'work',messages:['연장 3시간']},
    lastDataQuery:null,draftTurn:'',workspaceTurn:'',ragDocument:null,memoryResetRequired:false,memoryNotice:''};
}
beforeEach(() => {
  Object.defineProperty(globalThis,'sessionStorage',{configurable:true,value:store});
  forgetAssistantHistory();
});

test('restores the latest thirty exchanges, citations, composer and continuation context in this login',async()=>{
  const rows=Array.from({length:32},(_,i)=>question(i));
  rows[31]={id:'31',question:'병가 신청',started:31,answer:{paragraphs:[{text:'근거 있는 안내',citations:[{source_id:'rule-1'}]}]}};
  const state=history(rows,'작성 중인 다음 질문');
  await saveAssistantHistory(session,state);
  assert.equal(tab.size,1);
  const persisted=[...tab.values()][0];
  for(const value of ['질문','근거 있는 안내','rule-1','작성 중인 다음 질문',session.chat_history_key])
    assert.ok(!persisted.includes(value));
  assert.deepEqual(await restoreAssistantHistory(session,noStaff),{...state,messages:rows.slice(-30)});
});

test('a new login or expired session cannot restore another session’s tab',async()=>{
  await saveAssistantHistory(session,history([question(1)]));
  assert.equal(await restoreAssistantHistory({...session,chat_history_expires_at:1},noStaff),null);
  assert.equal(await restoreAssistantHistory({...session,chat_history_key:'c'.repeat(64)},noStaff),null);
});

test('a page reload marks only unfinished turns as interrupted and retains completed compound steps',async()=>{
  const pending={id:'busy',question:'처리 중',started:9};
  await saveAssistantHistory(session,history([pending,{...pending,id:'group',steps:[question(1),pending]}]));
  const {messages}=await restoreAssistantHistory(session,noStaff);
  assert.ok(messages[0].interrupted);
  assert.deepEqual(messages[1].steps,[question(1),{...pending,interrupted:true}]);
});

test('late writes cannot resurrect a cleared chat or drop a newer answer',async()=>{
  const older=saveAssistantHistory(session,history([question(1)]));
  const newer=saveAssistantHistory(session,history([question(2)]));
  await Promise.all([older,newer]);
  assert.deepEqual((await restoreAssistantHistory(session,noStaff)).messages,[question(2)]);
  const saving=saveAssistantHistory(session,history([question(3)]));
  forgetAssistantHistory();
  await saving;
  assert.equal(await restoreAssistantHistory(session,noStaff),null);
});

test('staff answers and draft input need the same separately authenticated operator session',async()=>{
  const staff={id:'operator',question:'입사자 명단 조회',started:4,onboarding:{text:'담당자 결과',historyKey:operatorKey}};
  const snap=history([question(1),staff],'입사 담당자 입력');
  await saveAssistantHistory(session,snap);
  assert.deepEqual(await restoreAssistantHistory(session,async()=>operatorKey),snap);
  for(const key of [null,'c'.repeat(64)]){
    const restored=await restoreAssistantHistory(session,async()=>key);
    assert.deepEqual(restored.messages,[question(1)]);
    assert.equal(restored.input,'');
  }
});

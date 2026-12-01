// Exercise the real TS request/response contract without a browser or network.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { webcrypto } from "node:crypto";

const source = readFileSync(new URL("../../web/src/hr/api.ts", import.meta.url), "utf8");
const code = stripTypeScriptTypes(source, { mode: "transform" });
const api = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const cid = "12345678-1234-4234-8234-123456789abc";
const first = "병가 진단서는 언제 제출해요?", followup = "그럼 같은 사유면요?";
const policy = { enabled: true, version: "hr-question-memory-v1", temporary: true, same_session_only: true,
  questions_only: true, assistant_answers_stored: false, persistent: false, ttl_seconds: 3600,
  max_turns: 6, max_chars: 2400, reset_required_on_overflow: true };
const memory = (turns, chars, stored = true) => ({ ...policy, stored_turns: turns, stored_chars: chars,
  remaining_turns: 6 - turns, remaining_chars: 2400 - chars, overflow_requires_reset: false, current_question_stored: stored });
const base = { company: "KEPCO", ktcs_applicable: false, human_approved: false, employee_data_sent: false,
  status: "needs_review", paragraphs: [], sources: [], missing_information: ["고용형태를 확인해 주세요."], notice: "한전 참고자료", provider_calls: [] };
const metadata = { version: "hr-live-561-memory-20261115-v1", prompts: Object.fromEntries(
  ["intent", "answer", "review", "memory"].map(key => [key, { sha256: "a".repeat(64) }])) };
const response = { ...base, conversation_id: cid, conversation_memory: memory(1, first.length), prompt_metadata: metadata,
  conversation_context: { status: "none", history_turns: 0, used_turns: [], assistant_answers_used: false,
    history_as_evidence: false, current_question_preserved: true } };
assert.deepEqual(api.conversationQuestion(first, null), { question: first });
assert.deepEqual(api.conversationQuestion(followup, cid), { question: followup, conversation_id: cid });
assert.throws(() => api.conversationQuestion(first, "../other-session"));
assert.equal((await api.checkedAnswer(response, first, [])).conversation_id, cid);
const second = { ...response, conversation_memory: memory(2, first.length + followup.length),
  conversation_context: { ...response.conversation_context, status: "follow_up", history_turns: 1, used_turns: [1] },
  understanding: { status: "needs_clarification", intents: ["sick_leave"], interpreted_as: "병가", employment: "unspecified",
    explicit_conditions: ["같은 사유"], clarification: "어떤 병가 대상인가요?", original_question_preserved: true,
    employee_profile_sent: false, eligibility_decision: false, context_used: true,
    context_conditions: [], context_topics: [{ origin: "history", turn: 1, quote: "병가" }] } };
await api.checkedAnswer(second, followup, [first]);
await assert.rejects(api.checkedAnswer({ ...second, conversation_memory: { ...second.conversation_memory, assistant_answers_stored: true } }, followup, [first]));
await assert.rejects(api.checkedAnswer({ ...second, conversation_context: { ...second.conversation_context, history_as_evidence: true } }, followup, [first]));
await assert.rejects(api.checkedAnswer({ ...second, understanding: { ...second.understanding,
  context_topics: [{ origin: "history", turn: 1, quote: "이전 AI가 허락했음" }] } }, followup, [first]));
await assert.rejects(api.checkedAnswer({ ...second, understanding: { ...second.understanding, explicit_conditions: ["진단서"] } }, followup, [first]));
await assert.rejects(api.checkedAnswer({ ...second, conversation_memory: memory(1, first.length) }, followup, [first]));
await api.checkedAnswer({ ...second, conversation_memory: memory(1, first.length, false) }, followup, [first]);
const overflow = { ...base, validation: "CONVERSATION_RESET_REQUIRED", conversation_id: cid,
  conversation_memory: { ...memory(6, 60, false), overflow_requires_reset: true } };
await api.checkedAnswer(overflow, followup, Array(6).fill("이전 질문"));
const fetches = [];
globalThis.fetch = async (path, options) => { fetches.push({ path, options }); return new Response(null, { status: 204 }); };
await api.clearConversation(cid);
assert.equal(fetches.length, 1);
assert.equal(fetches[0].path, "/api/benefits/hr/conversations/" + cid);
assert.equal(fetches[0].options.method, "DELETE");
assert.equal(fetches[0].options.credentials, "include");
assert.equal(fetches[0].options.body, undefined);
console.log("HR conversation client contract checks passed (network/model calls: 0)");

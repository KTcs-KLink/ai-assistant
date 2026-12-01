import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type DragEvent } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  ArrowRight,
  ArrowUpRight,
  Bell,
  BookOpen,
  ChevronDown,
  Image as ImageIcon,
  ImagePlus,
  List,
  LoaderCircle,
  PanelRightClose,
  PanelRightOpen,
  Paperclip,
  Plus,
  Search,
  Send,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import {
  HR,
  TEAM_CHAT,
  HrError,
  checkedAnswer,
  checkedConversationPolicy,
  clearConversation,
  conversationQuestion,
  isConversationId,
  isHrStaff,
  request,
  type EvidenceSource,
  type HrAnswer,
  type ConversationMemory,
  type ConversationMemoryPolicy,
  type HrSession,
} from "./api";
import { useHr } from "./HrContext";
import { currentSource } from "./HrKnowledge";
import { RetrievalConnection } from "./RetrievalView";
import { WorkspaceDialog } from "./HrWorkspaceShell";
import { isWorkCampusView, WorkCampusLink, WorkCampusPanel } from "./WorkCampusLink";
import { DeskSourceReader, DeskWelcome, EmployeeDeskLayout } from "./EmployeeDesk";
import { AssistantAnswer, answerForCopy } from "./AssistantAnswer";
import {
  AssistantEvidence,
  validateAssistantSource,
} from "./AssistantEvidence";
import "./assistant.css";
import { AnswerFeedback, HrEmployeeInbox } from "./HrWorkflows";
import { ensureEmployeeSession } from "./workflows";
import { acceptedCalculationMessages, type CalculationContext, type CalculationReply } from "../calculations/chatCalculation";
import type { CalculationFormValues } from "../calculations/calculationForm";
import { applyQuestionToDataQuery, dataQueryForQuestion, hasManualWorkWage, isCalculationDatabaseRequest, type CalculationDataQuery } from "../calculations/calculationData";
import { calculationKind, chatCalculationKind, isLeaveBalanceLookup, type CalculationKind } from "../calculations/classifyCalculation";
import {checkedLeaveBalance,leaveDays} from '../calculations/leaveBalance';
import { CalculationMessage } from "./CalculationMessage";
import {checkedToolRoute,toolStepLabel,type SingleToolRoute,type ToolRoute,type OffboardingChoice} from './employeeTools';
import {
  checkedWorkReply, draftReply, getDraft, workDraftCommand, workTemplatePath, WORK,
  type WorkDraftConversation, type WorkAlert, type WorkPurpose, type WorkReply,
} from './employeeWork';
import { EmployeeWorkCard } from './EmployeeWorkCard';
import { PayrollInvestigationControls, continueInvestigation, isInvestigationTime, isPayrollInvestigationQuestion,
  type InvestigationAction } from './PayrollInvestigationControls';
import { ReferenceLeaveCard, ReferenceLeaveFeatures } from './ReferenceLeaveCard';
import { checkLeaveInputs, LEAVE_TEMPLATES, type LeaveTemplate } from './referenceLeave';
import { ATTENDANCE_PROMPTS, CompanyAttendanceAccess, CompanyAttendanceMessage, companyAttendanceQuery,
  useCompanyAttendance } from './CompanyAttendance';
import { EmployeeWorkAttachment, EmployeeWorkCatalog } from './EmployeeWorkDialogs';
import type { UploadedPdf } from './PdfRag';
import { RecruitmentArchive, RecruitmentCard, RecruitmentRolePicker, RecruitmentTemplateList } from './RecruitmentCard';
import { RecruitmentReview } from './RecruitmentDocumentReview';
import { checkedReviewCatalog } from './recruitmentReview';
import { availableRecruitmentTemplates, latestRecruitmentStatus, loadRecruitmentDraft, prepareRecruitment, recruitmentArchive,
  recruitmentArchiveQuestion, recruitmentStatusQuestion, recruitmentTemplatesQuestion, type RecruitmentDraft } from './recruitment';
import { continuesRecruitment, recruitmentDraftCommand, recruitmentStartReply, START_RECRUITMENT } from './recruitmentChat';
import { ChatEmployeeInquiry } from './HrEmployee';
import { HrDocumentReview } from './HrDocumentReview';
import ChatWorkspace from './ChatWorkspace';
import { isStaffWorkspace, workspaceCommand, type ChatWorkspaceRequest } from './chatWorkspaceCommands';
import { FORM_TEXT_LIMIT, isFormDraftNote, isFormDraftRequest, isFormFieldInput, prepareFormDraft, prepareFormDraftFromChat,
  type FormDraftEditor, type FormDraftResult } from './formDraft';
import { OnboardingChatCard } from './OnboardingChatCard';
import { OFFBOARDING_PROMPT, offboardingDraftInput } from './offboarding';
import { referenceFormInput } from './referenceForms';
import { onboardingAccess, onboardingAction, runOnboardingAction, TODAY_NEW_HIRES, type OnboardingReply } from './onboardingChat';
import { useEmployeeDatabase, useTeamCloudDemo } from './ReferenceDataBoundary';
import { readTeamChatPhoto, TeamCloudResult, type TeamChatResult, type TeamChatSelection } from './TeamCloudChat';
import { forgetAssistantHistory, interruptUnfinished, restoreAssistantHistory, saveAssistantHistory,
  type AssistantHistory, type ChatMessage } from './assistantHistory';
import { ControlError } from './operations';
import { isAppointmentPolicyQuestion, isProfileChangeInput, isProfileChangeRequest } from './appointments';
import { isCommonDraftTarget, isCommonFieldInput, isCommonPolicyQuestion } from './commonWork';
import OutreachCard from './OutreachCard';
import { prepareOutreach, type OutreachTurn } from './outreach';
import { isOutreachRequest } from './outreachCommands';
import MemoReportCard from './MemoReportCard';
import {
  isReportMemo, memoReportCommand, memoReportHint, memoReportSelection, memoReportTitle, readReportImage, supplementReportMemo, validateReportImage,
  MEMO_REPORT_LIMIT, MEMO_REPORT_OPTIONS, REPORT_IMAGE_ACCEPT, REPORT_TITLES,
  type MemoReportFollowup, type MemoReportId, type MemoReportMode, type ReportImage,
} from './memoReport';

const ATTENDANCE_CALCULATION_PROMPT = {
  topic: '근태 계산', question: '근무시간 출근 09:00 퇴근 18:00 휴게 1시간 계산해줘',
};
const PROMPTS = [
  { topic: "복지", question: "복지혜택 추천해줘" },
  { topic: "휴가·증빙", question: "병가 때 진단서는 언제 제출해야 하나요?" },
  { topic: "급여", question: "정기 급여 지급일은 언제인가요?" },
  { topic: "근무시간", question: "업무 사정으로 휴게시간을 바꿀 수 있나요?" },
  ATTENDANCE_CALCULATION_PROMPT,
  {
    topic: "휴가 절차",
    question: "휴가는 미리 허가받아야 하나요?",
  },
];
const PERSONAL_PROMPTS = [
  { topic: '휴가 플래너', question: '12월에 연차 4일로 길게 쉬는 계획 추천해줘' },
  { topic: '휴직·복직', question: '휴직 준비부터 복직까지 도와줘' },
  { topic: '업무 목록', question: '채팅 업무 목록 보여줘' },
  { topic: '복지', question: '내 복지혜택 추천해줘' },
  { topic: '근태 마감', question: '이번 달 근태 마감 전에 내가 처리할 것만 알려줘' },
  { topic: '연차', question: '연차 몇 개 남았어?' },
  { topic: '급여', question: '이번 달 근무수당 차이 조사해줘' },
];
const COMPANY_WELFARE_PROMPTS = [
  { topic: '내 복지', question: '내 인사정보로 받을 수 있는 복지혜택을 정리해줘' },
];
function Waiting({ started, lookup=false }: { started: number;lookup?:boolean }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = setInterval(
      () => setSeconds(Math.floor((Date.now() - started) / 1000)),
      1000,
    );
    return () => clearInterval(timer);
  }, [started]);
  return (
    <div className="sa-waiting">
      <LoaderCircle size={17} />
      <div>
        <strong role="status">{lookup?'DB에서 잔여 연차를 조회하고 있어요.':'질문과 근거 원문을 확인하고 있어요.'}</strong>
        <span aria-live="off">
          {seconds}초 경과 · {lookup?'조회가 완료되면 바로 알려드릴게요.':'답변 확인까지 몇 분이 걸릴 수 있어요.'}
        </span>
      </div>
    </div>
  );
}
export function HrSaasAssistant({host}: {host: HTMLDivElement | null}) {
  const {session, state} = useHr();
  if (!session || state !== 'connected') return null;
  return <AssistantSession key={session.chat_history_key ?? session.account_id ?? session.mode} session={session} host={host} />;
}

function AssistantSession({host,session}: {host: HTMLDivElement | null; session: HrSession}) {
  const employeeDatabase = useEmployeeDatabase();
  const teamCloud = useTeamCloudDemo();
  const onboardingAllowed = !teamCloud && (isHrStaff(session) || (!employeeDatabase && session.mode === 'reference'));
  const [initial, setInitial] = useState<AssistantHistory | null>();
  const {chat_history_key,chat_history_expires_at} = session;
  useEffect(() => {
    const controller = new AbortController();
    void restoreAssistantHistory({chat_history_key,chat_history_expires_at}, async () =>
      onboardingAllowed ? (await onboardingAccess(controller.signal)).history_key ?? null : null
    ).then(snapshot => { if (!controller.signal.aborted) setInitial(snapshot); });
    return () => controller.abort();
  }, [chat_history_key,chat_history_expires_at,onboardingAllowed]);
  if (initial === undefined) return host && createPortal(<p role="status">대화를 불러오는 중이에요.</p>,host);
  return <AssistantConversation host={host} initial={initial} session={session} onboardingAllowed={onboardingAllowed} />;
}

function AssistantConversation({host,initial,session,onboardingAllowed}: {
  host: HTMLDivElement | null; initial: AssistantHistory | null; session: HrSession; onboardingAllowed: boolean;
}) {
  const { refresh, readiness } = useHr();
  const teamCloud = useTeamCloudDemo();
  const attendance = useCompanyAttendance(!teamCloud);
  const location = useLocation(),
    navigate = useNavigate();
  const desk = location.pathname.replace(/\/$/, '') === '/hr/desk';
  const campusOpen = isWorkCampusView(location.search);
  const [deskRulesOnly, setDeskRulesOnly] = useState(initial?.deskRulesOnly ?? false);
  const rulesComposer = desk && deskRulesOnly;
  const incomingTemplate = host && !teamCloud ? new URLSearchParams(location.search).get('form') : null;
  const incoming =
    host && typeof location.state?.draftQuestion === "string"
      ? location.state.draftQuestion.trim()
      : "";
  const [input, setInput] = useState<string>(() =>
      incoming.length >= 2 && incoming.length <= 500 ? incoming : initial?.input ?? "",
    ),
    [messages, setMessages] = useState<ChatMessage[]>(initial?.messages ?? []),
    [pending, setPending] = useState(false),
    [activeId, setActiveId] = useState(initial?.activeId ?? ""),
    [panelOpen, setPanelOpen] = useState(false),
    [compact, setCompact] = useState(
      () => window.matchMedia("(max-width: 1100px)").matches,
    ),
    [sourceMode, setSourceMode] = useState<"answer" | "search" | "review">(
      "search",
    ),
    [source, setSource] = useState<EvidenceSource | null>(null),
    [reviewQuery, setReviewQuery] = useState(""),
    [sourceLoading, setSourceLoading] = useState(false),
    [sourceError, setSourceError] = useState(""),
    [questionListOpen, setQuestionListOpen] = useState(false),
    [copiedId, setCopiedId] = useState(""),
    [copyError, setCopyError] = useState(""),
    [calculationContext, setCalculationContext] = useState<CalculationContext | null>(initial?.calculationContext ?? null),
    [, setMemoryPolicy] = useState<ConversationMemoryPolicy | null>(null),
    [, setConversationMemory] = useState<ConversationMemory | null>(null),
    [memoryResetRequired, setMemoryResetRequired] = useState(initial?.memoryResetRequired ?? false),
    [memoryNotice, setMemoryNotice] = useState(initial?.memoryNotice ?? ""),
    [resetting, setResetting] = useState(false);
  const hasPersonalWork = session?.data_scope === 'SELF';
  const staff = isHrStaff(session);
  const referenceMode = session?.mode === 'reference';
  const [referenceLeaveOpen, setReferenceLeaveOpen] = useState(false);
  const companySession = session?.mode === 'supabase';
  const onboardingNext = messages.at(-1)?.onboarding?.next;
  const staffKey = messages.filter(message => message.onboarding?.historyKey).at(-1)?.onboarding?.historyKey;
  const lastStaffKey = messages.at(-1)?.onboarding?.historyKey;
  const [staffView,setStaffView] = useState<{host:HTMLDivElement; key:string} | null>(null);
  useEffect(() => {
    if (!host || !staffKey || !onboardingAllowed) return;
    const controller = new AbortController();
    const check = async () => {
      setStaffView(null);
      const access = await onboardingAccess(controller.signal).catch(() => null);
      if (controller.signal.aborted) return;
      if (access?.history_key !== staffKey) {
        setMessages(previous => previous.filter(message => !message.staffTurn && !message.onboarding?.historyKey));
        if (lastStaffKey) setInput('');
      } else {
        setStaffView({host,key:staffKey});
      }
    };
    void check();
    window.addEventListener('focus',check);
    return () => { controller.abort(); window.removeEventListener('focus',check); };
  }, [host,staffKey,lastStaffKey,onboardingAllowed]);
  const [draftTurn, setDraftTurn] = useState(initial?.draftTurn ?? '');
  const [workspaceTurn, setWorkspaceTurn] = useState(initial?.workspaceTurn ?? '');
  const latestRecruitment = messages.filter(message => message.recruitment).at(-1);
  const latestOutreach = messages.filter(message => message.outreach).at(-1);
  const waitingForRecruitmentRole = messages.at(-1)?.waitingForRecruitmentRole === true;
  const recentNotice = messages.at(-1)?.recruitment;
  const activeRecruitment = recentNotice && (['draft','pending_review','returned'].includes(recentNotice.status)
    || recentNotice.status==='approved' && recentNotice.design?.custom_recruitment)
    ? recentNotice : null;
  const draftNeedsRole = activeRecruitment?.design?.custom_recruitment && !activeRecruitment.values.role;
  const updateRecruitment = useCallback((messageId: string, recruitment: RecruitmentDraft) => {
    setMessages(previous => previous.map(message => message.id === messageId && message.recruitment
      && message.recruitment.id === recruitment.id
      && message.recruitment.revision <= recruitment.revision ? {...message,recruitment} : message));
  }, []);
  const activeDraft = useRef<WorkDraftConversation>(null);
  const activeApproval = useRef<FormDraftEditor>(null);
  const [workCatalog, setWorkCatalog] = useState<'examples' | 'forms' | null>(null);
  const [workLaunchError, setWorkLaunchError] = useState('');
  const [workAttachment, setWorkAttachment] = useState<WorkPurpose | null>(null);
  const [ragDocument, setRagDocument] = useState<UploadedPdf | null>(initial?.ragDocument ?? null);
  const onboardingInput = ragDocument ? null : onboardingAction(input, onboardingNext);
  const longOnboardingInput = onboardingInput?.kind === 'register' || onboardingInput?.kind === 'first-day'
    || onboardingNext?.kind === 'registration' || onboardingNext?.kind === 'addresses';
  const longOffboardingInput = !ragDocument && offboardingDraftInput(input);
  const longReferenceInput = !hasPersonalWork && !ragDocument && referenceFormInput(input);
  const [reportImage, setReportImage] = useState<File | null>(null);
  const [reportImageDragging, setReportImageDragging] = useState(false);
  const [reportImageLoading, setReportImageLoading] = useState(false);
  const reportImageInput = useRef<HTMLInputElement>(null);
  const reportUpload = useRef<AbortController>(null);
  const canAttachReportImage = !rulesComposer && !pending && !resetting && !ragDocument && !reportImageLoading;
  const clearReportImage = useCallback(() => {
    reportUpload.current?.abort();
    reportUpload.current = null;
    setReportImage(null);
    setReportImageDragging(false);
    setReportImageLoading(false);
  }, []);
  const lastReportProfile = useRef<MemoReportId | null>(null);
  const teamReport = useRef<string | null>(null);
  const teamInquiry = useRef('');
  const reportFollowup = useRef<{ turnId: string; followup: MemoReportFollowup } | null>(null);
  const changeReportFollowup = useCallback((turnId: string, followup: MemoReportFollowup | null) => {
    if (followup) reportFollowup.current = { turnId, followup };
    else if (reportFollowup.current?.turnId === turnId) reportFollowup.current = null;
  }, []);
  const pastedMemo = useRef(false);
  const memoReportInput = !ragDocument && (memoReportCommand(input)
    || isReportMemo(input, pastedMemo.current));
  const longFormInput = teamCloud || longOnboardingInput || longOffboardingInput || longReferenceInput || !ragDocument && (
    Boolean(reportImage || memoReportInput) || (hasPersonalWork && (
      isFormDraftRequest(input) || isFormDraftNote(input) || recruitmentDraftCommand(input,waitingForRecruitmentRole) !== null
      || (activeRecruitment && (continuesRecruitment(input,activeRecruitment.design?.custom_recruitment)
      || draftNeedsRole && recruitmentStartReply(input)))
    || ((draftTurn || workspaceTurn) && isFormFieldInput(input))
    ))
  );
  useEffect(() => () => reportUpload.current?.abort(), []);
  const [alerts, setAlerts] = useState<WorkAlert[]>([]);
  const [alertRevision, setAlertRevision] = useState(0);
  const refreshAlerts = () => setAlertRevision(value => value + 1);
  useEffect(() => {
    setAlerts([]);
    if (teamCloud || !hasPersonalWork) return;
    const current = new AbortController();
    const load = () => void request<{ items: WorkAlert[] }>(WORK + '/alerts', 'GET', undefined, current.signal)
      .then(result => { if (!current.signal.aborted) setAlerts(result.items); }).catch(() => {});
    load();
    const timer = window.setInterval(() => { if (!document.hidden) load(); }, 60000);
    return () => { current.abort(); window.clearInterval(timer); };
  }, [hasPersonalWork, session?.account_id, alertRevision, teamCloud]);
  const payrollCatalog=useRef<Promise<boolean>|null>(null),lastDataQuery=useRef<CalculationDataQuery|null>(initial?.lastDataQuery ?? null);
  const getPayrollEnabled=useCallback(()=>{
    if(!payrollCatalog.current) payrollCatalog.current=request<{enabled:boolean}>(HR+'/calculation-data/catalog').then(value=>value.enabled===true).catch(()=>false);
    return payrollCatalog.current;
  },[]);
  useEffect(()=>{if (!teamCloud && !companySession && hasPersonalWork) void getPayrollEnabled()},[companySession, getPayrollEnabled, hasPersonalWork, teamCloud]);
  const [quickPrompts,setQuickPrompts]=useState(PROMPTS);
  useEffect(()=>{
    if (teamCloud || companySession) return;
    if (referenceMode) return;
    const current=new AbortController();
    void request<{items:{id:string;question:string;ready:boolean;frequency:number}[]}>(HR+'/answer-cache','GET',undefined,current.signal)
      .then(value=>{
        const ready = value.items.filter(item=>item.ready);
        if (ready.length) setQuickPrompts([ATTENDANCE_CALCULATION_PROMPT,
          ...ready.map(item=>({topic:'빠른 규정 답변',question:item.question}))]);
      })
      .catch(()=>{});
    return()=>current.abort();
  },[companySession,referenceMode,teamCloud]);
  const controller = useRef<AbortController | null>(null),
    sourceController = useRef<AbortController | null>(null),
    transcript = useRef<HTMLDivElement>(null),
    composer = useRef<HTMLTextAreaElement>(null),
    conversationId = useRef<string | null>(initial?.conversationId ?? null),
    rememberedQuestions = useRef<string[]>(initial?.rememberedQuestions ?? []);
  const {chat_history_key, chat_history_expires_at} = session;
  useLayoutEffect(() => {
    void saveAssistantHistory({chat_history_key, chat_history_expires_at}, {
      messages,input,deskRulesOnly,activeId,calculationContext,draftTurn,workspaceTurn,ragDocument,memoryResetRequired,memoryNotice,
      conversationId:conversationId.current, rememberedQuestions:rememberedQuestions.current,
      lastDataQuery:lastDataQuery.current,
    });
  }, [chat_history_key,chat_history_expires_at,messages,input,deskRulesOnly,activeId,calculationContext,draftTurn,workspaceTurn,
      ragDocument,memoryResetRequired,memoryNotice]);
  const accountKey = session?.company_session_key ?? session?.account_id;
  const accountOwner=useRef(accountKey);
  useEffect(()=>{
    if(accountOwner.current===accountKey)return;
    accountOwner.current=accountKey;
    controller.current?.abort();sourceController.current?.abort();controller.current=null;
    setPending(false);setMessages([]);setInput('');setActiveId('');setQuestionListOpen(false);
    setCalculationContext(null);setPanelOpen(false);setSource(null);setSourceLoading(false);setSourceError('');
    setWorkCatalog(null);setWorkAttachment(null);setWorkLaunchError('');setRagDocument(null);
    clearReportImage();
    setDraftTurn('');setWorkspaceTurn('');
    conversationId.current=null;rememberedQuestions.current=[];lastDataQuery.current=null;payrollCatalog.current=null;
  },[accountKey, clearReportImage]);
  useEffect(() => {
    const field = composer.current;
    if (!field) return;
    field.style.height = "auto";
    field.style.height = Math.max(28, Math.min(field.scrollHeight, 160)) + "px";
  }, [input,host]);
  const activeTurn = messages.find(message=>message.id===activeId || message.steps?.some(step=>step.id===activeId));
  const active = activeTurn?.steps?.find(step=>step.id===activeId)
    ?? activeTurn?.steps?.find(step=>step.answer?.sources.length)
    ?? activeTurn;
  useEffect(() => {
    if (!incoming) return;
    if (incoming.length >= 2 && incoming.length <= 500) setInput(incoming);
    navigate(location.pathname + location.search, {
      replace: true,
      state: null,
    });
  }, [incoming, location.pathname, location.search, navigate]);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 1100px)");
    const changed = () => {
      setCompact(media.matches);
      setPanelOpen(false);
    };
    media.addEventListener("change", changed);
    return () => media.removeEventListener("change", changed);
  }, []);
  useEffect(
    () => () => {
      controller.current?.abort();
      sourceController.current?.abort();
    },
    [],
  );
  useEffect(() => {
    const container = transcript.current,
      latest = container?.lastElementChild,
      target = latest?.querySelector(".chat-calculation-total") ?? latest;
    if (container && target && messages.length)
      container.scrollTop +=
        target.getBoundingClientRect().top -
        container.getBoundingClientRect().top -
        18;
  }, [messages, pending, host]);
  useEffect(() => {
    if (!copiedId) return;
    const timer = setTimeout(() => setCopiedId(""), 2500);
    return () => clearTimeout(timer);
  }, [copiedId]);
  function resetSource() {
    sourceController.current?.abort();
    sourceController.current = null;
    setSource(null);
    setSourceLoading(false);
    setSourceError("");
  }
  function currentForm() {
    return activeDraft.current ?? activeApproval.current;
  }
  function formOutcome(result: FormDraftResult, turnId: string, updateCurrent: boolean): Partial<ChatMessage> {
    setCalculationContext(null);
    setPanelOpen(false);
    if (result.kind === 'clarification') return {clarification:{text:result.text,choices:[]}};
    const editor = updateCurrent ? currentForm() : null;
    if (editor?.target === result.target) {
      if (!Object.keys(result.fields).length)
        return {clarification:{text:'채울 수 있는 값을 확인하지 못했어요. 날짜나 항목별 내용을 알려 주세요.',choices:[]}};
      const continuation = result.kind === 'employee' && (isCommonDraftTarget(result.target) || !!editor.values) ? result.result : null;
      if (editor.apply(result.fields)) return {
        employeeWork:{kind:'employee_work',title:result.kind==='employee'?result.result.title:result.title,
          text:continuation?.text ?? (result.target === 'employee:profile_change'
            ? '열린 인사정보 변경 신청서에 추가했어요. ‘작성 내용 확인해줘’로 누락 항목과 시연 결재선을 확인해 주세요.'
            : '확인한 내용을 열린 양식에 추가했어요.'),
          synthetic:result.kind==='employee'?result.result.synthetic:true,
          ...(result.kind==='employee'?{company:result.result.company,data_source:result.result.data_source}:{}),
          access_scope:'SELF',
          tables:continuation?.tables ?? [],
          sources:continuation?.sources ?? []},
      };
    }
    if (result.kind === 'employee') {
      setWorkspaceTurn('');
      setDraftTurn(turnId);
      return {employeeWork:result.result};
    }
    setDraftTurn('');
    setWorkspaceTurn(turnId);
    return {workspace:{kind:'business',title:result.title,search:'view=approvals',prepared:result}};
  }
  function addMemoReportTurn(question: string, outcome: Pick<ChatMessage, 'memoReport' | 'reportChoice'>) {
    if (controller.current || resetting || ragDocument || reportUpload.current) return;
    const id = crypto.randomUUID();
    setInput('');
    pastedMemo.current = false;
    setWorkLaunchError('');
    setDraftTurn('');
    setWorkspaceTurn('');
    setPanelOpen(false);
    setActiveId(id);
    setMessages(previous => [...previous, {
      id, question, started: Date.now(), ...outcome,
    }]);
  }

  function openMemoReport(profile: MemoReportMode, memo = '', label?: string) {
    if (controller.current || resetting || ragDocument || reportUpload.current) return;
    if (profile !== 'auto') lastReportProfile.current = profile;
    const question = label ?? (profile === 'auto' ? memo : REPORT_TITLES[profile] + ' 작성해줘');
    addMemoReportTurn(question, { memoReport: { profile, memo } });
  }

  function stageReportImage(files: ArrayLike<File>) {
    if (!canAttachReportImage || reportUpload.current || !files.length) return;
    if (files.length > 1) {
      setWorkLaunchError('메모 이미지는 한 번에 한 장을 첨부해 주세요.');
      return;
    }
    const file = files[0];
    try {
      validateReportImage(file);
    } catch (reason) {
      setWorkLaunchError(reason instanceof Error ? reason.message : '메모 이미지를 첨부하지 못했어요.');
      return;
    }
    setReportImage(file);
    setWorkLaunchError('');
    composer.current?.focus();
  }

  function dragReportImage(event: DragEvent<HTMLDivElement>) {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = canAttachReportImage ? 'copy' : 'none';
    setReportImageDragging(canAttachReportImage);
  }

  function dropReportImage(event: DragEvent<HTMLDivElement>) {
    const { files, types } = event.dataTransfer;
    if (!files.length && !types.includes('Files')) return;
    event.preventDefault();
    setReportImageDragging(false);
    stageReportImage(files);
  }

  async function sendReportImage(file: File, text: string) {
    if (!canAttachReportImage || reportUpload.current || controller.current) return;
    const report = memoReportCommand(text, true);
    const caption = report?.memo ?? text.trim();
    if (!reportMemoWithinLimit(caption)) return;
    const current = new AbortController();
    reportUpload.current = current;
    setReportImageLoading(true);
    setReportImageDragging(false);
    setWorkLaunchError('');
    let image: Pick<ReportImage, 'name' | 'memo'>;
    let needsReview = false;
    try {
      if (teamCloud) {
        const scan = await readTeamChatPhoto(file);
        image = { name: file.name, memo: scan.text };
        needsReview = scan.needsReview;
      } else {
        image = await readReportImage(file, AbortSignal.any([current.signal, AbortSignal.timeout(40000)]));
      }
    } catch (reason) {
      if (!current.signal.aborted) setWorkLaunchError(reason instanceof Error ? reason.message : '메모 이미지를 읽지 못했어요.');
      return;
    } finally {
      if (reportUpload.current === current) {
        reportUpload.current = null;
        setReportImageLoading(false);
      }
    }
    if (current.signal.aborted) return;
    const memo = [caption, image.memo].filter(Boolean).join('\n\n');
    if (!reportMemoWithinLimit(memo)) return;
    const label = ['메모 이미지 · ' + image.name, text.trim()].filter(Boolean).join('\n\n');
    setReportImage(null);
    if (teamCloud) {
      if (needsReview) {
        setInput(memo);
        setWorkLaunchError('판독한 내용을 확인하고 다시 보내 주세요.');
        composer.current?.focus();
        return;
      }
      const profile = report?.profile ?? memoReportHint(memo);
      void sendTeam(memo, profile ? { profile } : {}, label);
      return;
    }
    openMemoReport(report?.profile ?? memoReportHint(memo) ?? 'auto', memo, label);
  }

  function submitComposer() {
    if (reportImage) {
      void sendReportImage(reportImage, input);
      return;
    }
    const awaiting = reportFollowup.current;
    const question = input.trim();
    if (!rulesComposer && !ragDocument && awaiting && awaiting.turnId === messages.at(-1)?.id) {
      const memo = supplementReportMemo(awaiting.followup, question);
      if (memo && !memoReportCommand(question) && !isFormDraftRequest(question) && !isFormDraftNote(question) && !isOutreachRequest(question)
        && !isLeaveBalanceLookup(question) && !workspaceCommand(question) && !isCommonPolicyQuestion(question)
        && !isAppointmentPolicyQuestion(question)) {
        if (reportMemoWithinLimit(memo)) openMemoReport(awaiting.followup.profile, memo, question);
        return;
      }
    }
    void send(input, undefined, undefined, {rulesOnly: rulesComposer});
  }

  function pasteIntoChat(event: ClipboardEvent<HTMLTextAreaElement>) {
    if (ragDocument) return;
    const image = Array.from(event.clipboardData.items).find(item => item.kind === 'file' && item.type.startsWith('image/'));
    const file = image?.getAsFile();
    if (file) {
      event.preventDefault();
      stageReportImage([file]);
      return;
    }
    pastedMemo.current = !!event.clipboardData.getData('text/plain').trim();
  }

  function reportMemoWithinLimit(memo: string) {
    if (memo.length <= MEMO_REPORT_LIMIT) return true;
    setWorkLaunchError('보고서에 사용할 메모가 6,000자를 넘었어요. 내용을 나눠 작성해 주세요.');
    return false;
  }

  async function sendTeam(text: string, selection: TeamChatSelection = {}, label?: string) {
    if (controller.current || resetting || reportUpload.current) return;
    const question = text.trim();
    if ((!question && !selection.template) || !reportMemoWithinLimit(question)) return;

    const current = new AbortController();
    const id = crypto.randomUUID();
    const mail = isOutreachRequest(question);
    const chosenReport = mail ? null : teamReport.current;
    const options = mail ? { mail_context: teamInquiry.current }
      : chosenReport ? { profile: chosenReport } : {};
    const staffTurn = staff && /첫\s*출근|입사\s*안내|온보딩/u.test(question);
    controller.current = current;
    setPending(true);
    setInput('');
    setWorkLaunchError('');
    setActiveId(id);
    setMessages(previous => [...previous, { id, question: label ?? question, started: Date.now(), staffTurn }]);
    try {
      const result = await request<TeamChatResult>(TEAM_CHAT, 'POST',
        { text: question, ...options, ...selection }, AbortSignal.any([current.signal, AbortSignal.timeout(30000)]));
      current.signal.throwIfAborted();
      if (!result || typeof result.kind !== 'string') throw new HrError(0, '업무 응답을 확인하지 못했어요.');
      if (!mail && !Object.keys(selection).length && !chosenReport) teamInquiry.current = question;
      if (chosenReport) teamReport.current = null;
      setMessages(previous => previous.map(message => message.id === id ? { ...message, teamResult: result } : message));
    } catch (reason) {
      if (current.signal.aborted) return;
      if (reason instanceof HrError && reason.status === 401) void refresh();
      const error = reason instanceof Error ? reason.message : '팀 인사 업무에 연결하지 못했어요.';
      setMessages(previous => previous.map(message => message.id === id ? { ...message, error } : message));
      setInput(value => value || question);
    } finally {
      if (controller.current === current) {
        controller.current = null;
        setPending(false);
        requestAnimationFrame(() => composer.current?.focus());
      }
    }
  }

  async function send(text: string, formValues?: CalculationFormValues, dataOverride?:CalculationDataQuery|null,
    options: { rulesOnly?: boolean; selectedNotice?: string; investigationAction?: InvestigationAction; offboardingSelection?: OffboardingChoice } = {}) {
    if (teamCloud) return sendTeam(text);
    const { rulesOnly = false, selectedNotice, investigationAction, offboardingSelection } = options;
    if (controller.current || resetting || reportUpload.current) return;
    let question = text.trim();
    const firstDayInput = !rulesOnly && onboardingNext?.kind === 'first-day' ? onboardingAction(question, onboardingNext) : null;
    const canUseReport = !rulesOnly && !formValues && dataOverride === undefined && !ragDocument && firstDayInput?.kind !== 'first-day';
    if (canUseReport) {
      const reportChoice = messages.at(-1)?.reportChoice;
      const selectedReport = reportChoice && memoReportSelection(question);
      if (selectedReport) {
        const memo = reportChoice.memo;
        if (reportMemoWithinLimit(memo)) openMemoReport(selectedReport, memo);
        return;
      }
      const report = memoReportCommand(question);
      if (report) {
        const memo = report.memo;
        if (!reportMemoWithinLimit(memo)) return;
        const profile = report.profile ?? memoReportHint(memo)
          ?? (memo && report.refersToMemo ? lastReportProfile.current : null);
        if (profile || memo) openMemoReport(profile ?? 'auto', memo, report.command);
        else addMemoReportTurn(report.command, { reportChoice: { memo } });
        return;
      }
    }
    const wasPasted = pastedMemo.current;
    pastedMemo.current = false;
    const outreachRequest = !rulesOnly && !formValues && dataOverride === undefined && isOutreachRequest(question);
    const outreachApprovalHelp = !rulesOnly && !formValues && dataOverride === undefined && latestOutreach && !draftTurn && !workspaceTurn
      && /^(?:이대로|그대로|이\s*내용으로)\s*보내\s*(?:줘|주세요)[.!?]*$/.test(question);
    const plainChat = !rulesOnly && !outreachRequest && !outreachApprovalHelp && !ragDocument && !formValues && dataOverride===undefined && !selectedNotice && !offboardingSelection;
    const onboardingRequest = plainChat ? firstDayInput ?? onboardingAction(question, onboardingNext) : null;
    const personalText = !rulesOnly && hasPersonalWork && !onboardingRequest && !ragDocument && !formValues && dataOverride === undefined && !offboardingSelection;
    const recentInvestigation = messages.at(-1)?.employeeWork?.payroll_investigation;
    const investigationTurn = investigationAction ?? (personalText && !calculationContext && recentInvestigation?.pending
      && isInvestigationTime(question) ? { flow: recentInvestigation, answer: question } : undefined);
    const payrollIntent = !!investigationTurn || (personalText && isPayrollInvestigationQuestion(question));
    const canOpenForm = personalText && !payrollIntent;
    const requestedWorkspace = canOpenForm ? workspaceCommand(question) : null;
    const requestsForm = canOpenForm && isFormDraftRequest(question);
    const formNote = canOpenForm && !requestedWorkspace && !requestsForm && isFormDraftNote(question);
    let balanceLookup=!rulesOnly && !offboardingSelection && !onboardingRequest && !ragDocument && !formValues && dataOverride===undefined && isLeaveBalanceLookup(question);
    const canAnswerRecruitmentPrompt = !selectedNotice && !requestedWorkspace && !requestsForm && !formNote && !balanceLookup;
    const recruitmentCommand = canOpenForm ? recruitmentDraftCommand(question,waitingForRecruitmentRole && canAnswerRecruitmentPrompt) : null;
    const recruitmentBody = recruitmentCommand?.body ?? null;
    if (staff && recruitmentBody === '') {
      const waitingForRole = recruitmentCommand?.template==='jobkorea_custom';
      const prompt = waitingForRole
        ? '어떤 직무를 채용할까요? 카드에서 고르거나 직무명과 채용 조건을 입력해 주세요.'
        : '입력창 둘째 줄에 직무명이나 공고 내용을 적고 전송해 주세요.';
      const draftInput = waitingForRole ? '' : question + '\n';
      if (messages.at(-1)?.clarification?.text !== prompt) {
        const id = crypto.randomUUID();
        setMessages(previous => [...previous,{id,question,started:Date.now(),waitingForRecruitmentRole:waitingForRole,
          clarification:{text:prompt,choices:[]}}]);
        setActiveId(id);
      }
      resetSource();
      setCalculationContext(null);
      setDraftTurn('');
      setWorkspaceTurn('');
      setInput(draftInput);
      requestAnimationFrame(() => {
        const field = composer.current;
        if (field?.value === draftInput) {
          field.focus();
          field.setSelectionRange(draftInput.length,draftInput.length);
        }
      });
      return;
    }
    const checkingRecruitment = canOpenForm && recruitmentStatusQuestion(question);
    const listingRecruitment = canOpenForm && recruitmentArchiveQuestion(question);
    const listingTemplates = canOpenForm && recruitmentTemplatesQuestion(question);
    const noticeToOpen = canOpenForm ? selectedNotice : undefined;
    const recruitmentToContinue = canOpenForm && !checkingRecruitment && !listingRecruitment && !listingTemplates && !noticeToOpen && recruitmentBody === null
      && activeRecruitment && (continuesRecruitment(question,activeRecruitment.design?.custom_recruitment)
        || draftNeedsRole && canAnswerRecruitmentPrompt && recruitmentStartReply(question))
      ? activeRecruitment : null;
    const recruitmentRequest = checkingRecruitment || listingRecruitment || listingTemplates || !!noticeToOpen
      || recruitmentBody !== null || recruitmentToContinue !== null;
    if (canUseReport && !recruitmentRequest && isReportMemo(question, wasPasted)
      && (!isFormDraftNote(question) || isReportMemo(question, false))) {
      if (reportMemoWithinLimit(question)) openMemoReport('auto', question);
      return;
    }
    const staffAccessDenied = (!onboardingAllowed && !!onboardingRequest) || (!staff && (
      recruitmentRequest || !!requestedWorkspace && isStaffWorkspace(requestedWorkspace)
    ));
    const useExistingWorkspace = requestedWorkspace && (requestedWorkspace.kind !== 'business'
      || requestedWorkspace.start !== 'draft' || !requestedWorkspace.template);
    const commonInput = canOpenForm && isCommonFieldInput(question, currentForm()?.target);
    const profileInput = canOpenForm && isProfileChangeInput(question, currentForm()?.target);
    const openFieldInput = canOpenForm && currentForm()?.acceptsField?.(question);
    const profileRequest = canOpenForm && !profileInput && isProfileChangeRequest(question);
    const appointmentPolicy = isAppointmentPolicyQuestion(question);
    const newForm = !useExistingWorkspace && !commonInput && !profileInput && !appointmentPolicy && (requestsForm || profileRequest);
    const fillTarget = canOpenForm && !newForm && (!formNote || openFieldInput || commonInput || profileInput) && !appointmentPolicy
      && !isCommonPolicyQuestion(question) && (openFieldInput || isFormFieldInput(question, currentForm()?.target) || profileInput || commonInput) ? currentForm()?.target ?? '' : '';
    const formRequest = newForm || !!fillTarget;
    const automaticForm = formNote && !formRequest && !appointmentPolicy && !balanceLookup && !recruitmentRequest;
    let kind = rulesOnly || outreachRequest || outreachApprovalHelp || offboardingSelection || ragDocument || balanceLookup || formRequest || recruitmentRequest || onboardingRequest || payrollIntent ? null
      : formValues?.kind ?? dataOverride?.kind ?? chatCalculationKind(question, calculationContext, rememberedQuestions.current.length > 0);
    let regulationQuestion = question;
    let plannedQuery:CalculationDataQuery|null=null;
    const largeOnboardingRequest = onboardingRequest?.kind === 'register' || onboardingRequest?.kind === 'first-day'
      || onboardingRequest?.kind === 'roster' && !!onboardingRequest.addresses;
    const largeOffboardingRequest = !ragDocument && offboardingDraftInput(question);
    const largeReferenceRequest = !hasPersonalWork && !ragDocument && referenceFormInput(question);
    if (rulesOnly && question.length > 500) return;
    if (question.length < (kind || investigationTurn || onboardingRequest ? 1 : 2)
      || question.length > (outreachRequest || formRequest || automaticForm || recruitmentRequest || largeOnboardingRequest || largeOffboardingRequest || largeReferenceRequest ? FORM_TEXT_LIMIT : 500))
      return;
    const current = new AbortController(),
      id = crypto.randomUUID();
    controller.current = current;
    setPending(true);
    setInput("");
    setCopyError("");
    resetSource();
    setActiveId(id);
    setMessages((previous) => [
      ...previous,
      { id, question: staffAccessDenied ? '인사담당자 전용 업무' : offboardingSelection?.label ?? question, started: Date.now(),staffTurn:onboardingRequest?.kind==='register' || onboardingRequest?.kind==='first-day' || onboardingRequest?.kind==='invalid-addresses'
          || (onboardingRequest?.kind==='roster' && !!onboardingRequest.addresses),
        calculationKind:kind ?? undefined,
        calculationValues:formValues,leaveBalanceLookup:hasPersonalWork && balanceLookup },
    ]);
    let receivedConversationId: string | null = null;
    function update(values:Partial<ChatMessage>,stepId?:string) {
      if (values.employeeWork?.draft) setDraftTurn(stepId ?? id);
      if (values.steps) {
        const draftSteps = values.steps.filter(step => step.employeeWork?.draft);
        if (draftSteps.length === 1) setDraftTurn(draftSteps[0].id);
      }
      setMessages(items=>items.map(item=>{
        if(item.id!==id)return item;
        if(!stepId)return {...item,...values};
        return {...item,steps:item.steps?.map(step=>step.id===stepId?{...step,...values}:step)};
      }));
    }
    async function askRegulation(query:string) {
      receivedConversationId=null;
      let requestId="";
      const raw=await request<HrAnswer>(HR+"/answer","POST",
        {...conversationQuestion(query,conversationId.current),...(ragDocument ? {document_ids:[ragDocument.id]} : {})},
        AbortSignal.any([current.signal,AbortSignal.timeout(540000)]),
        response=>{requestId=response.headers.get("X-Klink-Meter-Id")??""});
      receivedConversationId=isConversationId(raw.conversation_id)?raw.conversation_id:null;
      if (ragDocument && raw.retrieval?.document_ids?.join(',') !== ragDocument.id)
        throw new HrError(0,'질문한 PDF와 답변의 검색 범위가 달라요.');
      if(conversationId.current && receivedConversationId && conversationId.current!==receivedConversationId)
        throw new HrError(0,"대화 연결이 달라졌어요. 새 대화를 시작해 주세요.");
      const answer=await checkedAnswer(raw,query,rememberedQuestions.current);
      current.signal.throwIfAborted();
      const basic=answer.answer_method==="GENERAL_CONVERSATION" || answer.answer_method==="LOCAL_RESPONSE";
      if(answer.conversation_id && answer.conversation_memory){
        conversationId.current=answer.conversation_id;
        if(answer.conversation_memory.current_question_stored)rememberedQuestions.current.push(query);
        setConversationMemory(answer.conversation_memory);
        setMemoryPolicy(checkedConversationPolicy(answer.conversation_memory));
        setMemoryResetRequired(answer.conversation_memory.overflow_requires_reset);
        setMemoryNotice(answer.conversation_memory.overflow_requires_reset
          ?"질문을 계속하려면 ‘새 대화’를 눌러 주세요."
          :basic || answer.conversation_memory.current_question_stored?"":"이번 질문은 기억에 추가하지 않았어요. 확인할 내용을 다시 구체적으로 질문해 주세요.");
      }
      void refresh();
      return {answer,requestId,basic};
    }
    async function calculate(query:string,kind:CalculationKind,planned:CalculationDataQuery|null,stepId?:string, fresh=false) {
      const ending=/^계산\s*(종료|취소|그만)$/.test(query);
      const manualRequested=/직접\s*입력|수동\s*(?:입력|계산)/.test(query);
      const dbRequested = isCalculationDatabaseRequest(query);
      const suppliedWage = !formValues && dataOverride === undefined && !planned && !stepId
        && kind === 'work' && hasManualWorkWage(query);
      const activeCalculation=!stepId && !fresh && !ending && calculationContext?.kind===kind?calculationContext:null;
      const previous = !manualRequested && !dbRequested && dataOverride === undefined
        && !(suppliedWage && activeCalculation?.data_query) ? activeCalculation : null;
      const history=!formValues && previous?[...previous.messages,query]:[query];
      const values=ending?undefined:formValues??(manualRequested?activeCalculation:previous)?.form_values;
      let dataQuery:CalculationDataQuery|null=null;
      if(!ending && !manualRequested && !suppliedWage){
        if(planned)dataQuery=planned;
        else if(dataOverride!==undefined)dataQuery=dataOverride;
        else if(previous && previous.data_query!==undefined)dataQuery=previous.data_query;
        else if(hasPersonalWork && await getPayrollEnabled())dataQuery=dataQueryForQuestion(kind,query,lastDataQuery.current??(session?.data_scenario?{kind,scenario:session.data_scenario,period:new Date().toISOString().slice(0,7),include_cash:false}:null));
        if(dataQuery)dataQuery=applyQuestionToDataQuery(dataQuery,query,dataOverride!==undefined);
      }
      update({calculationQuery:dataQuery},stepId);
      const calculation=await request<CalculationReply>(HR+"/calculation-chat","POST",
        {kind,messages:history,form_values:values,data_query:dataQuery,data_revision:previous?.data_revision,rules_revision:previous?.rules_revision},current.signal);
      current.signal.throwIfAborted();
      if(calculation.kind!==kind || calculation.llm_calls!==0 || !Array.isArray(calculation.missing) || !Array.isArray(calculation.summary))
        throw new Error("계산 응답 형식을 확인하지 못했어요.");
      update({calculation},stepId);
      if(calculation.data_source)lastDataQuery.current=calculation.data_source.query;
      setCalculationContext(calculation.status==='cancelled'?null:{kind,messages:acceptedCalculationMessages(history,calculation),form_values:calculation.form_values??values,data_query:calculation.data_source?.query??dataQuery,data_revision:calculation.data_source?.snapshot_id,rules_revision:calculation.rules_revision});
    }
    function readOutcome(route:SingleToolRoute):Partial<ChatMessage> {
      if(route.action==='leave_balance')return {leaveBalance:checkedLeaveBalance(route.result)};
      if(route.action==='employee_record')return {employeeRecord:route.result};
      if(route.action==='employee_work')return {employeeWork:checkedWorkReply(route.result)};
      if(route.action==='recruitment_review')return {recruitmentReview:checkedReviewCatalog(route.result)};
      if(route.action==='reference_leave')return {referenceLeave:route.result,leaveBalanceLookup:false};
      if(route.action==='clarification')return {clarification:{text:route.text,choices:route.choices,offboardingChoices:route.offboarding_choices}};
      return {};
    }
    function answerFailure(reason:unknown) {
      if(receivedConversationId && !conversationId.current)conversationId.current=receivedConversationId;
      if(conversationId.current && reason instanceof HrError && [0,401,404,409].includes(reason.status)){
        setMemoryResetRequired(true);
        setMemoryNotice("대화 기억이 만료되었거나 연결을 확인할 수 없어요. 새 대화를 시작해 주세요.");
      }
    }
    async function runExitMail(question:string, stepId?:string) {
      if (!onboardingAllowed) {
        update({clarification:{text:'입·퇴사 안내 메일은 인사담당자 계정에서 작성할 수 있어요.',choices:[]}},stepId);
        return;
      }
      setDraftTurn('');
      setWorkspaceTurn('');
      setCalculationContext(null);
      setPanelOpen(false);
      const exitMailRequest = {question, choice:stepId ? undefined : offboardingSelection};
      let onboarding: OnboardingReply;
      try {
        onboarding = await runOnboardingAction({kind:'exit-notice', question}, undefined, current.signal);
      } catch (reason) {
        current.signal.throwIfAborted();
        onboarding = {text:reason instanceof Error ? reason.message : '퇴사 안내 메일을 준비하지 못했어요.',
          needsAccess:reason instanceof ControlError && reason.status === 401};
      }
      current.signal.throwIfAborted();
      update({onboarding, exitMailRequest, calculationKind:undefined, leaveBalanceLookup:false}, stepId);
    }
    async function runCompound(plan:Extract<ToolRoute,{action:'compound'}>) {
      setCalculationContext(null);
      setPanelOpen(false);
      const steps=plan.steps.map(({question,route},index):ChatMessage=>{
        const step={id:id+'-'+index,question,label:route.action==='rag'?question:toolStepLabel(route),started:Date.now(),
          calculationKind:route.action==='calculation'?route.kind:undefined};
        try{return {...step,...readOutcome(route)}}
        catch(reason){return {...step,error:reason instanceof Error?reason.message:"조회 결과를 확인하지 못했어요."}}
      });
      update({steps,calculationKind:undefined});
      for(const [index,{route,question}] of plan.steps.entries()){
        current.signal.throwIfAborted();
        const stepId=steps[index].id;
        try{
          if(route.action==='rag'){
            const {answer,requestId}=await askRegulation(route.execution_question ?? question);
            update({answer,requestId},stepId);
          }else if(route.action==='offboarding_mail'){
            await runExitMail(question,stepId);
          }else if(route.action==='calculation'){
            const calculationQuestion=route.execution_question ?? question;
            await calculate(calculationQuestion,route.kind,(route.query?dataQueryForQuestion(route.kind,calculationQuestion,route.query):null),stepId);
          }
        }catch(reason){
          if(current.signal.aborted)return;
          if(route.action==='rag')answerFailure(reason);
          if(reason instanceof HrError && reason.status===401)void refresh();
          update({error:reason instanceof Error?reason.message:"이 요청의 결과를 확인하지 못했어요."},stepId);
        }
      }
    }
    try {
      if (rulesOnly) {
        // The answer endpoint applies the same scope, local guardrails and citation checks.
        // A reader asking about a rule must not start a personal lookup or draft.
        const { answer, requestId } = await askRegulation(question);
        setCalculationContext(null);
        update({answer, requestId});
        setSourceMode('answer');
        setPanelOpen(false);
        return;
      }
      if (staffAccessDenied) {
        update({clarification:{text:'이 업무는 인사담당자 계정으로 로그인한 뒤 이용할 수 있어요.',choices:[]}});
        return;
      }
      if (onboardingRequest) {
        setDraftTurn('');
        setWorkspaceTurn('');
        setCalculationContext(null);
        setPanelOpen(false);
        const result = await runOnboardingAction(onboardingRequest, onboardingNext, current.signal);
        current.signal.throwIfAborted();
        if (onboardingRequest.kind === 'signout') setMessages(items => items.filter(item => !item.staffTurn && !item.onboarding?.historyKey));
        update({onboarding: result.needsAccess ? {...result, next: onboardingNext} : result});
        return;
      }
      if (companySession) {
        const route = checkedToolRoute(await request<ToolRoute>(HR + '/assistant-route', 'POST', { question }, current.signal));
        current.signal.throwIfAborted();
        if (route.action === 'offboarding_mail') {
          await runExitMail(question);
        } else if (route.action === 'employee_work' || route.action === 'clarification') {
          update({ ...readOutcome(route), calculationKind: undefined, leaveBalanceLookup: false });
        } else {
          update({ clarification: { text: '회사 복지 조회나 신청 초안을 요청해 주세요.', choices: [COMPANY_WELFARE_PROMPTS[0].question] },
            calculationKind: undefined, leaveBalanceLookup: false });
        }
        return;
      }
      let payrollRoute: ToolRoute | undefined;
      if (investigationTurn) {
        const reply = await continueInvestigation(investigationTurn, current.signal);
        current.signal.throwIfAborted();
        setCalculationContext(null);
        setDraftTurn('');
        setPanelOpen(false);
        update({ employeeWork: reply, calculationKind: undefined });
        return;
      }
      if (payrollIntent) {
        payrollRoute = checkedToolRoute(await request<ToolRoute>(HR+'/assistant-route','POST',{question},current.signal));
        current.signal.throwIfAborted();
        if (payrollRoute.action === 'employee_work' || payrollRoute.action === 'clarification') {
          setCalculationContext(null);
          setDraftTurn('');
          setPanelOpen(false);
          update({ ...readOutcome(payrollRoute), calculationKind: undefined });
          return;
        }
      }
      if (!referenceMode) await ensureEmployeeSession(current.signal);
      current.signal.throwIfAborted();
      if (outreachApprovalHelp) {
        update({clarification:{text:'수신자와 최종 내용을 확인한 뒤 Gmail 문의 카드의 마지막 승인 항목을 선택하고 발송 버튼을 눌러 주세요. 채팅 문구만으로는 전송하지 않아요.',choices:[]},calculationKind:undefined});
        return;
      }
      if (outreachRequest) {
        const turns: OutreachTurn[] = [];
        for (const message of messages) {
          turns.push({role:'user',text:message.question});
          const answer = message.answer?.paragraphs.map(value => value.text).join('\n');
          if (answer) turns.push({role:'assistant',text:answer});
        }
        turns.push({role:'user',text:question});
        const outreach = await prepareOutreach(turns,current.signal);
        current.signal.throwIfAborted();
        setDraftTurn(''); setWorkspaceTurn(''); setCalculationContext(null); setPanelOpen(false);
        update({outreach,calculationKind:undefined,leaveBalanceLookup:false});
        return;
      }
      if (recruitmentRequest) {
        const result = listingRecruitment ? {recruitmentArchive:await recruitmentArchive(current.signal)}
          : listingTemplates ? {recruitmentTemplates:await availableRecruitmentTemplates(current.signal)} : {
          recruitment: noticeToOpen ? await loadRecruitmentDraft(noticeToOpen,current.signal)
            : checkingRecruitment ? await latestRecruitmentStatus(current.signal)
            : await prepareRecruitment(recruitmentBody ?? question,recruitmentToContinue,current.signal,id,recruitmentCommand?.template),
        };
        current.signal.throwIfAborted();
        setDraftTurn('');
        setWorkspaceTurn('');
        setCalculationContext(null);
        setPanelOpen(false);
        update(result.recruitmentArchive ? {recruitmentArchive:result.recruitmentArchive,leaveBalanceLookup:false}
          : result.recruitmentTemplates ? {recruitmentTemplates:result.recruitmentTemplates,leaveBalanceLookup:false}
          : result.recruitment ? {recruitment:result.recruitment,leaveBalanceLookup:false} : {clarification:{
          text:'아직 작성한 채용공고가 없어요. 채용공고 작성을 시작할 수 있어요.',
          choices:[START_RECRUITMENT],
        }});
        return;
      }
      if (formRequest) {
        const form = await prepareFormDraft(question, fillTarget || (profileRequest ? 'employee:profile_change' : ''), current.signal, undefined,
          fillTarget ? currentForm()?.values?.() : undefined);
        current.signal.throwIfAborted();
        update({...formOutcome(form,id,!!fillTarget),calculationKind:undefined,leaveBalanceLookup:false});
        return;
      }
      if (automaticForm) {
        const form = await prepareFormDraftFromChat(question, current.signal);
        current.signal.throwIfAborted();
        if (form) {
          update({...formOutcome(form,id,false),calculationKind:undefined,leaveBalanceLookup:false});
          return;
        }
        if (question.length > 500) {
          update({clarification:{text:'작성할 업무가 여러 가지로 보이거나 어떤 양식인지 확인하기 어려워요. 사용할 서식이나 작성하려는 업무를 알려 주세요.',choices:[]},calculationKind:undefined});
          return;
        }
      }
      const longDraft = question.length > 500 && (largeReferenceRequest || largeOffboardingRequest);
      const gate=longDraft ? null : await request<{hit:boolean;answer:HrAnswer|null;hr_question?:string}>(
        HR+'/chat-preflight','POST',conversationQuestion(question,conversationId.current),current.signal);
      if(gate?.hit && gate.answer){
        const answer=await checkedAnswer(gate.answer,question,rememberedQuestions.current);
        if(current.signal.aborted)return;
        setMessages(items=>items.map(item=>item.id===id?{...item,answer,calculationKind:undefined}:item));
        setPanelOpen(false);
        return;
      }
      if (gate?.hr_question) {
        question = gate.hr_question;
        balanceLookup = !formValues && dataOverride === undefined && isLeaveBalanceLookup(question);
        kind = balanceLookup ? null : formValues?.kind ?? dataOverride?.kind ?? chatCalculationKind(question, calculationContext, rememberedQuestions.current.length > 0);
        update({calculationKind:kind ?? undefined,leaveBalanceLookup:hasPersonalWork && balanceLookup});
      }
      if (ragDocument) {
        setCalculationContext(null);
        const {answer,requestId}=await askRegulation(question);
        update({answer,requestId,calculationKind:undefined,leaveBalanceLookup:false});
        setSourceMode('answer');setPanelOpen(false);
        return;
      }
      if (attendance.session && !formValues && dataOverride === undefined) {
        const result = await companyAttendanceQuery(question, current.signal);
        current.signal.throwIfAborted();
        if (result) {
          setCalculationContext(null);
          setPanelOpen(false);
          update({ attendance:result, calculationKind:undefined, leaveBalanceLookup:false });
          return;
        }
      }
      const workspace = !payrollIntent && canOpenForm ? workspaceCommand(question) : null;
      const referenceTemplates = !hasPersonalWork && workspace?.kind === 'business' && workspace.search === 'view=templates';
      const referenceDraftCommand = !hasPersonalWork && workspace?.kind === 'business' && workspace.start === 'draft';
      if (workspace && !referenceTemplates && !referenceDraftCommand) {
        setDraftTurn('');
        setCalculationContext(null);
        setWorkspaceTurn(id);
        setPanelOpen(false);
        update({workspace, calculationKind: undefined});
        return;
      }
      const command = !payrollIntent && !formValues && dataOverride === undefined && hasPersonalWork ? workDraftCommand(question) : null;
      const editor = activeDraft.current;
      const requestApproval = command === 'submit' ? currentForm()?.requestApproval : undefined;
      const input = command === 'input' ? editor?.input : undefined;
      if (command === 'review' || command === 'submit' || command === 'leave_submit' || input) {
        kind = null;
        setCalculationContext(null);
        let text = '먼저 확인하거나 제출할 문서를 이 대화에서 열어 주세요.';
        if (command === 'leave_submit' && !editor?.annualLeave) {
          text = '먼저 연차를 사용할 날짜와 신청 사유를 알려 주세요.';
        } else if (input) {
          text = await input(question, current.signal);
        } else if (requestApproval) {
          text = await requestApproval();
        } else if (editor) {
          text = await (command === 'review' ? editor.review(current.signal) : editor.submit(current.signal));
        }
        current.signal.throwIfAborted();
        update({ employeeWork: {
          kind: 'employee_work', title: editor?.title ?? '업무 신청', text, synthetic: editor?.target !== 'employee:benefit_request',
          ...(editor?.target === 'employee:benefit_request' ? {company:'KEPCO' as const,data_source:'KEPCO_ORIGINAL' as const}:{}),
          access_scope: 'SELF', tables: [], sources: [],
        }, calculationKind: undefined });
        setPanelOpen(false);
        return;
      }
      setDraftTurn('');
      const asksSeparateQuestion=/(?:알려\s*주고|보여\s*주고|조회\s*(?:하고|해서)|설명\s*(?:하고|해서)|그리고|그\s*다음)/.test(question);
      const attendanceClose = /(?:근태|출퇴근|근무\s*기록)\s*마감/.test(question);
      const continuation=!payrollIntent && calculationContext && kind===calculationContext.kind && !calculationKind(question) && !balanceLookup && !asksSeparateQuestion && !attendanceClose;
      const suppliedWorkWage = kind === 'work' && !asksSeparateQuestion && hasManualWorkWage(question);
      if (!formValues && dataOverride === undefined && !continuation && !suppliedWorkWage) {
        const previous = messages.at(-1)?.employeeWork;
        const correction = session?.mode === 'reference' && previous?.data_source === 'USER_INPUT'
          ? previous.attendance_correction : undefined;
        const route=payrollRoute ?? checkedToolRoute(await request<ToolRoute>(HR+'/assistant-route','POST',
          correction ? {question, attendance_correction:correction} : {question: referenceTemplates ? '서식 목록 보여줘' : question,offboarding_choice:offboardingSelection?.id},current.signal));
        if(current.signal.aborted)return;
        if(route.action==='compound'){
          await runCompound(route);
          return;
        }
        if(route.action==='offboarding_mail'){
          await runExitMail(question);
          return;
        }
        if(route.action==='leave_balance' || route.action==='employee_record' || route.action==='employee_work' || route.action==='recruitment_review' || route.action==='reference_leave' || route.action==='clarification'){
          setCalculationContext(null);
          update({...readOutcome(route),calculationKind:undefined,leaveBalanceLookup:false});
          setPanelOpen(false);return;
        }
        kind=route.action==='calculation'?route.kind:null;
        if (route.action === 'rag') regulationQuestion = route.execution_question ?? question;
        if (route.action==='calculation' && route.execution_question) {
          update({calculationKind:route.kind});
          await calculate(route.execution_question,route.kind,dataQueryForQuestion(route.kind,route.execution_question,route.query),undefined,true);
          return;
        }
        plannedQuery=route.action==='calculation' && route.query?dataQueryForQuestion(route.kind,question,route.query):null;
        update({calculationKind:kind??undefined});
      }
      if (kind) {
        await calculate(question,kind,plannedQuery);
        return;
      }
      // A new information question ends collection even if its answer fails.
      setCalculationContext(null);
      const {answer,requestId}=await askRegulation(regulationQuestion);
      update({answer,requestId});
      setActiveId(id);
      setSourceMode("answer");
      setPanelOpen(false);
    } catch (reason) {
      if (!current.signal.aborted) {
        if (onboardingRequest) {
          const needsAccess = reason instanceof ControlError && reason.status === 401;
          update({onboarding: {
            text: reason instanceof Error ? reason.message : '신규 입사자 요청을 처리하지 못했어요.',
            needsAccess, next: onboardingNext,
          }});
          return;
        }
        if(!kind && !recruitmentRequest && !payrollIntent)answerFailure(reason);
        setMessages((previous) =>
          previous.map((message) =>
            message.id === id
              ? {
                  ...message,
                  waitingForRecruitmentRole:waitingForRecruitmentRole && recruitmentCommand?.template==='jobkorea_custom',
                  error:
                    reason instanceof Error
                      ? reason.message
                      : "답변을 확인하지 못했어요.",
                }
              : message,
          ),
        );
        if (reason instanceof HrError && reason.status === 401) void refresh();
      }
    } finally {
      if (controller.current === current) {
        controller.current = null;
        setPending(false);
      }
    }
  }
  const addWork = useCallback((question: string, result: WorkReply) => {
    const id = crypto.randomUUID();
    setDraftTurn(result.draft ? id : '');
    setMessages(previous => [...previous, { id, question, employeeWork: result, started: Date.now() }]);
    setActiveId(id);
    setPanelOpen(false);
  }, []);
  function openWorkspace(workspace: ChatWorkspaceRequest) {
    if(session?.mode==='reference'){setWorkLaunchError('신청·결재에는 실제 업무 자료와 시스템 연결이 필요합니다.');return;}
    if (isStaffWorkspace(workspace) && !staff) {
      setWorkLaunchError('이 업무는 인사담당자 계정으로 로그인한 뒤 이용할 수 있어요.');
      return;
    }
    const id = crypto.randomUUID();
    setDraftTurn('');
    setCalculationContext(null);
    setWorkspaceTurn(id);
    setMessages(previous => [...previous, { id, question: workspace.title, workspace, started: Date.now() }]);
    setActiveId(id);
    setPanelOpen(false);
  }
  const openWorkDraft = useCallback(async (path: string, signal?: AbortSignal) => {
    const owner = accountOwner.current;
    const draft = await getDraft(path, signal);
    if (signal?.aborted || accountOwner.current !== owner) return;
    addWork(draft.title, draftReply(draft));
    setWorkCatalog(null);
    setWorkspaceTurn('');
  }, [addWork]);
  const clearTemplateRequest = useCallback(() => {
    const params = new URLSearchParams(location.search);
    if (!params.has('form')) return;
    params.delete('form');
    navigate({ pathname: location.pathname, search: params.toString() }, { replace: true });
  }, [location.pathname, location.search, navigate]);
  useEffect(() => {
    if (incomingTemplate === null || pending || resetting) return;
    const load = new AbortController();
    if (referenceMode && Object.prototype.hasOwnProperty.call(LEAVE_TEMPLATES, incomingTemplate)) {
      setWorkLaunchError('');
      void checkLeaveInputs({ template: incomingTemplate as LeaveTemplate, intent: 'draft', values: {} }, load.signal)
        .then(draft => {
          if (load.signal.aborted) return;
          const id = crypto.randomUUID();
          setCalculationContext(null);
          setMessages(previous => [...previous, { id, question: draft.title, referenceLeave: draft, started: Date.now() }]);
          setActiveId(id);
          setPanelOpen(false);
        })
        .catch(() => { if (!load.signal.aborted) setWorkLaunchError('작성 양식을 열지 못했어요. 휴가·휴직 기능에서 다시 선택해 주세요.'); })
        .finally(() => { if (!load.signal.aborted) clearTemplateRequest(); });
      return () => load.abort();
    }
    const path = workTemplatePath(incomingTemplate);
    if (!hasPersonalWork || !path) {
      setWorkLaunchError(hasPersonalWork ? '작성 양식을 찾지 못했어요.' : '이 양식은 업무 자료와 시스템 연결이 필요해요.');
      clearTemplateRequest();
      return;
    }
    setWorkLaunchError('');
    void openWorkDraft(path, load.signal)
      .catch(() => {
        if (!load.signal.aborted) setWorkLaunchError('작성 양식을 열지 못했어요. 서식 보관함에서 다시 선택해 주세요.');
      })
      .finally(() => {
        if (!load.signal.aborted) clearTemplateRequest();
      });
    return () => load.abort();
  }, [incomingTemplate, hasPersonalWork, referenceMode, pending, resetting, session?.account_id, clearTemplateRequest, openWorkDraft]);
  function stop() {
    controller.current?.abort();
    controller.current = null;
    setPending(false);
    setMessages(previous => previous.map(interruptUnfinished));
  }
  async function clear() {
    if (resetting) return;
    clearTemplateRequest();
    stop();
    reportUpload.current?.abort();
    setResetting(true);
    try {
      if (conversationId.current) {
        try { await clearConversation(conversationId.current); }
        catch (reason) {
          if (!(reason instanceof HrError) || ![401, 404].includes(reason.status)) throw reason;
        }
      }
    } catch {
      setMemoryNotice("이전 대화의 기억을 지우지 못했어요. 잠시 후 새 대화를 다시 눌러 주세요.");
      setMemoryResetRequired(true);
      setResetting(false);
      return;
    }
    conversationId.current = null;
    teamReport.current = null;
    teamInquiry.current = '';
    forgetAssistantHistory();
    rememberedQuestions.current = [];
    setConversationMemory(null);
    setMemoryResetRequired(false);
    setMemoryNotice("");
    setDeskRulesOnly(false);
    resetSource();
    setMessages([]);
    setRagDocument(null);
    clearReportImage();
    pastedMemo.current = false;
    lastReportProfile.current = null;
    reportFollowup.current = null;
    setDraftTurn('');
    setWorkspaceTurn('');
    setCalculationContext(null);
    lastDataQuery.current = null;
    setInput("");
    setWorkLaunchError("");
    setActiveId("");
    setCopiedId("");
    setCopyError("");
    setPanelOpen(false);
    setSourceMode("search");
    setResetting(false);
    requestAnimationFrame(() => composer.current?.focus());
  }
  async function openSource(item: EvidenceSource, messageId?: string) {
    resetSource();
    const current = new AbortController();
    sourceController.current = current;
    if (messageId) {
      setActiveId(messageId);
      setSourceMode("answer");
    }
    setPanelOpen(true);
    setSourceLoading(true);
    try {
      const result = await currentSource(
        item,
        AbortSignal.any([current.signal, AbortSignal.timeout(20000)]),
      );
      await validateAssistantSource(result);
      if (!current.signal.aborted) setSource(result);
    } catch (reason) {
      if (!current.signal.aborted) {
        setSourceError(
          reason instanceof Error
            ? reason.message
            : "원문을 조회하지 못했어요.",
        );
        if (reason instanceof HrError && reason.status === 401) void refresh();
      }
    } finally {
      if (!current.signal.aborted) setSourceLoading(false);
    }
  }
  function renderOutcome(message:ChatMessage,turnId:string) {
    if (message.teamResult) return <TeamCloudResult result={message.teamResult} followup={sendTeam}
      chooseReport={key => {
        teamReport.current = key;
        requestAnimationFrame(() => composer.current?.focus());
      }} />;
    const isLatest=messages[messages.length-1]?.id===turnId;
    if (message.onboarding) {
      const next = message.onboarding.next;
      const exitMail = message.exitMailRequest;
      return <OnboardingChatCard reply={message.onboarding} active={isLatest} disabled={pending || resetting}
        onRegistered={onboarding => setMessages(previous => previous.map(item => item.id === turnId
          ? { ...item, onboarding:{...onboarding,historyKey:item.onboarding?.historyKey} } : item))}
        ask={text => void send(text)} retry={() => void send(next?.kind === 'confirm'
          ? `${next.date} 신규 입사자 목록 보여줘` : exitMail?.question ?? message.question, undefined, undefined, {offboardingSelection: exitMail?.choice})} />;
    }
    if (message.waitingForRecruitmentRole && message.clarification) return <RecruitmentRolePicker prompt={message.clarification.text}
      disabled={pending || resetting || !hasPersonalWork || !isLatest || !!ragDocument}
      select={role => void send(role)} openArchive={() => void send('채용공고 보관함 보여줘')}/>;
    if (message.recruitmentArchive) return <RecruitmentArchive items={message.recruitmentArchive}
      disabled={pending || resetting || !hasPersonalWork} open={item => void send(`‘${item.title}’ 공고 열어줘`,undefined,undefined,{selectedNotice:item.id})}/>;
    if (message.recruitmentTemplates) return <RecruitmentTemplateList items={message.recruitmentTemplates}
      disabled={pending || resetting || !hasPersonalWork} start={item => void send(START_RECRUITMENT
        +(item ? `\n공고 서식: ${item.code}@${item.version}` : ''))}/>;
    if (message.recruitmentReview) return <RecruitmentReview catalog={message.recruitmentReview}
      disabled={pending || resetting || !hasPersonalWork} />;
    if (message.referenceLeave) return <ReferenceLeaveCard key={message.id} draft={message.referenceLeave} ask={question => void send(question)} />;
    if (message.reportChoice) {
      const { memo } = message.reportChoice;
      return <section className="sa-answer memo-report-choice" aria-label="보고서 종류 선택">
        <p><strong>저장된 양식 중 무엇을 작성할까요?</strong></p>
        <ul className="memo-report-choices">
          {MEMO_REPORT_OPTIONS.map(({ id, guide }) => <li key={id}>
            <button type="button" className="employee-work-button"
              aria-label={REPORT_TITLES[id]} aria-describedby={message.id + '-' + id}
              disabled={!isLatest || pending || resetting || !!ragDocument}
              onClick={() => {
                if (reportMemoWithinLimit(memo)) openMemoReport(id, memo);
              }}>
              <strong>{REPORT_TITLES[id]}</strong>
              <span id={message.id + '-' + id}>{guide}</span>
            </button>
          </li>)}
        </ul>
        <p>목록에서 고르거나 채팅에 이름을 입력하세요. 메모가 있으면 해당 양식으로 바로 작성합니다.</p>
      </section>;
    }
    if (message.memoReport) return <MemoReportCard key={message.id + ':' + (session?.account_id ?? 'preview')}
      initial={message.memoReport.profile} initialMemo={message.memoReport.memo}
      autoStart={!!message.memoReport.memo} active={isLatest} turnId={turnId}
      onFollowupChange={changeReportFollowup} onSaved={refreshAlerts}
      onProfileChange={profile => { lastReportProfile.current = profile; }} />;
    if (message.outreach) return <OutreachCard key={message.outreach.id} initial={message.outreach}
      disabled={pending || resetting || latestOutreach?.id !== message.id || session?.account_id !== message.outreach.account}
      changed={outreach => setMessages(previous => previous.map(value => value.id === message.id ? {...value,outreach} : value))} />;
    if (message.recruitment) return <RecruitmentCard key={message.recruitment.id+':'+message.recruitment.revision+':'+message.recruitment.status}
      messageId={message.id} draft={message.recruitment} live={latestRecruitment?.id === message.id && hasPersonalWork}
      disabled={pending || resetting || !hasPersonalWork || (message.recruitment.status !== 'published' && latestRecruitment?.id !== message.id)}
      onChange={updateRecruitment} />;
    if (message.workspace?.kind === 'catalog' && hasPersonalWork) return <EmployeeWorkCatalog startOnForms={false}
      disabled={pending || resetting} chooseTemplate={id => openWorkDraft(`${WORK}/templates/${id}`)}
      fill={text => void send(text)} />;
    if (message.workspace) return <ChatWorkspace workspace={message.workspace} active={workspaceTurn === message.id}
      disabled={pending || resetting} activate={() => { setDraftTurn(''); setWorkspaceTurn(message.id); }}
      ask={text => void send(text)} open={openWorkspace} onFocus={() => setDraftTurn('')}
      formDraftRef={workspaceTurn===message.id ? activeApproval : undefined} />;
    if (message.attendance) return <CompanyAttendanceMessage result={message.attendance} ask={question=>void send(question)} />;
    if (message.employeeWork) {
      const reply = message.employeeWork;
      const workspace = reply.workspace_action;
      return <EmployeeWorkCard reply={reply} disabled={pending || resetting}
        send={text => void send(text)} attach={setWorkAttachment}
        onPrepared={prepared=>addWork(prepared.title,prepared)}
        onEdit={id => openWorkDraft(`${WORK}/items/${id}/draft`)} onChanged={refreshAlerts}
        draftRef={draftTurn === message.id ? activeDraft : undefined} onDraftSelect={() => setDraftTurn(message.id)}>
        {reply.payroll_investigation && <PayrollInvestigationControls flow={reply.payroll_investigation}
          disabled={pending || resetting || !hasPersonalWork}
          onAction={(text, action) => void send(text, undefined, undefined, {investigationAction: action})} />}
        {reply.catalog && <EmployeeWorkCatalog startOnForms={reply.catalog === 'forms'} disabled={pending || resetting}
          chooseTemplate={id => openWorkDraft(`${WORK}/templates/${id}`)} fill={text => void send(text)} />}
        {workspace === 'document_review' && <HrDocumentReview inChat />}
        {workspace === 'inbox' && <HrEmployeeInbox ask={question => void send(question)} />}
        {workspace && workspace !== 'document_review' && workspace !== 'inbox' && <ChatEmployeeInquiry mode={workspace} />}
      </EmployeeWorkCard>;
    }
    if (message.clarification) return <div className="sa-answer" aria-label="질문 의도 확인">
      <p>{message.clarification.text}</p>
      <div className="chat-calculation-choices">
        {message.clarification.choices.map(choice => <button key={choice} type="button" disabled={pending}
          onClick={() => void send(choice)}>{choice}</button>)}
        {message.clarification.offboardingChoices?.map(choice => <button key={choice.id} type="button" disabled={pending || !!ragDocument}
          onClick={() => void send(message.question, undefined, undefined, {offboardingSelection: choice})}>{choice.label}</button>)}
      </div>
    </div>;
    return message.employeeRecord ? <div className="sa-answer" aria-label="본인 DB 조회 결과">
      <p>{message.employeeRecord.text}</p>
      <details className="chat-rule-basis">
        <summary>근거 및 출처</summary>
        <p><strong>본인 기록</strong> · {message.employeeRecord.source} · {message.employeeRecord.period}</p>
        <p>{message.employeeRecord.note}</p>
        <table className="chat-input-table"><thead><tr><th>항목</th><th>조회값</th><th>구분</th></tr></thead><tbody>{message.employeeRecord.fields.map((field,index)=><tr key={index}><th>{field.label}</th><td>{field.value}</td><td>{field.detail}</td></tr>)}</tbody></table>
      </details>
    </div>
    : message.leaveBalance ? (
      <div className="sa-answer" aria-label="잔여 연차 DB 조회 결과">
        <p>{message.leaveBalance.totals ? <>남은 연차는 <strong>{leaveDays(message.leaveBalance.totals.remaining_minutes,message.leaveBalance.totals.standard_day_minutes)}일</strong>입니다.</> : message.leaveBalance.text}</p>
        <details className="chat-rule-basis"><summary>근거 및 출처</summary>
          <p><strong>본인 기록</strong> · 시연 연차 원장 · {message.leaveBalance.as_of} 기준 승인 내역</p>
          {message.leaveBalance.totals&&<p>부여 {leaveDays(message.leaveBalance.totals.granted_minutes,message.leaveBalance.totals.standard_day_minutes)}일 · 사용 {leaveDays(message.leaveBalance.totals.used_minutes,message.leaveBalance.totals.standard_day_minutes)}일</p>}
          <p>미승인 {message.leaveBalance.excluded.pending}건 · 미래 적용 {message.leaveBalance.excluded.future}건 · 만료 {message.leaveBalance.excluded.expired}건 제외</p>
          {message.leaveBalance.totals&&<ul>{message.leaveBalance.entries.map(row=><li key={row.entry_id}>{row.effective_date} · {row.event_type==='grant'?'부여':row.event_type==='use'?'사용':'사용 취소'} {leaveDays(row.quantity_minutes,message.leaveBalance!.totals!.standard_day_minutes)}일</li>)}</ul>}
        </details>
      </div>
    ) : message.calculation ? (
      <CalculationMessage reply={message.calculation} send={text=>void send(text)} submit={values=>void send('계산 입력표를 확인해줘',values)} active={isLatest} disabled={pending || !isLatest} />
    ) : message.answer ? (
      <>
        <AssistantAnswer
          answer={message.answer}
          onSource={(item) => void openSource(item, message.id)}
          onCopy={() => void copy(message)}
          copied={copiedId === message.id}
          feedback={message.requestId ? <AnswerFeedback requestId={message.requestId} /> : undefined}
          onReview={(query) => {
            setActiveId(message.id);
            resetSource();
            setReviewQuery(query);
            setSourceMode("review");
            setPanelOpen(true);
          }}
        />
      </>
    ) : message.error ? (
      <div className="sa-response-error" role="alert">
        <strong>답변을 확인하지 못했어요</strong>
        <p>{message.error}</p>
        {message.calculationKind && isLatest && <div className="chat-calculation-choices">
          <button type="button" disabled={pending} onClick={()=>void send(message.question,message.calculationValues,message.calculationQuery)}>{message.calculationQuery?'DB 다시 시도':'다시 계산'}</button>
          <button type="button" disabled={pending} onClick={()=>void send(message.calculationKind==='work'?'근무수당 계산해줘':'연차 계산해줘',undefined,null)}>직접 입력으로 계산</button>
        </div>}
        <button
          onClick={() => {
            setInput(message.question);
            composer.current?.focus();
          }}
        >
          질문 다시 작성
          <ArrowRight size={14} />
        </button>
        <Link to="/hr/library?tab=rules">원문 직접 검색</Link>
      </div>
    ) : message.interrupted ? (
      <p className="sa-interrupted">
        응답 수신을 중지했습니다. 이미 시작한 요청은 계속 처리될
        수 있어요.
      </p>
    ) : (
      <Waiting started={message.started} lookup={message.leaveBalanceLookup} />
    );
  }
  async function copy(message: ChatMessage) {
    if (!message.answer) return;
    setCopyError("");
    try {
      await navigator.clipboard.writeText(answerForCopy(message.answer));
      setCopiedId(message.id);
    } catch {
      setCopyError(
        "답변을 복사하지 못했어요. 브라우저의 클립보드 권한을 확인해 주세요.",
      );
    }
  }
  function jump(id: string) {
    setQuestionListOpen(false);
    setActiveId(id);
    resetSource();
    setSourceMode("answer");
    const container = transcript.current,
      item = document.getElementById("sa-message-" + id);
    if (container && item)
      container.scrollTop +=
        item.getBoundingClientRect().top -
        container.getBoundingClientRect().top -
        18;
  }
  const evidence = (
    <AssistantEvidence
      sources={active?.answer?.sources ?? []}
      question={active?.question}
      reviewQuery={reviewQuery}
      mode={sourceMode}
      setMode={setSourceMode}
      selected={source}
      renderSource={desk ? item => <DeskSourceReader source={item} /> : undefined}
      loading={sourceLoading}
      error={sourceError}
      onBack={resetSource}
      onSource={(item) => void openSource(item)}
    />
  );
  if (!host) return null;
  if (staffKey && (staffView?.host !== host || staffView.key !== staffKey))
    return createPortal(<p role="status">입사 안내 담당자 접속을 확인하고 있어요.</p>,host);
  function findRegulation() {
    resetSource();
    setSourceMode('search');
    setPanelOpen(true);
  }
  function askFromDesk(question: string, rules: boolean) {
    setDeskRulesOnly(rules);
    void send(question, undefined, undefined, {rulesOnly: rules});
  }
  const composerElement = (
          <div className="sa-composer-area sa-clean-composer-area"
            onDragOver={dragReportImage}
            onDragLeave={event => {
              if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) {
                setReportImageDragging(false);
              }
            }}
            onDrop={dropReportImage}
          >
            {incomingTemplate !== null && !pending && !resetting && <p role="status">서식을 여는 중이에요.</p>}
            {workLaunchError && <p className="sa-copy-error" role="alert">{workLaunchError}</p>}
            {memoryNotice && (!desk || memoryResetRequired) && <p className="sa-copy-error" role={memoryResetRequired ? "alert" : "status"}>{memoryNotice}</p>}
            {copyError && (
              <p className="sa-copy-error" role="alert">
                {copyError}
              </p>
            )}
            {ragDocument && <div className="sa-document-scope" aria-label="질문 자료">
              <span>질문 대상 <strong>{ragDocument.name}</strong></span>
              <button type="button" disabled={pending || resetting} onClick={() => {
                void clear().then(() => { if (!conversationId.current) setRagDocument(null); });
              }}>선택 해제</button>
            </div>}
            {reportImage && <div className="sa-report-image-attachment">
              <ImageIcon size={17} aria-hidden="true" />
              <span className="sa-report-image-info" role="status">
                <strong title={reportImage.name}>{reportImage.name}</strong>
                <span>{reportImageLoading ? '이미지에서 메모를 읽고 있어요.' : '전송 대기'}</span>
              </span>
              <button className="employee-work-attach" type="button" aria-label="첨부 이미지 제거" title="첨부 이미지 제거"
                disabled={reportImageLoading || resetting} onClick={() => {
                  clearReportImage();
                  setWorkLaunchError('');
                  composer.current?.focus();
                }}><X size={16} /></button>
            </div>}
            <form
              className={'sa-composer sa-clean-composer' + (reportImageDragging ? ' sa-report-image-drop' : '')}
              onSubmit={(event) => {
                event.preventDefault();
                submitComposer();
              }}
            >
              <label htmlFor="hr-question" className="p-sr-only">
                인사 질문
              </label>
              {desk && !ragDocument && <div className="kd-composer-options" role="group" aria-label="질문 처리 방식">
                <button type="button" aria-pressed={!deskRulesOnly} disabled={pending || resetting} onClick={() => setDeskRulesOnly(false)}><Sparkles size={14}/>업무 전체</button>
                <button type="button" aria-pressed={deskRulesOnly} disabled={pending || resetting || !!reportImage} onClick={() => setDeskRulesOnly(true)}><BookOpen size={14}/>규정만 묻기</button>
              </div>}
              {hasPersonalWork && !teamCloud && <button className="employee-work-attach" type="button" aria-label="파일 첨부·녹음" title="파일 첨부·녹음"
                disabled={pending || resetting || reportImageLoading} onClick={() => setWorkAttachment(!rulesComposer && (currentForm() || isFormDraftRequest(input)) ? 'form_draft' : 'rag_document')}><Paperclip size={17} /></button>}
              {!ragDocument && !rulesComposer && <>
                <input type="file" hidden accept={REPORT_IMAGE_ACCEPT} ref={reportImageInput}
                  aria-label="보고서 이미지 파일"
                  onChange={event => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) stageReportImage([file]);
                  }} />
                <button className="employee-work-attach" type="button" aria-label="메모 이미지 첨부" title="메모 이미지 첨부"
                  disabled={!canAttachReportImage} onClick={() => reportImageInput.current?.click()}>
                  <ImagePlus size={17} />
                </button>
              </>}
              <textarea
                id="hr-question"
                ref={composer}
                value={input}
                maxLength={rulesComposer || ragDocument ? 500 : FORM_TEXT_LIMIT}
                disabled={pending || resetting || reportImageLoading}
                rows={1}
                aria-describedby="hr-composer-help"
                onChange={(event) => {
                  if (!event.target.value.trim()) pastedMemo.current = false;
                  setInput(event.target.value);
                }}
                onPaste={pasteIntoChat}
                placeholder={reportImage ? '사진과 함께 보낼 메모를 입력하세요' : desk ? (rulesComposer ? '확인할 인사 규정을 물어보세요' : '질문이나 필요한 업무를 입력하세요') : '메시지를 입력하세요'}
                onKeyDown={(event) => {
                  if (
                    event.key === "Enter" &&
                    !event.shiftKey &&
                    !event.nativeEvent.isComposing
                  ) {
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              <div className="sa-composer-actions">
                {input.length >= 450 && <span>{input.length}/{!rulesComposer && longFormInput ? FORM_TEXT_LIMIT : 500}</span>}
                {pending ? (
                  <button type="button" className="sa-stop" onClick={stop} aria-label="응답 수신 중지" title="응답 수신 중지">
                    <Square size={15} />
                  </button>
                ) : (
                  <button
                    type="submit"
                    className="sa-send"
                    disabled={resetting || reportImageLoading || (!reportImage && (
                      input.trim().length < (!rulesComposer && (onboardingInput || chatCalculationKind(input.trim(), calculationContext, rememberedQuestions.current.length > 0)) ? 1 : 2)
                      || (input.length > 500 && (rulesComposer || !longFormInput))))}
                    aria-label="인사 질문 전송"
                    title="전송"
                  >
                    <Send size={16} />
                  </button>
                )}
              </div>
            </form>
            <p id="hr-composer-help" className="p-sr-only">Enter로 전송하고 Shift+Enter로 줄바꿈합니다. 회의 메모를 붙여넣거나 사진을 첨부해 전송하면 알맞은 원본 양식으로 보고서를 작성합니다.</p>
          </div>
  );
  const content = <>
      {!desk && <header className="sa-page-header">
        <div>
          <div className="sa-page-heading">
            <h1>AI 업무 도우미</h1>
            <WorkCampusLink className="work-campus-entry" />
          </div>
          <p>{teamCloud ? '팀 시연 계정으로 인사 질문, 업무 조회, 양식 작성을 한 대화에서 진행하세요.'
            : companySession ? '본인 인사정보와 회사 승인 규정을 대조해 복지를 확인하세요.'
            : hasPersonalWork ? '규정 질문부터 본인 기록 조회와 업무 신청까지 한 대화에서 진행하세요.'
            : '한전 규정을 확인하고, 직접 입력한 내용으로 계산하거나 신청서 초안을 작성하세요.'}</p>
        </div>
        <div>
          {teamCloud && <a className="sa-toolbar-button" href="/hr">전체 인사 업무</a>}
          {!teamCloud && !companySession && (hasPersonalWork ? <button className="sa-toolbar-button" type="button" onClick={() => setWorkCatalog('examples')} disabled={pending || resetting}>업무 모음</button> :
            <Link className="sa-toolbar-button" to="/hr/library">규정·양식</Link>)}
          {!companySession && !hasPersonalWork && <Link className="sa-toolbar-button" to="/hr/benefits">복지 혜택</Link>}
          {referenceMode && !ragDocument && messages.length > 0 && <button className="sa-toolbar-button" type="button"
            onClick={() => setReferenceLeaveOpen(true)}>휴가·휴직 기능</button>}
          {!teamCloud && <CompanyAttendanceAccess state={attendance}/>}
          {hasPersonalWork && !teamCloud && !companySession && <button className="sa-toolbar-button" type="button" disabled={pending || resetting}
            onClick={() => void send('업무보고·전자결재 보여줘')}>업무보고·전자결재</button>}
          <button className="sa-toolbar-button" type="button" disabled={!canAttachReportImage || !!reportImage}
            onClick={() => teamCloud ? void sendTeam(input.trim() || '보고서 작성해줘') : openMemoReport('auto', input.trim(), '메모로 보고서 작성')}>보고서 작성</button>
          <button
            className="sa-toolbar-button"
            onClick={() => setQuestionListOpen(true)}
            disabled={!messages.length}
            aria-label="현재 대화의 질문 목록"
          >
            <List size={16} />
            <span>질문 목록</span>
            {!!messages.length && <b>{messages.length}</b>}
          </button>
          {!teamCloud && !companySession && <button
            className="sa-toolbar-button"
            aria-label="근거 자료"
            aria-pressed={panelOpen}
            onClick={() => setPanelOpen((value) => !value)}
          >
            {panelOpen ? (
              <PanelRightClose size={16} />
            ) : (
              <PanelRightOpen size={16} />
            )}
            <span>근거 자료</span>
            {!!active?.answer?.sources.length && (
              <b>{active.answer.sources.length}</b>
            )}
          </button>}
          <button className="ws-primary" onClick={() => void clear()} disabled={resetting} aria-label="새 대화">
            <Plus size={16} /><span>{resetting ? "기억 지우는 중" : "새 대화"}</span>
          </button>
        </div>
      </header>}
      <div
        className={"sa-frame" + (panelOpen && !compact ? " with-evidence" : "")}
      >
        <section className="sa-chat" aria-label="인사 AI 대화">
          {teamCloud && <div className="sa-chat-topline"><span>팀 시연 DB · 공개 법령과 게시처 근거</span></div>}
          {!teamCloud && !desk && !companySession && <div className="sa-chat-topline">
            <span>
              <span className="ws-dot connected" />
              {ragDocument ? '내 업로드 PDF' : '답변용 한전 규정'}{" "}
              <b>{ragDocument ? ragDocument.source_count : readiness?.research.source_count ?? "—"}조문</b>
              {ragDocument && ragDocument.review_count > 0 && <span className="sa-review-count">추가 검토 {ragDocument.review_count}구간</span>}
              {!ragDocument && readiness?.research.source_scope === "expanded" && (
                <button
                  className="sa-review-count"
                  onClick={() => {
                    setSourceMode("review");
                    resetSource();
                    setPanelOpen(true);
                  }}
                >
                  검토 전용{" "}
                  {readiness.research.review_only_count?.toLocaleString(
                    "ko-KR",
                  ) ?? "미확인"}
                  구간
                </button>
              )}
            </span>
            {hasPersonalWork && <button className="employee-work-alert" type="button" disabled={pending || resetting} onClick={() => void send('내 업무 알림 보여줘')}>
              <Bell size={14} /> 업무 알림{alerts.length > 0 && <b>{alerts.length}</b>}
            </button>}
            <details className="sa-connection-details">
              <summary>
                검색 범위
                <ChevronDown size={12} />
              </summary>
              {ragDocument ? <p>선택한 PDF에서만 근거를 검색합니다. {ragDocument.name}</p>
                : <RetrievalConnection onMemoryPolicy={setMemoryPolicy} />}
              <p>KTcs 적용·현행성·최종 승인은 별도 확인이 필요합니다.</p>
            </details>
          </div>}
          <div
            ref={transcript}
            className="sa-transcript"
            role={desk && messages.length ? 'log' : undefined}
            aria-label="현재 대화"
          >
            {!messages.length && desk ? (
              <DeskWelcome composer={composerElement} ask={askFromDesk} library={findRegulation}
                sourceCount={readiness?.research.source_count} disabled={pending || resetting} documentName={ragDocument?.name}/>
            ) : !messages.length ? (
              <div className="sa-empty">
                <span className="sa-assistant-symbol">
                  <Sparkles size={25} />
                </span>
                <h2>{ragDocument ? '업로드한 PDF에 질문해 보세요.' : referenceMode ? '휴가·휴직 업무' : '어떤 인사 업무를 도와드릴까요?'}</h2>
                <p>{teamCloud ? '회의 메모를 붙여넣거나 복지, 수당, 인사 규정을 물어보세요.'
                  : companySession ? '추천 이유와 확인이 필요한 정보를 규정 근거와 함께 보여드립니다.'
                  : ragDocument ? '확인할 인사 규정이나 조건을 입력하면 답변과 해당 페이지의 근거를 보여드립니다.'
                  : referenceMode ? '할 일을 선택하거나 채팅에 직접 입력하세요.' : '연결된 한전 참고 규정에서 근거를 찾아 안내합니다.'}</p>
                {!ragDocument && referenceMode && <ReferenceLeaveFeatures disabled={pending || resetting} ask={question => void send(question)} />}
                {!ragDocument && !referenceMode && <div className="sa-prompts">
                  {(teamCloud ? [
                    { topic: '보고서', question: '보고서 작성해줘' },
                    { topic: '복지', question: '내 복지 추천해줘' },
                    { topic: '공개 법령', question: '근로기준법 제60조 알려줘' },
                    ...(staff ? [{ topic: '입사 안내', question: '첫 출근 안내' }] : []),
                  ] : attendance.session ? ATTENDANCE_PROMPTS[attendance.session.role].map(question=>({topic:'회사 근태',question}))
                    : companySession ? COMPANY_WELFARE_PROMPTS : [
                    ...(hasPersonalWork ? PERSONAL_PROMPTS : quickPrompts),
                    ...(onboardingAllowed ? [{ topic: '입사', question: TODAY_NEW_HIRES }] : []),
                    { topic: '퇴사', question: OFFBOARDING_PROMPT },
                  ]).map((prompt) => (
                    <button
                      key={prompt.question}
                      onClick={() => {
                        setInput(prompt.question);
                        composer.current?.focus();
                      }}
                    >
                      <span>{prompt.topic}</span>
                      <strong>{prompt.question}</strong>
                      <ArrowUpRight size={15} />
                    </button>
                  ))}
                </div>}
                {!teamCloud && !companySession && !ragDocument && <button
                  className="sa-find-original"
                  onClick={() => {
                    setSourceMode("search");
                    resetSource();
                    setPanelOpen(true);
                  }}
                >
                  <Search size={14} />
                  답변 전에 원문부터 검색
                  <ArrowRight size={14} />
                </button>}
              </div>
            ) : (
              messages.map((message) => (
                <article
                  className="sa-conversation"
                  id={"sa-message-" + message.id}
                  key={message.id}
                >
                  <div className="sa-user-message">
                    <span>나</span>
                    <p>{message.question}</p>
                  </div>
                  <div className="sa-assistant-message">
                    <div className="sa-message-heading">
                      <span className="sa-small-symbol">
                        <Sparkles size={15} />
                      </span>
                      <strong>K:LINK</strong>
                    </div>
                    {message.steps ? (
                      <div className="sa-compound-results">
                        {message.steps.map((step,index)=>(
                          <section key={step.id} className="sa-compound-step" aria-labelledby={step.id+'-title'}>
                            <h3 id={step.id+'-title'}>{index+1}. {step.label}</h3>
                            {renderOutcome(step,message.id)}
                          </section>
                        ))}
                      </div>
                    ) : renderOutcome(message,message.id)}
                  </div>
                </article>
              ))
            )}
          </div>
          {(!desk || messages.length > 0) && composerElement}
        </section>
        {panelOpen && !compact && (
          <aside className="sa-evidence-panel" aria-label="근거 자료 패널">
            <header>
              <h2>
                <BookOpen size={16} />
                근거 자료
              </h2>
              <button
                aria-label="근거 자료 닫기"
                onClick={() => setPanelOpen(false)}
              >
                <X size={16} />
              </button>
            </header>
            {evidence}
          </aside>
        )}
      </div>
      {panelOpen && compact && (
        <WorkspaceDialog title="근거 자료" close={() => setPanelOpen(false)}>
          {evidence}
        </WorkspaceDialog>
      )}
      {questionListOpen && (
        <WorkspaceDialog
          title="현재 대화의 질문"
          close={() => setQuestionListOpen(false)}
        >
          <div className="sa-question-list">
            {!desk && <p>현재 화면의 질문만 표시합니다. 새로고침하면 대화가 초기화됩니다.</p>}
            {messages.map((message, index) => (
              <button key={message.id} onClick={() => jump(message.id)}>
                <span>{index + 1}</span>
                <div>
                  <strong>{message.question}</strong>
                  <small>
                    {message.steps?'복합 요청':message.workspace?.title ?? message.employeeWork?.title ?? message.attendance?.title ?? message.referenceLeave?.title ?? message.recruitment?.title ?? (message.recruitmentReview?'제출서류 검토':undefined) ?? (message.reportChoice?'보고서 종류 선택':message.memoReport?memoReportTitle(message.memoReport.profile):message.employeeRecord?'본인 자료 조회 완료':message.clarification?'질문 의도 확인':message.leaveBalance ? (message.leaveBalance.status==='found'?'연차 조회 완료':'연차 미확인') : message.calculation ? (message.calculation.status==='calculated'?'계산 결과':'계산 입력 확인') : message.answer
                      ? message.answer.status === "answered"
                        ? "참고 답변"
                        : "확인 필요"
                      : message.error
                        ? "응답 확인 실패"
                        : message.interrupted
                          ? "수신 중지"
                          : "처리 중")}
                  </small>
                </div>
                <ArrowRight size={14} />
              </button>
            ))}
          </div>
        </WorkspaceDialog>
      )}
      {referenceMode && referenceLeaveOpen && <WorkspaceDialog title="휴가·휴직 기능" close={() => setReferenceLeaveOpen(false)}>
        <ReferenceLeaveFeatures disabled={pending || resetting} ask={question => {
          setReferenceLeaveOpen(false);
          void send(question);
        }} />
      </WorkspaceDialog>}
      {hasPersonalWork && workCatalog && <EmployeeWorkCatalog close={() => setWorkCatalog(null)} startOnForms={workCatalog === 'forms'}
        chooseTemplate={id => openWorkDraft(`${WORK}/templates/${id}`)} fill={text => {
          setWorkCatalog(null); void send(text);
        }} />}
      {hasPersonalWork && workAttachment && <EmployeeWorkAttachment initial={workAttachment}
        pdfReady={document => { void clear().then(() => {
          if (conversationId.current) return;
          setRagDocument(document);setWorkAttachment(null);
          requestAnimationFrame(() => composer.current?.focus());
        }); }}
        close={() => setWorkAttachment(null)} complete={(_purpose, result) => {
          setWorkAttachment(null); addWork('첨부 내용 확인', result);
        }} formDraft={{text:input, target:currentForm()?.target ?? '', previous:currentForm()?.values?.(), complete: result => {
          const id = crypto.randomUUID();
          const outcome = formOutcome(result, id, !isFormDraftRequest(input));
          setWorkAttachment(null);
          setInput('');
          setActiveId(id);
          setMessages(previous => [...previous,{id,question:'첨부 내용으로 양식 작성',started:Date.now(),...outcome}]);
        }}} />}
    </>;
  return createPortal(desk ? (
    <EmployeeDeskLayout session={session} messages={messages} activeId={activeTurn?.id ?? activeId}
      busy={pending || resetting} alerts={alerts.length} onNew={() => void clear()} onLibrary={findRegulation}
      onCatalog={() => { setDeskRulesOnly(false); setWorkCatalog('examples'); }}
      onAlerts={() => askFromDesk('내 업무 알림 보여줘', false)} onJump={jump} onHistory={() => setQuestionListOpen(true)}>
      {content}
    </EmployeeDeskLayout>
  ) : <div className="sa-assistant">
    {campusOpen && <WorkCampusPanel returnLabel="채팅으로 돌아가기" />}
    <div className="sa-chat-view" hidden={campusOpen}>{content}</div>
  </div>, host);
}

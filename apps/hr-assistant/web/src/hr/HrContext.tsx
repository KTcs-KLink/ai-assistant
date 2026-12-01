import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  Catalog,
  Configuration,
  EmployeeProfile,
  HR,
  HrError,
  HrSession,
  OfficialForm,
  Preparation,
  Readiness,
  ROOT,
  Updates,
  request,
} from "./api";
import { forgetAssistantHistory } from "./assistantHistory";
import { useEmployeeDatabase, useTeamCloudDemo } from "./ReferenceDataBoundary";

interface Data {
  session: HrSession | null;
  config: Configuration | null;
  catalog: Catalog | null;
  profile: EmployeeProfile | null;
  forms: OfficialForm[] | null;
  plans: Preparation[] | null;
  readiness: Readiness | null;
  updates: Updates | null;
}
interface HrState extends Data {
  state: "loading" | "offline" | "signedOut" | "connected";
  busy: boolean;
  notice: string;
  errors: string[];
  announce: (text: string) => void;
  refresh: () => Promise<void>;
  startDemo: () => Promise<void>;
  loginPersonal: (username:string,password:string) => Promise<void>;
  loginCompanyWelfare: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  saveProfile: (profile: EmployeeProfile) => Promise<void>;
  revoke: () => Promise<void>;
  prepare: (benefit: Catalog["cards"][number]) => Promise<void>;
  check: (plan: Preparation, index: number, value: boolean) => Promise<void>;
  remove: (id: string) => Promise<void>;
  reminders: (enabled: boolean) => Promise<void>;
}
const EMPTY: Data = {
  session: null,
  config: null,
  catalog: null,
  profile: null,
  forms: null,
  plans: null,
  readiness: null,
  updates: null,
};
const Context = createContext<HrState | null>(null);

function isTeamChatSession(session: HrSession) {
  return session.mode === "demo" && session.data_scope === "SELF"
    && (session.portal_role === "employee" || session.portal_role === "hr_staff");
}

export function HrProvider({ children }: { children: ReactNode }) {
  const employeeDatabase = useEmployeeDatabase();
  const teamCloud = useTeamCloudDemo();
  const [data, setData] = useState<Data>(EMPTY);
  const [state, setState] = useState<HrState["state"]>("loading");
  const [busy, setBusy] = useState(false),
    [notice, announce] = useState(""),
    [errors, setErrors] = useState<string[]>([]);
  const generation = useRef(0),
    lock = useRef(false);
  const verifiedChatKey = useRef<string | undefined>(undefined);
  const handleError = useCallback((error: unknown) => {
    if (error instanceof HrError && error.status === 401) {
      generation.current++;
      forgetAssistantHistory();
      setData((previous) => ({ ...EMPTY, config: previous.config }));
      setState("signedOut");
      announce("접속이 만료됐어요. 다시 시작해 주세요.");
      return;
    }
    announce(
      error instanceof Error ? error.message : "요청을 완료하지 못했어요.",
    );
  }, []);
  const load = useCallback(
    async (session: HrSession, config: Configuration | null, id: number) => {
      if (id !== generation.current) return;
      if (verifiedChatKey.current && verifiedChatKey.current !== session.chat_history_key) {
        forgetAssistantHistory();
        setData(EMPTY);
        setState("loading");
      }
      verifiedChatKey.current = session.chat_history_key;
      if (teamCloud) {
        setData({ ...EMPTY, session });
        setErrors([]);
        setState("connected");
        return;
      }
      const results = await Promise.allSettled([
        request<{ forms: OfficialForm[] }>(HR + "/forms"),
        request<Readiness>(HR + "/readiness", "GET", undefined, AbortSignal.timeout(90000)),
      ]);
      if (id !== generation.current) return;
      const denied = results.find(
        (result) =>
          result.status === "rejected" &&
          result.reason instanceof HrError &&
          result.reason.status === 401,
      );
      if (denied?.status === "rejected") {
        handleError(denied.reason);
        return;
      }
      const value = <T,>(index: number): T | null =>
        results[index].status === "fulfilled"
          ? (results[index].value as T)
          : null;
      setData({
        session,
        config,
        catalog: null,
        profile: null,
        forms: value<{ forms: OfficialForm[] }>(0)?.forms ?? null,
        plans: null,
        readiness: value<Readiness>(1),
        updates: null,
      });
      const names = ["공식 양식", "연결 상태"];
      setErrors(
        results.flatMap((result, index) =>
          result.status === "rejected"
            ? [
                names[index] +
                  ": " +
                  (result.reason instanceof Error
                    ? result.reason.message
                    : "조회하지 못했어요."),
              ]
            : [],
        ),
      );
      setState("connected");
    },
    [handleError, teamCloud],
  );
  const refresh = useCallback(async () => {
    const id = ++generation.current;
    try {
      if (!teamCloud) {
        const capability = await request<{ app: string }>(HR + "/capabilities");
        if (capability.app !== "KLINK_HR_DOMAIN") {
          throw new HrError(0, "지정된 인사 서비스가 아닙니다. 연결 주소를 확인해 주세요.");
        }
      }
      // Cloud ingestion is on hold. /config probes the external account store,
      // so local HR use does not request it or imply that storage was rechecked.
      const config: Configuration | null = null;
      if (id !== generation.current) return;
      try {
        const session = await request<HrSession>(ROOT + "/session");
        if (id !== generation.current) return;
        if (teamCloud && !isTeamChatSession(session)) {
          forgetAssistantHistory();
          setData(EMPTY);
          setErrors([]);
          setState("signedOut");
          return;
        }
        if (id === generation.current) await load(session, config, id);
      } catch (error) {
        if (id !== generation.current) return;
        if (error instanceof HrError && error.status === 401) {
          if (employeeDatabase) {
            forgetAssistantHistory();
            setData(EMPTY);
            setState("signedOut");
            return;
          }
          const session=await request<HrSession>(ROOT+"/session/reference","POST");
          if(id===generation.current)await load(session,config,id);
        } else throw error;
      }
    } catch (error) {
      if (id === generation.current) {
        setData(EMPTY);
        setState("offline");
        setErrors([
          error instanceof Error ? error.message : "연결을 확인하지 못했어요.",
        ]);
      }
    }
  }, [load,employeeDatabase,teamCloud]);
  useEffect(() => {
    void refresh();
    return () => {
      generation.current++;
    };
  }, [refresh]);
  useEffect(()=>{
    const check=()=>{if(document.visibilityState==='visible')void refresh()};
    window.addEventListener('focus',check);
    return()=>window.removeEventListener('focus',check);
  },[refresh]);
  const expires = data.session?.chat_history_expires_at;
  useEffect(() => {
    if (!expires) return;
    const timer = window.setTimeout(() => {
      forgetAssistantHistory();
      setData(EMPTY);
      setState("loading");
      void refresh();
    }, Math.max(0, expires * 1000 - Date.now()));
    return () => clearTimeout(timer);
  }, [expires, refresh]);
  const action = useCallback(
    async (run: () => Promise<void>) => {
      if (lock.current) return;
      lock.current = true;
      setBusy(true);
      announce("");
      try {
        await run();
      } catch (error) {
        handleError(error);
        throw error;
      } finally {
        lock.current = false;
        setBusy(false);
      }
    },
    [handleError],
  );
  async function reload() {
    const id = ++generation.current;
    if (data.session) await load(data.session, data.config, id);
  }
  const value: HrState = {
    ...data,
    state,
    busy,
    notice,
    errors,
    announce,
    refresh,
    loginPersonal: (username,password) => action(async()=>{
      const id=++generation.current;
      const session=await request<HrSession>(ROOT+'/session/personal-login','POST',{username,password});
      if (teamCloud && !isTeamChatSession(session)) {
        await request(ROOT+'/session','DELETE');
        throw new HrError(403, '일반 사용자 또는 인사담당자 시연 계정으로 로그인해 주세요.');
      }
      if (!teamCloud) await request('/api/control/session','DELETE').catch(()=>{});
      await load(session,data.config,id);
      announce('개인 계정으로 로그인했습니다. 본인 자료만 조회할 수 있습니다.');
    }),
    loginCompanyWelfare: (email, password) => action(async () => {
      const id = ++generation.current;
      const session = await request<HrSession>(ROOT + '/session/login', 'POST', { email, password, scope: 'welfare' });
      await load(session, data.config, id);
      announce('회사 계정으로 로그인했습니다.');
    }),
    startDemo: () =>
      action(async () => {
        const id = ++generation.current;
        const session = await request<HrSession>(
          ROOT + "/session/reference",
          "POST",
        );
        await load(session, data.config, id);
        announce(
          "한전 원문·청크와 수집 자료 이용을 시작했습니다.",
        );
      }),
    logout: () =>
      action(async () => {
        if (!teamCloud) await request(HR + "/attendance/session", "DELETE").catch(error => {
          if (!(error instanceof HrError) || error.status !== 423) throw error;
        });
        await request(ROOT + "/session", "DELETE");
        forgetAssistantHistory();
        generation.current++;
        setData((previous) => ({ ...EMPTY, config: previous.config }));
        setState("signedOut");
        if (!teamCloud) await request('/api/control/session','DELETE').catch(()=>{});
        setErrors([]);
        announce("서버에서 접속을 종료했어요.");
      }),
    saveProfile: (profile) =>
      action(async () => {
        await request(ROOT + "/profile", "PUT", profile);
        await reload();
        announce(
          "서버에 조건을 반영했어요. 이전 준비 항목은 다시 확인해 주세요.",
        );
      }),
    revoke: () =>
      action(async () => {
        await request(ROOT + "/profile", "DELETE");
        await reload();
        announce("서버에서 동의를 철회하고 조건·준비·알림 정보를 비웠어요.");
      }),
    prepare: (benefit) =>
      action(async () => {
        if (!data.catalog)
          throw new HrError(0, "최신 혜택을 먼저 확인해 주세요.");
        try {
          await request(
            HR + "/preparations/" + encodeURIComponent(benefit.id),
            "POST",
            {
              conditions_revision: data.catalog.conditions_revision,
              policy_sha256: benefit.policy_sha256,
            },
          );
        } catch (error) {
          if (error instanceof HrError && error.status === 409) await reload();
          throw error;
        }
        await reload();
        announce("서버 준비 목록에 담았어요. 실제 신청은 제출되지 않았습니다.");
      }),
    check: (plan, index, checked) =>
      action(async () => {
        try {
          await request(
            HR + "/preparations/" + encodeURIComponent(plan.id),
            "PATCH",
            { index, checked },
          );
        } catch (error) {
          if (error instanceof HrError && error.status === 409) await reload();
          throw error;
        }
        await reload();
      }),
    remove: (id) =>
      action(async () => {
        await request(HR + "/preparations/" + encodeURIComponent(id), "DELETE");
        await reload();
        announce("서버 준비 목록에서 삭제했어요.");
      }),
    reminders: (enabled) =>
      action(async () => {
        await request(HR + "/reminders", "PUT", { enabled });
        await reload();
        announce(
          enabled
            ? "화면 안의 변경·마감 안내를 켰어요. 외부 알림은 발송하지 않습니다."
            : "변경·마감 안내를 껐어요.",
        );
      }),
  };
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
export function useHr() {
  const value = useContext(Context);
  if (!value) throw new Error("HrProvider required");
  return value;
}

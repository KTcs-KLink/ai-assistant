import {createContext,useContext,useEffect,useState,type ReactNode} from 'react';
import {Link,Navigate,useLocation} from 'react-router-dom';
import './reference-data.css';

export type PersonalLoginAccount = {username: string; role: 'employee' | 'hr_staff'};

const EmployeeDatabase = createContext<{
  enabled: boolean;
  teamCloud: boolean;
  loginAccount: string | null;
  loginAccounts: PersonalLoginAccount[];
}>({enabled: false, teamCloud: false, loginAccount: null, loginAccounts: []});
export const useEmployeeDatabase = () => useContext(EmployeeDatabase).enabled;
export const useTeamCloudDemo = () => useContext(EmployeeDatabase).teamCloud;
export const usePersonalLoginAccount = () => useContext(EmployeeDatabase).loginAccount;
export const usePersonalLoginAccounts = () => useContext(EmployeeDatabase).loginAccounts;

export function ReferenceDataBoundary({children}:{children:ReactNode}) {
  const [state,setState]=useState<'loading'|'reference'|'employee'|'team'|'failed'>('loading');
  const [loginAccount,setLoginAccount]=useState<string | null>(null);
  const [loginAccounts, setLoginAccounts] = useState<PersonalLoginAccount[]>([]);
  const location=useLocation();
  useEffect(()=>{
    const controller=new AbortController();
    void fetch('/api/runtime/data-policy',{credentials:'same-origin',cache:'no-store',signal:controller.signal})
      .then(async response=>{if(!response.ok)throw new Error();return response.json();})
      .then(policy=>{
        if(controller.signal.aborted)return;
        const local = policy.mode === 'LOCAL_EMPLOYEE_DEMO' && policy.employee_data_provider === 'LOCAL_PERSONAL_SYNTHETIC';
        const team = policy.mode === 'TEAM_CLOUD_DEMO' && policy.employee_data_provider === 'D1_SYNTHETIC';
        if ((local || team) && policy.demo_login_enabled === true) {
          setLoginAccount(typeof policy.personal_login_account === 'string' ? policy.personal_login_account : null);
          if (Array.isArray(policy.personal_login_accounts)) {
            setLoginAccounts(policy.personal_login_accounts.filter((account: Partial<PersonalLoginAccount> | null) =>
              typeof account?.username === 'string' && (account.role === 'employee' || account.role === 'hr_staff')));
          }
          setState(team ? 'team' : 'employee');
        }
        else setState(policy.mode==='REFERENCE_ONLY' && policy.synthetic_data_enabled===false?'reference':'failed');
      })
      .catch(()=>{if(!controller.signal.aborted)setState('failed');});
    return()=>controller.abort();
  },[]);
  if (state === 'employee' || state === 'team') return <EmployeeDatabase.Provider value={{enabled:true,teamCloud:state==='team',loginAccount,loginAccounts}}>{children}</EmployeeDatabase.Provider>;
  if(state!=='reference') return <main className="reference-data-state" role="status"><h1>{state==='loading'?'자료 연결을 확인하고 있습니다.':'자료 이용 설정을 확인해 주세요.'}</h1>
    <p>한전 청크·원문과 수집 자료를 이용합니다.</p>{state==='failed' && <button onClick={()=>window.location.reload()}>다시 확인</button>}</main>;
  const path=location.pathname.replace(/\/$/,'') || '/';
  if(['/', '/hr','/hr/login'].includes(path))return <Navigate to="/hr/assistant" replace/>;
  if(['/hr/assistant','/hr/library','/hr/status','/hr/benefits','/hr/leave-reconciliation','/hr/company-attendance','/hr/admin/attendance-close'].includes(path))return children;
  return <main className="reference-data-state"><span className="reference-data-label">자료 기반 인사 AI</span><h1>실제 업무 자료 연결이 필요합니다.</h1>
    <p>현재 연결된 자료는 한전 청크·원문과 추가 수집 참고자료입니다.</p>
    <p>직원 기록 조회·신청·결재와 채용 게시에는 실제 직원 정보, 업무 기록 또는 시스템 연결이 더 필요합니다.</p>
    <p>가상 직원·예시 인사자료·역할 선택형 결재는 껐습니다.</p>
    <nav><Link to="/hr/assistant">원문 기반 AI 이용</Link><Link to="/hr/library">수집 규정·양식 보기</Link><Link to="/hr/benefits">복지 혜택 보기</Link><Link to="/hr/status">연결 상태 보기</Link></nav>
  </main>;
}

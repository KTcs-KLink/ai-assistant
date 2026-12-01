import { useEffect, useState } from "react";
import { ArrowRight, Calculator, ExternalLink, ShieldCheck } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { type CalculationKind } from "../calculations/classifyCalculation";
import { WorkspaceDialog } from "./HrWorkspaceShell";
import "./calculators.css";

const CALCULATORS = {
  leave: {
    title: "연차·연차수당 계산",
    description: "확인한 부여일수와 사용 내역으로 잔여 연차와 수당 환산액을 계산합니다.",
    path: "/leave-calculator",
    scope: "통상근로 기준 · 부여일수 직접 입력 또는 지원되는 발생일수 산정",
  },
  work: {
    title: "연장·야간·휴일수당 계산",
    description: "월 통상임금과 확인한 근무일별 시간을 입력해 근무수당을 계산합니다.",
    path: "/work-allowance-calculator",
    scope: "월급제 통상근로 기준 · 확인된 근무 구분과 시간 사용",
  },
} satisfies Record<CalculationKind, { title: string; description: string; path: string; scope: string }>;

export function HrCalculatorDialog({ kind, close }: { kind: CalculationKind; close: () => void }) {
  const calculator = CALCULATORS[kind];
  const [loading, setLoading] = useState(true);
  return (
    <WorkspaceDialog title={calculator.title} close={close} className="hr-calculator-modal">
      <div className="hr-calculator-frame" aria-busy={loading}>
        {loading && <div className="hr-calculator-loading" role="status">계산 화면을 준비하고 있어요…</div>}
        <iframe title={calculator.title + " 입력 화면"} src={calculator.path} referrerPolicy="no-referrer" onLoad={() => setLoading(false)} />
      </div>
      <footer className="hr-calculator-footer">
        <span>입력은 계산 요청에만 사용합니다. 창을 닫으면 입력 화면이 초기화됩니다.</span>
        <a href={calculator.path} target="_blank" rel="noreferrer">새 창으로 열기<ExternalLink size={13} /></a>
      </footer>
    </WorkspaceDialog>
  );
}

export function HrCalculatorButtons({ open, disabled = false }: { open: (kind: CalculationKind) => void; disabled?: boolean }) {
  return (
    <div className="hr-calculator-buttons" aria-label="인사 계산 도구">
      <button type="button" disabled={disabled} onClick={() => open("leave")}><Calculator size={15} />연차·수당 계산</button>
      <button type="button" disabled={disabled} onClick={() => open("work")}><Calculator size={15} />근무수당 계산</button>
    </div>
  );
}

export function HrCalculators() {
  const location = useLocation();
  const navigate = useNavigate();
  const requestedKind = location.state?.calculationKind;
  const [kind, setKind] = useState<CalculationKind | null>(() => requestedKind === "leave" || requestedKind === "work" ? requestedKind : null);
  useEffect(() => {
    if (requestedKind !== "leave" && requestedKind !== "work") return;
    setKind(requestedKind);
    navigate(location.pathname, { replace: true, state: null });
  }, [requestedKind, location.pathname, navigate]);
  return (
    <section className="hr-calculators-page">
      <header><p className="emp-eyebrow">HR CALCULATORS</p><h1>연차·수당 계산</h1><p>채팅으로 필요한 값을 주고받으며 계산하고 산식을 함께 확인하세요.</p></header>
      <div className="hr-calculator-cards">
        {(Object.keys(CALCULATORS) as CalculationKind[]).map((key) => {
          const calculator = CALCULATORS[key];
          return <article key={key}><span className="hr-calculator-icon"><Calculator size={24} /></span><h2>{calculator.title}</h2><p>{calculator.description}</p><small>{calculator.scope}</small><button className="ws-primary" type="button" onClick={() => navigate('/hr/assistant',{state:{draftQuestion:key==='work'?'근무수당 계산해줘':'연차 계산해줘'}})}>채팅으로 계산<ArrowRight size={16} /></button><button type="button" onClick={() => setKind(key)}>직접 입력 화면</button></article>;
        })}
      </div>
      <div className="hr-calculator-notice"><ShieldCheck size={20} /><div><strong>한전 공개 규정을 바탕으로 한 참고 계산입니다.</strong><p>채팅에서는 시연 DB의 급여·근태·연차 값을 가져오고, 없는 항목만 입력합니다. 직접 입력 화면도 사용할 수 있습니다. 실제 회사 원본 연동과 지급 여부·KTcs 적용은 별도 확인이 필요합니다. 보충한 입력은 계산에만 사용하며 DB나 GPT에 보내지 않습니다.</p></div></div>
      <Link className="hr-calculator-back" to="/hr/assistant">규정이 궁금하면 AI 업무 도우미에서 질문하세요<ArrowRight size={15} /></Link>
      {kind && <HrCalculatorDialog kind={kind} close={() => setKind(null)} />}
    </section>
  );
}

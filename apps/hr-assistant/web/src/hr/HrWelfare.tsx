import { useEffect, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import {
  ArrowRight, BookOpen, Building2, ChevronRight, CircleCheck,
  CircleHelp, CircleMinus, Gift, GraduationCap, Grid2X2, HeartPulse,
  Home, Settings2, Shirt, Users, Utensils, Wallet, type LucideIcon,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { HR, request, type Catalog, type HrBenefit } from './api';
import { useHr } from './HrContext';
import { WorkspaceDialog } from './HrWorkspaceShell';
import type { WelfareGroup } from './employeeWork';
import { WelfareProgramDetails, type WelfareProgram } from './WelfareProgramDetails';
import { WelfareConditionFields, WelfareProfileForm, describeWelfareFacts, type WelfareFacts } from './WelfareProfileForm';
import './welfare.css';

interface WelfareCatalog extends Catalog {
  data_source: 'KEPCO_ORIGINAL' | 'COMPANY_POLICY_REGISTRY' | 'NOT_CONNECTED';
  groups: WelfareGroup[];
}

type Match = NonNullable<HrBenefit['situation_match']>;
type Filter = 'all' | Match;
type Mode = 'reference' | 'personal' | 'guest';
type Listing = { program: WelfareProgram; card: HrBenefit };
type Comparison = { facts: WelfareFacts; catalog: WelfareCatalog };

const summaries = [
  { key: 'all', label: '전체 제도·안내', icon: Grid2X2 },
  { key: 'self_report_matches', label: '조건에 맞는 후보', icon: CircleCheck },
  { key: 'unknown', label: '추가 확인 필요', icon: CircleHelp },
  { key: 'difference', label: '입력 조건에 차이', icon: CircleMinus },
] as const;

const statusLabels: Record<Match, string> = {
  self_report_matches: '조건과 유사',
  unknown: '추가 확인',
  difference: '조건 차이',
};
const categoryIcons: Record<string, LucideIcon> = {
  '자녀 학자금': GraduationCap,
  급식비: Utensils,
  동호회: Users,
  건강진단: HeartPulse,
  주택자금: Home,
  선택적복지: Wallet,
  '시설 이용': Building2,
  '업무 피복': Shirt,
};

function statusOf(card: HrBenefit): Match {
  return card.situation_match ?? 'unknown';
}

function reviewConditions(cards: HrBenefit[]) {
  const items = new Map<string, { label: string; count: number }>();
  for (const card of cards) {
    if (statusOf(card) !== 'unknown') continue;
    for (const check of card.checks) {
      if (check.state !== 'unknown' || check.id === 'company') continue;
      const count = (items.get(check.id)?.count ?? 0) + 1;
      items.set(check.id, { label: check.label, count });
    }
  }
  return [...items.values()].sort((first, second) => second.count - first.count).slice(0, 3);
}

function conditionSummary(card: HrBenefit) {
  const status = statusOf(card);
  const state = status === 'self_report_matches' ? 'pass' : status === 'difference' ? 'fail' : 'unknown';
  const labels = card.checks.filter(check => check.id !== 'company' && check.state === state).map(check => check.label);
  if (!labels.length) return '원문에서 조건을 확인하세요.';
  const visible = labels.slice(0, 2).join(' · ');
  return labels.length > 2 ? `${visible} 외 ${labels.length - 2}개` : visible;
}

async function loadCatalog(facts?: WelfareFacts, signal?: AbortSignal) {
  const data = await request<WelfareCatalog>(HR + '/catalog', facts ? 'POST' : 'GET', facts, signal);
  if (data.company !== 'KEPCO' || data.data_source !== 'KEPCO_ORIGINAL' || data.synthetic !== false
    || !Array.isArray(data.groups) || !data.groups.length || !Array.isArray(data.cards)) {
    throw new Error('한전 복지 조문 데이터의 연결을 확인해 주세요.');
  }
  return data;
}

function WelfareConditionsDialog({ initial, close, apply }: {
  initial: WelfareFacts;
  close: () => void;
  apply: (result: Comparison) => void;
}) {
  const [facts, setFacts] = useState(initial);
  const mutation = useMutation({ mutationFn: (values: WelfareFacts) => loadCatalog(values), gcTime: 0 });
  const hasFacts = Object.values(facts).some(value => value !== null && value !== undefined);

  return <WorkspaceDialog title="내 복지 조건" close={close} className="welfare-dialog welfare-condition-dialog">
    <form className="welfare-condition-form" aria-label="복지 추천 조건" onSubmit={event => {
      event.preventDefault();
      if (hasFacts) mutation.mutate(facts, { onSuccess: (catalog, values) => apply({ catalog, facts: values }) });
    }}>
      <p>아는 조건만 선택하세요. 입력은 이 화면에서 추천을 비교하는 데 사용합니다.</p>
      <fieldset disabled={mutation.isPending}>
        <WelfareConditionFields values={facts} onChange={setFacts} />
      </fieldset>
      {mutation.isError && <p className="welfare-error" role="alert">{mutation.error.message}</p>}
      <footer className="welfare-dialog-actions">
        <button className="welfare-button welfare-secondary" type="button" onClick={close}>취소</button>
        <button className="welfare-button welfare-primary" type="submit" disabled={!hasFacts || mutation.isPending}>
          {mutation.isPending ? '조건을 비교하는 중…' : '추천 보기'}<ArrowRight size={16} aria-hidden="true" />
        </button>
      </footer>
    </form>
  </WorkspaceDialog>;
}

function ProgramCard({ group, listings, compared, open }: {
  group: WelfareGroup;
  listings: Listing[];
  compared: boolean;
  open: (programId: string) => void;
}) {
  const CategoryIcon = categoryIcons[group.title] ?? Gift;
  return <article className={listings.length > 1 ? 'welfare-card welfare-card-wide' : 'welfare-card'} aria-label={group.title}>
    <header className="welfare-card-header">
      <span className="welfare-category-icon"><CategoryIcon size={19} aria-hidden="true" /></span>
      <h3>{group.title}</h3>
    </header>
    <ul className="welfare-program-list">
      {listings.map(({ program, card }) => {
        const status = statusOf(card);
        return <li key={program.id}>
          <div className="welfare-program-heading">
            <strong>{program.title}</strong>
            {compared && <span className="welfare-status" data-status={status}>{statusLabels[status]}</span>}
          </div>
          <p>{conditionSummary(card)}</p>
          <button className="welfare-card-action" type="button"
            aria-label={program.title + ' 조건·원문 보기'} onClick={() => open(program.id)}>
            조건·원문 보기<ChevronRight size={15} aria-hidden="true" />
          </button>
        </li>;
      })}
    </ul>
  </article>;
}

function ProfilePanel({ comparison, clear, edit }: {
  comparison: Comparison | null;
  clear: () => void;
  edit: () => void;
}) {
  const facts = comparison ? describeWelfareFacts(comparison.facts) : [];
  const suggested = comparison ? reviewConditions(comparison.catalog.cards) : [];
  return <>
    <section className="welfare-panel" aria-label="내 조건 요약">
      <div className="welfare-panel-heading"><h2>내 조건</h2><Settings2 size={18} aria-hidden="true" /></div>
      {facts.length ? <>
        <dl className="welfare-profile-facts">
          {facts.slice(0, 5).map(fact => <div key={fact.label}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}
        </dl>
        {facts.length > 5 && <p className="welfare-muted">입력한 조건 외 {facts.length - 5}개</p>}
        <div className="welfare-profile-actions">
          <button type="button" className="welfare-button welfare-secondary" onClick={edit}>조건 수정</button>
          <button type="button" className="welfare-text-button" onClick={clear}>조건 지우기</button>
        </div>
      </> : <p className="welfare-muted">재직, 자녀, 근무 조건을 입력하면 관련 혜택부터 보여드려요.</p>}
    </section>
    {suggested.length > 0 && <section className="welfare-panel" aria-label="추가로 확인할 조건">
      <div className="welfare-panel-heading"><h2>추가로 확인할 조건</h2><CircleHelp size={18} aria-hidden="true" /></div>
      <ul className="welfare-suggestions">
        {suggested.map(item => <li key={item.label}><span>{item.label}</span><small>{item.count}개 제도</small></li>)}
      </ul>
    </section>}
  </>;
}

function WelfareDashboard({ mode, account, busy }: { mode: Mode; account?: string | null; busy: boolean }) {
  const [filter, setFilter] = useState<Filter>('all');
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [editing, setEditing] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const catalog = useQuery({
    queryKey: ['welfare-corpus-catalog', mode, account ?? null],
    queryFn: ({ signal }) => loadCatalog(undefined, signal),
    staleTime: 0,
    gcTime: 0,
  });
  const data = comparison?.catalog ?? catalog.data;
  const compared = comparison !== null || mode === 'personal';
  const available = new Map(data?.cards.map(card => [card.id, card]));
  const groups = data?.groups.map(group => ({
    group,
    listings: group.programs.flatMap(program => {
      const card = available.get(program.id);
      return card ? [{ program, card }] : [];
    }),
  })) ?? [];
  const listings = groups.flatMap(group => group.listings);
  const counts: Record<Filter, number> = { all: listings.length, self_report_matches: 0, unknown: 0, difference: 0 };
  for (const { card } of listings) counts[statusOf(card)]++;
  const visibleGroups = groups.map(({ group, listings }) => ({
    group, listings: filter === 'all' ? listings : listings.filter(({ card }) => statusOf(card) === filter),
  })).filter(({ listings }) => listings.length > 0);
  const selected = selectedId ? listings.find(({ program }) => program.id === selectedId) : undefined;
  const section = summaries.find(item => item.key === filter)?.label ?? summaries[0].label;
  const facts = comparison?.facts ?? {};

  function apply(result: Comparison) {
    setComparison(result);
    setFilter('all');
    setEditing(false);
  }

  function clear() {
    setComparison(null);
    setFilter('all');
  }

  return <div className="hr-welfare welfare-dashboard">
    <header className="welfare-hero">
      <div>
        <p className="welfare-data-label"><BookOpen size={15} aria-hidden="true" />한전 원문 기준</p>
        <h1>내 복지 대시보드</h1>
        <p>내 상황에 맞는 복지를 찾고, 원문과 신청 준비 항목을 확인하세요.</p>
      </div>
      {mode === 'reference' && <button className="welfare-button welfare-primary" type="button"
        onClick={() => setEditing(true)} disabled={!data}>
        <Settings2 size={17} aria-hidden="true" />{comparison ? '내 조건 수정' : '내 조건 입력'}
      </button>}
      {mode === 'guest' && <Link className="welfare-button welfare-primary" to="/hr/login?view=welfare-personal">
        내 조건 입력 로그인<ArrowRight size={16} aria-hidden="true" />
      </Link>}
    </header>
    {catalog.isPending && <p className="welfare-notice" role="status">한전 복지 조문을 불러오는 중이에요.</p>}
    {catalog.isError && !data && <div className="welfare-notice" role="alert">
      {catalog.error.message}
      <button className="welfare-text-button" type="button" onClick={() => void catalog.refetch()}>다시 조회</button>
    </div>}
    {data && <>
      <p className="welfare-coverage">
        <strong>{data.groups.length}개 분야 · {data.cards.length}개 제도 및 안내</strong>
        {data.profile_source === 'LOCAL_EMPLOYEE_DB' && <span>{account} 직원 시연 DB 기준</span>}
        <span>KTcs 적용 여부와 실제 접수 경로는 확인이 필요합니다.</span>
      </p>
      <div className="welfare-metrics" role="group" aria-label="추천 결과 필터">
        {summaries.map(({ key, label, icon: Icon }) => <button className="welfare-metric" data-status={key} key={key}
          type="button" aria-pressed={filter === key} onClick={() => setFilter(key)}>
          <span className="welfare-metric-label"><Icon size={17} aria-hidden="true" />{label}</span>
          <strong>{counts[key]}</strong>
        </button>)}
      </div>
      <div className="welfare-layout">
        <section className="welfare-results" aria-label="복지 추천 결과">
          <header className="welfare-results-heading">
            <h2>{comparison ? '내 조건 기준 추천' : '복지 분야'}</h2>
            <p role="status">{filter === 'all' ? `${counts.all}개 제도` : `${section} ${counts[filter]}개`}</p>
          </header>
          {visibleGroups.length ? <div className="welfare-card-grid">
            {visibleGroups.map(({ group, listings }) => <ProgramCard key={group.id}
              group={group} listings={listings} compared={compared} open={setSelectedId} />)}
          </div> : <div className="welfare-notice">
            {compared ? '이 상태에 해당하는 제도가 없어요.' : '내 조건을 입력하면 비교 결과를 볼 수 있어요.'}
            <button className="welfare-text-button" type="button" onClick={() => setFilter('all')}>전체 보기</button>
          </div>}
        </section>
        {mode !== 'guest' && <aside className="welfare-sidebar">
          {mode === 'reference'
            ? <ProfilePanel comparison={comparison} clear={clear} edit={() => setEditing(true)} />
            : <section className="welfare-panel">
              <h2>내 조건</h2>
              <WelfareProfileForm disabled={busy || catalog.isFetching} onSaved={() => void catalog.refetch()} />
            </section>}
        </aside>}
      </div>
    </>}
    {editing && <WelfareConditionsDialog initial={facts} close={() => setEditing(false)} apply={apply} />}
    {selected && <WorkspaceDialog title={selected.program.title} className="welfare-dialog" close={() => setSelectedId(null)}>
      <WelfareProgramDetails program={selected.program} card={selected.card}
        personal={mode === 'personal'} referenceOnly={mode === 'reference'} />
    </WorkspaceDialog>}
  </div>;
}

export function HrWelfare() {
  const { session, busy } = useHr();
  useEffect(() => { document.title = 'K:LINK · 내 복지 대시보드'; }, []);
  if (session?.mode !== 'reference' && session?.mode !== 'demo') {
    return <div className="hr-welfare welfare-dashboard">
      <header className="welfare-hero">
        <h1>내 복지 대시보드</h1>
        <Link className="welfare-button welfare-primary" to="/hr/assistant">회사 계정 복지 조회로 이동</Link>
      </header>
    </div>;
  }
  const mode = session.mode === 'reference' ? 'reference' : session.data_scope === 'SELF' ? 'personal' : 'guest';
  return <WelfareDashboard key={mode + ':' + (session.account_id ?? '')} mode={mode} account={session.account_id} busy={busy} />;
}

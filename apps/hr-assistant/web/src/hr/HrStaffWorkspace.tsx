import { ArrowRight } from "lucide-react";
import { Link } from "react-router-dom";
import "./staff-workspace.css";

const STAFF_WORK = [
  {
    title: "채용",
    links: [
      { label: "채용공고 작성", question: "채용공고 작성해줘" },
      { label: "지원서 일괄 검토", question: "지원자 제출서류 일괄 분류해줘" },
      { label: "채용공고 승인", path: "/hr/admin/work-approvals" },
    ],
  },
  {
    title: "입·퇴사",
    links: [
      { label: "신규 입사자 명단", question: "오늘 신규 입사자 목록화 해줘" },
      { label: "입·퇴사 안내 메일", question: "입퇴사 메일 목록 보여줘" },
    ],
  },
  {
    title: "인사발령·근태",
    links: [
      { label: "인사발령 관리", path: "/hr/admin/appointments" },
      { label: "근태 마감 현황", path: "/hr/admin/attendance-close" },
      { label: "휴가·근태 파일 대조", path: "/hr/leave-reconciliation" },
    ],
  },
  {
    title: "직원 신청·문의",
    links: [
      { label: "직원 업무 결재", path: "/hr/admin/work-approvals" },
      { label: "제출 서류 검토", path: "/hr/admin/document-reviews" },
      { label: "직원 문의 관리", path: "/hr/admin/cases" },
    ],
  },
] as const;

export function HrStaffWorkspace() {
  return (
    <div className="hr-staff-page">
      <header className="hr-staff-heading">
        <h1>인사담당 업무</h1>
        <Link className="p-text-link" to="/hr/admin">인사 운영 콘솔 <ArrowRight size={15} /></Link>
      </header>
      <div className="hr-staff-grid">
        {STAFF_WORK.map(({ title, links }) => (
          <section className="hr-staff-section" key={title}>
            <h2>{title}</h2>
            {links.map((item) => (
              <Link key={item.label}
                to={"path" in item ? item.path : "/hr/assistant"}
                state={"question" in item ? { draftQuestion: item.question } : undefined}>
                {item.label} <ArrowRight size={15} aria-hidden="true" />
              </Link>
            ))}
          </section>
        ))}
      </div>
    </div>
  );
}

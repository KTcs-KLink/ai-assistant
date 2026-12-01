import { BookOpen, ClipboardList, FileCheck2, FileText } from "lucide-react";
import { Link } from "react-router-dom";

export const HR_DOCUMENTS_TITLE = "규정·서식·결재";
export type BusinessView = "templates" | "approvals" | "reports";

const SECTIONS = [
  { id: "rules", title: "규정 원문", to: "/hr/library?tab=rules", icon: BookOpen },
  { id: "templates", title: "서식 보관함", to: "/hr/business?view=templates", icon: FileText },
  { id: "approvals", title: "전자결재", to: "/hr/business?view=approvals", icon: FileCheck2 },
  { id: "reports", title: "업무보고", to: "/hr/business?view=reports", icon: ClipboardList },
] as const;

export function HrDocumentsNavigation({
  section,
  companyForms = false,
  inChat = false,
  busy = false,
  onBusinessView,
}: {
  section: "rules" | BusinessView;
  companyForms?: boolean;
  inChat?: boolean;
  busy?: boolean;
  onBusinessView?: (view: BusinessView) => void;
}) {
  const Heading = inChat ? "h2" : "h1";
  return (
    <header className="hr-documents-heading">
      <Heading>{HR_DOCUMENTS_TITLE}</Heading>
      <nav className="hr-documents-tabs" aria-label="규정·서식·결재 메뉴">
        {SECTIONS.map(({ id, title, to, icon: Icon }) => {
          const current = section === id ? "page" : undefined;
          const label = <><Icon size={17} aria-hidden="true" />{title}</>;
          return id !== "rules" && onBusinessView ? (
            <button
              key={id}
              type="button"
              aria-current={current}
              disabled={busy}
              onClick={() => onBusinessView(id)}
            >
              {label}
            </button>
          ) : (
            <Link key={id} to={to} aria-current={current}>{label}</Link>
          );
        })}
      </nav>
      {section === "templates" && (
        <nav className="hr-documents-subtabs" aria-label="서식 보관함 메뉴">
          <Link to="/hr/business?view=templates" aria-current={companyForms ? undefined : "page"}>
            작성용 서식
          </Link>
          <Link to="/hr/library?tab=forms" aria-current={companyForms ? "page" : undefined}>
            회사 양식 상태
          </Link>
        </nav>
      )}
    </header>
  );
}

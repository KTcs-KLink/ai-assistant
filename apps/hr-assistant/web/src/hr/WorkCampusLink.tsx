import { ArrowLeft, GraduationCap } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import "./work-campus.css";

const campusUrl = "https://klink-work-campus.skkuaws0229.chatgpt.site/?view=campus";
const campusParam = "onboarding";

export function isWorkCampusView(search: string) {
  return new URLSearchParams(search).get(campusParam) === "1";
}

export function WorkCampusLink({ className, onClick }: { className?: string; onClick?: () => void }) {
  const location = useLocation();
  const path = location.pathname.replace(/\/$/, "");
  const inCurrentPage = path === "/hr/login" || path === "/hr/assistant";
  const search = new URLSearchParams(inCurrentPage ? location.search : "");
  search.set(campusParam, "1");
  return (
    <Link to={{ pathname: inCurrentPage ? location.pathname : "/hr/assistant", search: search.toString() }}
      state={inCurrentPage ? location.state : undefined} className={className} onClick={onClick}>
      <GraduationCap size={18} aria-hidden="true" />
      <span>3D 온보딩</span>
    </Link>
  );
}

export function WorkCampusPanel({ returnLabel }: { returnLabel: string }) {
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  search.delete(campusParam);

  return (
    <section className="work-campus" aria-labelledby="work-campus-title">
      <header className="work-campus-header">
        <h1 id="work-campus-title">3D 온보딩</h1>
        <Link className="work-campus-entry" replace
          to={{ pathname: location.pathname, search: search.toString(), hash: location.hash }} state={location.state}>
          <ArrowLeft size={16} aria-hidden="true" />
          {returnLabel}
        </Link>
      </header>
      <iframe className="work-campus-frame" src={campusUrl} title="3D 사무실 온보딩 실습"
        referrerPolicy="no-referrer" sandbox="allow-downloads allow-forms allow-pointer-lock allow-same-origin allow-scripts"
        allowFullScreen />
    </section>
  );
}

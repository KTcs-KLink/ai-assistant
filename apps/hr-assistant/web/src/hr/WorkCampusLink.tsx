import { ArrowUpRight, GraduationCap } from "lucide-react";

const campusUrl = "https://klink-work-campus.skkuaws0229.chatgpt.site/?view=campus";

export function WorkCampusLink({ className, onClick }: { className?: string; onClick?: () => void }) {
  return (
    <a href={campusUrl} target="_blank" rel="noopener noreferrer" className={className}
      onClick={onClick} aria-label="3D 온보딩 (새 탭에서 열기)" title="3D 온보딩 (새 탭에서 열기)">
      <GraduationCap size={18} aria-hidden="true" />
      <span>3D 온보딩</span>
      <ArrowUpRight size={14} aria-hidden="true" />
    </a>
  );
}

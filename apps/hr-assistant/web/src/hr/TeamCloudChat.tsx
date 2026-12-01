import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { REPORT_TITLES } from "./memoReport";

export type TeamChatResult = { kind: string };
export type TeamChatSelection = { profile?: string; template?: string; hire_number?: string; mail_context?: string };

type TeamResultActions = {
  followup: (text: string, selection: TeamChatSelection) => Promise<void>;
  chooseReport: (key: string) => void;
};

const rendererPath = "/work-desk.js";
const ocrPath = "/desk-ocr.js";
const reports = Object.entries(REPORT_TITLES).map(([key, title]) => ({ key, title }));

export async function readTeamChatPhoto(file: File): Promise<{ text: string; needsReview: boolean }> {
  const { readPhoto } = await import(/* @vite-ignore */ ocrPath);
  return readPhoto(file, () => {});
}

export function TeamCloudResult({ result, followup, chooseReport }: TeamResultActions & { result: TeamChatResult }) {
  const target = useRef<HTMLDivElement>(null);
  const actions = useRef({ followup, chooseReport });
  const [error, setError] = useState("");
  useLayoutEffect(() => {
    actions.current = { followup, chooseReport };
  }, [followup, chooseReport]);
  useEffect(() => {
    let active = true;
    const area = target.current;
    setError("");
    void import(/* @vite-ignore */ rendererPath).then(({ renderTeamChatResult }) => {
      if (!active || !area) return;
      renderTeamChatResult(area, result, {
        reports: () => reports,
        followup: (text: string, selection: TeamChatSelection) => actions.current.followup(text, selection),
        chooseReport: (key: string) => actions.current.chooseReport(key),
      });
    }).catch(() => {
      if (active) setError("업무 결과를 표시하지 못했습니다. 다시 시도해 주세요.");
    });
    return () => { active = false; };
  }, [result]);

  return <div className="sa-team-result" data-team-output>
    <div ref={target} />
    <p data-team-status role="status" />
    {error && <p role="alert">{error}</p>}
  </div>;
}

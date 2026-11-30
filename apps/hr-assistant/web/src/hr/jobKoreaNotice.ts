import { recruitmentJobs, type RecruitmentDraft, type RecruitmentNotice } from './recruitment';

// Match the extracted employer-detail form for JobKorea notice 50387087.
const FONT = "'Pretendard', '맑은 고딕', 'Malgun Gothic', sans-serif";
const RED = '#e83224';
const BODY = `font-family:${FONT};font-size:16px;line-height:1.7;color:#494949;background:#fff;`;
const COLUMN = `height:34px;padding:0 5px 3px;background:${RED};color:#fff;text-align:center;font-size:16px;font-weight:700;line-height:1;border-bottom:1px solid #dfdfdf;`;
const ROW_LABEL = 'padding:8px 4px;border-bottom:1px solid #d9d9d9;text-align:center;font-size:16px;font-weight:700;';
const ROW_VALUE = 'padding:7px;border-bottom:1px solid #d9d9d9;border-left:1px solid #d9d9d9;vertical-align:middle;text-align:left;overflow-wrap:anywhere;';
const TITLE = `font-family:${FONT};color:${RED};margin:0 0 12px;padding-left:23px;font-size:23px;font-weight:700;line-height:1.5;`;
const PANEL = 'border:1px solid #dfdfdf;background:#e6e6e6;padding:16px 20px;';

function escapeText(text: string) {
  return text.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
    .replaceAll('"','&quot;').replaceAll("'","&#39;");
}

function lines(text: string) {
  return escapeText(text).replace(/\r?\n/g,'<br>');
}

export function jobKoreaPostingHtml(notice: RecruitmentNotice, showUnfilled = false) {
  if (notice.template_html !== undefined) return notice.template_html;
  const fields = notice.values;
  const customized = notice.design?.custom_recruitment;
  const missing = showUnfilled ? '확인 필요' : '';
  const value = (key: string) => lines(fields[key] || missing);
  const optional = (key: string) => lines(fields[key] || '');
  const labeled = (label: string, content: string) => content
    ? `<div style="margin:0 0 3px;"><strong>${label}</strong> ${content}</div>` : '';
  const section = (title: string, body: string) =>
    `<section style="margin:50px 0 0;"><h2 style="${TITLE}">${title}</h2>${body}</section>`;
  const panel = (body: string) => `<div style="${PANEL}">${body || '&nbsp;'}</div>`;
  const dates = customized && !fields.start && fields.end ? `${lines(fields.end)}까지` : fields.start || fields.end
    ? `${lines(fields.start || missing)} ~ ${lines(fields.end || missing)}` : missing;
  const jobs = customized ? recruitmentJobs(fields) : [fields];
  const eligibility = (job: Record<string,string>) => labeled('경력',lines(job.career || ''))
    +labeled('학력',lines(job.education || ''))+labeled('우대 조건',lines(job.preferred || (customized ? '' : missing)));
  const roleHeading = (job: Record<string,string>, index: number) =>
    `<h3 style="margin:16px 0 7px;color:#333;font-size:18px;">${lines(job.role || `직무 ${index+1}`)}</h3>`;
  const tables = jobs.map((job,index) => {
    const filled = (key: string) => lines(job[key] || missing);
    const given = (key: string) => lines(job[key] || '');
    const rows = [
      ['담당업무',labeled('부서',given('department'))+labeled('모집 인원',job.headcount ? filled('headcount')+'명' : '')+filled('duties')],
      ['자격요건',filled('requirements')],
      ['근무형태',filled('employment')+labeled('근무요일',given('workdays'))+labeled('근무시간',given('hours'))],
      ['급여조건',filled('pay')],
      ['근무장소',filled('location')+labeled('대중교통',given('transport'))],
    ];
    return `${customized ? roleHeading(job,index) : ''}<table cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;table-layout:fixed;font-family:${FONT};font-size:16px;line-height:1.7;color:#494949;">
    <colgroup><col style="width:25%;"><col></colgroup>
    <thead><tr><th scope="col" width="25%" style="${COLUMN}">구분</th><th scope="col" style="${COLUMN}">상세내용</th></tr></thead>
    <tbody>${rows.map(([label,content]) => `<tr><th scope="row" style="${ROW_LABEL}">${label}</th>
      <td style="${ROW_VALUE}">${content || '&nbsp;'}</td></tr>`).join('')}</tbody>
  </table>`;
  }).join('');
  const eligibilityByRole = jobs.map((job,index) => {
    const content = eligibility(job);
    return content ? (jobs.length > 1 ? roleHeading(job,index) : '')+content : '';
  }).join('');
  const application = labeled('접수 기간',dates)+labeled('지원 방법',value('apply'))+labeled('제출 서류',optional('documents'));
  const process = labeled('서류 발표',optional('screening_result'))+labeled('서류 발표 안내',optional('screening_notice'))
    +labeled('면접 일정',optional('interview'))+labeled('면접 안내',optional('interview_notice'))
    +labeled('교육 및 입사 일정',optional('onboarding'));
  return `<div data-jobkorea-template="50387087" style="${BODY}width:100%;max-width:800px;box-sizing:border-box;margin:0 auto;text-align:left;padding:24px 15px 40px;overflow-wrap:anywhere;">
    <header style="padding:0 0 20px;text-align:center;">
      ${customized && fields.company ? `<div style="margin:0 0 8px;color:#494949;font-weight:700;">${optional('company')}</div>` : ''}
      <h1 style="margin:0;font-family:${FONT};font-size:30px;font-weight:bold;line-height:1.45;color:#111;overflow-wrap:anywhere;">${escapeText(notice.title)}</h1>
    </header>
    ${fields.introduction ? `<p style="margin:20px 0 0;color:#494949;line-height:1.7;">${value('introduction')}</p>` : ''}
    ${section('모집부문 및 자격요건',tables)}
    ${section('지원자격',panel(eligibilityByRole))}
    ${section('지원방법',panel(application))}
    ${section('채용 절차 및 일정',`<div style="padding:0 12px;margin:0 0 20px;">${value('steps') || '&nbsp;'}</div>`+panel(process))}
    ${section('복리후생',`<div style="padding:0 12px;">${value('benefits') || '&nbsp;'}</div>`)}
    ${section('기타',panel((customized ? labeled('채용 문의처',optional('contact')) : '')+value('notes')))}
  </div>`;
}

export function jobKoreaHtmlDocument(notice: RecruitmentNotice) {
  return `<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>${escapeText(notice.title)}</title></head><body style="margin:0;">${jobKoreaPostingHtml(notice)}</body></html>`;
}

export function downloadJobKoreaHtml(draft: RecruitmentDraft) {
  if (draft.approval?.state !== 'approved' || draft.approval.revision !== draft.revision) return;
  const url = URL.createObjectURL(new Blob([jobKoreaHtmlDocument(draft)],{type:'text/html;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = '채용공고-v'+draft.revision+'.html';
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url),1000);
}

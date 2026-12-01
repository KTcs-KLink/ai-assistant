import type { ReactNode } from 'react';
import { applicationUrl, type RecruitmentNotice, type RecruitmentSourceLayout } from './recruitment';

type RowHeading = { heading: string; span?: number };
type Cell = ReactNode | RowHeading;

function PostingTable({ columns, headers, rows }: {
  columns?: (number | undefined)[];
  headers: string[];
  rows: Cell[][];
}) {
  return <table className="recruitment-source-table" data-fixed={columns?.every(width => width !== undefined) || undefined}>
    {columns && <colgroup>
      {columns.map((width,index) => <col key={index} style={width === undefined ? undefined : {width: width+'%'}} />)}
    </colgroup>}
    <thead><tr>{headers.map((header,index) => <th key={index} scope="col">{header}</th>)}</tr></thead>
    <tbody>{rows.map((row,index) => <tr key={index}>{row.map((cell,column) =>
      cell && typeof cell === 'object' && 'heading' in cell
        ? <th key={column} scope={cell.span ? 'rowgroup' : 'row'} rowSpan={cell.span}>{cell.heading}</th>
        : <td key={column}>{cell}</td>,
    )}</tr>)}</tbody>
  </table>;
}

export function RecruitmentSourceNotice({ notice, layout, preview, showUnfilled }: {
  notice: RecruitmentNotice;
  layout: RecruitmentSourceLayout;
  preview: boolean;
  showUnfilled: boolean;
}) {
  const fields = notice.values;
  const missing = showUnfilled ? '확인 필요' : '—';
  const Title = preview ? 'h4' : 'h1';
  const Heading = preview ? 'h5' : 'h2';
  const training = layout === 'training-purple-v1';
  const value = (key: string) => fields[key] || missing;
  const heading = (text: string, span?: number): RowHeading => ({heading:text,span});
  const caption = (title: string, content: ReactNode) =>
    <section className="recruitment-source-section"><Heading>{title}</Heading>{content}</section>;
  const labeled = (label: string, content: ReactNode) => <div className="recruitment-source-line">
    <strong>{label}</strong> {content}
  </div>;
  const applyUrl = applicationUrl(fields.apply);
  const apply = applyUrl ? <a href={applyUrl} target="_blank" rel="noopener noreferrer">온라인 지원</a> : value('apply');
  const dates = fields.start || fields.end ? (fields.start || missing)+' ~ '+(fields.end || missing) : missing;
  const role = <div className="recruitment-source-role">
    <strong>{value('role')}</strong>
    {(fields.department || showUnfilled) && <div>{labeled('부서',value('department'))}</div>}
    {(fields.headcount || showUnfilled) && <div>{labeled('인원',fields.headcount ? fields.headcount+'명' : missing)}</div>}
  </div>;
  const qualifications = <>{value('requirements')}
    {(fields.career || showUnfilled) && labeled('경력',value('career'))}
    {(fields.education || showUnfilled) && labeled('학력',value('education'))}
    {(fields.preferred || showUnfilled) && labeled('우대 조건',value('preferred'))}
  </>;
  const benefits = <>
    {(fields.benefits || !notice.benefits_image) && <p>{value('benefits')}</p>}
    {notice.benefits_image && <img className="recruitment-source-benefits-image" src={notice.benefits_image.url}
      width={notice.benefits_image.width} height={notice.benefits_image.height} alt="복리후생 안내" decoding="async" />}
  </>;
  const applicationDetails = <>
    {labeled('접수 기간',dates)}
    {labeled('지원 방법',apply)}
    {labeled('제출 서류',value('documents'))}
  </>;
  const conditionsLocation = <>
    {value('location')}
    {(fields.transport || showUnfilled) && labeled('대중교통',value('transport'))}
  </>;
  const workingTime = <>
    {(fields.workdays || showUnfilled) && labeled('근무요일',value('workdays'))}
    {labeled('근무시간',value('hours'))}
  </>;
  const poster = notice.image
    ? <img src={notice.image.url} width={notice.image.width} height={notice.image.height}
      alt={notice.title+' 직무 이미지'} decoding="async" />
    : preview && <span className="recruitment-source-image-empty">대표 이미지</span>;

  return <article className={'recruitment-notice recruitment-source recruitment-source-'+layout}
    aria-label={preview ? 'KTcs 원본 서식 미리보기' : '게시된 채용공고'}>
    {(notice.image || preview) && <header className="recruitment-source-cover">
      {poster}
      {!training && <Title>{notice.title}</Title>}
    </header>}
    {(training || (!notice.image && !preview)) && <Title>{notice.title}</Title>}
    <div className="recruitment-source-body">
      {fields.introduction && <p className="recruitment-source-intro">{fields.introduction}</p>}
      {layout === 'customer-blue-v1' && <>
        {caption('모집부문 및 자격요건', <PostingTable
          headers={['모집부문','담당업무','자격요건']} rows={[[role,value('duties'),qualifications]]} />)}
        {caption('근무시간 및 급여조건', <PostingTable columns={[9.4,9.8,15.8,65]}
          headers={['구분','근무요일','근무시간','급여조건']}
          rows={[[value('role'),value('workdays'),value('hours'),value('pay')]]} />)}
        {caption('근무조건', <PostingTable columns={[9.9,13.1,77]}
          headers={['구분','구분','상세내용']} rows={[
            [heading('공통',3),heading('고용형태'),value('employment')],
            [heading('근무장소'),value('location')],
            [heading('대중교통'),value('transport')],
          ]} />)}
        {caption('전형일정', <PostingTable columns={[15.7,48.8,35.5]}
          headers={['모집부문','담당업무','기타']} rows={[
            [heading('서류전형'),dates,labeled('제출 서류',value('documents'))],
            [heading('서류발표'),value('screening_result'),value('screening_notice')],
            [heading('면접전형'),value('interview'),value('interview_notice')],
            [heading('교육 및 입사'),value('onboarding'),labeled('전형 절차',value('steps'))],
          ]} />)}
        {caption('복리후생', <div className="recruitment-source-notes">{benefits}</div>)}
        {caption('지원방법', <div className="recruitment-source-notes">{apply}</div>)}
        {caption('기타사항', <div className="recruitment-source-notes">{value('notes')}</div>)}
      </>}
      {training && <>
        {caption('모집부문', <PostingTable columns={[15,undefined,undefined]}
          headers={['모집분야','담당업무','자격요건']} rows={[[role,value('duties'),qualifications]]} />)}
        {caption('근무조건', <PostingTable columns={[15,85]} headers={['구분','상세요강']} rows={[
          [heading('고용형태'),value('employment')],
          [heading('근무시간'),workingTime],
          [heading('급여조건'),value('pay')],
          [heading('근무장소'),conditionsLocation],
        ]} />)}
        {caption('접수방법', <PostingTable columns={[25,75]} headers={['구분','상세요강']} rows={[
          [heading('서류접수 및 발표'),<>{applicationDetails}{labeled('서류 발표',value('screening_result'))}
            {fields.screening_notice && <p>{fields.screening_notice}</p>}</>],
          [heading('면접일정'),<>{value('interview')}{fields.interview_notice && <p>{fields.interview_notice}</p>}</>],
          [heading('교육 및 입사일정'),value('onboarding')],
        ]} />)}
        <div className="recruitment-source-schedule">{labeled('전형 절차',value('steps'))}</div>
        {caption('기타사항', <div className="recruitment-source-notes">
          <p>{value('notes')}</p>
          {(fields.benefits || notice.benefits_image || showUnfilled) && <div>
            <strong>복리후생</strong>{benefits}
          </div>}
        </div>)}
      </>}
      {layout === 'development-red-v1' && <>
        {caption('모집부문 및 자격요건', <PostingTable columns={[25,75]}
          headers={['구분','상세내용']} rows={[
            [heading('담당업무'),<>{role}<p>{value('duties')}</p></>],
            [heading('자격요건'),value('requirements')],
            [heading('근무형태'),<>{value('employment')}{workingTime}</>],
            [heading('급여조건'),value('pay')],
            [heading('근무장소'),conditionsLocation],
          ]} />)}
        {caption('지원자격', <div className="recruitment-source-notes">
          {labeled('경력',value('career'))}{labeled('학력',value('education'))}{labeled('우대 조건',value('preferred'))}
        </div>)}
        {caption('지원방법', <div className="recruitment-source-notes">{applicationDetails}</div>)}
        {caption('채용 절차 및 일정', <div className="recruitment-source-notes">
          {labeled('전형 절차',value('steps'))}
          {labeled('서류 발표',value('screening_result'))}
          {fields.screening_notice && <p>{fields.screening_notice}</p>}
          {labeled('면접 일정',value('interview'))}
          {fields.interview_notice && <p>{fields.interview_notice}</p>}
          {labeled('교육 및 입사 일정',value('onboarding'))}
        </div>)}
        {caption('복리후생', <div className="recruitment-source-notes">{benefits}</div>)}
        {caption('기타', <div className="recruitment-source-notes">{value('notes')}</div>)}
      </>}
    </div>
  </article>;
}

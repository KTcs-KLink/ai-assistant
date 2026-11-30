import { useId } from 'react';
import { ArrowDown, ArrowUpRight, BriefcaseBusiness, CalendarDays, Clock3, MapPin, Users, Wallet } from 'lucide-react';
import { RecruitmentSourceNotice } from './RecruitmentSourceNotice';
import { jobKoreaHtmlDocument, jobKoreaPostingHtml } from './jobKoreaNotice';
import { applicationUrl, noticeStyle, RECRUITMENT_DETAIL_LAYOUT, usesStandardRecruitmentLayout, type RecruitmentNotice } from './recruitment';
import './recruitment.css';

export function JobNotice({ notice, preview = false, showUnfilled = false }: {
  notice: RecruitmentNotice; preview?: boolean; showUnfilled?: boolean;
}) {
  const applicationId = useId();
  const fields = notice.values;
  const reference = notice.design?.reference;
  if (notice.template_html !== undefined) {
    return <iframe className="recruitment-template-preview" title="등록된 공고 서식 미리보기" sandbox=""
      srcDoc={jobKoreaHtmlDocument(notice)} />;
  }
  if (notice.design?.jobkorea_template) {
    return <article className="recruitment-notice recruitment-jobkorea"
      aria-label={preview ? '잡코리아 서식 미리보기' : '게시된 채용공고'}
      dangerouslySetInnerHTML={{__html:jobKoreaPostingHtml(notice,showUnfilled)}} />;
  }
  if (reference?.source_layout) {
    return <RecruitmentSourceNotice notice={notice} layout={reference.source_layout} preview={preview} showUnfilled={showUnfilled} />;
  }
  const stackedLayout = notice.design?.layout === RECRUITMENT_DETAIL_LAYOUT;
  const standardLayout = usesStandardRecruitmentLayout(notice);
  const SectionTitle = preview ? 'h5' : 'h2';
  const DetailTitle = stackedLayout ? (preview ? 'h6' : 'h3') : SectionTitle;
  const customerLayout = notice.design?.layout === 'customer';
  const missing = showUnfilled ? '확인 필요' : '입력 대기';
  const dates = showUnfilled && (!fields.start || !fields.end)
    ? [fields.start || missing, fields.end || missing].join(' ~ ')
    : [fields.start, fields.end].filter(Boolean).join(' ~ ');
  const details = [
    { key:'employment', label: '고용 형태', value: fields.employment, icon: BriefcaseBusiness },
    { key:'location', label: '근무지', value: fields.location, icon: MapPin },
    { key:'headcount', label: '모집 인원', value: fields.headcount ? fields.headcount + '명' : '', icon: Users },
    ...(standardLayout ? [
      { key:'hours', label: '근무시간', value: fields.hours, icon: Clock3 },
      { key:'pay', label: '급여', value: fields.pay, icon: Wallet },
    ] : [{ key:'dates', label: '접수 기간', value: dates, icon: CalendarDays }]),
  ].filter(item => item.value || showUnfilled);
  const conditionOrder = reference?.form_sections?.conditions;
  if (conditionOrder) details.sort((first,second) => conditionOrder.indexOf(first.key) - conditionOrder.indexOf(second.key));
  const facts = details.length > 0 && <dl className="recruitment-facts">
    {details.map(({ label, value, icon: Icon }) => <div key={label}>
      <dt><Icon size={15} aria-hidden="true" />{label}</dt><dd>{value || missing}</dd>
    </div>)}
  </dl>;
  const Heading = preview ? 'h4' : 'h1';
  const applicationShortcut = standardLayout && fields.apply &&
    <a className="recruitment-apply-shortcut" href={'#'+applicationId}>
      지원 안내 <ArrowDown size={15} aria-hidden="true" />
    </a>;
  const header = <div className="recruitment-heading">
    <div className="recruitment-hero-top">
      <span className="recruitment-wordmark"><span aria-hidden="true">K</span>K:LINK 채용</span>
      <span className="recruitment-tag">{standardLayout || !preview ? notice.phase : '디자인 미리보기'}</span>
    </div>
    {fields.department && <p className="recruitment-department">{fields.department}</p>}
    <Heading>{notice.title}</Heading>
    {applicationShortcut}
  </div>;
  const style = 'recruitment-notice ' + noticeStyle(notice);
  const label = preview ? '게시용 디자인 미리보기' : '게시된 채용공고';
  const duties = <section className="recruitment-duties">
    <DetailTitle>{reference?.duties_label ?? '주요 업무'}</DetailTitle><p>{fields.duties || missing}</p>
  </section>;
  if (standardLayout) {
    const applyUrl = applicationUrl(fields.apply);
    const cover = notice.image && <img className="recruitment-cover" src={notice.image.url} width={notice.image.width}
      height={notice.image.height} alt={notice.title+' 직무 이미지'} decoding="async" />;
    const qualifications = <section>
      <DetailTitle>{reference?.qualifications_label ?? '지원 자격'}</DetailTitle>
      {(fields.career || fields.education || showUnfilled) && <dl className="recruitment-qualification">
        {(fields.career || showUnfilled) && <div><dt>경력</dt><dd>{fields.career || missing}</dd></div>}
        {(fields.education || showUnfilled) && <div><dt>학력</dt><dd>{fields.education || missing}</dd></div>}
      </dl>}
      <p>{fields.requirements || missing}</p>
      {(fields.preferred || showUnfilled) && <p className="recruitment-preferred"><strong>우대 조건</strong> {fields.preferred || missing}</p>}
    </section>;
    const steps = (fields.steps || showUnfilled) && <section><DetailTitle>전형 절차</DetailTitle><p>{fields.steps || missing}</p></section>;
    const benefits = (fields.benefits || notice.benefits_image || showUnfilled) && <section className="recruitment-benefits">
      <DetailTitle>복리후생</DetailTitle>
      {(fields.benefits || showUnfilled && !notice.benefits_image) && <p>{fields.benefits || missing}</p>}
      {notice.benefits_image && <img className="recruitment-benefits-image" src={notice.benefits_image.url}
        width={notice.benefits_image.width} height={notice.benefits_image.height} alt="복리후생 안내 이미지" decoding="async" />}
    </section>;
    const application = <>
      {dates && <p className="recruitment-application-dates"><CalendarDays size={17} aria-hidden="true" />{dates}</p>}
      <p>{applyUrl ? '온라인 접수' : fields.apply || missing}</p>
      {(fields.documents || showUnfilled) && <p className="recruitment-preferred"><strong>제출 서류</strong> {fields.documents || missing}</p>}
      {applyUrl && <a className="recruitment-application-link" href={applyUrl} target="_blank"
        rel="noopener noreferrer">지원 사이트 열기 <ArrowUpRight size={16} aria-hidden="true" /></a>}
    </>;
    if (stackedLayout) {
      const reception = <section className="recruitment-detail-apply"><DetailTitle>접수 방법</DetailTitle>{application}</section>;
      return <article className={style} aria-label={label}>
        <header className="recruitment-detail-header">
          <div className="recruitment-detail-meta">
            {fields.department && <p>{fields.department}</p>}
            <span className="recruitment-tag">{notice.phase}</span>
          </div>
          <div className="recruitment-detail-title"><Heading>{notice.title}</Heading>{applicationShortcut}</div>
        </header>
        {cover && <figure className="recruitment-detail-media">{cover}</figure>}
        <div className="recruitment-detail-body">
          {fields.introduction && <p className="recruitment-introduction">{fields.introduction}</p>}
          <section className="recruitment-detail-section">
            <SectionTitle>모집 업무·지원 자격</SectionTitle>
            <div className="recruitment-detail-columns">
              {reference?.qualifications_first ? <>{qualifications}{duties}</> : <>{duties}{qualifications}</>}
            </div>
          </section>
          <section className="recruitment-detail-section recruitment-detail-conditions">
            <SectionTitle>근무 조건</SectionTitle>
            {facts || <p>입력 대기</p>}
            {benefits}
          </section>
          <section className="recruitment-detail-section" id={applicationId}>
            <SectionTitle>전형·접수</SectionTitle>
            <div className="recruitment-detail-columns">
              {reference?.application_first ? <>{reception}{steps}</> : <>{steps}{reception}</>}
            </div>
          </section>
        </div>
      </article>;
    }
    return <article className={style} aria-label={label}>
      <header className="recruitment-hero" data-with-cover={Boolean(notice.image)}>
        {header}
        {cover}
      </header>
      <div className="recruitment-content recruitment-standard-content">
        {fields.introduction && <p className="recruitment-introduction">{fields.introduction}</p>}
        {facts && <section className="recruitment-overview"><SectionTitle>근무 조건</SectionTitle>{facts}</section>}
        <div className="recruitment-standard-details">
          <div className="recruitment-sections">
            {duties}
            {qualifications}{steps}{benefits}
          </div>
          <section className="recruitment-apply" id={applicationId}>
            <SectionTitle>접수 및 지원</SectionTitle>
            {application}
          </section>
        </div>
      </div>
    </article>;
  }
  return (
    <article className={style} aria-label={label}>
      <header className="recruitment-hero">{header}</header>
      <div className="recruitment-content">
        {fields.introduction && <p className="recruitment-introduction">{fields.introduction}</p>}
        {customerLayout && duties}
        {facts}
        <div className="recruitment-sections">
          {!customerLayout && duties}
          <section><SectionTitle>지원 요건</SectionTitle><p>{fields.requirements || '입력 대기'}</p></section>
          <section className="recruitment-apply"><SectionTitle>지원 방법</SectionTitle><p>{fields.apply || '입력 대기'}</p></section>
        </div>
      </div>
    </article>
  );
}

import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowLeft, ArrowUpRight, BriefcaseBusiness } from 'lucide-react';
import { HrError, request } from './api';
import { JobNotice } from './RecruitmentNotice';
import { RecruitmentIntake } from './RecruitmentIntake';
import { CAREERS, checkedNotice, noticeStyle, NOTICE_ID } from './recruitment';
import type { RecruitmentNotice } from './recruitment';

type LoadState = { path: string; items: RecruitmentNotice[]; error: string };

export default function CareersPage() {
  const { noticeId } = useParams();
  const path = noticeId ? CAREERS + '/' + noticeId : CAREERS;
  const [result,setResult] = useState<LoadState | null>(null);
  const valid = !noticeId || NOTICE_ID.test(noticeId);
  useEffect(() => {
    document.title = 'K:LINK · 시연 공개채용';
    if (!valid) return;
    const load = new AbortController();
    const data = noticeId
      ? request<RecruitmentNotice>(path,'GET',undefined,load.signal).then(item => [checkedNotice(item)])
      : request<{ items: RecruitmentNotice[] }>(path,'GET',undefined,load.signal).then(body => body.items.map(checkedNotice));
    void data.then(items => {
      if (!load.signal.aborted) setResult({ path,items,error:'' });
    }).catch(reason => {
      if (!load.signal.aborted) setResult({ path,items:[],error:reason instanceof HrError && reason.status === 404
        ? '게시된 채용공고를 찾지 못했어요.' : '채용공고를 불러오지 못했어요. 새로고침해서 다시 시도해 주세요.' });
    });
    return () => load.abort();
  }, [noticeId,path,valid]);
  const current = result?.path === path ? result : null;
  return <div className="recruitment-site">
    <header className="recruitment-site-header">
      <Link to="/careers" className="recruitment-site-brand"><span aria-hidden="true">K</span>K:LINK 채용</Link>
      <span className="recruitment-site-demo">시연 채용 사이트</span>
    </header>
    <main className="recruitment-site-main">
      {noticeId && <Link className="recruitment-back" to="/careers"><ArrowLeft size={17} aria-hidden="true" /> 공개채용 목록</Link>}
      {!noticeId && <div className="recruitment-site-heading"><h1>공개채용</h1><p>게시된 공고와 접수 일정을 확인하세요.</p></div>}
      {!valid || current?.error ? <p role="alert" className="recruitment-empty">{current?.error || '게시된 채용공고를 찾지 못했어요.'}</p>
        : !current ? <p role="status">채용공고를 불러오고 있어요.</p>
        : noticeId && current.items[0] ? <>
          <JobNotice notice={current.items[0]} />
          {current.items[0].phase === '접수 중' && <RecruitmentIntake key={noticeId} noticeId={noticeId} />}
        </>
        : !current.items.length ? <p className="recruitment-empty">현재 게시된 공고가 없어요.</p>
        : <ul className="recruitment-list">{current.items.map(item => <li key={item.id}>
          <Link to={item.url || '/careers'} className={'recruitment-list-item ' + noticeStyle(item)}
            data-with-cover={Boolean(item.image)}>
            {item.image ? <img className="recruitment-list-cover" src={item.image.url} alt="" loading="lazy"
              width={item.image.width} height={item.image.height} />
              : <span className="recruitment-list-icon"><BriefcaseBusiness size={22} aria-hidden="true" /></span>}
            <div><span className="recruitment-list-team">{item.values.department}</span><h2>{item.title}</h2>
              <p>{[item.values.employment,item.values.location,item.values.end && item.values.end + ' 마감'].filter(Boolean).join(' · ')}</p>
            </div>
            <span className="recruitment-list-phase">{item.phase}</span><ArrowUpRight size={17} aria-hidden="true" />
          </Link>
        </li>)}</ul>}
    </main>
  </div>;
}

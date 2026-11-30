"""Allowlisted employee chat actions and editable, explicitly demo forms."""
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from . import hr_education

from .hr_report_profiles import PROFILES as MEMO_PROFILES, REQUIRED_DETAILS, REVIEW_SECTION


DOMAINS = {
    'D01-01': '채용', 'D01-02': '입사·퇴사', 'D01-03': '인사정보·발령',
    'D01-04': '근태·출장', 'D01-05': '휴가·휴직', 'D01-06': '급여·노무',
    'D01-07': '복리후생', 'D01-08': '교육·평가', 'COMMON': '증명서·업무 문서',
}


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = 'text'
    required: bool = True


@dataclass(frozen=True)
class Template:
    title: str
    domain: str
    fields: tuple[Field, ...]
    reviewers: tuple[str, ...] = ()


def form(title, domain, *fields, reviewers=()):
    return Template(title, domain, tuple(fields), reviewers)


START = Field('start', '시작일', 'date')
END = Field('end', '종료일', 'date')
DAY = Field('day', '대상일', 'date')
DETAIL = Field('detail', '상세 내용', 'multiline')
REASON = Field('reason', '신청 사유', 'multiline')
NOTE = Field('note', '비고', 'multiline', False)
ROLE = Field('role', '직무')
DEPT = Field('department', '부서')
PURPOSE = Field('purpose', '용도')
RECIPIENT = Field('recipient', '제출처', required=False)
TRANSCRIPT = Field('transcript', '회의 전사문', 'multiline')


TEMPLATES = {
    'job_post': form('채용공고 초안', 'D01-01', ROLE, DEPT, Field('introduction', '공고 소개', 'multiline', False),
                     Field('duties', '주요 업무', 'multiline'),
                     Field('requirements', '지원 요건', 'multiline'), Field('employment', '고용 형태'),
                     START, END, Field('apply', '지원 방법'), Field('location', '근무지', required=False),
                     Field('headcount', '모집 인원', 'number', False),
                     Field('pay', '급여', required=False), Field('hours', '근무시간', required=False),
                     Field('career', '경력', required=False), Field('education', '학력', required=False),
                     Field('preferred', '우대 조건', 'multiline', False),
                     Field('benefits', '복리후생', 'multiline', False),
                     Field('steps', '전형 절차', 'multiline', False),
                     Field('documents', '제출 서류', 'multiline', False)),
    'candidate_files': form('지원서류 확인표', 'D01-01', Field('candidate', '시연 지원자 번호'),
                            Field('checks', '제출·누락 항목', 'multiline'), NOTE),
    'candidate_review': form('채용 자격 검토표', 'D01-01', Field('candidate', '시연 지원자 번호'),
                             Field('checks', '공고 요건별 확인 사항', 'multiline'), NOTE),
    'onboarding': form('온보딩 체크리스트', 'D01-02', DEPT, DAY, Field('checks', '준비 항목', 'multiline'), NOTE,
                       reviewers=('인사 담당',)),
    'entry_form': form('입사 정보등록 초안', 'D01-02', DEPT, ROLE, DAY, Field('checks', '제출 서류', 'multiline'),
                       reviewers=('소속 부서', '인사 담당')),
    'exit_checklist': form('퇴사 업무 체크리스트', 'D01-02', DAY, Field('checks', '확인 사항', 'multiline'), NOTE,
                           reviewers=('소속 부서', 'IT 권한 담당', '총무·자산 담당')),
    'resignation': form('사직 신청서', 'D01-02', DAY, REASON, NOTE, reviewers=('소속 부서', '인사 담당')),
    'handover': form('업무 인수인계서', 'D01-02', Field('recipient', '인계 대상 직책'),
                     Field('detail', '담당 업무·진행 상태', 'multiline'), DAY, Field('location', '문서 보관 위치', required=False)),
    'insurance': form('사회보험 취득·상실 업무 준비서', 'D01-02', Field('event', '업무 구분'), DAY,
                      Field('checks', '확인 자료', 'multiline'), reviewers=('인사 담당', '사회보험 담당')),
    'transfer': form('인사발령안', 'D01-03', DAY, DEPT, ROLE, Field('position', '새 직책', required=False),
                     REASON, reviewers=('소속 부서', '인사 담당')),
    'access_change': form('시스템 권한 변경 요청서', 'D01-03', Field('system', '대상 시스템'),
                          Field('permission', '변경 권한·회수 범위'), DAY, REASON, reviewers=('소속 부서', 'IT 권한 담당')),
    'profile_change': form('인사정보 변경 신청서', 'D01-03', Field('address', '새 주소', required=False),
                           Field('phone', '새 연락처', 'tel', False), REASON, reviewers=('인사정보 담당',)),
    'attendance_fix': form('근태 정정 신청서', 'D01-04', DAY, Field('check_in', '정정 출근 시각', 'time', False),
                           Field('check_out', '정정 퇴근 시각', 'time', False),
                           Field('end_day', '퇴근일 (자정 넘김 시)', 'date', False),
                           Field('break_minutes', '정정 휴게시간(분)', 'number', False),
                           REASON, reviewers=('소속 부서', '근태 담당')),
    'trip_report': form('출장복명서', 'D01-04', START, END, Field('destination', '출장지'), PURPOSE,
                       Field('detail', '수행 업무·결과', 'multiline'), reviewers=('소속 부서',)),
    'leave_request': form('연차·휴가 신청서', 'D01-05', Field('leave_kind', '휴가 유형'), START, END, REASON,
                          Field('leave_unit', '사용 구분(종일·오전 반차·오후 반차)', required=False),
                          Field('leave_minutes', '시간 연차 사용시간(분)', 'number', False),
                          Field('leave_basis', '공가 사유 또는 경조 구분', required=False),
                          Field('evidence', '휴가 증빙 문서 번호', required=False),
                          reviewers=('소속 부서', '근태 담당')),
    'leave_of_absence': form('휴직 신청서', 'D01-05', Field('leave_kind', '휴직 유형'), START, END, REASON,
                             reviewers=('소속 부서', '인사 담당')),
    'return_to_work': form('복직 신청서', 'D01-05', DAY, Field('leave_kind', '기존 휴직 유형'), REASON,
                           reviewers=('소속 부서', '인사 담당')),
    'allowance_request': form('근무수당 신청서', 'D01-06', DAY, Field('work_kind', '근무 구분'),
                              Field('minutes', '신청 시간(분)', 'number'), REASON, Field('evidence', '증빙 문서 번호'),
                              reviewers=('소속 부서', '급여 담당')),
    'tax_check': form('연말정산 제출서류 확인표', 'D01-06', Field('year', '귀속연도', 'number'),
                      Field('checks', '항목별 제출 상태', 'multiline'), NOTE),
    'benefit_request': form('복리후생 신청서', 'D01-07', Field('program', '복리후생 제도'), REASON,
                            Field('company', '소속 회사(본인 입력)'),
                            Field('request_details', '대상·신청 내역(본인 입력)', 'multiline'),
                            Field('evidence', '증빙 문서 번호', required=False), reviewers=('복리후생 담당',)),
    'training_request': form('교육 신청서', 'D01-08', Field('program', '교육 과정'), Field('day', '교육일', 'date'), REASON,
                             reviewers=('소속 부서', '교육 담당')),
    'evaluation': form('인사평가 자기기술서', 'D01-08', Field('period', '평가 기간'),
                       Field('goals', '목표', 'multiline'), Field('detail', '주요 실적·근거', 'multiline'),
                       Field('plan', '개선 계획', 'multiline'), reviewers=('소속 부서', '평가 담당')),
    'employment_cert': form('재직증명서 발급 신청서', 'COMMON', PURPOSE, RECIPIENT, reviewers=('증명서 담당',)),
    'career_cert': form('경력증명서 발급 신청서', 'COMMON', START, END, PURPOSE, RECIPIENT, reviewers=('증명서 담당',)),
    'income_cert': form('소득·원천징수 증명서 발급 신청서', 'COMMON', Field('year', '귀속연도', 'number'), PURPOSE, RECIPIENT,
                        Field('certificate_kind','요청 증명서',required=False),
                        reviewers=('급여·증명서 담당',)),
    'trip_expense': form('출장비 정산서', 'COMMON', Field('trip', '출장 번호'), Field('amount', '신청 금액(원)', 'number'),
                        Field('evidence', '영수증·증빙 문서 번호'), DETAIL, reviewers=('소속 부서', '정산 담당')),
}

REPORTS = {
    key: form(title, 'COMMON', Field('subject', subject), DAY,
              Field('participants', '참석자', required=False), TRANSCRIPT,
              Field('note', '작성 결과(초안)', 'multiline', False))
    for key, title, subject in (
        ('minutes', '회의록', '회의 제목'),
        ('meeting_report', '회의 결과보고서', '회의 제목'),
        ('work_report', '업무 보고서·후속 업무 목록', '보고 제목'))
}
MEMO_REPORTS = {
    key: form(profile.title, 'COMMON',
              *(Field(column.key, column.label, required=column.key in REQUIRED_DETAILS)
                for column in profile.details),
              *(Field(section.key, section.label, 'multiline', False) for section in profile.sections),
              Field(*REVIEW_SECTION, 'multiline', False))
    for key, profile in MEMO_PROFILES.items()
}
# These original HWP layouts are available in the memo workflow under the same display titles.
ALTERNATE_REPORT_FORMS = {'memo_minutes': 'minutes', 'memo_result': 'meeting_report'}
FORMS = {**TEMPLATES, **REPORTS,
         'payroll_inquiry': form('급여 확인 요청서', 'D01-06', START, END, Field('work_kind', '수당 종류'),
                                Field('comparison', '대조 근거', 'multiline'), NOTE, reviewers=('급여 담당',)), **MEMO_REPORTS}
CERTIFICATES = {'employment_cert', 'career_cert', 'income_cert'}
STAFF_TEMPLATES = frozenset({'job_post', 'candidate_files', 'candidate_review'})
STAFF_FEATURES = frozenset({'HR-REC-02', 'HR-REC-03', 'HR-REC-05'})


def require_template_access(key, identity):
    if key in STAFF_TEMPLATES:
        from .hr_data_policy import require_hr_staff
        require_hr_staff(identity['username'])


# Specific phrases are evaluated before generic record and policy routes.
TASKS = (
    ('inquiry_create', 'COMMON', '문의 등록해줘',
     r'^(?:(?:새(?:로운)?|인사|업무|규정)\s*)?문의(?:를)?\s*(?:등록|작성|접수|남기|남겨)(?:\s*(?:해\s*(?:줘|주세요|보고\s*싶어)?|하고\s*싶어|고\s*싶어|\s*줘|주세요))?[.!?？~]*$'),
    ('inquiry_list', 'COMMON', '내 문의 조회해줘',
     r'^(?:(?:내|본인|등록한|남긴|내가\s*(?:등록한|남긴))\s*)?문의(?:\s*(?:내역|목록|상태))?(?:를|을)?\s*(?:조회(?:해\s*(?:줘|주세요)?)?|보여\s*(?:줘|주세요)|확인(?:해\s*(?:줘|주세요)?)?|알려\s*(?:줘|주세요))?[.!?？~]*$'),
    ('inquiry_cancel', 'COMMON', '내 문의 취소해줘',
     r'^(?:(?:내|본인|등록한|남긴|내가\s*(?:등록한|남긴))\s*)?문의(?:를)?\s*(?:취소|철회)(?:\s*(?:해\s*(?:줘|주세요)?|하고\s*싶어))?[.!?？~]*$'),
    ('inbox', 'COMMON', '내 할 일 보여줘',
     r'^내\s*할\s*일(?:을)?(?:\s*(?:보여\s*(?:줘|주세요)|확인해\s*(?:줘|주세요)|조회해\s*(?:줘|주세요)))?[.!?？~]*$'),
    ('document_review', 'COMMON', '근로계약서 제출할래',
     r'^(?:(?:근로\s*)?계약서|서류|문서)(?:를)?\s*(?:사전\s*검토(?:\s*(?:내역|목록|결과)(?:을|를)?)?(?:\s*(?:해\s*(?:줘|주세요)|시작해\s*(?:줘|주세요)|열어\s*(?:줘|주세요)|보여\s*(?:줘|주세요)|조회해\s*(?:줘|주세요)))?|제출(?:할래|하고\s*싶어|해\s*(?:줘|주세요)))[.!?？~]*$'),
    ('work_catalog', 'COMMON', '인사 업무 목록 보여줘',
     r'^(?:인사\s*)?업무\s*(?:목록|도구|별\s*질문)(?:을|를)?(?:\s*(?:보여|알려|열어)\s*(?:줘|주세요))?[.!?？~]*$'),
    ('calculation_demos', 'D01-06', '수당 계산 시연 보여줘',
     r'^(?:근무\s*)?수당\s*계산\s*(?:시연|예시|예제)(?:을|를)?(?:\s*(?:보여|알려)\s*(?:줘|주세요))?[.!?？~]*$'),
    ('attendance_flow', 'D01-04', '근무시간 확인하고 누락된 기록 있으면 정정 신청서 작성해줘',
     r'(?:근무|근로|출퇴근|근태).{0,130}(?:누락|이상).{0,55}(?:정정|보완).{0,25}(?:작성|초안|만들)'),
    ('absence_journey','D01-05','휴직 준비부터 복직까지 도와줘',
     r'(?:휴직|복직).{0,32}(?:준비|진행\s*현황|여정|후속\s*업무|처리\s*과정)|휴직.{0,35}복직.{0,15}(?:까지|도와)'),
    ('leave_execution','D01-05','내 휴가 반영 결과 보여줘',
     r'(?:연차|휴가).{0,25}(?:자동\s*반영|반영\s*(?:결과|내역)|실행\s*(?:결과|내역))'),
    ('leave_planner','D01-05','12월에 연차 4일로 길게 쉬는 계획 추천해줘',
     r'(?:연차|휴가).{0,48}(?:계획|플랜).{0,15}(?:추천|짜|세워|만들)|(?:연차|휴가).{0,30}(?:길게\s*쉬|이어\s*쉬|휴식\s*추천)'
     r'|(?:연차|휴가)\s*플래너'),
    ('statuses', 'COMMON', '내 업무 신청 상태 조회해줘',
     r'(?:신청|결재|업무|발급|승인).{0,16}(?:처리\s*)?상태|(?:신청|결재|승인).{0,12}(?:이력|진행|현황)|(?:내\s*)?업무\s*알림|신청\s*취소'),
    ('issued', 'COMMON', '발급된 증명서 조회해줘',
     r'(?:발급된|발급\s*완료|다운로드할|발급받은).{0,15}(?:증명서|문서)|증명서.{0,15}(?:다운로드|내려받기|받은\s*내역)'),
    ('approval', 'COMMON', '전자결재 기안과 결재선 추천해줘', r'결재선|전자\s*결재.{0,20}(?:기안|작성|시작)'),
    ('job_post', 'D01-01', '채용공고 초안 작성해줘',
     r'^(?:(?:새(?:로운)?|신규|다른)\s+)?채용\s*공고(?:를|을)?\s*(?:초안\s*)?(?:자동\s*)?'
     r'(?:(?:작성|기안)(?:\s*(?:해\s*(?:줘|주세요|줄래(?:요)?)|부탁(?:해(?:요)?|합니다)))?|'
     r'(?:만들어|써)\s*(?:줘|주세요|줄래(?:요)?))\s*[.!:：]*$'),
    ('candidate_files', 'D01-01', '지원자 제출서류와 누락 항목 확인해줘', r'지원자?.{0,32}(?:제출\s*서류|누락|서류\s*확인)'),
    ('candidate_review', 'D01-01', '지원자의 채용 자격을 검토해줘',
     r'(?:지원자|채용\s*자격).{0,30}(?:자격|요건|충족|검토).{0,18}(?:검토|확인|판단|충족|봐\s*줘)|지원자의?\s*채용\s*자격.{0,10}검토'),
    ('hiring_calendar', 'D01-01', '채용 일정과 전형 안내해줘', r'채용.{0,14}(?:일정|전형\s*현황)|전형\s*(?:일정|단계)\s*(?:조회|안내|확인)'),
    ('onboarding', 'D01-02', '입사 온보딩 체크리스트 만들어줘', r'온보딩|입사.{0,16}체크\s*리스트'),
    ('entry_form', 'D01-02', '입사 정보등록서 작성해줘', r'입사.{0,18}(?:등록서|서약서|서식|신청서).{0,15}(?:작성|초안|만들)'),
    ('exit_checklist', 'D01-02', '퇴사 체크리스트 만들어줘', r'(?:퇴사|퇴직).{0,15}체크\s*리스트'),
    ('resignation', 'D01-02', '사직 신청서 작성해줘',
     r'(?:사직|퇴사|퇴직)\s*(?:신청서|신청\s*(?:해|하고\s*싶)|초안|결재\s*올려)'),
    ('handover', 'D01-02', '업무 인수인계서 작성해줘', r'인수\s*인계서.{0,16}(?:작성|초안|만들)'),
    ('offboarding', 'D01-02', '퇴사 계정 회수와 자산 반납 상태 확인해줘',
     r'(?:퇴사|퇴직).{0,28}(?:계정\s*회수|자산\s*반납)|자산\s*반납|퇴사\s*계정'),
    ('insurance', 'D01-02', '4대 보험 자격 취득·상실 준비서류 확인해줘', r'(?:4\s*대\s*|사회\s*)보험.{0,30}(?:취득|상실|적용|준비|신고|서류|연계)'),
    ('transfer_history', 'D01-03', '내 부서·직책·직무 변경 이력을 조회해줘',
     r'(?:인사\s*발령|부서|직책|직무).{0,40}(?:변경|발령).{0,14}(?:이력|내역|조회)|(?:인사\s*발령|인사\s*이동)\s*(?:이력|조회)'),
    ('access_change', 'D01-03', '인사발령에 따른 시스템 권한 변경 요청서 작성해줘',
     r'(?:시스템\s*)?권한.{0,12}(?:변경|회수|신청).{0,18}(?:신청|요청|작성|접수)'),
    ('profile_change', 'D01-03', '주소나 연락처 변경 신청서 작성해줘',
     r'(?:인사\s*정보|(?:내\s*)?주소|연락처).{0,33}(?:변경|수정).{0,15}(?:신청|작성|요청|초안|해\s*줘|하고\s*싶)'
     r'|(?:개인|인사)\s*정보\s*변경\s*신청|(?:내\s*)?(?:주소|연락처)(?:를|을)?\s*바꿔\s*줘'),
    ('profile_lookup', 'D01-03', '내 인사정보 조회해줘',
     r'(?:내|본인(?:의)?|나의|저의|제)\s*(?:인사\s*정보|개인\s*정보|주소|연락처).{0,24}(?:조회|보여|알려|확인)'),
    ('transfer', 'D01-03', '인사발령 문서 초안 작성해줘', r'(?:인사\s*발령|발령안).{0,20}(?:작성|초안|기안|만들)'),
    ('attendance_fix', 'D01-04', '근태 정정 신청서 작성해줘', r'(?:근태|출퇴근|출근|퇴근).{0,12}정정.{0,24}(?:신청|작성|초안|만들)'),
    ('schedule', 'D01-04', '이번 달 내 근무표 조회해줘', r'근무\s*표|근무\s*(?:일정|스케줄)|내\s*근무제도'),
    ('attendance_flags', 'D01-04', '이번 달 지각·조퇴·결근 의심과 누락 확인해줘',
     r'(?:지각|조퇴|결근).{0,40}(?:확인|검토|누락|의심|기록|탐지|찾아|분석)|(?:근태|출퇴근|출근|퇴근)\s*(?:기록)?\s*(?:이상|누락|알림)|(?:누락|이상)된\s*(?:근태|출퇴근|출근|퇴근)\s*기록'),
    ('work_time', 'D01-04', '이번 달 실제 근무시간 합계 계산해줘',
     r'(?:실\s*)?(?:근무|근로)\s*시간.{0,130}(?:계산|합산|합계|몇\s*시간|집계)|(?:일별|주별|월별)\s*(?:근무|근로)\s*시간'),
    ('mobile_sync', 'D01-04', '모바일 근태 기록 동기화해줘', r'모바일.{0,25}(?:동기화|불러와서\s*반영)'),
    ('mobile', 'D01-04', '모바일 근태 기록을 조회해줘', r'모바일.{0,18}(?:근태|출퇴근|출근|퇴근)|(?:연장|야간|휴일)\s*(?:근로|근무)\s*(?:시간|기록).{0,15}(?:조회|확인|보여)'),
    ('trip_expense', 'COMMON', '출장비 정산서 초안 작성해줘', r'출장.{0,10}(?:경비|출장비|정산).{0,15}(?:초안|작성|연계|신청|해\s*줘)'),
    ('trip_report', 'D01-04', '출장복명서 작성해줘', r'출장\s*(?:복명서|보고서).{0,18}(?:초안|작성|만들|기안)'),
    ('trips', 'D01-04', '내 출장 일정과 근태 확인해줘', r'출장\s*(?:일정|근태|내역|기록)'),
    ('leave_expiry', 'D01-05', '내 연차 사용 기한과 소멸 예정일 조회해줘',
     r'(?:내|이번|올해|내가|저의|제)\s*(?:남은\s*)?연차.{0,28}(?:기한|소멸|만료)|연차.{0,15}(?:소멸|만료)\s*예정'),
    ('leave_check', 'D01-05', '휴가 신청 가능 여부와 일정 충돌 확인해줘',
     r'(?:연차|연가|반차|휴가|병가|공가|휴직).{0,45}(?:일정\s*충돌|가능\s*여부|겹치|신청\s*조건\s*(?:검증|점검|확인))'
     r'|(?:일정|출장).{0,18}(?:연차|휴가|휴직).{0,20}(?:충돌|겹치)'),
    ('leave_request', 'D01-05', '연차 신청서 작성해줘',
     r'(?:연차|연가|반차|휴가|병가|공가)(?!\s*수당).{0,22}(?:신청서|신청\s*(?:초안|작성|해))'
     r'|(?:연차|휴가).{0,20}(?:신청\s*접수|신청하고\s*싶)'
     r'|(?:연차|연가)(?:를|을)?\s*(?:(?:하루|이틀|사흘|나흘|\d+\s*일)(?:만)?\s*)?'
     r'(?:써\s*(?:줘|주세|줄래)|쓰(?:겠|고\s*싶)|쓸게|내\s*(?:줘|주세|줄래)|내고\s*싶'
     r'|(?:신청\s*|결재\s*)?올려\s*(?:줘|주세|줄래))'),
    ('leave_of_absence', 'D01-05', '휴직 신청서 작성해줘', r'휴직.{0,14}(?:신청서|초안|신청\s*(?:작성|해))'),
    ('return_to_work', 'D01-05', '복직 신청서 작성해줘', r'복직.{0,14}(?:신청서|초안|신청해)'),
    ('lifecycle_status', 'D01-05', '내 휴직·복직 이력 보여줘',
     r'(?:내|본인)\s*(?:휴직|복직|재직)\s*(?:[·/·]?\s*(?:휴직|복직))?\s*(?:이력|기록|원장|상태)'),
    ('pay_stub', 'D01-06', '이번 달 내 급여명세서와 항목별 설명 보여줘', r'급여\s*명세서.{0,20}(?:조회|설명|보여|확인|있어)|(?:내|나의|이번\s*달|지난\s*달).{0,10}급여\s*명세서'),
    ('allowance_check', 'D01-06', '이번 달 근무수당 계산과 지급내역 검증해줘', r'(?:수당|급여).{0,40}(?:지급|차이).{0,14}(?:검증|대조|비교|점검)|수당.{0,12}(?:검증|대조|점검)'),
    ('allowance_request', 'D01-06', '야간근무 수당 신청서 작성해줘', r'수당.{0,16}(?:신청서|신청\s*초안|신청해|증빙\s*(?:확인|검토))'),
    ('labor_check', 'D01-06', '근로계약서와 근로시간·휴게·수당 기준을 비교해줘', r'(?:근로\s*계약서?|노무).{0,55}(?:비교|검토|대조|점검)'),
    ('tax_check', 'D01-06', '연말정산 제출·누락 서류 확인해줘', r'연말\s*정산.{0,35}(?:제출|누락|(?:서류|자료|증빙).{0,8}(?:확인|검토|점검|대조)|점검)'),
    ('benefits', 'D01-07', '내가 받을 수 있는 복리후생과 증빙을 확인해줘',
     r'(?:복리\s*후생|복지\s*혜택).{0,30}(?:추천|자격\s*검증|자격을?\s*확인|증빙|가능한\s*혜택)|(?:내가|나한테|나에게).{0,18}(?:복리\s*후생|복지\s*혜택)'),
    ('benefit_request', 'D01-07', '복리후생 신청서 작성해줘', r'(?:복리\s*후생|복지\s*혜택).{0,12}(?:신청서|신청해)'),
    ('training_plan', 'D01-08', '내 교육 이수 계획 만들어줘', r'교육.{0,25}(?:이수\s*계획|학습\s*계획|교육\s*계획)|교육\s*계획.{0,15}(?:작성|추천|세워|만들)'),
    ('training_request', 'D01-08', '교육 신청서 작성해줘', r'교육.{0,14}(?:신청서|신청해)'),
    ('training', 'D01-08', '내 교육 이수 현황과 필수 교육 마감일 알려줘',
     r'교육.{0,22}(?:이수\s*현황|신청\s*현황|미이수|마감|추천)|필수\s*교육|(?:내|나에게).{0,20}교육.{0,16}(?:이수|조회|추천)'),
    ('evaluation', 'D01-08', '인사평가 자기기술서 작성해줘', r'(?:인사\s*평가|자기\s*기술서).{0,20}(?:서식|초안|작성|만들)'),
    ('evaluation_status', 'D01-08', '내 인사평가 결과 조회해줘', r'(?:내|본인).{0,20}평가.{0,16}(?:결과|점수|등급|현황)'),
    ('employment_cert', 'COMMON', '재직증명서 발급 신청해줘', r'재직\s*증명서.{0,15}(?:신청|발급해|만들)'),
    ('career_cert', 'COMMON', '경력증명서 발급 신청해줘', r'경력\s*증명서.{0,15}(?:신청|발급해|만들)'),
    ('income_cert', 'COMMON', '원천징수 증명서 발급 신청해줘', r'(?:소득\s*증명서|원천\s*징수|소득\s*금액\s*증명).{0,20}(?:신청|발급해|만들)'),
    ('meeting_report', 'COMMON', '회의 결과보고서 작성해줘', r'회의\s*결과\s*보고서'),
    ('minutes', 'COMMON', '회의록 작성해줘', r'회의\s*(?:녹음|녹취|록)|음성.{0,16}(?:텍스트|전사)'),
    ('work_report', 'COMMON', '업무 보고서와 후속 업무 목록 만들어줘', r'업무\s*보고서|후속\s*업무\s*목록'),
    ('attachment', 'COMMON', '첨부 서류 OCR과 개인정보 마스킹 해줘', r'(?:\bocr\b|마스킹|첨부.{0,12}서류.{0,16}검토)'),
    ('forms', 'COMMON', '업무 작성 양식 목록 보여줘', r'(?:업무\s*)?(?:작성\s*양식|개발용\s*양식|인사\s*양식)\s*목록'),
)

PATTERNS = tuple((key, re.compile(pattern, re.I)) for key, _, _, pattern in TASKS)
FORM_TITLES = {template.title: key for key, template in FORMS.items()
               if key != 'payroll_inquiry' and key not in ALTERNATE_REPORT_FORMS}
FORM_COMMAND = re.compile(r'(.+?)\s*(?:양식(?:을|를)?\s*)?(?:작성해|열어|만들어)\s*(?:줘|주세요)[.!?？~]*$')
RECORDS_WITH_FORMS = {'candidate_files', 'candidate_review', 'insurance', 'tax_check'}


def choose(question):
    from . import hr_attendance, hr_welfare
    if task := hr_welfare.choose(question):
        return task
    education = hr_education.choose(question)
    if education:
        return None if education == 'rules' else education
    from . import hr_common
    if hr_common.policy_question(question) or hr_common.declined(question):
        return None
    if task := hr_common.task(question):
        return task
    command = FORM_COMMAND.fullmatch(question)
    draft = FORM_TITLES.get(command[1].strip()) if command else None
    if draft in RECORDS_WITH_FORMS:
        return 'draft:' + draft
    for key, pattern in PATTERNS:
        if not (pattern.search(question) or key == 'attendance_fix' and hr_attendance.correction_requested(question)):
            continue
        if key in {'benefits', 'benefit_request'} and hr_welfare.POLICY.search(question):
            continue
        if key in {'attendance_fix','attendance_flow', 'attendance_flags', 'work_time'} and re.search(r'규정|기준|절차|방법|(?:필요|구비|제출(?:할|해야\s*할)?)\s*서류', question):
            continue
        # General procedure questions still use the source-checked RAG flow.
        if key in {'leave_request', 'leave_of_absence', 'return_to_work', 'leave_planner', 'absence_journey', 'leave_execution', 'resignation', 'attendance_fix', 'transfer', 'access_change',
                   'profile_change', 'profile_lookup', 'benefit_request', 'training_request', 'allowance_request',
                   'employment_cert', 'career_cert', 'income_cert', 'job_post', 'mobile', 'schedule', 'statuses',
                   'insurance', 'tax_check', 'training', 'benefits', 'offboarding'}:
            if re.search(r'규정|신청\s*(?:방법|절차|조건|기준)|관련\s*절차|기준은|할\s*수\s*있는\s*조건', question):
                continue
        if key == 'hiring_calendar' and re.search(r'규정|절차|통상|공고\s*기간', question):
            continue
        if key == 'leave_request' and re.search(r'어떻게\s*신청|신청하지\s*마|써도\s*(?:돼|되)|몇\s*개\s*남', question):
            continue
        if key == 'labor_check' and (re.search(r'검토\s*(?:기준|절차|방법|조건)', question)
                or (re.search(r'규정', question) and not re.search(r'근로\s*계약', question))):
            continue
        if key == 'tax_check' and re.search(r'필요\s*(?:한\s*)?서류|어떤\s*서류|제출\s*(?:방법|절차|기준)|공제\s*(?:조건|요건|가능)', question):
            continue
        if key == 'allowance_check' and re.search(r'연차|연가|휴가\s*보상', question):
            continue
        return key
    return 'draft:' + draft if draft else None


EXISTING = {
    'D01-01': ('채용 관련 규정과 절차를 알려줘',),
    'D01-02': ('신규 입사 절차에 관한 규정을 알려줘', '퇴직 절차와 필요 서류 규정을 알려줘'),
    'D01-03': ('인사발령 절차와 기준은 무엇인가요?',),
    'D01-04': ('이번 달 근태 마감 전에 내가 처리할 것만 알려줘', '내 출퇴근 기록 조회해줘', '근로시간과 휴게시간 규정을 알려줘'),
    'D01-05': ('연차 몇 개 남았어?', '연차 계산해줘', '휴직과 복직 절차를 알려줘'),
    'D01-06': ('연장·야간·휴일 근무수당 계산해줘', '정기 급여 지급일은 언제인가요?',
               '연말정산 공제 항목 규정을 알려줘', '원천징수 증명서 관련 규정을 알려줘',
               '이번 달 근무수당 차이 조사해줘', '수당 차이 조사 이어서 해줘'),
    'D01-07': ('복리후생 제도에 관한 규정을 찾아줘',),
    'D01-08': ('교육훈련 규정과 불참 시 조치를 알려줘', '근무성적평정의 기준과 절차를 알려줘'),
}


# Launcher actions for workflows contributed by the domain workspaces.
# The normal chat/router handles every prompt and rechecks authorization.
WORKSPACE_ACTIONS = {
    'D01-01': [('채용공고 작성', '채용공고 작성해줘', 'staff'),
               ('채용 서류 일괄 검토·배점', '지원자 제출서류 일괄 분류해줘', 'staff')],
    'D01-02': [('퇴사 서류·인수인계', '퇴사 서류 준비해줘', 'personal'),
               ('신규 입사자·안내 메일', '오늘 신규 입사자 목록 보여줘', 'staff')],
    'D01-03': [('내 발령 통지·후속 업무', '내 발령 통지함 열어줘', 'personal'),
               ('인사정보 변경 신청', '인사정보 변경 신청서 작성해줘', 'personal'),
               ('발령 등록·결재·반영', '인사담당자 인사발령 관리 열어줘', 'staff')],
    'D01-04': [('내 근무시간·누락 기록', '이번 달 근무시간과 누락 기록 확인해줘', 'personal'),
               ('근태 정정', '근무시간 정정해줘', 'personal'),
               ('근태 마감 검토', '관리자 근태 마감 현황 열어줘', 'staff')],
    'D01-05': [('잔여 연차', '연차 몇 개 남았어?', 'personal'),
               ('휴가 계획 비교', '12월에 연차 4일로 길게 쉬는 계획 추천해줘', 'personal'),
               ('휴가 승인·근태 파일 대조', '휴가 승인과 근태 파일 대조 열어줘', 'staff'),
               ('휴직 준비·복직', '휴직 준비부터 복직까지 도와줘', 'personal')],
    'D01-06': [('급여 조회·수당 계산', '야간수당 좀 봐줘', 'personal'),
               ('지급 차이 조사', '이번 달 근무수당 차이 조사해줘', 'personal'),
               ('야간수당 지급 규정', '야간수당 지급 기준을 알려줘', 'personal')],
    'D01-07': [('내 복지 혜택·신청', '내 복지 대시보드 열어줘', 'personal')],
    'D01-08': [('교육 이수·마감', '내 교육 이수 현황과 필수 교육 마감일 알려줘', 'personal'),
               ('자기평가서 작성', '인사평가 자기기술서 작성해줘', 'personal')],
    'COMMON': [('재직증명서 신청', '재직증명서 발급 신청해줘', 'personal'),
               ('메모로 보고서 작성', '메모로 보고서 작성해줘', 'personal'),
               ('서식 보관함', '업무 서식 보관함 보여줘', 'personal'),
               ('전자결재·신청 상태', '내 업무 신청 상태 조회해줘', 'personal')],
}


def workspace_actions(*, staff):
    allowed = {'personal', 'staff'} if staff else {'personal'}
    return {domain: [dict(title=title, question=question) for title, question, role in actions if role in allowed]
            for domain, actions in WORKSPACE_ACTIONS.items()}


def catalog(*, staff=True):
    features = json.loads((Path(__file__).with_name('data')/'hr-d01-features-v2.1.json').read_text(encoding='utf-8'))['features']
    if not staff:
        features = [item for item in features if item['id'] not in STAFF_FEATURES]
    return {
        'domains': [dict(id=key, title=label, examples=list(dict.fromkeys([*EXISTING.get(key, ()),
                     *(example for task, domain, example, _ in TASKS if domain == key and (staff or task not in STAFF_TEMPLATES)),
                     *(item['example'] for item in features if item['domain']==key)]))) for key, label in DOMAINS.items()],
        'features': features,
        'templates': [dict(id=key, **asdict(template)) for key, template in FORMS.items()
                      if (staff or key not in STAFF_TEMPLATES) and key not in ALTERNATE_REPORT_FORMS],
        'synthetic': True,
    }


def library_templates():
    from .hr_public_forms import public_form

    return [
        dict(id=key, title=template.title, category=DOMAINS[template.domain],
             kind='report' if key in REPORTS or key in MEMO_REPORTS else 'employee', public_form=public_form('chat', key))
        for key, template in FORMS.items() if key != 'payroll_inquiry'
        if key not in ALTERNATE_REPORT_FORMS
    ]

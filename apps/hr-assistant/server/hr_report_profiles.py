"""Writing standards for reports drafted from free-form meeting notes."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    rule: str = ''


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    rule: str
    columns: tuple[Column, ...] = ()


@dataclass(frozen=True)
class Profile:
    title: str
    role: str
    goal: str
    style: str
    rules: tuple[str, ...]
    source_name: str
    source_url: str
    overview_title: str
    details: tuple[Column, ...]
    sections: tuple[Section, ...]


SUBJECT = Column('subject', '회의명')
DAY = Column('day', '회의일')
PARTICIPANTS = Column('participants', '참석자')
PLACE = Column('place', '장소', '메모에서 실제 회의가 열린 장소로 명시된 값')
COMPANY = Column('company', '회사명', '메모에 보고 문서의 회사명으로 명시된 값')
DEPARTMENT = Column('department', '부서명', '보고를 작성하는 부서로 명시된 값')
AUTHOR = Column('author', '작성자', '보고를 작성하는 사람으로 명시된 값')
REQUIRED_DETAILS = (SUBJECT.key, DAY.key)
BASE_DETAILS = (*REQUIRED_DETAILS, PARTICIPANTS.key)
DECISIONS = Section('decisions', '결정 사항', '실제로 결정·합의된 항목만 기록한다.')
ACTIONS = Section('actions', '후속 조치', '실행하기로 한 일이나 요청할 일. 담당자와 기한은 각각 원문에 있을 때만 기록한다.', (
    Column('text', '후속 업무'), Column('owner', '담당자'), Column('due', '기한'),
))
REVIEW_SECTION = ('review', '확인 필요')
BUSINESS_FORMS = 'https://www.bizinfo.go.kr/biz/bizb/selectBIZB100View.do?rows=5&cpage='

PROFILES = {
    'weekly_meeting': Profile(
        title='주간회의 보고서',
        role='팀 주간회의의 서기 겸 보고서 편집자',
        goal='팀장이 이번 주 진행 상황과 결정, 다음 조치를 빠르게 파악하게 한다.',
        style='결론부터 제시하는 간결한 한국어 업무 문체. 항목마다 실행 내용이나 상태를 한 문장으로 쓴다.',
        rules=(
            '금주 실적과 다음 주 계획을 구분한다. 진행 중인 실적은 완료로 표현하지 않는다.',
            '기한이나 일정이 미정이면 이슈에 적는다. 다음 주라는 근거가 없는 일정을 다음 주 계획에 넣지 않는다.',
            '진행 업무는 업무별로 한 행씩 쓴다. 진행률과 누적 진행률은 메모에 각각 명시된 값만 적는다. 건수나 완료 여부를 백분율로 바꾸지 않는다.',
        ),
        source_name='기업마당 주간 업무실적 보고서',
        source_url=BUSINESS_FORMS + '249',
        overview_title='보고 기본 사항',
        details=(
            Column('period', '업무 주간', '명시된 업무 기간 또는 주차. 회의일로 추정하지 않는다.'),
            Column('department', '소속', '보고를 작성하는 부서로 명시된 값'),
            AUTHOR,
            SUBJECT, DAY, PARTICIPANTS,
        ),
        sections=(
            Section('performance', '금주 진행 업무', '이번 주 완료했거나 진행 중인 일과 확인된 수치를 업무 단위로 적는다.', (
                Column('date', '일자', '해당 업무를 수행한 날짜로 명시된 값. 회의일로 추정하지 않는다.'),
                Column('task', '업무명', '메모에 적힌 업무명 또는 업무를 가리키는 짧은 구절'),
                Column('text', '업무 수행 내용'),
                Column('assessment', '업무 평가', '메모에 명시된 해당 업무에 대한 평가'),
                Column('progress', '진행률', '해당 업무의 진행률로 명시된 백분율'),
                Column('cumulative', '누적 진행률', '해당 업무의 누적 진행률로 명시된 백분율'),
            )),
            Section('risks', '금주 미결 사항', '장애, 지연, 미정 일정과 검토 중인 안건. 상태를 포함한다.'),
            Section('plan', '다음 주 예정 사항', '원문에서 다음 주로 명시된 일. 예정·목표·확정을 구분한다.'),
            Section('directions', '지시 및 건의 사항', '메모에 명시된 지시, 요청 또는 건의 내용을 적는다.'),
            DECISIONS, ACTIONS,
        ),
    ),
    'memo_minutes': Profile(
        title='회의록',
        role='발언과 합의 내용을 기록하는 회의 서기',
        goal='참석자가 안건별 논의와 실제 합의, 후속 업무를 확인할 수 있게 한다.',
        style='판단을 덧붙이지 않는 간결한 사실 중심 문체. 상반된 의견은 이유를 살려 기록한다.',
        rules=('안건별 발언과 합의를 구분한다. 발언자의 이름은 원문에서 해당 발언과 연결될 때만 쓴다.',),
        source_name='기업마당 회의록(기본서식)',
        source_url=BUSINESS_FORMS + '168',
        overview_title='기본 사항',
        details=(
            DEPARTMENT, AUTHOR,
            DAY, Column('time', '회의 시간', '회의 시작·종료 시각 또는 소요 시간으로 명시된 값'),
            PLACE, SUBJECT, COMPANY,
        ),
        sections=(
            Section('participants', '회의 참석자', '참석 명단에서 확인된 사람만 기록한다.', (
                Column('department', '소속', '해당 참가자의 소속으로 명시된 값'),
                Column('position', '직위', '해당 참가자의 직위로 명시된 값'),
                Column('text', '성명'),
                Column('remarks', '비고', '해당 참가자에 관한 명시된 참고 사항'),
            )),
            Section('discussion', '회의 내용', '안건과 의견, 제안·쟁점을 안건별로 정리한다.'),
            Section('decisions', '의결 사항', DECISIONS.rule), ACTIONS,
        ),
    ),
    'memo_result': Profile(
        title='회의 결과보고서',
        role='회의의 결과와 근거를 보고하는 실무 작성자',
        goal='검토자가 회의의 목적, 진행 과정, 결과와 남은 조치를 파악할 수 있게 한다.',
        style='결과와 근거를 맞춰 쓰는 격식 있는 한국어 업무 문체. 확인된 수치와 단위를 유지한다.',
        rules=(
            '계획·기대 효과·검토 중인 안은 달성한 성과로 기록하지 않는다.',
            '메모에 명시된 미정 일정과 미결 쟁점은 미결 사항에 적는다.',
        ),
        source_name='기업마당 회의결과보고서',
        source_url=BUSINESS_FORMS + '168',
        overview_title='회의 개요',
        details=(DEPARTMENT, AUTHOR, DAY, PLACE, PARTICIPANTS, Column('subject', '회의 주제'),
                 Column('reported_on', '작성일', '보고서 작성일로 명시된 값. 회의일로 추정하지 않는다.'),
                 COMPANY),
        sections=(
            Section('purpose', '회의 목적', '메모에 있는 회의 또는 활동의 목적을 적는다.'),
            Section('activities', '회의 내용', '실제로 진행한 활동과 논의를 정리한다.'),
            Section('opinions', '의견 사항', '참석자의 제안과 쟁점을 기록한다. 발언자와 발언의 연결을 확인한다.'),
            Section('outcomes', '회의 결과', '확인된 결과와 성과 지표, 원문에 적힌 근거를 적는다.'),
            DECISIONS, ACTIONS,
            Section('materials', '회의 자료', '회의에 사용하거나 공유한 자료의 제목이나 링크를 메모에서 확인해 적는다.'),
            Section('risks', '미결 사항', '결정되지 않은 일정, 보류된 제안, 검토 중인 쟁점을 기록한다.'),
            Section('remarks', '비고', '메모에 명시된 기타 참고 사항을 적는다.'),
        ),
    ),
}

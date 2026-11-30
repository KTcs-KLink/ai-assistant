"""D01-08 routing and checks; regulation answers still use the existing RAG path."""
import json
import re


DOMAIN = re.compile(r'교육|훈련|연수|(?:인사|업적|성과|근무성적)\s*평가|근무\s*평정|자기\s*(?:기술서|평가서|실적\s*평가서)|평가\s*(?:기간|점수|등급|결과|서식)')
POLICY = re.compile(r'규정|기준|절차|방법|조건|대상|의무|불참|미달|불복|이의\s*신청')
WRITE = re.compile(r'(?:작성|만들어?|채워|써|열어)\s*(?:해\s*)?(?:줘|주세요|줄래|부탁)|(?:초안|서식|양식)\s*(?:작성|생성|열기)?\s*$')
DECLINE = re.compile(r'(?:작성|만들|신청|제출).{0,6}(?:하지\s*마|하지\s*말|말고|안\s*해|필요\s*없)')
TRAINING_FORM = re.compile(r'(?:교육|훈련|연수)\s*(?:훈련\s*)?(?:참가\s*|수강\s*)?신청서')
EVALUATION_FORM = re.compile(r'자기\s*(?:기술서|평가서|실적\s*평가서)|인사\s*평가\s*(?:서식|양식|초안)')
PERSONAL = re.compile(r'(?:^|\s)(?:내|나의|제|저의|본인(?:의)?)\s*')


def choose(question):
    """Return 'rules' to keep policy questions away from personal record tools."""
    if not DOMAIN.search(question):
        return None
    # Labels may contain words such as '규정'; they are supplied form values.
    command = question.split('\n', 1)[0]
    if not DECLINE.search(command) and WRITE.search(command):
        if TRAINING_FORM.search(command):
            return 'training_request'
        if EVALUATION_FORM.search(command):
            return 'evaluation'
    if POLICY.search(command) or DECLINE.search(command):
        return 'rules'
    if PERSONAL.search(command) and re.search(r'평가|평정', command) and re.search(r'점수|등급|결과|이력|내역|조회|현황', command):
        return 'evaluation_status'
    if re.search(r'교육|훈련|연수', command):
        if re.search(r'(?:이수|학습|교육)\s*계획', command) and (PERSONAL.search(command) or WRITE.search(command)):
            return 'training_plan'
        if re.search(r'이수\s*(?:현황|내역|이력)|신청\s*현황|미이수|마감|추천', command) or (
                PERSONAL.search(command) and re.search(r'이수|조회|현황|필수', command)):
            return 'training'
    if re.search(r'어떻게|무엇|누가|언제|필수\s*교육', command):
        return 'rules'
    return None


def training_issues(context, values, conn=None, *, exclude_item=''):
    """Check only the signed-in account's demo course ledger, never infer eligibility."""
    from . import hr_work_store as store

    if conn is None:
        with store.connection() as read:
            return training_issues(context, values, read, exclude_item=exclude_item)
    course = next((row for row in context.records('training', conn=conn)
                   if row['name'] == values['program']), None)
    if not course:
        return ['본인 교육 현황에서 확인되는 과정명을 입력해 주세요. 외부 교육은 교육 담당자 확인이 필요해요.']
    if course['state'] != '신청 가능':
        return ['이 과정의 현재 상태는 ‘' + course['state'] + '’입니다. 신청 가능한 과정을 선택해 주세요.']
    if not str(context.as_of) <= values['day'] <= course['due']:
        return ['교육일은 오늘부터 해당 과정의 시연 마감일(' + course['due'] + ') 사이로 입력해 주세요.']
    rows = conn.execute("SELECT id,fields FROM hr_work_item WHERE owner=? AND template='training_request' "
                        "AND status IN ('submitted','approved')", (context.identity['id'],)).fetchall()
    pending = any(row['id'] != exclude_item and json.loads(row['fields']).get('program') == values['program']
                  for row in rows)
    return ['같은 과정의 교육 신청이 이미 검토 중이거나 승인됐어요. 내 신청 상태를 확인해 주세요.'] if pending else []


def draft_note(template, missing):
    message = ('확인할 항목은 ' + ', '.join(missing) + '입니다. ' if missing
               else '입력한 내용으로 초안을 채웠어요. ')
    if template == 'training_request':
        message += '채팅에 ‘교육 과정: 과정명’, ‘교육일: 12월 3일’, ‘신청 사유: 내용’처럼 알려 주세요. '
        message += '본인 시연 원장의 신청 가능 상태와 마감일을 확인하며, 실제 일정·정원·비용은 교육 담당자 확인이 필요해요.'
    else:
        message += '채팅에 평가 기간·목표·주요 실적·개선 계획을 항목명과 함께 알려 주세요. '
        message += '제공한 내용만 자기기술서에 옮기며 평가 점수·등급이나 최종 평가는 정하지 않아요.'
    return message + ' 작성 내용을 확인한 뒤 기존 시연 결재를 요청할 수 있어요.'

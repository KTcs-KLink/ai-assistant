"""D01-03 profile fields, processed locally within the existing form workflow."""
import re
import unicodedata

from fastapi import HTTPException

from . import hr_preflight


PROFILE_TARGET = 'employee:profile_change'
LABEL = re.compile(
    r'(?<!\w)(?P<label>(?:새\s*)?주소|(?:새\s*)?(?:연락처|전화번호)|'
    r'(?:변경\s*|신청\s*)?사유|이유)\s*(?P<separator>[:=：]|은\s+|는\s+)\s*')
UNSUPPORTED = re.compile(
    r'(?<!\w)(?:부서|소속|직급|직책|직무|급여|계좌|성명|이름|사번|대상자|이메일)\s*(?:[:=：]|은\s+|는\s+)')


def policy_question(text):
    if not re.search(r'발령|보직|전보|전근|인사\s*이동|인사\s*정보|주소|연락처', text):
        return False
    if re.search(r'규정|절차|방법|조건|기준|기한|필요\s*서류', text):
        return True
    if re.search(r'이력|내역|조회|기록|신청|작성|요청|바꿔', text):
        return False
    return bool(re.search(r'종류|구분|언제|어떻게|고려|무엇|뭐', text))


def profile_values(text, identity):
    """Accept only explicitly labelled values; never infer a person or HR change."""
    text = unicodedata.normalize('NFKC', text).strip()
    targets = re.findall(r'\b(?:hr\.[a-z0-9_]+|demo-e\d+)\b', text, re.I)
    if (any(target.lower() not in {identity['username'], identity['employee_id'].lower()} for target in targets)
            or re.search(r'다른\s*(?:직원|사람)|동료(?:의|\s)|타인(?:의|\s)', text)):
        raise HTTPException(403, '로그인한 본인의 인사정보 변경 신청서만 작성할 수 있어요.')
    if UNSUPPORTED.search(text):
        raise HTTPException(422, '이 신청서는 주소·연락처 변경용이에요. 다른 인사항목 변경은 인사 담당자에게 확인해 주세요.')
    markers = list(LABEL.finditer(text))
    if hr_preflight.PRIVATE.search(text[:markers[0].start()] if markers else text):
        raise HTTPException(422, '연락처는 ‘새 연락처: 전화번호’ 항목에 입력하고 다른 개인정보·인증정보는 제외해 주세요.')
    values = {}
    for index, marker in enumerate(markers):
        label = re.sub(r'\s+', '', marker['label'])
        key = 'address' if '주소' in label else 'phone' if ('연락처' in label or '전화번호' in label) else 'reason'
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        value = text[marker.end():end].strip(' \t\n,;')
        if marker['separator'].strip() in {'은', '는'}:
            value = re.sub(r'(?:입니다|이에요|예요)[.!]?$', '', value).strip()
        if key != 'phone' and hr_preflight.PRIVATE.search(value):
            raise HTTPException(422, '주소와 신청 사유에는 연락처·주민등록번호·인증정보를 넣지 말아 주세요.')
        if not value:
            continue
        if key in values and values[key] != value:
            raise HTTPException(422, '같은 항목에 서로 다른 값이 있어요. 변경할 값 하나만 알려 주세요.')
        values[key] = value
    return values


def profile_message(missing):
    detail = ('확인할 항목은 ' + ', '.join(missing) + '입니다. ' if missing else '변경할 내용을 채웠어요. ')
    return (detail + '채팅에 ‘새 주소: …’, ‘새 연락처: …’, ‘신청 사유: …’처럼 알려 주거나 양식에 입력해 주세요. '
            '작성 내용 확인과 제출 후 인사정보 담당의 시연 승인을 거쳐 본인 기록에 반영됩니다.')

"""Score explicit approved career and certificate requirements against submitted text."""
from dataclasses import dataclass
import json
import re
from unicodedata import normalize

from fastapi import HTTPException

from . import hr_recruitment_document_review as review
from . import hr_work_store as store


METHOD = 'approved_career_and_certificate_v1'
WEIGHT_SCHEMA = '''CREATE TABLE IF NOT EXISTS hr_recruitment_qualification_weights (
    notice_id TEXT NOT NULL, notice_revision INTEGER NOT NULL, rule_set_sha256 TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0), points TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(notice_id, notice_revision, rule_set_sha256),
    FOREIGN KEY(notice_id, notice_revision) REFERENCES hr_recruitment_approval(notice_id, revision))'''
REVIEW = 'needs_review'
SUPPORTED = 'supported'
CONTRADICTED = 'contradicted'

DURATION = r'(?:[0-9]{1,2}\s*년(?:\s*[0-9]{1,2}\s*개월)?|[0-9]{1,4}\s*개월)'
CAREER_LABEL = r'[가-힣A-Za-z0-9 ()/-]{0,36}경력(?:\s*기간)?'
CAREER_RULE = re.compile(rf'(?:(?P<label>{CAREER_LABEL})\s*[:：]?\s*)?(?P<duration>{DURATION})\s*이상')
CAREER_SUFFIX = re.compile(rf'(?P<duration>{DURATION})\s*이상의?\s*(?P<label>{CAREER_LABEL})')
CAREER_CLAIM = re.compile(rf'(?P<label>{CAREER_LABEL})\s*[:：]\s*(?P<duration>{DURATION})')
UNSPECIFIED_SCOPE = re.compile(r'관련|유관|동종|해당|인정|경력직|우대')

CERTIFICATE_NAME = re.compile(r'[A-Za-z0-9가-힣][A-Za-z0-9가-힣 +._·-]{0,59}')
CERTIFICATE_TITLE = re.compile(r'(?:기사|기능사|기술사|기능장|면허|[0-9]급)$')
CERTIFICATE_RULE = re.compile(r'(?:필수\s*)?(?:보유\s*)?자격증(?:\s*명)?\s*[:：]\s*(.+)')
CERTIFICATE_SUFFIX = re.compile(r'(.+?)\s*(자격증)?\s*(?:보유자?|소지자?|필수)(?:\s*필수)?')
CERTIFICATE_CLAIM = re.compile(r'(?:(미보유|보유|취득)\s*)?자격(?:증(?:\s*명)?|\s*종목|\s*명)\s*[:：]\s*(.+)')
CLAIM_SUFFIX = re.compile(r'(.+?)\s*(미보유|소지하지\s*않음|취득\s*예정|준비\s*중|만료|정지)')
CERTIFICATE_STATUS = re.compile(r'(?:자격증\s*)?(?:상태|유효\s*여부|보유\s*여부)\s*[:：]\s*(?:미보유|취득\s*예정|준비\s*중|만료|정지)')
CONTEXT = re.compile(r'또는|혹은|동등|대체|예외|제외|유효|만료|기준일|마감일|이내|중\s*[0-9한]|단\s*[,，:]|우대|선택|해당자|미보유|취득\s*예정')
CONTINUATION = re.compile(r'^(?:또는|혹은|다만|단\s*[,，:]|예외|제외|기준일|유효|접수\s*마감|공고일|위\s*조건)|(?:또는|혹은|다만|중)\s*$|중\s*[0-9한]')
OPTIONAL = re.compile(r'(?:(?:총\s*)?경력|자격증)\s*(?:무관|제한\s*없음|불필요)|신입(?:\s*가능)?')
BULLET = re.compile(r'^\s*(?:[-*•·]\s*|[0-9]+[.)]\s+)')


@dataclass(frozen=True)
class Rule:
    id: str
    criterion_id: str
    text: str
    kind: str
    key: str
    minimum: int | None

    def basis(self):
        return dict(rule_id=self.id, criterion_id=self.criterion_id, text=self.text, kind=self.kind)


def compact(value):
    return re.sub(r'\s+', '', normalize('NFKC', value)).casefold()


def career_scope(label):
    key = compact(label or '경력').removesuffix('기간')
    return '경력' if key in {'경력', '총경력', '전체경력'} else key


def months(duration):
    years = re.search(r'([0-9]+)\s*년', duration)
    remainder = re.search(r'([0-9]+)\s*개월', duration)
    value = int(remainder[1]) if remainder else 0
    if years and value > 11:
        return None
    return int(years[1]) * 12 + value if years else value


def certificate_name(name):
    return compact(name) if CERTIFICATE_NAME.fullmatch(name) else ''


def optional(value):
    return bool(OPTIONAL.fullmatch(value) or value.endswith(('우대', '우대함', '우대합니다')))


def classify_clause(text, source):
    value = normalize('NFKC', text).strip().rstrip('.。')
    if optional(value):
        return None
    career = CAREER_RULE.fullmatch(value) or CAREER_SUFFIX.fullmatch(value)
    if career and (career['label'] or source == 'career') and not CONTEXT.search(value):
        label = career_scope(career['label'])
        minimum = months(career['duration'])
        if minimum is not None and not UNSPECIFIED_SCOPE.search(label):
            return 'career', label, minimum
    named_certificate = CERTIFICATE_RULE.fullmatch(value)
    suffix = CERTIFICATE_SUFFIX.fullmatch(value)
    name = re.sub(r'\s+필수$', '', named_certificate[1].strip()) if named_certificate else ''
    if suffix and (suffix[2] or CERTIFICATE_TITLE.search(suffix[1].strip())) and not name:
        name = suffix[1].strip()
    if not name and CERTIFICATE_TITLE.search(value) and (' ' not in value or re.fullmatch(r'[가-힣A-Za-z0-9]+\s*[0-9]급', value)):
        name = value
    key = certificate_name(name)
    if key and not CONTEXT.search(value) and not re.search(r'관련|유사|자격증', name):
        return 'certificate', key, None
    if source == 'career' or re.search(r'경력|경험|자격증|운전\s*면허|(?:기사|기능사|기술사|기능장)\b', value):
        # Preserve the full clause when alternatives/scopes cannot be compared exactly.
        return 'manual', compact(value), None
    return None


def requirements(criteria):
    rules, groups, seen = [], {}, {}
    for source in criteria['requirements']:
        source_id = source['criterion_id']
        if source_id not in {'requirements', 'career'}:
            continue
        lines = [BULLET.sub('', line).strip() for line in source['text'].splitlines() if line.strip()]
        if len(lines) > 1 and any(CONTINUATION.search(line) for line in lines):
            lines = [source['text']]
        parsed = []
        for line in lines:
            parts = re.split(r'\s*[,，;；]\s*|\s+및\s+', line)
            split = [(part, classify_clause(part, source_id)) for part in parts]
            if all(test and test[0] != 'manual' or optional(part.strip().rstrip('.。')) for part, test in split):
                parsed.extend(split)
            else:
                parsed.append((line, classify_clause(line, source_id)))
        ids = []
        for text, test in parsed:
            if test is None:
                continue
            if test not in seen:
                seen[test] = Rule(f'Q{len(rules) + 1}', source_id, text, *test)
                rules.append(seen[test])
            ids.append(seen[test].id)
        if ids and len(ids) == len(parsed):
            groups[source_id] = ids
    return rules, groups


def claims(application, rules):
    scopes = {rule.key for rule in rules if rule.kind == 'career'}
    names = {rule.key for rule in rules if rule.kind == 'certificate'}
    careers = {scope: {} for scope in scopes}
    certificates = {name: {} for name in names}
    if not scopes and not names:
        return careers, certificates
    for document in application['documents']:
        if document['requirement_id'] == review.UNASSIGNED:
            continue
        uncertain_status = None
        document_certificates = {}
        for page in document['pages']:
            for original in page['text'].splitlines():
                quote = BULLET.sub('', original).strip()
                value = normalize('NFKC', quote).rstrip('.。')
                if not value or len(quote) > 180:
                    continue
                career = CAREER_CLAIM.fullmatch(value) if scopes else None
                if career:
                    scope = career_scope(career['label'])
                    duration = months(career['duration'])
                    if scope in careers and duration is not None:
                        careers[scope].setdefault(duration, (document, page, quote))
                if names and CERTIFICATE_STATUS.fullmatch(value):
                    uncertain_status = document, page, quote
                certificate = CERTIFICATE_CLAIM.fullmatch(value) if names else None
                if not certificate:
                    continue
                for certificate_text in re.split(r'\s*[,，;；]\s*', certificate[2]):
                    status = SUPPORTED if certificate[1] != '미보유' else CONTRADICTED
                    suffix = CLAIM_SUFFIX.fullmatch(certificate_text.strip())
                    if suffix:
                        certificate_text = suffix[1]
                        status = CONTRADICTED if compact(suffix[2]) in {'미보유', '소지하지않음'} else REVIEW
                    key = certificate_name(certificate_text.strip())
                    if key in certificates:
                        document_certificates.setdefault((key, status), (document, page, quote))
        for (key, status), citation in document_certificates.items():
            if uncertain_status and status == SUPPORTED:
                certificates[key].setdefault(REVIEW, [citation, uncertain_status])
            else:
                certificates[key].setdefault(status, [citation])
    return careers, certificates


def item_check(rule, careers, certificates, incomplete):
    if rule.kind == 'career':
        values = careers[rule.key]
        evidence = list(values.values())[:2]
        if len(values) > 1:
            return REVIEW, '같은 범위의 경력 기간이 서류마다 달라요. 인정 기간을 확인해 주세요.', evidence
        if values and not incomplete:
            observed = next(iter(values))
            state = SUPPORTED if observed >= rule.minimum else CONTRADICTED
            reason = f'서류에 적힌 같은 범위의 경력 {observed}개월을 공고 기준 {rule.minimum}개월 이상과 비교했어요.'
            return state, reason, evidence
        if not incomplete:
            return REVIEW, '공고와 같은 범위로 명시된 경력 기간을 찾지 못했어요.', evidence
    elif rule.kind == 'certificate':
        values = certificates[rule.key]
        evidence = [citation for citations in values.values() for citation in citations][:2]
        if len(values) > 1 or REVIEW in values:
            return REVIEW, '해당 자격증의 보유·취득 상태를 확인해 주세요.', evidence
        if values and not incomplete:
            state = next(iter(values))
            reason = '공고에 명시된 이름과 같은 자격증이 제출 본문에 기재되어 있어요.'
            if state == CONTRADICTED:
                reason = '제출 본문에 공고가 요구하는 자격증을 미보유한다고 적혀 있어요.'
            return state, reason, evidence
        if not incomplete:
            return REVIEW, '공고와 같은 이름의 자격증 보유 여부를 제출 본문에서 확인하지 못했어요.', evidence
    else:
        return REVIEW, '공고 문구의 조건이나 인정 범위를 담당자가 확인해 주세요.', []
    return REVIEW, '읽지 못한 서류나 페이지가 있어 근거를 확인해 주세요.', evidence


def checked_points(rules, entries):
    requested = {entry['rule_id']: entry['points'] for entry in entries}
    if (not rules or len(entries) != len(rules) or set(requested) != {rule.id for rule in rules}
            or any(type(value) is not int or not 0 <= value <= 100 for value in requested.values())
            or sum(requested.values()) != 100):
        raise ValueError('invalid qualification weights')
    return [dict(rule_id=rule.id, points=requested[rule.id]) for rule in rules]


def weight_plan(conn, criteria, rules):
    rule_set_sha256 = review.digest([criteria['criteria_sha256'], [rule.basis() for rule in rules]])
    row = conn.execute(
        '''SELECT revision, points FROM hr_recruitment_qualification_weights
           WHERE notice_id=? AND notice_revision=? AND rule_set_sha256=?''',
        (criteria['notice_id'], criteria['notice_revision'], rule_set_sha256),
    ).fetchone()
    try:
        points = checked_points(rules, json.loads(row['points'])) if row else None
    except (KeyError, TypeError, ValueError):
        raise HTTPException(409, '저장된 배점을 확인하지 못했어요. 채용 담당자에게 확인해 주세요.') from None
    return dict(revision=row['revision'] if row else 0, rule_set_sha256=rule_set_sha256, points=points)


def save_weight_plan(identity, notice_id, notice_revision, criteria_sha256, rule_set_sha256,
                     expected_revision, entries, confirmed):
    if not confirmed:
        raise HTTPException(422, '배점 변경을 확인해 주세요.')
    with store.connection(write=True) as conn:
        review.ensure_schema(conn)
        conn.execute(WEIGHT_SCHEMA)
        criteria = review.criteria(conn, identity, notice_id, notice_revision)
        if criteria['criteria_sha256'] != criteria_sha256 or not criteria['documents_confirmed']:
            raise HTTPException(409, '승인 공고가 바뀌었어요. 다시 분류한 뒤 배점을 설정해 주세요.')
        rules, _ = requirements(criteria)
        current = weight_plan(conn, criteria, rules)
        if current['rule_set_sha256'] != rule_set_sha256 or current['revision'] != expected_revision:
            raise HTTPException(409, '항목이나 배점이 바뀌었어요. 다시 분류한 뒤 설정해 주세요.')
        try:
            points = checked_points(rules, entries)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, '각 지원요건에 0~100점을 입력하고 합계를 100점으로 맞춰 주세요.') from None
        if points == current['points']:
            return current
        revision = current['revision'] + 1
        conn.execute(
            '''INSERT INTO hr_recruitment_qualification_weights VALUES (?,?,?,?,?,?)
               ON CONFLICT(notice_id, notice_revision, rule_set_sha256) DO UPDATE
               SET revision=excluded.revision, points=excluded.points, updated_at=excluded.updated_at''',
            (notice_id, notice_revision, rule_set_sha256, revision, store.encode(points), store.timestamp()),
        )
    return dict(revision=revision, rule_set_sha256=rule_set_sha256, points=points)


def report(application, rules, plan, *, include_evidence=False):
    careers, certificates = claims(application, rules)
    incomplete = application.get('unassigned_documents', 0) > 0 or any(
        document['extraction_state'] != 'readable' for document in application['documents']
    )
    weights = {entry['rule_id']: entry['points'] for entry in (plan['points'] or [])}
    checks = []
    for rule in rules:
        state, reason, citations = item_check(rule, careers, certificates, incomplete)
        item = dict(rule_id=rule.id, state=state, reason=reason, weight=weights.get(rule.id, 1))
        if include_evidence:
            item['evidence'] = [
                dict(**review.evidence(document, page, quote), requirement_id=document['requirement_id'])
                for document, page, quote in citations
            ]
        checks.append(item)
    states = [check['state'] for check in checks]
    total = len(states)
    weight_total = sum(check['weight'] for check in checks)
    matched = sum(check['weight'] for check in checks if check['state'] == SUPPORTED)
    pending = sum(check['weight'] for check in checks if check['state'] == REVIEW)
    score = 100 * matched // weight_total if weight_total > pending else None
    maximum = 100 * (matched + pending) // weight_total if score is not None else None
    group = ('not_applicable' if not total else 'differences_found' if CONTRADICTED in states else
             'needs_review' if REVIEW in states else 'matched')
    fingerprint = review.digest([METHOD, application['application_id'], review.fingerprint(application, False), plan])
    return dict(score=score, maximum_score=maximum, group=group, checks=checks,
                weight_total=weight_total, input_fingerprint=fingerprint)


def evidence_for_application(identity, application_id, criteria_sha256, expected_fingerprint):
    with store.connection() as conn:
        review.ensure_schema(conn)
        conn.execute(WEIGHT_SCHEMA)
        if not conn.in_transaction:
            conn.execute('BEGIN')
        row = review.owned_application(conn, identity, application_id)
        application = review.application_view(conn, identity, row)
        criteria = application['criteria']
        if criteria['criteria_sha256'] != criteria_sha256 or not criteria['documents_confirmed']:
            raise HTTPException(409, '승인 공고가 달라졌어요. 다시 분류한 뒤 근거를 확인해 주세요.')
        rules, _ = requirements(criteria)
        plan = weight_plan(conn, criteria, rules)
        result = report(application, rules, plan, include_evidence=True)
        if result['input_fingerprint'] != expected_fingerprint:
            raise HTTPException(409, '제출서류 또는 배점이 바뀌었어요. 다시 분류한 뒤 근거를 확인해 주세요.')
    return dict(application_id=application_id, criteria_sha256=criteria_sha256, **result)

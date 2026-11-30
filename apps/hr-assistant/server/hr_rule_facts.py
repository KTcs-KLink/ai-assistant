"""Render narrow regulation answers from the currently approved article text."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re

from . import hr_evidence, hr_retrieval_rules


Paragraph = tuple[str, tuple[str, ...]]
WORK_RULES = "취업규칙"
PAY_RULES = "연봉및복리후생관리규정"
OVERTIME_POLICY_QUESTION = "취업규칙 제34조와 제35조는 연장근무의 인정 기준과 사전 절차를 각각 어떻게 정하나요?"


def compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def clause(text: str, number: str) -> str:
    match = re.search(rf"(?:^|\n)({number}[^\n]*(?:\n(?![①-⑳])[^\n]*)*)", text)
    return match[1].strip() if match else ""


def annual_entitlement(text: str) -> list[Paragraph]:
    quote = clause(text, "⑧")
    match = re.search(
        r"계속하여근로한기간이(\d+)년미만인직원또는\d+년간\d+퍼센트미만출근한직원에게"
        r"(\d+)개월개근시(\d+)일의유급휴가를준다", compact(quote))
    if not match:
        return []
    years, months, days = match.groups()
    return [(f"계속 근로한 기간이 {years}년 미만인 직원은 {months}개월 개근하면 "
             f"{days}일의 유급휴가가 생깁니다.", (quote,))]


def annual_leave_seniority(text: str) -> list[Paragraph]:
    base, additional = clause(text, "②"), clause(text, "③")
    base_terms = re.fullmatch(r"②(\d+)년간(\d+)퍼센트이상출근한직원에게는(\d+)일의연차유급휴가를준다"
                              r"\.(?:<개정[^>]*>)?", compact(base))
    terms = re.fullmatch(
        r"③(\d+)년이상근속한직원에대하여는최초(\d+)년을초과하는근속년수매(\d+)년에대하여"
        r"제2항의연차유급휴가에(\d+)일을가산한휴가를준다\.이경우가산휴가를포함한총휴가일수는"
        r"(\d+)일을한도로한다\.(?:<개정[^>]*>)?", compact(additional))
    if not base_terms or not terms:
        return []
    minimum, first_years, interval, days, limit = terms.groups()
    return [
        (f"{minimum}년 이상 근속했다면 최초 {first_years}년을 뺀 근속기간을 기준으로 "
         f"{interval}년마다 기본 연차에 {days}일을 더합니다. 가산분을 포함한 총 연차는 최대 {limit}일입니다.",
         (base, additional)),
        (f"기본 연차는 {base_terms[1]}년간 {base_terms[2]}퍼센트 이상 출근한 직원에게 "
         f"{base_terms[3]}일을 부여합니다.", (base,)),
    ]


def annual_leave_period(text: str) -> list[Paragraph]:
    quote = clause(text, "⑥")
    if not re.fullmatch(r"⑥연차휴가계산기간은전년도입사일자부터해당년도입사일자전일까지로한다"
                        r"\.(?:<개정[^>]*>)?", compact(quote)):
        return []
    return [("연차를 산정하는 기간은 전년도 입사일부터 해당 연도 입사일의 전날까지입니다.", (quote,))]


def shift_leave_unit(text: str) -> list[Paragraph]:
    quote = clause(text, "④")
    match = re.search(r"연차유급휴가는직원의자유의사에따라(\d+)분단위로분할하여사용할수있다"
                      r"\.단,교대근무자의연차유급휴가는반일\(日\)단위로분할하여사용할수있다",
                      compact(quote))
    if not match:
        return []
    return [(f"교대근무자는 연차유급휴가를 반일 단위로 나눠 쓸 수 있습니다. "
             f"{match[1]}분 단위는 일반 연차 사용 기준입니다.", (quote,))]


def attendance_order(text: str) -> list[Paragraph]:
    match = re.search(r"업무상\s*필요할\s*때에는\s*휴일이나\s*토요일\s*또는\s*휴가\s*중\s*이라도"
                      r"\s*출근을\s*명할\s*수\s*있다\.", text)
    if not match:
        return []
    return [("업무상 필요할 때에는 휴일이나 토요일, 휴가 중에도 회사가 출근을 명할 수 있습니다.", (match[0],))]


def overtime_scope(text: str) -> list[Paragraph]:
    if not re.fullmatch(
        r"제34조\(연장및휴일근무\)사명에의하여소정의근무시간을연장근무할때에는연장근무,"
        r"휴일에근무할때에는휴일근무로한다\.다만,출장비의지불을받는자는이조의규정을적용하지않는다\."
        r"(?:<개정[^>]*>)?", compact(text),
    ):
        return []
    return [("회사의 지시로 정해진 근무시간을 연장해 일하면 연장근무로, 휴일에 일하면 휴일근무로 봅니다. "
             "출장비를 지급받는 직원에게는 이 조항을 적용하지 않습니다.", (text,))]


def overtime_order(text: str) -> list[Paragraph]:
    if not re.fullmatch(
        r"제35조\(근무명령\)연장또는휴일근무자는미리그근무명령서에의하여수명한후근무한다\."
        r"(?:<개정[^>]*>)?", compact(text),
    ):
        return []
    return [("연장근무나 휴일근무를 하기 전에 근무명령서로 근무명령을 받아야 합니다.", (text,))]


def monthly_salary_period(text: str) -> list[Paragraph]:
    period = re.fullmatch(
        r"제\d+조\(계산기간\)보수의계산기간은전월(\d+)일부터당월(\d+)일까지로한다\.(?:<개정[^>]*>)?",
        compact(text),
    )
    if not period:
        return []
    start, end = period.groups()
    return [(f"직원 보수는 전월 {start}일부터 당월 {end}일까지의 기간을 기준으로 계산합니다.", (text,))]


def performance_salary_authority(text: str) -> list[Paragraph]:
    quote = clause(text, "②")
    if not re.fullmatch(r"②성과연봉의지급시기및지급률은급여담당부서장이정한다\.(?:<개정[^>]*>)?",
                        compact(quote)):
        return []
    return [("직원 성과연봉의 지급 시기와 지급률을 정하는 사람은 급여담당부서장입니다.", (quote,))]


def base_salary_period(text: str) -> list[Paragraph]:
    composition, period = clause(text, "①"), clause(text, "②")
    match = re.search(r"계산기간은전년도(\d+월\d+일)부터당해연도(\d+월\d+일)또는"
                      r"전년도(\d+월\d+일)부터당해연도(\d+월\d+일)까지(\d+)년을기준으로한다",
                      compact(period))
    if "기준급은기본연봉과직무연봉으로하며" not in compact(composition) or not match:
        return []
    first, first_end, second, second_end = (day.replace("월", "월 ") for day in match.groups()[:4])
    return [
        ("직원의 기준급은 기본연봉과 직무연봉으로 구성됩니다.", (composition,)),
        (f"계산기간은 전년도 {first}부터 해당 연도 {first_end}까지 또는 전년도 {second}부터 "
         f"해당 연도 {second_end}까지의 {match[5]}년입니다.", (period,)),
    ]


def base_salary_adjustment(text: str) -> list[Paragraph]:
    match = re.search(r"기준급은매년(\d+월\d+일)또는(\d+월\d+일)을기준으로조정함을원칙으로한다"
                      r"\.단,채용[･·ㆍ]승진등신분변경시에는발령일자를기준으로한다", compact(text))
    if not match:
        return []
    first, second = (day.replace("월", "월 ") for day in match.groups())
    return [(f"기준급은 매년 {first} 또는 {second}을 기준으로 조정하는 것이 원칙입니다. "
             "채용·승진 등으로 신분이 바뀌면 발령일자를 기준으로 합니다.", (text,))]


def retirement_proration(text: str) -> list[Paragraph]:
    item = re.search(r"(?m)^3\.\s*퇴직[\s\S]+?(?=^\d+\.\s|\Z)", text)
    if not item:
        return []
    quote = item[0].strip()
    match = re.search(
        r"퇴직[․·ㆍ]사망또는휴직시에는발령일까지일할계산한다\.다만,다음각목의경우에는최종보수월액전액을지급한다"
        r"\.가\.징계처분해임자를제외한(\d+)년이상근속한직원이(\d+)일이상근무후퇴직한경우"
        r"나\.재직중업무상질병[․·ㆍ]부상등으로사망하여퇴직한경우", compact(quote))
    if not match:
        return []
    return [
        ("퇴직할 때는 원칙적으로 발령일까지 보수를 일할 계산합니다.", (quote,)),
        (f"징계처분으로 해임된 직원을 제외하고, {match[1]}년 이상 근속한 직원이 "
         f"{match[2]}일 이상 근무한 후 퇴직하면 최종 보수월액 전액을 지급합니다.", (quote,)),
        ("재직 중 업무상 질병·부상 등으로 사망하여 퇴직한 경우에도 최종 보수월액 전액을 지급합니다.", (quote,)),
    ]


def honorary_retirement_service(text: str) -> list[Paragraph]:
    eligibility, exclusions = clause(text, "①"), clause(text, "③")
    minimum = re.search(r"1\.(\d+)년이상근속자", compact(eligibility))
    if not minimum or not re.search(r"근속연수산정시다음각호의기간을제외한다\."
                                     r"(?:<[^>]+>)?1\.직위해제기간2\.정직기간", compact(exclusions)):
        return []
    return [(f"명예퇴직의 {minimum[1]}년 이상 근속 요건을 계산할 때 "
             "직위해제 기간과 정직 기간은 모두 제외합니다.", (eligibility, exclusions))]


def honorary_retirement_application(text: str) -> list[Paragraph]:
    if not re.fullmatch(
        r"제\d+조\(명예퇴직신청\)취업규칙제60조의3제1항에해당하는자가명예퇴직을희망하는경우에는"
        r"소속처\(실\)장또는1차사업소장을경유하여본사인사담당부서장에게명예퇴직을신청하여야한다"
        r"\.(?:<개정[^>]*>)?",
        compact(text),
    ):
        return []
    return [("취업규칙 제60조의3 제1항의 명예퇴직 요건에 해당하는 직원은 소속 처(실)장 또는 "
             "1차사업소장을 거쳐 본사 인사담당부서장에게 신청해야 합니다.", (text,))]


def voluntary_early_retirement(text: str) -> list[Paragraph]:
    timing, request = clause(text, "①"), clause(text, "②")
    dates = re.search(r"퇴직시기는(\d+월\d+일)및(\d+월\d+일)자로한다", compact(timing))
    match = re.search(r"제1항의경우에만(\d+)세생일이지난후본인이조기퇴직을희망할때에는"
                      r"제1항에준하여처리할수있다", compact(request))
    if not dates or not match:
        return []
    first, second = (day.replace("월", "월 ") for day in dates.groups())
    return [(f"만 {match[1]}세 생일이 지난 뒤 본인이 조기퇴직을 희망하면, 제1항의 "
             f"{first}과 {second} 기준에 준해 처리할 수 있습니다.", (timing, request))]


def external_interview_members(text: str) -> list[Paragraph]:
    quote = clause(text, "②")
    if not all(phrase in compact(quote) for phrase in (
        "제1항의공개경쟁시험", "서류전형과면접전형등채용과정에서외부전문가를참여시켜야한다",
        "면접전형의경우에는전체위원의절반이상을외부위원으로구성하여야한다",
        "위원의구성에관한사항은채용업무관리지침에따른다",
    )):
        return []
    return [("공개경쟁 채용의 면접전형에서는 전체 위원의 절반 이상을 외부위원으로 구성해야 합니다. "
             "서류·면접전형 등 채용 과정에는 외부전문가가 참여해야 하며, 위원 구성 사항은 채용업무관리지침을 따릅니다.", (quote,))]


def hiring_decision_authority(text: str) -> list[Paragraph]:
    if not re.fullmatch(
        r"제\d+조\(합격자결정\)최종합격자는상임인사위원회에서정하는기준에따라"
        r"1직급직원은사장이,2·3·4직급직원은인사담당상임이사가결정한다\.(?:<개정[^>]*>)?",
        compact(text),
    ):
        return []
    return [("채용 최종 합격자는 상임인사위원회가 정한 기준에 따라 결정합니다. "
             "1직급은 사장이 결정하고, 2·3·4직급은 인사담당상임이사가 결정합니다.", (text,))]


def scheduled_return_application(text: str) -> list[Paragraph]:
    quote = clause(text, "①")
    if not re.fullmatch(r"①휴직후복직일은휴직원상휴직종료일익일로하며,"
                        r"당초예정대로복직하는경우복직원제출없이복직발령을시행할수있다"
                        r"\.(?:<신설[^>]*>)?", compact(quote)):
        return []
    return [("예정대로 복직하는 경우에는 복직원 제출 없이 복직발령을 시행할 수 있습니다.", (quote,))]


def position_assignment_principles(text: str) -> list[Paragraph]:
    if not re.fullmatch(
        r"제\d+조\(보직의원칙\)보직에있어서는다음각호의원칙이준수되어야한다\."
        r"1\.적재적소의원칙:각업무의소요자격요건에가장적합한자를보직하여야한다\."
        r"2\.기회균등의원칙:모든직원은각자의자력에적합한업무에보직될기회가균등히부여되어야한다\."
        r"3\.욕구충족의원칙:모든직원은가능한한각자의욕구가충족되어개인의안정과발전이보장될수있도록보직되어야한다\.",
        compact(text),
    ):
        return []
    return [(
        "보직은 각 업무에 필요한 자격 요건에 가장 적합한 사람에게 부여합니다. 모든 직원에게 본인의 능력에 맞는 "
        "보직 기회를 균등하게 주며, 개인의 안정과 발전을 위해 직원의 희망은 가능한 한 반영하도록 합니다.",
        (text,),
    )]


@dataclass(frozen=True)
class Rule:
    title: str
    heading: str
    terms: tuple[str, ...]
    render: Callable[[str], list[Paragraph]]
    outside_scope: str = ""


SCHEDULED_RETURN_APPLICATION = Rule(WORK_RULES, "복직", (), scheduled_return_application)
RETURN_APPLICATION_QUESTION = re.compile(
    r"(?:그날|그때|그럼|그러면|그경우|이경우)?복직원[을은도]?(?:꼭|반드시)?"
    r"(?:(?:내|제출해)야(?:하나요|해요|하나|하죠|되나요|돼요|돼)|제출이필요(?:한가요|한지알려줘))\??"
)
SCHEDULED_RETURN_CONDITION = re.compile(
    r"(?:당초)?예정대로(?:끝내(?:고|면)|마치(?:고|면)|복직(?:하고|하면|하는)?|돌아오(?:고|면))"
)
OTHER_RETURN_SCOPE = re.compile(
    r"질병|병가|공상|육아|가족돌봄|자기개발|군복무|연장|조기|앞당|늦게|일찍|미정|다른|"
    r"않|아니|못|정규직|계약직|기간제|시간제|파견|임원|ktcs|ktis"
)


def match_return_followup(question: str, previous: dict) -> Rule | None:
    """Resolve the verified article's narrow scheduled-return scenario."""
    if not RETURN_APPLICATION_QUESTION.fullmatch(compact(hr_retrieval_rules.normalize(question))):
        return None
    prior_question = compact(previous["question"]).lower()
    if "휴직" not in prior_question or OTHER_RETURN_SCOPE.search(prior_question):
        return None
    if any(SCHEDULED_RETURN_CONDITION.fullmatch(compact(quote)) for quote in previous["allowed_condition_quotes"]):
        return SCHEDULED_RETURN_APPLICATION
    return None


RULES = (
    Rule(WORK_RULES, "연차유급휴가", (r"연차|유급휴가", r"1년(?:이|을)?(?:미만|안|못|되기전)", r"입사|근속|근로"),
         annual_entitlement, r"병가|휴직|결근|출근율|수당|이월|소멸|정산"),
    Rule(WORK_RULES, "연차유급휴가",
         (r"연차|유급휴가", r"장기(?:근속|근무)|오래(?:일|근무|근속)|(?:일을|근무를)오래|근속(?:연수|기간)|\d+년이상근속",
          r"가산|추가|붙는|늘(?:어|고)|더해|더한|상한|최대"),
         annual_leave_seniority,
         r"교대|병가|휴직|퇴직|퇴사|수당|이월|소멸|정산|보상|출근율|반일|시간|분할|신청|취소|철회|결재|승인|포털"),
    Rule(WORK_RULES, "연차유급휴가",
         (r"연차|유급휴가", r"입사(?:일|기념일|한날|날짜)",
          r"계산기간|산정기간|기준기간|기산일|언제부터.{0,12}언제까지|시작일.{0,18}(?:종료일|마지막날)"),
         annual_leave_period,
         r"가산|교대|병가|휴직|퇴직|퇴사|수당|이월|소멸|정산|보상|신청|취소|철회|결재|승인|포털"),
    Rule(WORK_RULES, "연차유급휴가", (r"연차|유급휴가", r"교대", r"단위|분할|나눠|쪼개|반일|몇분|30분"),
         shift_leave_unit, r"수당|이월|소멸|시간환산"),
    Rule(WORK_RULES, "출근명령", (r"출근(?:을)?(?:명령|명할|명하|지시)|출근하라고", r"휴가|토요일|휴일|휴무"),
         attendance_order, r"징계|거부|수당|보상"),
    Rule(PAY_RULES, "계산기간",
         (r"급여|월급|보수", r"한달|월별|월(?:급|보수)|직원",
          r"계산기간|산정기간|집계기간|반영되는기간|며칠부터며칠까지|시작일.{0,18}(?:종료일|마지막날)"),
         monthly_salary_period,
         r"연간|기준급|퇴직|수당|연차|성과연봉|지급일|월급날|일할|명세서|포털"),
    Rule(PAY_RULES, "성과연봉 지급",
         (r"성과연봉", r"지급(?:시기|시점|률|비율)", r"누가|누구|결정권|정하는권한|(?:어느|어떤)(?:부서|직책)"),
         performance_salary_authority,
         r"경영평가|공공기관운영위원회|내부평가급|직무평가급|별표|확정일|공개시각"),
    Rule(PAY_RULES, "기준급", (r"기준급", r"구성|무엇으로|항목|계산기간|산정기간"),
         base_salary_period, r"조정일|차등|별표|인상률|금액"),
    Rule(PAY_RULES, "기준급 조정일", (r"기준급", r"조정일|언제조정|조정하는날|조정날짜|인상시기"),
         base_salary_adjustment, r"계산기간|구성|무엇으로|항목|차등|별표|인상률|금액"),
    Rule(PAY_RULES, "지급기준", (r"퇴직|퇴사", r"보수|급여|월급", r"일할|전액|예외"),
         retirement_proration, r"퇴직소득|세금|공제|보험|실수령|지급일"),
    Rule(WORK_RULES, "명예퇴직", (r"명예퇴직|명퇴", r"근속|연수|자격", r"직위해제|정직"),
         honorary_retirement_service, r"강등|휴직|제외되는기간전부|모든제외|퇴직금"),
    Rule("인사관리규정", "명예퇴직 신청",
         (r"명예퇴직|명퇴", r"신청|접수|제출|올리", r"경유|거쳐|거치|제출처|접수처|(?:누구|어디)(?:에게|에)"),
         honorary_retirement_application,
         r"퇴직금|마감|포털|작성|양식|파일|결정권|승인권|신청자격"),
    Rule(WORK_RULES, "시기", (r"조기퇴직", r"생일|60세", r"본인|희망|원하면|원하는"),
         voluntary_early_retirement, r"폐직|과원|제47조|신청절차|퇴직금|자격|의무적으로신청"),
    Rule("인사관리규정", "채용원칙", (r"채용|공채|공개경쟁|지원자", r"면접", r"위원", r"외부|내부|절반|비율|구성|전부"),
         external_interview_members, r"특별채용|이해관계|기피|회피|승진|교육"),
    Rule("인사관리규정", "합격자 결정",
         (r"채용|공채|선발|뽑", r"최종합격|마지막합격|합격(?:자)?결정",
          r"누가|누구|결정권|결정주체|(?:어느|어떤|정하는)(?:사람|부서|직책)"),
         hiring_decision_authority,
         r"특별채용|승진|[5-9]직급|4\([가나]\)|예비합격|서류전형|필기|면접|발표|공지|문자|통보|통지"),
    Rule("인사관리규정", "보직의 원칙",
         (r"보직", r"보직.{0,10}원칙|적재적소|기회균등|욕구충족|"
          r"(?:자격|자력|능력|요건).{0,30}(?:희망|욕구|선호)|(?:희망|욕구|선호).{0,30}(?:자격|자력|능력|요건)"),
         position_assignment_principles,
         r"특수|직위|직급|직종|직군|전근|전보|전환|이동|변경|해제|근속|보직기간|임기|"
         r"무보직|예외|누가|권한|공석|부서장|신청|제출|희망서|포털|내가|내보직|제보직|발령일"),
)


def match(question: str) -> Rule | None:
    normalized = compact(hr_retrieval_rules.normalize(question)).lower()
    if re.search(r"ktcs|비정규직|계약직|기간제|단시간근로|임원|올해|내년|최신|현행|20\d\d년"
                 r"|그리고|이어서|아울러|추가로|실제지급|내급여|내연차|내퇴직|내가받", normalized):
        return None
    matches = [rule for rule in RULES if all(re.search(term, normalized) for term in rule.terms)
               and not (rule.outside_scope and re.search(rule.outside_scope, normalized))]
    return matches[0] if len(matches) == 1 else None


def select_source(question: str, rule: Rule) -> dict | None:
    rows = hr_evidence.corpus()[0]
    question_title = hr_evidence.title_key(question)
    named = {hr_evidence.title_key(row["title"]) for row in rows}
    if any(title and title != rule.title and title in question_title for title in named):
        return None
    named_articles = {hr_evidence.article_key(ref) for ref in
                      re.findall(r"제\s*\d+\s*조(?:\s*의\s*\d+)?", question)}
    candidates = []
    for row in rows:
        if hr_evidence.title_key(row["title"]) != rule.title:
            continue
        if rule.title == PAY_RULES and " > 제3장 직원연봉 > " not in row["section"]:
            continue
        if rule.heading == "시기" and " > 제10절 퇴직 및 해임 > " not in row["section"]:
            continue
        heading = hr_evidence.section_heading(row["section"])
        if not re.fullmatch(rf"제\s*\d+\s*조(?:\s*의\s*\d+)?\s+{rule.heading}(?:\s*<[^>]*>)?\s*", heading):
            continue
        if named_articles and named_articles != {hr_evidence.article_key(heading)}:
            continue
        if hr_evidence.query_source_allowed(question, row):
            candidates.append(row)
    if len(candidates) != 1 or hr_evidence.ambiguous_versions(question, candidates):
        return None
    return candidates[0]


def overtime_references(question: str) -> list[tuple[Rule, dict]]:
    if compact(hr_retrieval_rules.normalize(question)) != compact(hr_retrieval_rules.normalize(OVERTIME_POLICY_QUESTION)):
        return []
    rules = (
        (34, Rule(WORK_RULES, "연장 및 휴일근무", (), overtime_scope)),
        (35, Rule(WORK_RULES, "근무명령", (), overtime_order)),
    )
    verified_candidates = []
    for article, rule in rules:
        source = select_source(f"취업규칙 제{article}조", rule)
        if source is None:
            return []
        verified_candidates.append((rule, source))
    return verified_candidates

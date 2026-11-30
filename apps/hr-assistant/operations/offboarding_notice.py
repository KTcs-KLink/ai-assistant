"""Organize HR staff's supplied offboarding instructions into a notice."""

import re
from typing import Literal
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

from server.hr_offboarding_intent import MAIL_DETAILS, mail_command
from server.hr_offboarding_writing import DATE_NOTE, ITEMS, ITEM
from server.hr_work_media import CREDENTIAL


Topic = Literal["general", "handover", "assets", "documents", "settlement"]
TITLES = {
    "general": "퇴사 안내",
    "handover": "업무 인수인계 안내",
    "assets": "장비·출입증 반납 안내",
    "documents": "퇴사 서류 안내",
    "settlement": "정산 안내",
}
TOPIC_PATTERNS = {
    "handover": r"인수\s*인계|업무\s*인계",
    "assets": r"반납|장비|출입증|자산",
    "documents": r"서류|증명서|원천징수",
    "settlement": r"정산",
}
TARGET = re.compile(r"(?<!\w)(?:대상|수신자|받는\s*사람)\s*[:：]\s*([^\n,;.!?]+)")
TO_EMPLOYEE = r"\s*(?:(?:님|씨|분)\s*)?(?:에게|한테|께)"
ADDRESS_START = r"(?:^|[.!?;\n]\s*|(?:달라고|하라고|내용으로)\s*)(?:(?:이번에|오늘|어제)\s*(?:퇴사|퇴직)(?:한|하는)\s+)?"
UNNAMED = re.compile(r"^(?:이번\s*)?(?:퇴사자|퇴직자|퇴사하는\s*직원|[가-힣]{2,5})" + TO_EMPLOYEE + r"(?=\s|[,.;]|$)")
ONLY_TOPIC = re.compile(r"(?:(?:퇴사자?|퇴직자?|업무|장비|노트북|출입증|반납|인수인계|정산|서류|증명서|원천징수|안내|공지|내용|사항|초안)\s*)+")
ASSET_ACTION = re.compile(r"\s*반납\s*(?:해\s*달라고|해\s*주라고|하라고|하도록|해\s*주세요)[.!]?$")
ASSET_ITEMS = re.compile(rf"(?<!\w)({ITEMS.pattern})(?:을|를|은|는)?(?=\s|$)")
ASSET_PLACE = re.compile(r"(?P<place>[가-힣A-Za-z0-9· -]{2,65}?)(?:으로|로|에서|에)")
CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
GOVERNMENT_ID = re.compile(r"\b\d{6}[- ]?[1-8]\d{6}\b")
LABEL_START = r"(?:기한|기준일|일정|장소|반납\s*물품|제출\s*서류|문의처|필요\s*서류|담당자)\s*[:：]"


def has_private_input(value: str) -> bool:
    return bool(CONTROLS.search(value) or CREDENTIAL.search(value) or GOVERNMENT_ID.search(value))


class NoticeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    source_event_id: str = Field(min_length=1, max_length=160)
    topic: Topic
    details: str = Field(min_length=1, max_length=2400)

    @field_validator("details")
    @classmethod
    def clean_details(cls, value: str) -> str:
        if has_private_input(value):
            raise ValueError("인증정보나 주민등록번호를 지운 뒤 작성해 주세요.")
        lines = re.split(r"\r?\n|[,;]\s*(?=" + LABEL_START + r")", value)
        instructions = "\n".join(line.strip() for line in lines if line.strip())
        if not instructions:
            raise ValueError("메일에 넣을 안내 내용을 입력해 주세요.")
        return instructions


class StoredNotice(NoticeInput):
    prepared_at: float
    rephrase: bool = False


def _asset_facts(text: str) -> str:
    if not ASSET_ACTION.search(text):
        return ""
    remaining = ASSET_ACTION.sub("", text).strip()
    if not (items := ASSET_ITEMS.search(remaining)):
        return ""
    remaining = (remaining[:items.start()] + remaining[items.end():]).strip()
    dates = list(DATE_NOTE.finditer(remaining))
    if len(dates) > 1:
        return ""
    parts = ["반납 물품: " + "·".join(re.findall(ITEM, items[1]))]
    if dates:
        when = dates[0]
        # A bare date is an appointment. Only identify a deadline when the user wrote one.
        key = "반납 기한" if when[0].endswith("까지") else "일정"
        parts.append(f"{key}: {when[0]}")
        remaining = (remaining[:when.start()] + remaining[when.end():]).strip()
    if remaining:
        if not (place := ASSET_PLACE.fullmatch(remaining)):
            return ""
        parts.append("반납 장소: " + place["place"])
    return "\n".join(parts)


def _natural_details(prefix: str, topic: str) -> str:
    text = prefix.strip(" ,:：.!?;\t\n\"“”")
    text = re.sub(r"\s+(?:내용|문구)(?:으로|을|를)?$", "", text).strip()
    if not text or ONLY_TOPIC.fullmatch(text):
        return ""
    if topic == "assets" and (facts := _asset_facts(text)):
        return facts
    text = re.sub(r"\s*달라고$", " 주세요.", text)
    text = re.sub(r"하라고$", "해 주세요.", text)
    text = re.sub(r"\s*말라고$", " 말아 주세요.", text)
    for plain, polite in {"넘기라고": "넘겨 주세요.", "받으라고": "받아 주세요.",
                          "보내라고": "보내 주세요.", "내라고": "내 주세요."}.items():
        if text.endswith(plain):
            return text.removesuffix(plain) + polite
    return re.sub(r"(?:이라고|라는\s*점을|라는\s*내용으로)$", "입니다.", text)


def interpret(text: str, employees: list[dict]) -> dict:
    normalized = unicodedata.normalize("NFKC", text).strip()
    details_label = MAIL_DETAILS.search(normalized)
    request_text = normalized[:details_label.start()] if details_label else normalized
    command = mail_command(request_text)
    header = request_text[:command.end()] if command else request_text.partition("\n")[0]
    explicit = TARGET.search(request_text if details_label else header)
    if explicit:
        target = explicit[1].strip()
        selected = [row for row in employees if row["employee_name"] == target]
        if not selected and target.endswith('님'):
            selected = [row for row in employees if row["employee_name"] == target.removesuffix('님').rstrip()]
    else:
        selected = [row for row in employees if re.search(
            ADDRESS_START + re.escape(row["employee_name"]) + TO_EMPLOYEE, header)]
    reference = selected[0]["source_event_id"] if len(selected) == 1 else ""
    tail = normalized[details_label.end():] if details_label else normalized[len(header):]
    tail = tail.lstrip(" :：.!?;\t\n").rstrip()
    topic_text = header if not tail or any(re.search(pattern, header) for pattern in TOPIC_PATTERNS.values()) else tail
    matches = [key for key, pattern in TOPIC_PATTERNS.items() if re.search(pattern, topic_text)]
    topic = matches[0] if len(matches) == 1 else ("general" if not matches else "")
    if not details_label and not tail and command:
        if inline := command.groupdict().get('inline_details'):
            tail = _natural_details(inline, topic)
        else:
            prefix = normalized[:command.start()]
            if explicit:
                prefix = TARGET.sub("", prefix, count=1)
            for name in dict.fromkeys(row["employee_name"] for row in selected):
                prefix = re.sub(rf"({ADDRESS_START}){re.escape(name)}{TO_EMPLOYEE}", r"\1", prefix, count=1)
            tail = _natural_details(UNNAMED.sub("", prefix.strip(), count=1), topic)
    return dict(source_event_id=reference, topic=topic, details=tail)

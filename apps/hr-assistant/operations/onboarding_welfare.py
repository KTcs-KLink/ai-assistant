"""Render a new hire's welfare reference from the verified KEPCO catalog."""

from fastapi import HTTPException

from server import hr_data_policy, hr_welfare


def for_delivery(mode: str) -> str:
    if mode == "preview" and hr_data_policy.team_public_demo():
        return (
            "입사 후 확인할 복지\n"
            "팀 시연에는 복지제도 적용 기준이 연결되어 있지 않습니다. "
            "이용할 수 있는 제도와 신청 방법은 인사 담당자에게 확인해 주세요."
        )
    return reference_text()


def reference_text() -> str:
    groups = hr_welfare.grouped_programs(hr_welfare.catalog({"mode": "reference"}))
    if not groups:
        raise HTTPException(503, "입사 안내에 넣을 복지 원문을 확인하지 못했어요.")

    lines = [
        "입사 후 확인할 복지",
        "한국전력공사 원문을 바탕으로 정리한 참고 안내입니다.",
        "KTcs의 운영 여부, 적용 대상, 신청 방법과 제출 서류는 인사 담당자에게 확인해 주세요.",
        "",
    ]
    for group in groups:
        programs = group["programs"]
        titles = " / ".join(program["title"] for program in programs)
        label = f"{group['title']} · {titles}" if len(programs) > 1 else titles
        lines.append(f"- {label}")
        checks = dict.fromkeys(
            check["label"]
            for program in programs
            for check in program["checks"]
            if check["id"] not in {"company", "active"}
        )
        if checks:
            lines.append(f"  확인 항목 · {', '.join(checks)}")

    return "\n".join(lines)

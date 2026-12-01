"""Collect only allowlisted public statutory blank forms; never touch RAG or DBs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "operations/business_data"
FORMS = [("attendance", "근무상황부", "18493757", "0001"),
         ("travel", "출장신청서", "18493763", "0003"),
         ("duty", "당직근무 일지", "18493769", "0006")]


def collect(item):
    import re
    key, title, seq, no = item
    page_url = f"https://www.law.go.kr/법령별표서식/(국가공무원복무규칙,20261002,서식{int(no)})"
    with httpx.Client(timeout=40, follow_redirects=True, trust_env=False) as client:
        response = client.post("https://www.law.go.kr/LSW/lsBylContentsInfoR.do", data={
            "bylSeq":seq, "lsiSeq":seq, "bylNo":no, "bylBrNo":"00", "bylClsCd":"110202",
            "lsId":"012857", "bylEfYd":"20261002", "chrClsCd":"010202"})
        response.raise_for_status()
        result = dict(id=key, title=title, publisher="인사혁신처 / 국가법령정보센터", company="대한민국 공공 법령 서식",
                      source_url=page_url, source_version="국가공무원 복무규칙 · 2026-10-02 시행 · 총리령 제2161호",
                      retrieved_on="2026-11-22", provenance="PUBLIC_STATUTORY_FORM", ktcs_approved=False,
                      applicability="공무원용 공개 참고 서식. KTCS의 공식 서식·적용 규정으로 승인되지 않음.", files={})
        for ext, field in [("pdf", "pdfFlSeq"), ("hwp", "hanFlSeq")]:
            match = re.search(r'id="'+field+r'"[^>]*value="(\d+)"', response.text)
            if not match: raise ValueError(f"Missing public {ext} for {key}")
            url = "https://www.law.go.kr/LSW/flDownload.do?flSeq="+match[1]
            raw = client.get(url); raw.raise_for_status()
            if ext == "pdf" and not raw.content.startswith(b"%PDF-"): raise ValueError("Not PDF")
            if ext == "hwp" and not raw.content.startswith(bytes.fromhex("d0cf11e0a1b11ae1")): raise ValueError("Not HWP")
            relative = f"originals/{key}.{ext}"
            path = DEST/relative; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw.content)
            result["files"][ext] = dict(path=relative, url=url, status=raw.status_code,
                                        content_type=raw.headers.get("content-type"), bytes=len(raw.content),
                                        sha256=hashlib.sha256(raw.content).hexdigest())
        return result


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        forms = list(pool.map(collect, FORMS))
    record = dict(version="public-forms-20261122-v1", forms=forms, excluded=[dict(
        title="기업마당 주간 업무실적 보고서", status="NOT_DOWNLOADED_NOT_BUNDLED",
        source_url="https://www.bizinfo.go.kr/biz/bizb/selectBIZB100View.do?cpage=249&rows=5",
        policy_url="https://www.bizinfo.go.kr/biz/bizd/selectBIZD120View.do",
        reason="저작권 정책에 사전 협의·허락 조건이 있어 배포·변형 대상에서 제외. 주간보고는 K:LINK 자체 시연 양식으로 제공.")])
    (DEST/"sources.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"forms":len(forms),"original_files":sum(len(x['files']) for x in forms),"database_writes":0}))

"""Admin uses the final reviewed golden summary, not the earlier preparation counts."""
import json
from operations import unified


def test_golden_named_route_reads_final_review_counts(tmp_path,monkeypatch):
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.setenv('KLINK_UNIFIED_GOLD_DIR',str(tmp_path))
    (tmp_path/'summary.json').write_text(json.dumps(dict(questions=960,code_checked_draft_ready_cases=520)))
    (tmp_path/'local-review-summary.json').write_text(json.dumps(dict(total_cases=960,
        local_review_draft_ready_cases=660,remaining_draft_hold_cases=300)))
    result=unified.summary('golden')
    assert result['questions']==960 and result['code_checked_draft_ready_cases']==660 and result['held_cases']==300

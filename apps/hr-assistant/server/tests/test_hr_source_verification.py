"""Source identity boundaries; no model, network or original-data mutations."""
from copy import deepcopy
import hashlib

import pytest

from server import hr_evidence, hr_source_verification as verification


def source():
    text = '시험용 규정: 사무인계 사항은 후임자에게 인계한다.'
    return dict(id='fixture-handover', title='시험용 규정', section='제1조 사무인계', text=text,
        sha256=hashlib.sha256(text.encode()).hexdigest(), source_file_sha256='a'*64,
        version='fixture-v1', company='KEPCO', human_approved=False, ktcs_applicable=False,
        answer_eligible=True, review_only=False, source_mapping_verified=True,
        source_spans=[dict(start=0, end=len(text), text=text)], employee_scope='일반 직원')


@pytest.fixture
def allowed(monkeypatch):
    row = source()
    monkeypatch.setattr(hr_evidence, 'corpus', lambda: ([row],))
    monkeypatch.setattr(hr_evidence, 'query_source_allowed', lambda question, candidate: True)
    return row


def test_verified_sources_are_detached_canonical_snapshots(allowed):
    selected = deepcopy(allowed) | dict(score=0.5)
    result = verification.verify('사무인계는?', [selected])
    assert result == [selected]
    allowed['source_spans'][0]['text'] = 'changed'
    assert result[0]['source_spans'][0]['text'] == selected['text']


@pytest.mark.parametrize('changes', [
    dict(id='unknown'), dict(text='위조된 원문'), dict(sha256='0'*64),
    dict(source_file_sha256='b'*64), dict(version='fixture-v2'), dict(company='KTcs'),
    dict(human_approved=True), dict(ktcs_applicable=True), dict(answer_eligible=False),
    dict(review_only=True), dict(source_mapping_verified=False), dict(section='제2조 휴가'),
    dict(employee_scope='임원'), dict(source_spans=[]), dict(source_context='invented'),
])
def test_a_self_reported_identity_cannot_override_the_allowlist(allowed, changes):
    with pytest.raises(verification.SourceUnavailable):
        verification.verify('사무인계는?', [deepcopy(allowed) | changes])


def test_a_forged_body_with_a_consistent_hash_is_still_rejected(allowed):
    forged = deepcopy(allowed)
    forged['text'] = '위조 본문과 자체 해시는 일치한다.'
    forged['sha256'] = hashlib.sha256(forged['text'].encode()).hexdigest()
    with pytest.raises(verification.SourceUnavailable, match='IDENTITY_CHANGED'):
        verification.verify('사무인계는?', [forged])


@pytest.mark.parametrize('key,value', [
    ('company', 'KTcs'), ('human_approved', True), ('ktcs_applicable', True),
    ('answer_eligible', False), ('review_only', True), ('source_mapping_verified', False),
    ('source_file_sha256', 'missing'), ('version', ''), ('sha256', '0'*64),
])
def test_canonical_but_ineligible_or_corrupt_sources_fail_closed(allowed, key, value):
    allowed[key] = value
    with pytest.raises(verification.SourceUnavailable, match='SCOPE_OR_HASH_INVALID'):
        verification.verify('사무인계는?', [deepcopy(allowed)])


def test_current_question_scope_is_rechecked(monkeypatch, allowed):
    seen = []
    def scope(question, row):
        seen.append((question, row['id']))
        return False
    monkeypatch.setattr(hr_evidence, 'query_source_allowed', scope)
    with pytest.raises(verification.SourceUnavailable):
        verification.verify('일반 직원 사무인계는?', [deepcopy(allowed)])
    assert seen == [('일반 직원 사무인계는?', allowed['id'])]


@pytest.mark.parametrize('count', [0, 2, 6])
def test_empty_duplicate_and_oversized_source_sets_are_rejected(allowed, count):
    with pytest.raises(verification.SourceUnavailable):
        verification.verify('사무인계는?', [deepcopy(allowed) for _ in range(count)])


def test_allowlist_reload_failure_is_not_a_permissive_fallback(monkeypatch, allowed):
    def unavailable():
        raise ValueError('PINNED_SOURCE_PACKAGE_CHANGED')
    monkeypatch.setattr(hr_evidence, 'corpus', unavailable)
    with pytest.raises(verification.SourceUnavailable, match='ALLOWLIST_UNAVAILABLE'):
        verification.verify('사무인계는?', [deepcopy(allowed)])


def test_rechecking_an_older_snapshot_detects_a_new_valid_version(allowed):
    snapshot = verification.verify('사무인계는?', [deepcopy(allowed)])
    allowed['version'] = 'fixture-v2'
    with pytest.raises(verification.SourceUnavailable, match='IDENTITY_CHANGED'):
        verification.verify('사무인계는?', snapshot)

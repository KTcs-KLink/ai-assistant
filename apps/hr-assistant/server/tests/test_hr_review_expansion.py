"""Verify source release, preserved vectors, isolated caches and fail-closed gates."""
from collections import Counter
import hashlib,json,shutil
import numpy as np
import pytest
from server import hr_review_expansion as connection,hr_domain_connection as previous,hr_live_data,hr_evidence,hr_vectors,hr_answer_cache

@pytest.fixture
def enabled(monkeypatch):
    for key,value in {'KLINK_HR_REVIEW_EXPANSION':'1','KLINK_HR_DOMAIN_CONNECTION':'1','KLINK_HR_LIVE_561':'1',
        'KLINK_SUPABASE_HOLD':'1','KLINK_HR_UNIFIED':'1','KLINK_HR_SOURCE_SCOPE':'expanded',
        'KLINK_LOCAL_REVIEWED_UNITS':str(hr_live_data.CORPUS)}.items():monkeypatch.setenv(key,value)
    return connection.package()

def test_each_of_the_256_holds_has_an_individual_original_review(enabled):
    records=enabled['audit']['records']
    assert len(records)==len({r['id'] for r in records})==256
    assert Counter(r['status'] for r in records)=={'release':105,'hold':151}
    for r in records:
        assert r['independent_human_approval'] is False
        if r['status']=='release':
            assert not r['mapping_errors'] and not r['reasons'] and r['native_checks']
            assert all(c['passed'] for c in r['native_checks'])
            assert not any(c.get('record_level',1)>1 for c in r['native_checks'])

def test_exact_text_identity_and_original_scope_flags_are_retained(enabled):
    source=hr_live_data.canonical_sources(enabled['new_ids'])
    for row in enabled['active']:
        if row['id'] not in source:continue
        original=source[row['id']]
        assert row['text']==original['text']
        assert row['sha256']==original['text_sha256']==hashlib.sha256(row['text'].encode()).hexdigest()
        assert row['version']==original['file_version_key']
        assert row['human_approved'] is row['ktcs_applicable'] is row['review_only'] is False
    assert {r['id'] for r in enabled['catalog'] if r['status']=='review_only'}.isdisjoint(source)

@pytest.mark.parametrize('guard,question,other',[
    ('security_police','청원경찰의 징계 및 수당 기준','일반 직원의 징계 및 수당 기준'),
    ('executive','상임임원의 청렴의무 심의','직원의 청렴의무 심의'),
    ('grade5','5직급 신규채용 규정','직원 신규채용 규정'),
    ('audit_staff','감사인의 보직과 직위','직원의 보직과 직위'),
    ('discipline_request','징계양정 요구에 관한 지침 기준','일반 징계 감경 기준'),
    ('volunteer','회사 봉사활동은 근무로 인정되나요','개인활동은 근무로 인정되나요'),
    ('safety_staff','안전관리자와 보건관리자 배치 기준','직원 배치 기준'),
])
def test_narrow_rules_require_the_corresponding_question_scope(enabled,guard,question,other):
    rows=[r for r in enabled['active'] if r.get('review_origin')=='hr_native_review_20261119' and r['question_scope_guard']==guard]
    assert rows
    assert all(hr_evidence.query_source_allowed(question,r) for r in rows)
    assert all(not hr_evidence.query_source_allowed(other,r) for r in rows)

def test_original_600_and_561_remain_available_with_new_profile_disabled(enabled,monkeypatch):
    assert len(hr_live_data.corpus()[0])==705
    assert len(previous.package()['active'])==600
    monkeypatch.setenv('KLINK_HR_REVIEW_EXPANSION','0')
    assert len(hr_live_data.corpus()[0])==600
    monkeypatch.setenv('KLINK_HR_DOMAIN_CONNECTION','0')
    assert len(hr_live_data.corpus()[0])==561

def test_original_vectors_are_unchanged_and_one_new_source_has_its_own_vector(enabled):
    from server import hr_source_scope
    index=hr_vectors.VectorIndex(hr_live_data.corpus()[0],hr_live_data.CORPUS)
    assert index.source_count==705 and len(index.ids)==len(index.vectors)==719
    windows=previous.rows(hr_source_scope.INPUTS['windows'])
    ids={r['id'] for r in enabled['active']}
    selected=[i for i,w in enumerate(windows) if w['unit_record_id'] in ids]
    original=np.load(hr_vectors.INDEX/'windows.npy',mmap_mode='r',allow_pickle=False)
    assert len(selected)==718 and np.array_equal(index.vectors[:-1],original[selected])
    assert index.ids[-1]=='HF-6c59cff262bbf9907bc4b8be2b24'
    assert abs(float(np.linalg.norm(index.vectors[-1]))-1)<1e-4

def test_full_runtime_summary_includes_the_newly_indexed_source(enabled):
    from server import hr_source_scope
    summary=hr_evidence.summary()
    assert summary['source_count']==705 and summary['review_only_count']==151
    manifest=hr_source_scope.load(hr_live_data.CORPUS)
    row=next(r for r in manifest['units'] if r['id']=='HF-6c59cff262bbf9907bc4b8be2b24')
    assert row['answer_eligible'] and row['structural_verified'] and row['original_eligibility'] is False
    assert hr_source_scope.file_sha(hr_source_scope.MANIFEST)==hr_source_scope.MANIFEST_SHA256

def test_unknown_ids_cannot_be_added_by_the_runtime_scope_overlay(enabled,monkeypatch):
    from server import hr_source_scope
    monkeypatch.setattr(hr_live_data,'allowed_ids',lambda:{r['id'] for r in enabled['active']}|{'invented-source'})
    with pytest.raises(ValueError,match='통합 원문 목록'):hr_source_scope.load(hr_live_data.CORPUS)

def test_still_held_fragments_do_not_reenter_answer_or_review_results(enabled):
    matches=connection.review_search('명예퇴직금')
    held={r['id'] for r in enabled['catalog'] if r['status']=='review_only'}
    assert matches and all(r['id'] in held and r['review_only'] and not r['answer_eligible'] for r in matches)
    assert connection.review_search('명예퇴직금','non_hr')==[]

def test_manifest_tampering_fails_closed(enabled,monkeypatch,tmp_path):
    target=tmp_path/'data';shutil.copytree(connection.DATA,target)
    path=target/'manifest.json';manifest=json.loads(path.read_text(encoding='utf-8'))
    manifest['counts']['active_sources']=706;path.write_text(json.dumps(manifest),encoding='utf-8')
    monkeypatch.setattr(connection,'DATA',target)
    with pytest.raises(ValueError,match='NATIVE_REVIEW_MANIFEST_CHANGED'):connection.package()

def test_hold_is_enforced_even_with_a_cached_corpus(enabled,monkeypatch):
    connection.corpus();monkeypatch.setenv('KLINK_SUPABASE_HOLD','0')
    with pytest.raises(ValueError,match='NATIVE_REVIEW_REQUIRES_HOLD'):connection.corpus()

def test_cache_uses_a_fresh_namespace_without_touching_prior_caches(enabled,monkeypatch,tmp_path):
    monkeypatch.setenv('KLINK_DATA_DIR',str(tmp_path))
    with hr_answer_cache.AnswerCache().connect() as db:db.execute('INSERT INTO frequency VALUES (?,?,?)',('new-native-review',1,0))
    assert (tmp_path/'hr-reviewed-answer-cache-20261119.sqlite3').is_file()
    assert not (tmp_path/'hr-domain-answer-cache-20261119.sqlite3').exists()
    assert not (tmp_path/'hr-answer-cache.sqlite3').exists()

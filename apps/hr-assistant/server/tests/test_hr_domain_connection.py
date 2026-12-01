"""Connection checks use local public sources, with no GPT or new embeddings."""
from collections import Counter
import hashlib,json,shutil
import pytest
from server import hr_domain_connection as connection,hr_live_data,hr_evidence,hr_answer_cache

@pytest.fixture
def enabled(monkeypatch):
    for key,value in {'KLINK_HR_DOMAIN_CONNECTION':'1','KLINK_HR_LIVE_561':'1','KLINK_SUPABASE_HOLD':'1',
                      'KLINK_HR_UNIFIED':'1','KLINK_HR_SOURCE_SCOPE':'expanded',
                      'KLINK_LOCAL_REVIEWED_UNITS':str(hr_live_data.CORPUS)}.items():monkeypatch.setenv(key,value)
    return connection.package()

def test_all_domain_ids_are_accounted_for_without_releasing_holds(enabled):
    catalog=enabled['catalog'];active=enabled['active']
    assert len(catalog)==len({r['id'] for r in catalog})==796
    assert Counter(r['status'] for r in catalog)=={'existing_answer':501,'new_answer':39,'review_only':256}
    assert len(active)==600
    legacy={r['id'] for r in connection.rows(hr_live_data.DATA/'active-sources.jsonl')}
    assert legacy<={r['id'] for r in active}
    assert not {r['id'] for r in active}&{r['id'] for r in catalog if r['status']=='review_only'}

def test_new_articles_keep_exact_text_version_and_unapproved_status(enabled):
    original=hr_live_data.canonical_sources(enabled['new_ids'])
    for row in enabled['active']:
        if row['id'] not in enabled['new_ids']:continue
        assert row['text']==original[row['id']]['text']
        assert hashlib.sha256(row['text'].encode()).hexdigest()==row['sha256']==original[row['id']]['text_sha256']
        assert row['human_approved'] is row['ktcs_applicable'] is row['review_only'] is False
        assert row['version']==original[row['id']]['file_version_key']

def test_live_corpus_uses_new_profile_and_keeps_original_baseline(enabled):
    assert len(hr_live_data.corpus()[0])==600
    assert len(hr_live_data.rows(hr_live_data.DATA/'active-sources.jsonl'))==561

@pytest.mark.parametrize('sid,matching,other',[
 ('HF-e097c3cbd2ebd8feaed745821805','상임임원 근무시간 규정','일반 직원의 근무시간 규정'),
 ('HF-67fd7e799e02e1fe1f8c289181a7','임원의 퇴직급여 기준','직원의 퇴직급여 기준'),
 ('HF-be3f73ba41a54bd0fb5cbb3a3e3b','5직급 대치직군이란','일반 직원 직군이란'),
 ('HF-e91f17de27859bf398365bd80dd8','비정규직 사용자 책임 규정','직원 일반 책임 규정'),
])
def test_specialist_additions_do_not_replace_general_employee_rules(enabled,sid,matching,other):
    row=next(r for r in enabled['active'] if r['id']==sid)
    assert hr_evidence.query_source_allowed(matching,row)
    assert not hr_evidence.query_source_allowed(other,row)

def test_review_search_is_hr_only_and_never_answer_evidence(enabled):
    matches=connection.review_search('총무규정 신원조사')
    assert matches
    allowed={r['id'] for r in enabled['active']}
    for row in matches:
        assert row['id'] not in allowed and row['review_only'] is True and row['answer_eligible'] is False
        assert row['source_mapping_verified'] is True and row['excerpt_only'] is True
    assert connection.review_search('신원조사','non_hr')==[]

def test_all_answer_sources_reuse_verified_existing_windows(enabled):
    from server import hr_source_scope
    windows=connection.rows(hr_source_scope.INPUTS['windows']);allowed={r['id']:r for r in enabled['active']}
    selected=[w for w in windows if w['unit_record_id'] in allowed]
    assert len(selected)==613 and {w['unit_record_id'] for w in selected}==set(allowed)
    for window in selected:
        row=allowed[window['unit_record_id']]
        assert hashlib.sha256(row['text'][window['start']:window['end']].encode()).hexdigest()==window['text_sha256']

def test_changed_manifest_fails_closed_instead_of_loading_legacy(enabled,monkeypatch,tmp_path):
    target=tmp_path/'data';shutil.copytree(connection.DATA,target)
    manifest=json.loads((target/'manifest.json').read_text(encoding='utf-8'));manifest['counts']['active_sources']=601
    (target/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
    monkeypatch.setattr(connection,'DATA',target)
    with pytest.raises(ValueError,match='DOMAIN_MANIFEST_CHANGED'):connection.load(('tampered',))

def test_public_cache_namespace_preserves_the_old_cache(enabled,monkeypatch,tmp_path):
    monkeypatch.setenv('KLINK_DATA_DIR',str(tmp_path))
    cache=hr_answer_cache.AnswerCache()
    with cache.connect() as db:db.execute('INSERT INTO frequency VALUES (?,?,?)',('new-profile',1,0))
    assert (tmp_path/'hr-domain-answer-cache-20261119.sqlite3').is_file()
    assert not (tmp_path/'hr-answer-cache.sqlite3').exists()


def test_hold_is_checked_even_after_the_package_is_cached(enabled,monkeypatch):
    monkeypatch.setenv('KLINK_SUPABASE_HOLD','0')
    with pytest.raises(ValueError,match='DOMAIN_CONNECTION_REQUIRES_HOLD'):connection.package()

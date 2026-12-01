"""Pinned, read-only 561-source live profile. No golden questions or answer caches."""
from collections import Counter
from functools import lru_cache
import hashlib
import json
import os
import re
from pathlib import Path

from .hr_paths import WORKSPACE
DATA = WORKSPACE / 'outputs/klink_hr_ollama_20261111/data'
CORPUS = WORKSPACE / 'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'
MANIFEST_SHA = 'b75f713e891534652ca2c824dfa09b63921883388251b7bb059b2538b9c6bb97'
ACTIVE_SHA = 'af9a916c32f98c284bbe82d815f99873f57fa234c1f04e4067c7036cfbc64115'
BASELINE_SHA = '8fe562b048da362ae3af691d801e601781d01ee807b2abdbe27fd0f4655f857c'
NEW_IDS = frozenset({'HF-16bebd935324b984ffdea497cb8f', 'HF-c6e1eb7ab255ac0224136a37c0b2', 'HF-256139bb4f8135e6fc5a7366bbed'})
SPECIALIZED_SCOPE = {
    'HF-16bebd935324b984ffdea497cb8f': r'청원경찰|경비인력|총무규정.{0,30}제\s*117\s*조',
    'HF-256139bb4f8135e6fc5a7366bbed': r'청원경찰|경비인력|총무규정.{0,30}제\s*111\s*조',
    'HF-c6e1eb7ab255ac0224136a37c0b2': r'내부회계|회계관리',
}


def scope_matches(question,row):
    """Narrow additions cannot replace a general employee leave/training rule."""
    pattern = SPECIALIZED_SCOPE.get(row['id'])
    if pattern is not None and not re.search(pattern, question):return False
    profile=connection_profile()
    return profile is None or profile.scope_matches(question,row)


def connection_profile():
    from . import hr_domain_connection,hr_review_expansion
    if hr_review_expansion.enabled():return hr_review_expansion
    return hr_domain_connection if hr_domain_connection.enabled() else None


def enabled():
    return os.getenv('KLINK_HR_LIVE_561') == '1'


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def canonical_sources(allowed):
    """Stream the large preserved corpus; retain only the active source bodies."""
    result = {}
    with CORPUS.open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():continue
            row = json.loads(line)
            if row['id'] in allowed:
                if row['id'] in result:raise ValueError('LIVE_CANONICAL_ID_DUPLICATE')
                result[row['id']] = row
    return result


def fingerprint():
    profile=connection_profile()
    if profile is not None:return profile.fingerprint()
    paths = [DATA / 'manifest.json', CORPUS]
    manifest = json.loads(paths[0].read_text(encoding='utf-8'))
    for name in manifest.get('package_files', {}):
        path = (DATA / name).resolve()
        if Path(name).name != name or not path.is_relative_to(DATA.resolve()):
            raise ValueError('LIVE_SOURCE_PACKAGE_PATH_INVALID')
        paths.append(path)
    # Revalidate all identities if any protected file changes; never silently reload a new profile.
    return tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in paths)


@lru_cache(maxsize=1)
def _load(stamps):
    from . import hr_evidence
    if sha(DATA / 'manifest.json') != MANIFEST_SHA:
        raise ValueError('LIVE_SOURCE_MANIFEST_CHANGED')
    manifest = json.loads((DATA / 'manifest.json').read_text(encoding='utf-8'))
    counts = manifest['counts']
    if (manifest.get('company') != 'KEPCO' or manifest.get('prior_data_manifest_sha256') != BASELINE_SHA
            or counts.get('human_approved') is not False or counts.get('ktcs_applicable') is not False
            or counts.get('source_currentness_verified') is not False or counts.get('supabase_ingestion') != 'HOLD'
            or counts.get('active_sources') != 561 or counts.get('new_active_sources') != 3):
        raise ValueError('LIVE_SOURCE_SCOPE_INVALID')
    for name, expected in manifest['package_files'].items():
        if sha(DATA / name) != expected:
            raise ValueError('LIVE_SOURCE_PACKAGE_CHANGED')
    if manifest['package_files'].get('active-sources.jsonl') != ACTIVE_SHA:
        raise ValueError('LIVE_ACTIVE_SOURCES_CHANGED')
    active = rows(DATA / 'active-sources.jsonl')
    allowed = {row['id'] for row in active}
    if len(active) != 561 or len(allowed) != 561:
        raise ValueError('LIVE_SOURCE_COUNT_INVALID')
    canonical = canonical_sources(allowed)
    newly_active = {row['id'] for row in rows(DATA / 'newly-active-sources.jsonl')}
    if newly_active != NEW_IDS or not NEW_IDS <= allowed:
        raise ValueError('LIVE_SOURCE_ADDITIONS_INVALID')
    held = {row['id'] for row in rows(DATA / 'baseline-structure-holds.jsonl')}
    if len(held) != 1 or allowed & held:
        raise ValueError('LIVE_HELD_SOURCE_LEAK')
    for row in active:
        original = canonical.get(row['id'], {})
        if (hashlib.sha256(row['text'].encode()).hexdigest() != row.get('sha256')
                or row.get('sha256') != original.get('text_sha256')
                or row.get('text') != original.get('text')
                or row.get('source_file_sha256') != original.get('source_file_sha256')
                or row.get('version') != original.get('file_version_key')
                or row.get('company') != 'KEPCO' or row.get('human_approved') is not False
                or row.get('ktcs_applicable') is not False or row.get('answer_eligible') is not True
                or row.get('review_only') is not False or row.get('source_scope_reviewed') is not True
                or hr_evidence.PRIVATE.search(row['text'])):
            raise ValueError('LIVE_SOURCE_IDENTITY_OR_GATE_INVALID')
        for span in row.get('source_spans', []):
            if not (0 <= span['start'] < span['end'] <= len(row['text']) and row['text'][span['start']:span['end']] == span['text']):
                raise ValueError('LIVE_SOURCE_SPAN_INVALID')
        row.update(source_scope='expanded', unified_source_scope=True, source_mapping_verified=True)
        if not row.get('employee_scope'):
            row['employee_scope'] = '적용 대상 확인 필요: 원문 범위를 확인하고 일반 직원으로 확대하지 않음'
    return enrich_sources(active)


def enrich_sources(active):
    from . import hr_evidence
    # Never attach ranking/context changes to the frozen package records.
    active=[dict(row) for row in active]
    # Preserve the frozen package; enrich only the context of six already
    # allowed bodies whose original standard-form boundary was rechecked.
    from . import hr_template_context
    active = [hr_template_context.annotate(row) for row in active]
    versions = {}
    for row in active:
        versions.setdefault(hr_evidence.title_key(row['title']), {})[row['version']] = row['title']
    links = hr_evidence.reference_links(active)
    lookup = {row['id']: row for row in active}
    for row in active:
        row['version_options'] = [dict(version=key, title=title) for key, title in sorted(versions[hr_evidence.title_key(row['title'])].items())]
        row['referenced_source_ids'] = sorted(links[row['id']])
    counters = [Counter(hr_evidence.tokens(row['title'] + ' ' + row['section']) * 3 + hr_evidence.tokens(row['text'])
                + hr_evidence.tokens(' '.join(hr_evidence.section_heading(lookup[rid]['section']) for rid in links[row['id']]))) for row in active]
    return active, counters, Counter(token for counter in counters for token in counter), [sum(counter.values()) for counter in counters], 0


def corpus():
    if not enabled() or os.getenv('KLINK_SUPABASE_HOLD') != '1':
        raise ValueError('LIVE_PROFILE_REQUIRES_EXPLICIT_HOLD')
    profile=connection_profile()
    if profile is not None:return profile.corpus()
    return _load(fingerprint())


def verified_active_sources():
    if not enabled() or os.getenv('KLINK_SUPABASE_HOLD') != '1':
        raise ValueError('LIVE_PROFILE_REQUIRES_EXPLICIT_HOLD')
    profile = connection_profile()
    if profile is not None:
        return profile.package()['active']
    return _load(fingerprint())[0]


def allowed_ids():
    return {row['id'] for row in corpus()[0]}

"""Group applications by the next document review task for one approved notice."""
import json

from fastapi import HTTPException

from . import hr_recruitment_document_review as review
from . import hr_recruitment_qualification as qualification
from . import hr_work_store as store


METHOD = 'receipt_and_readability_v1'
QUEUE_ORDER = {
    'record_check': 0,
    'assignment_check': 1,
    'missing_documents': 2,
    'reading_check': 3,
    'criteria_check': 4,
    'ready_for_review': 5,
}


def latest_review_status(conn, application):
    row = conn.execute(
        '''SELECT input_fingerprint, reviewed_at, result FROM hr_recruitment_assessment
           WHERE application_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1''',
        (application['application_id'],),
    ).fetchone()
    if not row:
        return 'not_started'
    try:
        use_model = json.loads(row['result'])['use_model']
        if not isinstance(use_model, bool) or review.fingerprint(application, use_model) != row['input_fingerprint']:
            return 'stale'
    except (ValueError, TypeError, KeyError):
        return 'stale'
    return 'reviewed' if row['reviewed_at'] else 'pending'


def triage_row(conn, row, criteria, rules, groups, weight_plan):
    identity_fields = dict(application_id=row['id'], candidate_reference=row['candidate_reference'])
    try:
        application = review.application_inputs(conn, row, criteria)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        # An inconsistent record stays visible, but receives no score or evidence labels.
        return dict(**identity_fields, queue='record_check', readiness_score=None, document_checks=[],
                    criterion_checks=[], qualification=None, review_status=None, issue=error.detail)

    document_checks = [dict(requirement_id=item['requirement_id'], state=item['state'])
                       for item in review.check_documents(application)]
    fit = qualification.report(application, rules, weight_plan)
    states = {item['rule_id']: item['state'] for item in fit['checks']}
    criterion_checks = []
    for item in criteria['requirements']:
        criterion_id = item['criterion_id']
        checks = [states[rule_id] for rule_id in groups.get(criterion_id, ())]
        state = ('needs_review' if not checks or 'needs_review' in checks else
                 'contradicted' if 'contradicted' in checks else 'supported')
        criterion_checks.append(dict(criterion_id=criterion_id, state=state))
    received = sum(item['state'] != 'missing' for item in document_checks)
    readable = sum(item['state'] == 'received' for item in document_checks)
    required = len(document_checks)
    score = 100 * (received + readable) // (2 * required) if required else None

    if application['unassigned_documents']:
        queue, score = 'assignment_check', None
    elif received < required:
        queue = 'missing_documents'
    elif readable < required:
        queue = 'reading_check'
    elif any(item['state'] != 'supported' for item in criterion_checks):
        queue = 'criteria_check'
    else:
        queue = 'ready_for_review'
    return dict(**identity_fields, queue=queue, readiness_score=score, document_checks=document_checks, qualification=fit,
                criterion_checks=criterion_checks, review_status=latest_review_status(conn, application), issue=None,
                receipt=application['receipt'], unassigned_documents=application['unassigned_documents'])


def list_applications(identity, notice_id, revision, expected_sha):
    with store.connection() as conn:
        review.ensure_schema(conn)
        conn.execute(qualification.WEIGHT_SCHEMA)
        if not conn.in_transaction:
            conn.execute('BEGIN')
        criteria = review.criteria(conn, identity, notice_id, revision)
        if criteria['criteria_sha256'] != expected_sha or not criteria['documents_confirmed']:
            raise HTTPException(409, '확정된 필수서류가 있는 승인 공고 버전을 다시 선택해 주세요.')
        rules, groups = qualification.requirements(criteria)
        weight_plan = qualification.weight_plan(conn, criteria, rules)

        applications = conn.execute(
            '''SELECT id, criteria_sha256, notice_id, notice_revision, candidate_reference
               FROM hr_recruitment_application
               WHERE owner=? AND tenant=? AND notice_id=? AND notice_revision=?''',
            (identity['id'], identity['tenant_id'], notice_id, revision),
        )
        rows = [triage_row(conn, row, criteria, rules, groups, weight_plan) for row in applications]
    rows.sort(key=lambda row: (QUEUE_ORDER[row['queue']], row['candidate_reference'].casefold(), row['application_id']))
    return dict(kind='recruitment_triage', criteria=criteria, rows=rows, scoring_method=METHOD,
                qualification_method=qualification.METHOD, qualification_rules=[rule.basis() for rule in rules],
                qualification_weights=weight_plan,
                checked_at=store.timestamp(), automatic_decision=False, synthetic=True,
                access_scope='assigned_recruitment_only')

"""Recheck retrieved evidence against the current, pinned source allowlist.

This verifies source identity and eligibility, not answer meaning or approval.
Keep a detached snapshot so a later corpus reload cannot alter model evidence.
"""
from copy import deepcopy
import hashlib
import re

from . import hr_evidence, hr_trace


class SourceUnavailable(ValueError):
    pass


@hr_trace.timed("evidence_check")
def verify(question: str, selected: list[dict]) -> list[dict]:
    """Return canonical snapshots; reject invented or stale retrieval metadata."""
    try:
        if not isinstance(selected, list) or not 1 <= len(selected) <= 5:
            raise SourceUnavailable('SOURCE_SELECTION_INVALID')
        current = hr_evidence.corpus()[0]
        allowed = {row['id']: row for row in current}
        if len(allowed) != len(current):
            raise SourceUnavailable('SOURCE_ALLOWLIST_DUPLICATE')
        seen, verified = set(), []
        for candidate in selected:
            if not isinstance(candidate, dict):
                raise SourceUnavailable('SOURCE_SELECTION_INVALID')
            sid = candidate.get('id')
            if not isinstance(sid, str) or sid in seen or sid not in allowed:
                raise SourceUnavailable('SOURCE_ID_NOT_ALLOWED_OR_DUPLICATE')
            seen.add(sid)
            row = allowed[sid]
            # Retrieval may attach only its ranking score. All evidence fields,
            # including heading, version, original spans and scope, stay canonical.
            if {k: v for k, v in candidate.items() if k != 'score'} != row:
                raise SourceUnavailable('SOURCE_IDENTITY_CHANGED')
            if (row.get('company') != 'KEPCO' or row.get('human_approved') is not False
                    or row.get('ktcs_applicable') is not False or row.get('answer_eligible') is not True
                    or row.get('review_only') is not False or row.get('source_mapping_verified') is not True
                    or not isinstance(row.get('text'), str) or not row['text']
                    or not isinstance(row.get('version'), str) or not row['version']
                    or not re.fullmatch(r'[a-f0-9]{64}', row.get('source_file_sha256', ''))
                    or hashlib.sha256(row['text'].encode()).hexdigest() != row.get('sha256')
                    or not hr_evidence.query_source_allowed(question, row)):
                raise SourceUnavailable('SOURCE_SCOPE_OR_HASH_INVALID')
            snapshot = deepcopy(row)
            if 'score' in candidate:
                snapshot['score'] = candidate['score']
            verified.append(snapshot)
        return verified
    except SourceUnavailable:
        raise
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SourceUnavailable('SOURCE_ALLOWLIST_UNAVAILABLE') from error

"""Identity-bound context for an existing KEPCO standard contract form.

Six existing active bodies map exactly inside normalized K-163-A01 offsets
[65506, 69617), headed '별표 3-2 / 근로계약서 표준 양식 / 제10조 관련'.
The original HWP SHA and mapped text offsets were rechecked on 2026-11-16.
This is a metadata correction, not source promotion or human approval.
"""
import re

FILE_SHA = '2ba6dff94902c6a0119e55eb7b2cb8c4a0cae8f01129c21afb32c5ba6045c705'
VERSION = 'kepco-standard-contract-context-20261116-v1'
TEXT_HASHES = {
    'HF-4eda379aa8da701af781ad478c4d': '74cd94ad91d4a423cb43c7e78e72c5f8f706e16282034febf15b9ed70ea24f09',
    'HF-164f249f4938ef76f006c6b379fd': 'a18ae05476ca264cba912c106dbc0ed89888605e3252d818ce850561470f9d2a',
    'HF-7c4fd369cad8e71f8de03dc9e991': 'f2083b5c6f10f011233212706daafe598ff2800919692ae4620e85eac7453cae',
    'HF-b1f16ba6b37d4849a340b63fe085': '9590f8a411e14dc50aaac33088fe742e49e456d904473dc54ea4d77e06bc0f95',
    'HF-c0afde8b8eb022a68ac833d55f92': '3fb9e0222215b1d350c513b0ed491f72db7eab9cd13ca09deb2a49326605d508',
    'HF-5c390853de6b8856d5d1b4331b19': '1f84b74ebc88d9dbab887e2039f586d5b2df7ec64c64b361884f1e48f6d2222c',
}
CONTEXT = ('인사관리규정 별표 3-2 근로계약서 표준 양식(제10조 관련)에 속한 계약 조항입니다. '
           '양식의 문구를 모든 직원의 일반 규정으로 확대하지 않습니다.')


def annotate(row):
    """Keep the source identity/body/gates; reject stale metadata annotations."""
    expected = TEXT_HASHES.get(row['id'])
    if expected is None:
        return row
    if (row.get('sha256') != expected or row.get('source_file_sha256') != FILE_SHA
            or row.get('version') != 'K-163-A01:' + FILE_SHA):
        raise ValueError('CONTRACT_CONTEXT_SOURCE_IDENTITY_CHANGED')
    return {**row, 'source_role': 'contract_template', 'source_context': CONTEXT,
            'source_context_version': VERSION}


def without_form_identifier(text, row):
    """A verified form number identifies a source, not a wage/period amount.

    Remove only the literal form label for the six identity-pinned bodies.
    All other numbers, including amounts sharing those digits, stay checked.
    """
    if (row.get('id') not in TEXT_HASHES or row.get('source_role') != 'contract_template'
            or row.get('source_context_version') != VERSION):
        return text
    annotate(row)  # A changed body/file/version cannot inherit this allowance.
    return re.sub(r'별표\s*3\s*-\s*2', '해당 표준 양식', text)

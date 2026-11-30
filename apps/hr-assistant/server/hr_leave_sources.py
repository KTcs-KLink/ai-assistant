"""Evidence used by leave applications. Only the active, verified reference corpus supplies rules."""
import re
from dataclasses import dataclass

from . import hr_evidence, hr_source_verification


ARTICLES = {'병가': 'HF-e8a98aa6c73d32ca427c18551e4e', '공가': 'HF-24c91794dfadb5493f702743452a'}


def article(kind, question=''):
    sid = ARTICLES.get(kind)
    if sid:
        try:
            row = hr_evidence.source(sid)
            if row:
                return hr_source_verification.verify(question or kind, [row])[0]
        except (hr_source_verification.SourceUnavailable, OSError, ValueError):
            return None
    return None


def citation(row):
    return dict(title=row['section'], path='/api/benefits/hr/sources/'+row['id'])


@dataclass(frozen=True)
class SickRule:
    annual_limit: int
    continuous_days: int
    evidence_from: int


def sick_rule(row):
    if not row:
        return None
    text = re.sub(r'\s+', '', row['text'])
    limit = re.search(r'병가\(일반적질병또는부상\)[:：]연(\d+)일', text)
    continuous = re.search(r'공휴일과토요일은휴가일수에서제외한다.*?기간이(\d+)일이상계속되는경우에는공휴일,대체공휴일및토요일은휴가일수에산입',text)
    evidence = re.search(r'연간누계(\d+)일까지.{0,45}없어도사용할수있으나,(\d+)일째되는시점부터', text)
    if not (limit and continuous and evidence and int(evidence[2]) == int(evidence[1])+1
            and '연차유급휴가계산기간에따른다' in text and '최초제출한진단서로갈음' in text):
        return None
    return SickRule(int(limit[1]), int(continuous[1]), int(evidence[2]))

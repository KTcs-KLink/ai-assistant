"""Question-focused public FAQ prose, pinned to the exact checked source text.

These four reviewed-in-code summaries need no runtime generation. A source
change disables the seed and returns the question to the ordinary RAG path.
Full source bodies remain in evidence; answer text is deliberately separate.
"""
from copy import deepcopy
import re

METHOD='CURATED_FAQ_NATURAL_LANGUAGE'
VALIDATION='CURATED_FAQ_NATURAL_LANGUAGE_SOURCE_CHECKED'
ANSWERS={
 'payday':dict(source_id='HF-494011cc5429922fc8d467d27746',
   sha256='a6be7f2af43b954f1349b3a81411cb04059fddf1774bfc367ca112f32f898949',
   paragraphs=['급여는 매월 25일에 지급됩니다. 지급일이 토요일이나 휴일이면 그 전날 지급합니다.']),
 'sick_evidence':dict(source_id='HF-e8a98aa6c73d32ca427c18551e4e',
   sha256='0ad5e72c524f469faddf0f9a2c08ea5e9a6e6d341e35c07e698a235a9d33cddc',
   paragraphs=[
     '병가는 연간 누계 7일째부터 증빙자료를 제출해야 합니다. 의료법 제17조에 따라 교부된 진단서 또는 의료비 영수증 등의 자료가 해당하며, 연간 누계 6일까지는 증빙자료 없이 사용할 수 있습니다.',
     '같은 사유의 병가는 처음 제출한 진단서로 갈음할 수 있습니다. 증빙자료를 제출하지 못하면 해당 병가일수는 연차에서 차감되며, 남은 연차가 없으면 그 일수만큼 급여가 감액될 수 있습니다.']),
 'work_break':dict(source_id='HF-bb7639e356502171f5c669832d3e',
   sha256='55cb8a3662c4b3d27d850b074fd8792f7d14b53cf4bd1da4d244e64462cee2e8',
   paragraphs=[
     '네. 업무 사정에 따라 휴게시간을 다르게 정해 운영할 수 있습니다.',
     '통상근무자의 휴게시간은 원칙적으로 낮 12시부터 오후 1시까지이며, 특수근무자의 휴게시간도 업무 사정에 따라 달리 운영할 수 있습니다.']),
 'leave_permission':dict(source_id='HF-2a0c3b321d98b0d1cceaf889b70a',
   sha256='0983e6393316cbc6f35515952a273aad7c64b7e70645a59e9319bb333ba5deaf',
   paragraphs=['네. 취업규칙 제29조부터 제30조의3까지에 따른 휴가는 사용하기 전에 미리 허가를 받아야 합니다.']),
}


def draft(faq_id,row):
    spec=ANSWERS.get(faq_id)
    if not spec or row.get('id')!=spec['source_id'] or row.get('sha256')!=spec['sha256']:
        return None
    quotes=[row['text'] for _ in spec['paragraphs']]
    if faq_id=='sick_evidence':
        # Keep only the question's clauses in the citations, while leaving the
        # complete approved article available under source evidence.
        fifth=re.search(r'⑤[\s\S]*?(?=⑥)',row['text'])
        sixth=re.search(r'⑥[\s\S]*?(?=\[본조신설|$)',row['text'])
        if not fifth or not sixth:return None
        quotes=[fifth.group().strip(),fifth.group().strip()+'\n'+sixth.group().strip()]
    paragraphs=[dict(text=text,citations=[dict(source_id=row['id'],quote=quote)])
                for text,quote in zip(spec['paragraphs'],quotes)]
    return dict(company='KEPCO',human_approved=False,ktcs_applicable=False,employee_data_sent=False,
        status='answered',paragraphs=deepcopy(paragraphs),missing_information=[],sources=[row],
        validation=VALIDATION,answer_method=METHOD)

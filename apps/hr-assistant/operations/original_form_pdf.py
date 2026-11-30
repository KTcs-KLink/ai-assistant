"""Write into verified public form cells. Coordinates use the publisher's top-left origin."""
from io import BytesIO
import re

from fastapi import HTTPException
from pypdf import PdfReader, PdfWriter

from server.hr_public_forms import public_file
from .business_pdf import PublicFormOverlay, fit
from .business_catalog import form_fields
from .business_tables import line_items


def candidate(sheet, v, person):
    docs = ('응시원서','자기소개서','직무수행계획서','개인정보 제공 동의서','자격요건 검증','공정채용 확인서',
            '취업제한','가족 채용','무도 단증','자동차운전면허증','주민등록초본','국가유공자','사무관리','반환 청구서')
    checks = v.get('checks','').replace(' ','')
    names = [doc.replace(' ','') for doc in docs]
    occurrences = list(re.finditer('|'.join(map(re.escape,names)),checks))
    fragments = {name:[] for name in names}
    for i, found in enumerate(occurrences):
        end = occurrences[i+1].start() if i+1<len(occurrences) else len(checks)
        fragments[found[0]].append(checks[found.end():end])
    for i, doc in enumerate(docs):
        matches = fragments[doc.replace(' ','')]
        statuses = set()
        for s in matches:
            if re.search('누락|미제출|미첨부|제출안|제출하지|제출대기|제출예정|미확인',s):
                statuses.add('미확인' if re.search('미확인|예정|대기',s) else '미제출')
            elif re.search('제출|완료|첨부',s):
                statuses.add('제출')
        if len(statuses)==1:
            y = 263 + 22.5*i
            sheet(0,(439,y,516,y+17),statuses.pop())
    if v.get('candidate'):
        sheet(0,(45,184,519,203),'지원자 번호  '+v['candidate'])


def evaluation(sheet, v, person):
    sheet(0,(147,131,510,151),v.get('period'),hide=True)
    sheet(0,(189,154,245,173),person['name'],size=7)
    sheet(0,(333,155,511,173),' '.join(filter(None,(person['department'],person['role']))))
    sheet(0,(167,298,502,366),v.get('detail'))
    sheet(1,(337,122,500,289),'\n'.join(x for x in (v.get('goals'), v.get('plan')) if x))


def insurance(sheet, v, person):
    if '취득' in v.get('event',''):
        sheet(0,(75,329,155,345),person['name'])
        sheet(0,(327,330,373,364),v.get('day'),size=7)
    else:
        sheet(0,(84,318,119,348),person['name'],size=7)
        sheet(0,(269,318,323,347),v.get('day'),size=7)


def training(sheet, v, person):
    for box, text in [((195,224,507,246), person['name']), ((195,297,509,318), v.get('program')),
                      ((194,325,508,417),v.get('reason')), ((195,423,507,444), v.get('day'))]:
        sheet(0,box,text)


def items(key, values):
    schema = next(f for f in form_fields(key) if f['key']=='items')
    rows, amounts, total = line_items(schema,values.get('items',''))
    return [(row, amount if row.get('quantity') and row.get('unit_price') else None)
            for row,amount in zip(rows,amounts)]


def travel(sheet, v, person):
    sheet(0,(156,177,266,199),person['department'])
    sheet(0,(487,177,560,199),person['name'])
    sheet(0,(325,177,408,199),person['role'])
    period = ' ~ '.join(filter(None,(v.get('start'),v.get('end'))))
    sheet(0,(224,211,560,233),period,hide=True)
    sheet(0,(224,239,560,260),v.get('destination'))
    rows = items('travel_expense',v) if 'items' in v else []
    fares = [(row['item'], amt) for row,amt in rows if re.search(r'철도|KTX|SRT|열차|버스|택시|기차|교통|운임',row['item'],re.I)]
    for i,(kind,amt) in enumerate(fares[:4]):
        y = 361 + 28*i
        sheet(0,(222,y,287,y+22),kind)
        if amt is not None:
            sheet(0,(498,y,562,y+22),f'{amt:,}')
    lodging = [amt for row,amt in rows if '숙박' in row['item'] and amt is not None]
    if lodging:
        sheet(0,(360,280,423,319),f'{sum(lodging):,}')
    supplementary = []
    for k,label in [('trip','출장 번호'),('amount','신청 총액(원)'),('detail','명세'),('purpose','출장 업무')]:
        if v.get(k): supplementary.append(label+' '+v[k])
    sheet(0,(86,653,562,681),' · '.join(supplementary))
    sheet(0,(261,540,563,567),v.get('evidence') or v.get('evidence_note'))


def purchase(sheet, v, person):
    if person['name']: sheet(0,(70,588,320,609),'작성자  '+person['name'])
    sheet(0,(121,138,250,159),v.get('purpose'))
    sheet(0,(128,161,250,176),v.get('department'),size=8)
    sheet(0,(228,610,365,636),v.get('request_date'),hide=True)
    for i,(row,amount) in enumerate(items('purchase',v)[:8]):
        y = 455 + i*15.9
        for left,right,key in [(130,181,'item'),(185,250,'specification'),(297,347,'quantity'),(352,414,'unit_price')]:
            sheet(0,(left,y,right,y+14),row.get(key),size=7)
        if amount is not None: sheet(0,(418,y,477,y+14),f'{amount:,}',size=7)


def expense(sheet, v, person):
    if person['name']: sheet(0,(353,65,534,84),'작성자  '+person['name'])
    for box,text in [((141,211,532,232),v.get('purpose')),((140,240,215,266),v.get('department')),
                     ((211,408,340,428),v.get('payee')),((224,549,341,568),v.get('payment_method')),
                     ((223,570,341,589),v.get('evidence_note'))]:
        sheet(0,box,text)
    rows = items('expense',v)
    sheet(0,(157,362,533,382),', '.join(row['item'] for row,_ in rows))
    if rows and all(amt is not None for _,amt in rows):
        sheet(0,(165,335,439,358),f'금 {sum(amt for _,amt in rows):,} 원',hide=True)


def certificate(sheet, v, person):
    sheet(0,(171,173,511,193),v.get('person') or person['name'])
    sheet(0,(240,347,516,369),v.get('purpose'))
    sheet(0,(493,419,526,440),v.get('copies'))
    if v.get('certificate_kind') in {'경력','재직'}:
        where = (402,641,465,660) if v['certificate_kind']=='경력' else (270,660,332,679)
        sheet.circle(0,where)


def cooperation(sheet, v, person):
    sheet(0,(359,349,474,365),' '.join(filter(None,(person['department'],person['name']))))
    sheet(0,(434,212,479,235),v.get('due_date'),size=7)
    sheet(0,(199,260,471,295),v.get('deliverable') or v.get('request'))
    sheet(0,(200,329,341,363),v.get('recipient_department'))
    body = '\n'.join(label+' '+v[k] for k,label in [('request','요청'),('reason','배경'),('deliverable','결과물'),('contact','담당')] if v.get(k))
    sheet(0,(126,406,468,492),body)


def withholding(sheet, v, person):
    sheet(0,(208,230,523,249),person['name'])
    supplied = ' · '.join(label+' '+v[k] for k,label in [('year','귀속연도'),('purpose','사용 목적')] if v.get(k))
    sheet(0,(64,620,530,646),supplied)


PROJECTORS = {
    'candidate_submissions':candidate,'staff_self_evaluation':evaluation,'insurance_acquisition':insurance,
    'insurance_loss':insurance,'training_open_course':training,'domestic_travel_expense':travel,
    'purchase_requisition':purchase,'expense_resolution':expense,'employee_certificate_request':certificate,
    'cooperation_letter':cooperation,'withholding_request':withholding,
}


class Sheets:
    def __init__(self, writer):
        self.writer = writer
        self.overlays = {}

    def overlay(self,page):
        if page not in self.overlays:
            self.overlays[page] = PublicFormOverlay(self.writer.pages[page])
        return self.overlays[page]

    def __call__(self,page,box,text,size=9,hide=False):
        if not text:
            return
        overlay = self.overlay(page)
        if hide:
            overlay.hide_hint(box)
        try:
            fit(overlay,box,text,size)
        except HTTPException as error:
            if error.status_code!=422: raise
            fit(overlay,box,'별첨',6)

    def circle(self,page,box):
        overlay = self.overlay(page)
        x,y,r,b=box
        overlay.canvas.ellipse(x,overlay.height-b,r,overlay.height-y)


def render(source, values, person, annex):
    _, raw = public_file(source)
    writer = PdfWriter(clone_from=PdfReader(BytesIO(raw)))
    sheets = Sheets(writer)
    PROJECTORS[source](sheets,values,person)
    for overlay in sheets.overlays.values():
        overlay.finish()
    writer.append(PdfReader(BytesIO(annex)))
    out = BytesIO()
    writer.write(out)
    return out.getvalue()

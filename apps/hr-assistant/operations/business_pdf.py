"""Fill retained public PDFs and append application and approval details."""
from __future__ import annotations

import hashlib
import io
import json
from xml.sax.saxutils import escape

from fastapi import HTTPException
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from server import hr_public_forms

from .business_catalog import ACTORS, DATA, PUBLIC_LIBRARY_PDFS, can_fill_original, form_fields, source, template
from .pdf_runtime import korean_font
from .business_tables import line_items

STATES={"draft":"임시저장","pending":"결재 진행","approved":"로컬 시연 승인 완료","returned":"반려·보완","withdrawn":"회수","published":"보고 제출 완료"}


def summary(doc):
    font=korean_font()
    buffer=io.BytesIO()
    pdf=SimpleDocTemplate(buffer,pagesize=(595,841),leftMargin=44,rightMargin=44,topMargin=45,bottomMargin=45,
                          title="별첨 작성·결재 내역",author="K:LINK")
    normal=ParagraphStyle("normal",fontName=font,fontSize=9,leading=15,wordWrap="CJK",spaceAfter=6)
    title=ParagraphStyle("title",parent=normal,fontSize=21,leading=28,spaceAfter=15)
    small=ParagraphStyle("small",parent=normal,fontSize=7,leading=11,textColor=colors.HexColor("#676767"))
    field_label=ParagraphStyle("field_label",parent=small,keepWithNext=True)
    heading=ParagraphStyle('section',parent=normal,fontSize=11,spaceBefore=9,keepWithNext=True)
    def p(text,style=normal):return Paragraph(escape(str(text)).replace("\n","<br/>"),style)
    story=[p("K:LINK  /  업무보고·전자결재",small),p(doc["title"]+" · 별첨 작성·결재 내역",title),
           p("로컬 시연용 · 실제 KTCS 신청/승인 효력 없음"),
           p("상태: "+STATES.get(doc["status"],doc["status"])+"  |  문서: "+doc.get("id","미저장 미리보기"),small)]
    key = doc['template_id']
    public = hr_public_forms.public_form('library', key)
    adapted = public and public['kind'] == 'adapted'
    if adapted:
        story.extend([p('공개 원본 · '+public['title'],small),p(public['links'][0]['href'],small)])
    else:
        story.extend([p(doc["source"]["source_version"],small),p(doc["source"]["source_url"],small),
                      p("공개 원본의 표·항목·비고를 보존한 기입본입니다. 서명·날인은 생성하지 않습니다.",small)])
    if public and not adapted:
        story.extend([p('작성 참고 · '+public['title'],small),p(public['links'][0]['href'],small)])
    story.append(Spacer(1,12))
    section=None
    for field in form_fields(key) if adapted else template(key)['fields']:
        value=doc["fields"].get(field["key"],"")
        if adapted and value and section!=field['section']:
            section=field['section']
            story.append(p(section,heading))
        if field['type']=='line_items':
            entries,amounts,total=line_items(field,value)
            rows=[[p(column['label'],small) for column in field['columns']]+[p('금액(원)',small)]]
            for entry,amount in zip(entries,amounts):
                rows.append([p(entry[column['key']],small) for column in field['columns']]+[p(f'{amount:,}' if isinstance(amount,int) else '',small)])
            if len(rows)==1:rows.append([p('',small) for _ in rows[0]])
            widths=[230,60,100,110] if len(rows[0])==4 else [125,110,65,95,105]
            grid=Table(rows,colWidths=widths,repeatRows=1,hAlign='LEFT')
            grid.setStyle(TableStyle([('GRID',(0,0),(-1,-1),.4,colors.HexColor('#dddddd')),('VALIGN',(0,0),(-1,-1),'TOP'),
                                      ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#f6f6f7')),('TOPPADDING',(0,0),(-1,-1),7)]))
            story.extend([p(field['label'],field_label),grid,Spacer(1,8),
                          p(f'합계(입력한 수량 × 단가): {total:,} 원'),
                          p('세금·지급 한도·정산 가능 여부를 자동 결정하지 않습니다. 회사 기준은 담당자 확인이 필요합니다.',small),Spacer(1,12)])
            continue
        if not value:continue
        story.extend([p(field["label"],field_label),p(value),Spacer(1,5)])
    if doc.get("reviewers"):
        story.append(p("결재 이력 (가상 계정)"))
        rows=[[p("순서",small),p("결재자",small),p("처리",small)]]
        for index,actor in enumerate(doc["reviewers"]):
            decision=next((x for x in doc.get("approvals",[]) if x["step"]==index),None)
            label=("승인" if decision["action"]=="approve" else "반려") if decision else "대기"
            rows.append([p(index+1),p(ACTORS[actor]["name"]+" · "+ACTORS[actor]["title"]),p(label+(" / "+decision["note"] if decision and decision["note"] else ""))])
        table=Table(rows,colWidths=[35,170,302]);table.setStyle(TableStyle([
            ("GRID",(0,0),(-1,-1),.4,colors.HexColor("#dddddd")),("VALIGN",(0,0),(-1,-1),"TOP"),
            ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#f6f6f7")),("TOPPADDING",(0,0),(-1,-1),7)]));story.extend([table,Spacer(1,12)])
    for item in doc.get("attachments",[]):story.append(p("첨부: "+item["name"]+" · SHA256 "+item["sha256"],small))
    for version in doc.get("submitted_versions",[]):story.append(p("제출 당시 버전 "+str(version["revision"])+" · "+version["at"],small))
    digest=hashlib.sha256(json.dumps(doc["fields"],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    story.extend([Spacer(1,10),p("입력내용 SHA256: "+digest,small),p("데이터 구분: 공개 참고 서식 / 가상 직원·시연 결재. 데이터베이스 적재 HOLD.",small)])
    def footer(canvas,_):
        canvas.setFont(font,7);canvas.setFillColor(colors.HexColor("#7b7b7b"));canvas.drawString(44,26,"K:LINK 로컬 시연 · "+str(canvas.getPageNumber()))
    pdf.build(story,onFirstPage=footer,onLaterPages=footer)
    return buffer.getvalue()


class PublicFormOverlay:
    """Write only into retained, hash-verified blank statutory forms.

    A white patch hides preprinted placeholder hints; it is NOT secure redaction
    and must never be used to remove personal data from uploaded documents.
    """
    def __init__(self,page):
        self.page=page
        self.height=float(page.mediabox.height)
        self.buffer=io.BytesIO()
        self.font=korean_font()
        self.canvas=Canvas(self.buffer,pagesize=(float(page.mediabox.width),self.height),pageCompression=1)

    def hide_hint(self,rect):
        x0,y0,x1,y1=rect
        self.canvas.saveState()
        self.canvas.setFillColor(colors.white)
        self.canvas.rect(x0,self.height-y1,x1-x0,y1-y0,stroke=0,fill=1)
        self.canvas.restoreState()

    def finish(self):
        self.canvas.save()
        self.page.merge_page(PdfReader(io.BytesIO(self.buffer.getvalue())).pages[0])


def fit(page,rect,text,size=8):
    if not text:return
    x0,y0,x1,y1=rect
    for font_size in sorted({max(5.5,size),max(5.5,size-1),max(5.5,size-2),5.5},reverse=True):
        style=ParagraphStyle("cell",fontName=page.font,fontSize=font_size,leading=font_size*1.3,wordWrap="CJK")
        paragraph=Paragraph(escape(str(text)).replace("\n","<br/>"),style)
        width,height=paragraph.wrap(x1-x0,y1-y0)
        if height<=y1-y0:
            paragraph.drawOn(page.canvas,x0,page.height-y0-height)
            return
    raise HTTPException(422,"원본 서식 칸에 들어가지 않는 내용이 있습니다. 길이를 줄인 뒤 다시 생성해 주세요.")


def render(doc):
    key=doc["template_id"]
    if not can_fill_original(key):
        raise HTTPException(404,'이 서식의 공개 원본 기입본은 준비되지 않았어요.')
    try:korean_font()
    except ValueError as error:raise HTTPException(503,str(error)) from None
    current=source(key)
    if current!=doc["source"]:raise HTTPException(409,"원본 버전이 달라 서식을 생성하지 않았습니다.")
    audit=summary(doc)
    if key in hr_public_forms.LIBRARY_PDF_CELLS:
        from .original_form_pdf import render as render_cells
        values = doc['fields']
        person = dict(name=values.get('person',''),department=values.get('department',''),role='')
        return render_cells(PUBLIC_LIBRARY_PDFS[key],values,person,audit)
    if key in {'proposal', 'business_report'}:
        from .public_form_pdf import render as render_public
        values = doc['fields']
        body = '\n'.join(f"{f['label']}  {values[f['key']]}" for f in form_fields(key)
                         if f['key'] not in {'department', 'person'} and values.get(f['key']))
        return render_public('work_report', dict(subject=doc['title'], transcript=body),
                             dict(name=values.get('person', ''), department=values.get('department', ''), role=''), audit)
    if key in {'career_break', 'leave'}:
        from .public_form_pdf import render as render_public

        values = dict(doc['fields'])
        for name in ('start', 'end'):
            values[name] = values.get(name, '').replace('T', ' ')
        return render_public('leave_of_absence' if key == 'career_break' else 'leave_request', values, dict(
            department=values.get('department',''), name=values.get('person',''),
            role=ACTORS[doc['owner']]['title']), audit)
    if key == 'overtime':
        _, data = hr_public_forms.public_file(PUBLIC_LIBRARY_PDFS[key])
        pdf = PdfReader(io.BytesIO(data))
    else:
        pdf = PdfReader(DATA/current["files"]["pdf"]["path"])
    writer=PdfWriter(clone_from=pdf)
    sheets=[PublicFormOverlay(sheet) for sheet in writer.pages];page=sheets[0];v=doc["fields"]
    if key=="travel":
        for box in [(288,262,363,304),(420,115,520,130)]:page.hide_hint(box)
        positions={"grade":(76,267,140,303),"person":(146,267,209,303),"purpose":(216,264,282,305),
                   "destination":(368,264,432,305),"transfer":(150,648,515,669),"cost":(151,680,298,699)}
        for name,box in positions.items():fit(page,box,v.get(name,""))
        fit(page,(291,267,362,304),v.get("start","")+"부터\n"+v.get("end","")+"까지",7)
        fit(page,(423,116,520,131),doc["created_at"][:10],8)
    elif key=="attendance":
        page.hide_hint((74,147,480,162))
        fit(page,(75,148,520,164),f"(부서: {v.get('department','')}   직급: {v.get('grade','')}   성명: {v.get('person','')})",9)
        positions={"kind":(75,235,120,261),"start":(124,235,171,261),"end":(174,235,221,261),
                   "duration":(225,235,270,261),"reason":(275,235,334,261),"contact":(339,235,411,261)}
        for name,box in positions.items():fit(page,box,v.get(name,"").replace("T","\n") if name in {"start","end"} else v.get(name,""),7)
    elif key=="duty":
        page.hide_hint((139,188,335,225))
        page.hide_hint((201,658,276,764))
        fit(page,(145,198,335,222),v.get("duty_date","")+"  "+v.get("duty_type",""),9)
        positions={"duty_name":(96,288,126,331),"department":(131,288,159,331),"grade":(165,288,197,331),"person":(202,288,242,331),
                   "instructions":(96,387,159,502),"action":(201,387,275,502),"issued":(96,515,159,653),
                   "outcome":(201,515,275,653),"reports":(96,662,159,760),
                   "doc_kind":(282,333,315,379),"doc_no":(320,333,353,379),"recipient":(358,333,396,379),
                   "doc_title":(401,333,435,379),"received":(440,333,469,379),"transferred":(473,333,498,379),"doc_note":(503,333,534,379),
                   "overtime_dept":(282,584,366,614),"overtime_workers":(371,584,447,614),"overtime_hours":(452,584,534,614)}
        for name,box in positions.items():fit(page,box,v.get(name,""),7)
        fit(page,(203,664,275,760),"1. 물품: "+v.get("handover_items","")+"\n2. 문서: "+v.get("handover_documents","")+"\n3. 기타: "+v.get("handover_other",""),7)
        back=sheets[1]
        back.hide_hint((61,208,124,261))
        positions={"patrol_note":(131,211,220,260),"patrol_person":(228,211,284,229),
                   "contact_summary":(62,370,123,395),"contact_org":(131,370,198,395),
                   "receiver_position":(205,370,284,395),"receiver":(291,370,370,395),
                   "sender":(378,370,467,395),"anomaly":(475,370,534,395),"back_note":(100,688,530,774)}
        fit(back,(63,212,123,260),v.get("patrol_from","")+"부터\n"+v.get("patrol_to","")+"까지",8)
        for name,box in positions.items():fit(back,box,v.get(name,""),7)
    elif key == 'overtime':
        start, end = v.get('start', ''), v.get('end', '')
        fit(page, (128, 205, 277, 226), v.get('department'))
        fit(page, (329, 205, 530, 226), start[:10])
        fit(page, (113, 291, 168, 321), v.get('person'))
        fit(page, (175, 291, 235, 321), v.get('work_kind'))
        if start or end:
            page.hide_hint((242, 289, 317, 322))
            end_label = end[11:] if end[:10] == start[:10] else end.replace('T', ' ')
            times = '\n'.join(part for part in (start[11:] and start[11:] + '부터', end_label and end_label + '까지') if part)
            fit(page, (244, 290, 316, 322), times, 7)
        if purpose := v.get('purpose'):
            region = (322, 291, 476, 321)
            try:
                fit(page, region, purpose)
            except HTTPException as error:
                if error.status_code != 422:
                    raise
                fit(page, region, '별첨 작성 내역 참조', 7)
        if minutes := v.get('requested_minutes'):
            fit(page, (481, 291, 536, 321), f'신청 {minutes}분', 7)
    for sheet in sheets:
        fit(sheet,(58,785,540,808),"K:LINK 로컬 시연 · KTCS 적용 미승인 · 서명/날인 없음",8)
        sheet.finish()
        sheet.page.compress_content_streams()
    writer.append(PdfReader(io.BytesIO(audit)))
    writer.add_metadata({"/Title":"K:LINK 업무 서식 · 공개 원본 참고 기입본","/Author":"K:LINK"})
    output=io.BytesIO();writer.write(output);return output.getvalue()

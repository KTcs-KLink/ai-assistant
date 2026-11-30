"""Independently authored business forms, without vendor code or policy defaults."""
LIBRARY_REVISION='klink-form-library-20261122-v1'


def expanded_templates(field):
    def identity():return [field('department','작성 부서',limit=40),field('person','작성자',limit=24)]
    def items(specification=False):
        columns=[dict(key='item',label='품목·지출 내용',type='text',max_length=120)]
        if specification:columns.append(dict(key='specification',label='규격',type='text',max_length=80,required=False))
        columns.extend([dict(key='quantity',label='수량·횟수',type='quantity'),dict(key='unit_price',label='단가(원)',type='money')])
        result=field('items','세부 내역','line_items',limit=12000,section='금액 내역')
        return {**result,'columns':columns,'max_rows':20,'calculation':'quantity_times_unit_price'}
    def form(key,title,category,description,fields):
        return dict(id=key,title=title,category=category,provenance='KLINK_ORIGINAL_MOCK',description=description,fields=fields)
    return {
        'expense':form('expense','지출결의서','지출·구매','지출 목적·근거와 항목별 금액을 정리하는 K:LINK 자체 양식',identity()+[
            field('request_date','작성일','date'),field('payment_method','결제 구분','select',options=['법인카드','개인 선지출','현금','기타']),
            field('purpose','지출 목적','textarea',limit=800),field('payee','지급처(비식별 시연)',limit=80),items(),
            field('evidence_note','증빙 확인사항','textarea',False,600,section='확인사항')]),
        'purchase':form('purchase','구매 품의서','지출·구매','구매 필요성·납기·품목과 예상 금액을 사전 검토하는 자체 양식',identity()+[
            field('request_date','작성일','date'),field('due_date','납품 희망일','date'),field('purpose','구매 필요성','textarea',limit=1000),
            field('vendor','구매처 후보',required=False,limit=80),items(True),field('budget_note','예산·검토사항','textarea',False,600,section='확인사항')]),
        'travel_expense':form('travel_expense','출장비 정산 신청서','지출·구매','출장 중 실제 사용한 경비를 기재하며 지급 기준은 별도 확인하는 자체 양식',identity()+[
            field('destination','출장지',limit=80),field('start','출장 시작일','date'),field('end','출장 종료일','date'),
            field('purpose','출장 업무','textarea',limit=600),items(),field('evidence_note','영수증·사용내역 확인','textarea',False,600,section='확인사항')]),
        'leave':form('leave','휴가 신청서','근태','기간·인수인계를 기록하며 휴가 승인이나 잔여일을 확정하지 않는 자체 양식',identity()+[
            field('leave_kind','신청 휴가 구분','select',options=['연차','병가','공가','경조','기타']),field('start','휴가 시작','datetime-local'),field('end','휴가 종료','datetime-local'),
            field('duration','신청 일수·시간',limit=24),field('delegate','업무 인수자(시연)',required=False,limit=24),
            field('reason','추가 설명(민감정보 제외)','textarea',False,600),field('handover','업무 인계 내용','textarea',False,600)]),
        'overtime':form('overtime','연장·휴일근무 신청서','근태','근무 예정 시간과 업무를 검토하는 자체 신청 양식으로 수당을 확정하지 않음',identity()+[
            field('work_kind','신청 근무 구분','select',options=['연장','휴일','야간','기타']),field('start','근무 시작','datetime-local'),field('end','근무 종료','datetime-local'),
            field('requested_minutes','신청 근무시간(분)','number',limit=4),field('purpose','업무 내용','textarea',limit=1000),field('reason','신청 사유','textarea',limit=600)]),
        'condolence':form('condolence','경조금 신청서','인사·복리','비식별 경조 사항과 요청 내용을 기록하며 지급액을 자동 결정하지 않는 자체 양식',identity()+[
            field('event_kind','경조 구분','select',options=['결혼','출산','사망','기타']),field('event_date','경조일','date'),
            field('relationship','대상과의 관계(실명 제외)','select',options=['본인','배우자','직계가족','기타']),
            field('requested_amount','요청 금액(원)','number',False,12),field('leave_request','휴가 요청사항',required=False,limit=120),
            field('evidence_note','담당자 확인사항(민감정보 제외)','textarea',False,600)]),
        'career_break':form('career_break','휴직 신청서','인사·복리','휴직 사유·예정 기간·인수인계를 기재하는 자체 양식으로 자격 판정은 별도',identity()+[
            field('leave_kind','휴직 구분','select',options=['육아','개인 사유','질병','기타']),field('start','휴직 시작일','date'),field('end','휴직 종료 예정일','date'),
            field('return_date','복직 예정일','date',False),field('reason','신청 설명(병명·가족 식별정보 제외)','textarea',False,600),
            field('handover','업무 인수인계 계획','textarea',limit=1000),field('delegate','업무 인수자(시연)',required=False,limit=24)]),
        'certificate_request':form('certificate_request','증명서 발급 신청서','인사·복리','발급을 요청하는 자체 양식이며 회사 증명서나 직인을 생성하지 않음',identity()+[
            field('certificate_kind','요청 증명서','select',options=['재직','경력','소득','기타']),field('language','발급 언어','select',options=['한국어','영어']),
            field('copies','발급 부수','number',limit=2),field('purpose','사용 목적','textarea',limit=600),field('submit_to','제출처',required=False,limit=100),
            field('delivery','수령 방식','select',options=['PDF 요청','출력물 요청'])]),
        'proposal':form('proposal','업무 기안서','일반','배경·실행안·기대효과를 검토하는 K:LINK 자체 양식',identity()+[
            field('request_date','기안일','date'),field('proposal_kind','업무 구분','select',options=['프로젝트','계약 검토','업무 개선','기타']),
            field('background','추진 배경','textarea',limit=1200),field('details','실행안','textarea',limit=1800),field('expected','기대효과','textarea',limit=1000),
            field('budget','예상 예산(원)','number',False,12),field('target_date','완료 목표일','date',False)]),
        'business_report':form('business_report','업무 보고서','업무보고','주간보고와 별도로 진행·완료·이슈 보고를 정리하는 자체 양식',identity()+[
            field('report_kind','보고 구분','select',options=['진행 보고','완료 보고','이슈 보고','기타']),field('start','보고 대상 시작일','date'),field('end','보고 대상 종료일','date'),
            field('details','진행 내용','textarea',limit=1800),field('results','결과','textarea',limit=1800),field('issues','이슈·대응','textarea',False,1200),
            field('next_steps','후속 조치','textarea',False,1200)]),
        'cooperation':form('cooperation','업무 협조 요청서','일반','요청·수신 부서와 회신 기한을 기록하며 외부 메시지를 보내지 않는 자체 양식',identity()+[
            field('recipient_department','협조 요청 부서',limit=60),field('contact','협조 담당자(시연)',required=False,limit=24),
            field('due_date','회신 희망일','date'),field('request','협조 요청 내용','textarea',limit=1800),field('reason','요청 배경','textarea',limit=1000),
            field('deliverable','필요한 결과물','textarea',False,800)]),
    }

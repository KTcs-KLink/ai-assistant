"""PDF replacement regressions: Korean output, boundary failures and real rasterization."""
import io
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen.canvas import Canvas

from operations import business_pdf, pdf_runtime
from operations.business_catalog import source


def blank_pdf(pages=1, password=None):
    writer=PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595,height=842)
    if password:
        writer.encrypt(password)
    output=io.BytesIO();writer.write(output);return output.getvalue()


def weekly_document():
    return dict(template_id='weekly',title='한글 보존 검사',id='synthetic-font-check',status='draft',
                created_at='2026-11-22',source=source('weekly'),reviewers=[],
                fields=dict(person='김가상',department='인사팀',performance='문서 생성과 한글 표시를 확인했습니다.'))


def test_korean_output_embeds_bundled_font_and_survives_independent_renderer():
    import pypdfium2 as pdfium
    content=business_pdf.render(weekly_document())
    reader=PdfReader(io.BytesIO(content));fonts=reader.pages[0]['/Resources']['/Font'].get_object()
    names=[];embedded=False
    for ref in fonts.values():
        font=ref.get_object();names.append(str(font['/BaseFont']))
        if 'NanumGothic' in str(font['/BaseFont']):
            embedded=bool(font['/FontDescriptor']['/FontFile2'].get_object().get_data())
    assert embedded and not any('Malgun' in name or 'HYSMyeong' in name for name in names)
    with pdfium.PdfDocument(content) as pdf:
        page=pdf[0]
        try:
            text=page.get_textpage()
            try:
                assert '김가상' in text.get_text_range()
                assert '문서 생성과 한글 표시를 확인했습니다.' in text.get_text_range()
            finally:text.close()
        finally:page.close()
    with Image.open(io.BytesIO(pdf_runtime.render_page_png(content,0,long_edge=600))) as image:
        assert max(image.size)==600


@pytest.mark.parametrize('asset',['font','license'])
def test_missing_font_or_notice_fails_closed_without_os_fallback(monkeypatch,tmp_path,asset):
    if asset=='font':monkeypatch.setattr(pdf_runtime,'FONT_PATH',tmp_path/'missing.ttf')
    else:monkeypatch.setattr(pdf_runtime,'FONT_DIR',tmp_path)
    with pytest.raises(HTTPException) as error:business_pdf.render(weekly_document())
    assert error.value.status_code==503


@pytest.mark.parametrize('data',[b'%PDF-broken',blank_pdf(password='synthetic-password'),blank_pdf(pages=21)])
def test_invalid_encrypted_and_excess_pages_rejected(data):
    with pytest.raises(Exception):pdf_runtime.read_pdf(data,max_pages=20)


def test_parallel_scan_renders_are_safe_and_complete():
    data=blank_pdf()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pages=list(pool.map(lambda _:pdf_runtime.render_page_png(data,0,long_edge=300),range(8)))
    assert len(pages)==8
    for blob in pages:
        with Image.open(io.BytesIO(blob)) as image:
            assert max(image.size)==300 and image.convert('RGB').getpixel((0,0))==(255,255,255)


def test_mixed_text_and_scan_preserves_pages_and_masks_ocr_result(monkeypatch):
    from server import hr_work_media
    output=io.BytesIO();canvas=Canvas(output,pagesize=(595,842))
    canvas.drawString(52,760,'work_date: 2026-11-22');canvas.showPage();canvas.showPage();canvas.save()
    calls=[]
    def ocr(blob,extension):
        with Image.open(io.BytesIO(blob)) as image:
            assert max(image.size)==2000
        calls.append(extension)
        return '연락처: 010-0000-0000\n검토 결과: 확인'
    monkeypatch.setattr(hr_work_media,'windows_ocr',ocr)
    result=hr_work_media.extract('mixed.pdf',output.getvalue(),'.pdf')
    assert calls==['.png'] and result['pages']==2 and result['extraction_complete']
    assert 'work_date: 2026-11-22' in result['text'] and '검토 결과: 확인' in result['text']
    assert '010-0000-0000' not in result['text']

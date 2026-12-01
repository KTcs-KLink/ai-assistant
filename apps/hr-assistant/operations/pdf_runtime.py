"""PDF helpers using permissive libraries and a retained OFL Korean font.

PDFium is used only for rasterization, under a process-wide lock because its
native API is not thread safe. No operating-system font files are read.
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
from threading import RLock

from pypdf import PdfReader

FONT_DIR = Path(__file__).with_name("pdf_assets") / "fonts" / "nanumgothic"
FONT_PATH = FONT_DIR / "NanumGothic-Regular.ttf"
FONT_SHA256 = "76f45ef4a6bcff344c837c95a7dcc26e017e38b5846d5ae0cdcb5b86be2e2d31"
LICENSE_SHA256 = "eeacf16032901d0ed0456876ec77b8f0fda6b3fecec7d972f8543eb602e6c30f"
FONT_NAME = "KlinkNanumGothic"
_FONT_LOCK = RLock()
_PDFIUM_LOCK = RLock()


def korean_font() -> str:
    """Fail closed if the shipped font or its copyright/license is missing."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for path, digest in [(FONT_PATH, FONT_SHA256), (FONT_DIR / "OFL.txt", LICENSE_SHA256)]:
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("배포용 한글 폰트와 이용 조건을 확인하지 못했습니다.")
    with _FONT_LOCK:
        if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH)))
    return FONT_NAME


def read_pdf(data: bytes | Path, *, max_pages: int) -> PdfReader:
    """Validate the same header, password and whole-document page boundaries."""
    blob = data.read_bytes() if isinstance(data, Path) else data
    if not blob.startswith(b"%PDF-"):
        raise ValueError("PDF 파일 형식을 확인해 주세요.")
    reader = PdfReader(io.BytesIO(blob))
    if reader.is_encrypted:
        raise ValueError("암호를 해제한 PDF를 올려 주세요.")
    if not 1 <= len(reader.pages) <= max_pages:
        raise ValueError(f"PDF는 {max_pages}쪽 이하로 올려 주세요.")
    return reader


def page_text(page) -> str:
    # Layout extraction preserves spatial line order for labelled forms.
    return (page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False) or "").strip()


def render_page_png(data: bytes, index: int, *, long_edge: int = 2000) -> bytes:
    """Render one complete page. All native objects are closed inside the lock."""
    import pypdfium2 as pdfium

    with _PDFIUM_LOCK:
        with pdfium.PdfDocument(data) as document:
            page = document[index]
            try:
                width, height = page.get_size()
                scale = min(3, long_edge / max(width, height))
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    try:
                        output = io.BytesIO()
                        image.save(output, format="PNG")
                        return output.getvalue()
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()

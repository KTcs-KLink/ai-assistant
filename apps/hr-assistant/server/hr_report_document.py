"""Report layout shared by the editable Word file and the print-ready PDF."""
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .hr_report_profiles import PROFILES, REQUIRED_DETAILS, REVIEW_SECTION, Section


MISSING = {'', '-', '미정', '미입력', '미확인', '미기재', '확인 필요'}
INK = '18344C'
RULE = 'CBD7E0'
FILL = 'F0F4F7'
TABLE_SEPARATOR = ' · '


def requirements(template, values):
    profile = PROFILES[template]
    issues = [f'{column.label}{"을" if column.key == "day" else " 항목을"} 입력해 주세요.'
              for column in profile.details if column.key in REQUIRED_DETAILS
              and values.get(column.key, '').strip() in MISSING]
    if not any(item_lines(values.get(section.key, '')) for section in profile.sections
               if section.key != 'participants'):
        issues.append('보고할 내용을 한 항목 이상 입력해 주세요.')
    return issues


def item_lines(value):
    lines = (line.strip().removeprefix('- ').strip() for line in value.splitlines())
    return [line for line in lines if line not in MISSING]


def layout(template, values):
    profile = PROFILES[template]
    metadata = [(column.label, values.get(column.key) or '미기재') for column in profile.details]
    sections = [(section, item_lines(values.get(section.key, '')))
                for section in profile.sections]
    review_key, label = REVIEW_SECTION
    if notes := item_lines(values.get(review_key, '')):
        sections.append((Section(review_key, label, ''), notes))
    return profile, metadata, sections


def table_rows(section, lines):
    rows = [tuple(column.label for column in section.columns)]
    label_keys = {column.label: column.key for column in section.columns if column.key != 'text'}
    for line in lines:
        parts = line.split(TABLE_SEPARATOR)
        values = {}
        while len(parts) > 1:
            label, sep, value = parts[-1].partition(': ')
            key = label_keys.get(label)
            if not sep or not key or key in values:
                break
            values[key] = value
            parts.pop()
        values['text'] = TABLE_SEPARATOR.join(parts)
        rows.append(tuple(values.get(column.key) or '미기재' for column in section.columns))
    return rows


def column_widths(section, total):
    weights = [dict(text=2.4, task=1.2, assessment=1.15, progress=0.8, cumulative=0.9)
               .get(column.key, 1) for column in section.columns]
    return tuple(round(total * weight / sum(weights)) for weight in weights)


def word_package(body):
    main = '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    page = '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'
    with BytesIO() as output:
        with ZipFile(output, 'w', ZIP_DEFLATED) as package:
            package.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            package.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            package.writestr('word/document.xml', main + body + page + '</w:body></w:document>')
        return output.getvalue()


def word_paragraph(text, *, kind='body'):
    rules = {
        'title': (42, '164', '240', True),
        'heading': (26, '260', '95', True),
        'label': (21, '0', '0', True),
        'cell': (21, '0', '0', False),
        'body': (22, '0', '85', False),
        'source': (18, '200', '0', False),
    }
    size, before, after, bold = rules[kind]
    keep = '<w:keepNext/>' if kind in {'title', 'heading'} else ''
    align = '<w:jc w:val="center"/>' if kind == 'title' else ''
    style = ('<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="맑은 고딕"/>'
             + ('<w:b/>' if bold else '')
             + f'<w:color w:val="{INK}"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    lines = '<w:br/>'.join(f'<w:t xml:space="preserve">{escape(line)}</w:t>' for line in text.splitlines())
    return (f'<w:p><w:pPr>{keep}<w:spacing w:before="{before}" w:after="{after}" w:line="300" w:lineRule="auto"/>'
            f'{align}</w:pPr><w:r><w:rPr>{style}</w:rPr>{lines}</w:r></w:p>')


def word_table(rows, widths, *, header=False):
    borders = ''.join(f'<w:{edge} w:val="single" w:sz="5" w:color="{RULE}"/>'
                      for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
    grid = ''.join(f'<w:gridCol w:w="{width}"/>' for width in widths)
    parts = [f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/>'
             f'<w:tblBorders>{borders}</w:tblBorders><w:tblLayout w:type="fixed"/>'
             '<w:tblCellMar><w:top w:w="90" w:type="dxa"/><w:left w:w="150" w:type="dxa"/>'
             '<w:bottom w:w="90" w:type="dxa"/><w:right w:w="150" w:type="dxa"/></w:tblCellMar>'
             f'</w:tblPr><w:tblGrid>{grid}</w:tblGrid>']
    for index, row in enumerate(rows):
        heading = header and index == 0
        parts.append('<w:tr><w:trPr><w:tblHeader/></w:trPr>' if heading else '<w:tr>')
        for column, (value, width) in enumerate(zip(row, widths)):
            label = heading or (not header and column == 0)
            shade = f'<w:shd w:val="clear" w:fill="{FILL}"/>' if label else ''
            text = word_paragraph(value, kind='label' if label else 'cell')
            parts.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>{text}</w:tc>')
        parts.append('</w:tr>')
    return ''.join((*parts, '</w:tbl>'))


def word_report(template, values):
    profile, metadata, sections = layout(template, values)
    parts = [word_paragraph(profile.title, kind='title'),
             word_paragraph('1. ' + profile.overview_title, kind='heading'),
             word_table(metadata, (1750, 7880))]
    for index, (section, lines) in enumerate(sections, 2):
        parts.append(word_paragraph(f'{index}. {section.label}', kind='heading'))
        if section.columns:
            parts.append(word_table(table_rows(section, lines or ['미기재']), column_widths(section, 9630), header=True))
        else:
            parts.extend(word_paragraph('• ' + line) for line in (lines or ['미기재']))
    parts.append(word_paragraph(f'양식 참고 · {profile.source_name}', kind='source'))
    return word_package(''.join(parts))


def pdf_report(template, values):
    from operations.pdf_runtime import korean_font
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    profile, metadata, sections = layout(template, values)
    font = korean_font()
    text_color = colors.HexColor('#' + INK)
    normal = ParagraphStyle('report-text', fontName=font, fontSize=10.5, leading=17,
                            spaceAfter=4, wordWrap='CJK', textColor=text_color)
    heading = ParagraphStyle('report-heading', parent=normal, fontSize=13, leading=18,
                             spaceBefore=13, spaceAfter=6, keepWithNext=True)
    title_style = ParagraphStyle('report-title', parent=heading, fontSize=21, leading=30,
                                 spaceBefore=0, spaceAfter=14, alignment=TA_CENTER)

    def table(rows, widths, *, header=False):
        body = [[Paragraph(escape(value), normal) for value in row] for row in rows]
        table = Table(body, colWidths=widths, repeatRows=1 if header else 0, splitInRow=1)
        end = (-1, 0) if header else (0, -1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), end, colors.HexColor('#' + FILL)),
            ('GRID', (0, 0), (-1, -1), 0.45, colors.HexColor('#' + RULE)),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        return table

    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, leftMargin=55, rightMargin=55,
                                 topMargin=54, bottomMargin=55, title=profile.title, author='K:LINK')
    story = [Paragraph(profile.title, title_style), Paragraph('1. ' + profile.overview_title, heading),
             table(metadata, (88, 385))]
    for index, (section, lines) in enumerate(sections, 2):
        story.append(Paragraph(f'{index}. {section.label}', heading))
        if section.columns:
            story.append(table(table_rows(section, lines or ['미기재']), column_widths(section, 473), header=True))
        else:
            story.extend(Paragraph('• ' + escape(line), normal) for line in (lines or ['미기재']))
    source = ParagraphStyle('report-source', parent=normal, fontSize=8.5, spaceBefore=12)
    story.append(Paragraph(f'양식 참고 · <link href="{escape(profile.source_url)}">'
                           f'{escape(profile.source_name)}</link>', source))

    def page_number(canvas, doc):
        canvas.setFont(font, 9)
        canvas.setFillColor(colors.HexColor('#536778'))
        canvas.drawCentredString(A4[0] / 2, 29, str(doc.page))

    document.build(story, onFirstPage=page_number, onLaterPages=page_number)
    return output.getvalue()

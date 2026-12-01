const bytes = new TextEncoder();
const CRC_TABLE = Uint32Array.from({ length: 256 }, (_, value) => {
  for (let bit = 0; bit < 8; bit++) value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  return value;
});

function checksum(data) {
  let crc = 0xffffffff;
  for (const value of data) crc = (crc >>> 8) ^ CRC_TABLE[(crc ^ value) & 255];
  return (crc ^ 0xffffffff) >>> 0;
}

function zip(entries) {
  const parts = entries.map(([key, value]) => {
    const name = bytes.encode(key);
    const data = bytes.encode(value);
    return { name, data, crc: checksum(data) };
  });
  const localSize = parts.reduce((sum, part) => sum + 30 + part.name.length + part.data.length, 0);
  const directorySize = parts.reduce((sum, part) => sum + 46 + part.name.length, 0);
  const output = new Uint8Array(localSize + directorySize + 22);
  const view = new DataView(output.buffer);
  const u16 = (at, value) => view.setUint16(at, value, true);
  const u32 = (at, value) => view.setUint32(at, value, true);
  let offset = 0;
  let central = localSize;
  for (const { name, data, crc } of parts) {
    u32(offset, 0x04034b50);
    u16(offset + 4, 20);
    u16(offset + 12, 33);
    u32(offset + 14, crc);
    u32(offset + 18, data.length);
    u32(offset + 22, data.length);
    u16(offset + 26, name.length);
    output.set(name, offset + 30);
    output.set(data, offset + 30 + name.length);
    u32(central, 0x02014b50);
    u16(central + 4, 20);
    u16(central + 6, 20);
    u16(central + 14, 33);
    u32(central + 16, crc);
    u32(central + 20, data.length);
    u32(central + 24, data.length);
    u16(central + 28, name.length);
    u32(central + 42, offset);
    output.set(name, central + 46);
    central += 46 + name.length;
    offset += 30 + name.length + data.length;
  }
  u32(central, 0x06054b50);
  u16(central + 8, parts.length);
  u16(central + 10, parts.length);
  u32(central + 12, directorySize);
  u32(central + 16, localSize);
  return output;
}

const xml = (value) => String(value ?? "").replace(/[&<>]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[char]);
const STYLES = {
  title: [38, 120, 200, true], heading: [25, 180, 75, true],
  cell: [21, 0, 0, false], label: [21, 0, 0, true], body: [22, 0, 60, false],
};

function wordParagraph(text, style = "body") {
  const [size, before, after, bold] = STYLES[style];
  const run = String(text).split(/\r?\n/).map((line) => '<w:t xml:space="preserve">' + xml(line) + "</w:t>").join("<w:br/>");
  const keep = ["title", "heading"].includes(style) ? "<w:keepNext/>" : "";
  const align = style === "title" ? '<w:jc w:val="center"/>' : "";
  return '<w:p><w:pPr>' + keep + '<w:spacing w:before="' + before + '" w:after="' + after + '"/>' + align +
    '</w:pPr><w:r><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="맑은 고딕"/>' +
    (bold ? "<w:b/>" : "") + '<w:color w:val="18344C"/><w:sz w:val="' + size + '"/></w:rPr>' + run + "</w:r></w:p>";
}

function wordTable(rows, widths, header = false) {
  const borders = ["top", "left", "bottom", "right", "insideH", "insideV"]
    .map((edge) => "<w:" + edge + ' w:val="single" w:sz="5" w:color="CBD7E0"/>').join("");
  const grid = widths.map((value) => '<w:gridCol w:w="' + value + '"/>').join("");
  const body = rows.map((row, index) => "<w:tr><w:trPr><w:cantSplit/>" +
    (header && index === 0 ? "<w:tblHeader/>" : "") + "</w:trPr>" + row.map((text, col) => {
    const label = header ? index === 0 : col === 0;
    const shade = label ? '<w:shd w:fill="F0F4F7"/>' : "";
    return '<w:tc><w:tcPr><w:tcW w:w="' + widths[col] + '" w:type="dxa"/>' + shade +
      "</w:tcPr>" + wordParagraph(text || "미기재", label ? "label" : "cell") + "</w:tc>";
  }).join("") + "</w:tr>").join("");
  return '<w:tbl><w:tblPr><w:tblBorders>' + borders +
    '</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>' + grid + "</w:tblGrid>" + body + "</w:tbl>";
}

function tableContents(section, lines) {
  const labels = new Map(section.columns.filter((column) => column.key !== "text").map((column) => [column.label, column.key]));
  const entries = lines.map((line) => {
    const parts = line.split(" · ");
    const cells = {};
    while (parts.length > 1) {
      const [label, ...rest] = parts.at(-1).split(": ");
      const key = labels.get(label);
      if (!key || !rest.length || cells[key]) break;
      cells[key] = rest.join(": ");
      parts.pop();
    }
    return section.columns.map((column) => column.key === "text" ? parts.join(" · ") : cells[column.key]);
  });
  return [section.columns.map((column) => column.label), ...entries];
}

const CONTENT_TYPES = '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>';
const RELS = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>';
const DOC_START = '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>';
const DOC_END = '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1020" w:right="1134" w:bottom="1020" w:left="1134" w:header="420" w:footer="420" w:gutter="0"/></w:sectPr></w:body></w:document>';

function makeWord(body) {
  return zip([["[Content_Types].xml", CONTENT_TYPES], ["_rels/.rels", RELS], ["word/document.xml", DOC_START + body + DOC_END]]);
}

export function reportWord(profile, fields, { blank = false } = {}) {
  let body = wordParagraph(profile.title, "title") + wordParagraph(profile.overview_title, "heading") +
    wordTable(profile.details.map((item) => [item.label, fields[item.key]]), [1750, 7880]);
  for (const section of profile.sections) {
    const lines = (fields[section.key] ?? "").split("\n").map((line) => line.replace(/^\s*[-•]\s*/, "").trim()).filter(Boolean);
    if (lines.length === 0 && !blank) continue;
    body += wordParagraph(section.label, "heading");
    if (section.columns.length) {
      const widths = section.columns.map(() => Math.floor(9630 / section.columns.length));
      const rows = lines.length ? lines : [""];
      body += wordTable(tableContents(section, rows), widths, true);
    } else {
      body += lines.length ? lines.map((line) => wordParagraph("• " + line)).join("") : wordParagraph("");
    }
  }
  if (fields.review) body += wordParagraph("확인 사항", "heading") + wordParagraph(fields.review);
  return makeWord(body);
}

export function formWord(template, fields, profile, status) {
  return makeWord(wordParagraph(template.title, "title") + wordParagraph("시연용 문서 · " + status) +
    wordTable([["소속", profile.department], ["작성자", profile.author],
      ...template.fields.map((field) => [field.label, fields[field.key]])], [2300, 7330]));
}

function utf16Hex(value) {
  return Array.from(String(value), (character) => {
    const code = character.codePointAt(0);
    return (code < 0x10000 ? code : 0xfffd).toString(16).padStart(4, "0");
  }).join("");
}

export function certificatePdf(title, pairs) {
  const lines = [title, "K:LINK 시연용 증명서", ...pairs];
  const stream = "BT /F1 19 Tf 66 762 Td <" + utf16Hex(lines[0]) + "> Tj /F1 12 Tf\n" +
    lines.slice(1).map((line) => "0 -31 Td <" + utf16Hex(line) + "> Tj").join("\n") + "\nET";
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
    "<< /Length " + stream.length + " >>\nstream\n" + stream + "\nendstream",
    "<< /Type /Font /Subtype /Type0 /BaseFont /HYSMyeongJo-Medium /Encoding /UniKS-UCS2-H /DescendantFonts [6 0 R] >>",
    "<< /Type /Font /Subtype /CIDFontType0 /BaseFont /HYSMyeongJo-Medium /CIDSystemInfo << /Registry (Adobe) /Ordering (Korea1) /Supplement 2 >> /DW 1000 /FontDescriptor 7 0 R >>",
    "<< /Type /FontDescriptor /FontName /HYSMyeongJo-Medium /Flags 6 /FontBBox [-28 -148 1001 880] /ItalicAngle 0 /Ascent 880 /Descent -148 /CapHeight 700 /StemV 90 >>",
  ];
  let pdf = "%PDF-1.4\n";
  const offsets = ["0000000000 65535 f \n"];
  objects.forEach((value, index) => {
    offsets.push(String(pdf.length).padStart(10, "0") + " 00000 n \n");
    pdf += (index + 1) + " 0 obj\n" + value + "\nendobj\n";
  });
  const crossReference = pdf.length;
  return bytes.encode(pdf + "xref\n0 " + offsets.length + "\n" + offsets.join("") +
    "trailer\n<< /Size " + offsets.length + " /Root 1 0 R >>\nstartxref\n" + crossReference + "\n%%EOF\n");
}

import Papa from 'papaparse';
import readWorkbook from 'read-excel-file/universal';
import type { Sheet } from './leaveReconciliationData';

const maxFileBytes = 10 * 1024 * 1024;
const maxRows = 30000;
const maxColumns = 120;

export type FileResult = { sheets: Sheet[] } | { error: string };

function decodeCsv(bytes: ArrayBuffer) {
  const data = new Uint8Array(bytes);
  if (data[0] === 0xff && data[1] === 0xfe) return new TextDecoder('utf-16le', { fatal: true }).decode(data);
  if (data[0] === 0xfe && data[1] === 0xff) return new TextDecoder('utf-16be', { fatal: true }).decode(data);
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(data);
  } catch {
    return new TextDecoder('euc-kr', { fatal: true }).decode(data);
  }
}

function readCsv(bytes: ArrayBuffer): Sheet[] {
  const decoded = decodeCsv(bytes);
  if (decoded.includes('\0')) throw new Error('CSV 저장 형식을 확인해 주세요. UTF-8 또는 한글 CSV를 사용할 수 있습니다.');
  const result = Papa.parse<string[]>(decoded, { preview: maxRows + 2, delimitersToGuess: [',', '\t', ';'] });
  if (result.errors.length) throw new Error('CSV 열 구분이나 따옴표를 읽을 수 없습니다. ERP에서 CSV UTF-8로 다시 내보내 주세요.');
  return [{ name: 'CSV', rows: result.data }];
}

// Check the archive directory before the XLSX parser expands worksheet XML.
function checkArchive(bytes: ArrayBuffer) {
  const view = new DataView(bytes);
  const invalid = () => new Error('엑셀 파일을 읽을 수 없습니다. 암호가 없는 .xlsx로 다시 저장해 주세요.');
  let end = view.byteLength - 22;
  const lower = Math.max(0, end - 65535);
  for (; end >= lower; end--) {
    if (view.getUint32(end, true) === 0x06054b50 && end + 22 + view.getUint16(end + 20, true) === view.byteLength) break;
  }
  if (end < lower || view.getUint16(end + 4, true) || view.getUint16(end + 6, true)) throw invalid();
  const entries = view.getUint16(end + 10, true);
  let offset = view.getUint32(end + 16, true);
  const limit = offset + view.getUint32(end + 12, true);
  if (entries < 1 || entries > 250 || limit > end || view.getUint16(end + 8, true) !== entries) throw invalid();
  let expanded = 0;
  for (let i = 0; i < entries; i++) {
    if (offset + 46 > limit || view.getUint32(offset, true) !== 0x02014b50 || view.getUint16(offset + 8, true) & 1) throw invalid();
    expanded += view.getUint32(offset + 24, true);
    if (expanded > 48 * 1024 * 1024) throw new Error('엑셀 내부 데이터가 너무 큽니다. 기간이나 시트를 나눠 주세요.');
    offset += 46 + view.getUint16(offset + 28, true) + view.getUint16(offset + 30, true) + view.getUint16(offset + 32, true);
  }
  if (offset !== limit) throw invalid();
}

async function load(file: File): Promise<Sheet[]> {
  if (!file.size) throw new Error('빈 파일입니다. 내보낸 데이터를 다시 확인해 주세요.');
  if (file.size > maxFileBytes) throw new Error('한 파일에 10MB까지 읽을 수 있습니다.');
  const extension = file.name.split('.').pop()?.toLowerCase();
  if (extension !== 'csv' && extension !== 'xlsx') throw new Error('엑셀 .xlsx 또는 .csv 파일을 선택해 주세요.');
  const bytes = await file.arrayBuffer();
  let sheets;
  if (extension === 'xlsx') {
    checkArchive(bytes);
    try {
      sheets = (await readWorkbook(bytes, { parseNumber: value => value }))
        .map(sheet => ({ name: sheet.sheet, rows: sheet.data }));
    } catch {
      throw new Error('엑셀 시트를 읽을 수 없습니다. 암호가 없는 .xlsx 또는 CSV로 다시 내보내 주세요.');
    }
  } else {
    sheets = readCsv(bytes);
  }
  const nonempty = sheets.filter(sheet => sheet.rows.some(row => row.some(cell => cell !== '' && cell !== null)));
  if (!nonempty.length) throw new Error('읽을 수 있는 열 제목이 없습니다.');
  let cells = 0;
  for (const sheet of nonempty) {
    if (sheet.rows.length > maxRows + 1) throw new Error('파일에 3만 행이 넘습니다. 대조 기간을 줄여 주세요.');
    for (const row of sheet.rows) {
      cells += row.length;
      if (row.length > maxColumns || cells > 800000) throw new Error('파일의 열이나 시트가 너무 많습니다. 필요한 열만 남겨 주세요.');
    }
  }
  return nonempty;
}

self.addEventListener('message', async (event: MessageEvent<File>) => {
  let result: FileResult;
  try {
    result = { sheets: await load(event.data) };
  } catch (reason) {
    result = { error: reason instanceof Error && !(reason instanceof TypeError) && !(reason instanceof RangeError)
      ? reason.message : '파일을 읽을 수 없습니다. .xlsx 또는 CSV UTF-8로 다시 저장해 주세요.' };
  }
  self.postMessage(result);
});

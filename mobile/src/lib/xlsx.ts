/**
 * Minimal Excel (.xlsx) writer: one or more sheets of plain rows, a bold
 * header row, money columns with thousands separators, frozen header and
 * sensible column widths. Opens in Excel, LibreOffice and Google Sheets.
 *
 * Written by hand on top of a small zip library instead of pulling in a
 * full spreadsheet package: it is all we need for exports, it is tiny, and
 * it has no known security issues.
 */
import { strToU8, zipSync } from 'fflate';

export type Cell = string | number | null | undefined;
export type ColumnKind = 'text' | 'number' | 'money' | 'date';
export type Sheet = {
  name: string;
  columns: { header: string; kind?: ColumnKind; width?: number }[];
  rows: Cell[][];
  /** Optional bold last row, e.g. totals. */
  footer?: Cell[];
  /** Optional title lines above the table (business name, period). */
  title?: string[];
};

const esc = (s: string) =>
  s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    // control characters are not allowed in XML 1.0
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '');

function colName(i: number): string {
  let s = '';
  for (let n = i + 1; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
}

/** Excel stores dates as days since 1899-12-30. */
export function excelDate(iso: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return null;
  return (Date.UTC(+m[1], +m[2] - 1, +m[3]) - Date.UTC(1899, 11, 30)) / 86_400_000;
}

// Style ids, matching styles.xml below.
const S = { text: 0, bold: 1, number: 2, money: 3, date: 4, boldMoney: 5, title: 6, boldNumber: 7 } as const;

function cellXml(ref: string, value: Cell, style: number): string {
  if (value == null || value === '') return style ? `<c r="${ref}" s="${style}"/>` : '';
  if (typeof value === 'number' && Number.isFinite(value)) return `<c r="${ref}" s="${style}"><v>${value}</v></c>`;
  return `<c r="${ref}" s="${style}" t="inlineStr"><is><t xml:space="preserve">${esc(String(value))}</t></is></c>`;
}

function styleFor(kind: ColumnKind | undefined, value: Cell, bold: boolean): number {
  if (typeof value !== 'number') return bold ? S.bold : S.text;
  if (kind === 'money') return bold ? S.boldMoney : S.money;
  if (kind === 'date') return S.date;
  return bold ? S.boldNumber : S.number;
}

function sheetXml(sheet: Sheet): string {
  const rows: string[] = [];
  let r = 0;
  for (const t of sheet.title ?? []) {
    r++;
    rows.push(`<row r="${r}">${cellXml(`A${r}`, t, S.title)}</row>`);
  }
  if (sheet.title?.length) r++; // blank spacer row
  const headerRow = r + 1;
  r++;
  rows.push(`<row r="${r}">${sheet.columns.map((c, i) => cellXml(`${colName(i)}${r}`, c.header, S.bold)).join('')}</row>`);

  const all = sheet.footer ? [...sheet.rows, sheet.footer] : sheet.rows;
  all.forEach((row, idx) => {
    r++;
    const bold = sheet.footer != null && idx === all.length - 1;
    const cells = sheet.columns.map((c, i) => {
      let v = row[i];
      if (c.kind === 'date' && typeof v === 'string') v = excelDate(v) ?? v;
      return cellXml(`${colName(i)}${r}`, v, styleFor(c.kind, v, bold));
    });
    rows.push(`<row r="${r}">${cells.join('')}</row>`);
  });

  const widths = sheet.columns.map((c, i) => {
    const longest = Math.max(
      c.header.length,
      ...all.slice(0, 500).map((row) => {
        const v = row[i];
        return v == null ? 0 : typeof v === 'number' ? String(Math.round(v)).length + 4 : String(v).length;
      }),
    );
    const w = c.width ?? Math.min(Math.max(longest + 2, c.kind === 'date' ? 12 : 8), 60);
    return `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`;
  });

  const lastCol = colName(Math.max(sheet.columns.length - 1, 0));
  return (
    `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
    `<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">` +
    `<dimension ref="A1:${lastCol}${Math.max(r, 1)}"/>` +
    `<sheetViews><sheetView workbookViewId="0"><pane ySplit="${headerRow}" topLeftCell="A${headerRow + 1}" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>` +
    `<cols>${widths.join('')}</cols>` +
    `<sheetData>${rows.join('')}</sheetData>` +
    `<autoFilter ref="A${headerRow}:${lastCol}${headerRow + sheet.rows.length}"/>` +
    `</worksheet>`
  );
}

const stylesXml =
  `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
  `<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">` +
  `<numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0.00;[Red]-#,##0.00"/><numFmt numFmtId="165" formatCode="dd-mmm-yyyy"/></numFmts>` +
  `<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="14"/><name val="Calibri"/></font></fonts>` +
  `<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>` +
  `<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>` +
  `<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>` +
  `<cellXfs count="8">` +
  `<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>` + // 0 text
  `<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>` + // 1 bold
  `<xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>` + // 2 number
  `<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>` + // 3 money
  `<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>` + // 4 date
  `<xf numFmtId="164" fontId="1" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/>` + // 5 bold money
  `<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>` + // 6 title
  `<xf numFmtId="3" fontId="1" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyFont="1"/>` + // 7 bold number
  `</cellXfs>` +
  `<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>` +
  `</styleSheet>`;

/** Excel sheet names: max 31 chars, no []:*?/\ and unique. */
function sheetNames(sheets: Sheet[]): string[] {
  const used = new Set<string>();
  return sheets.map((s, i) => {
    let base = s.name.replace(/[[\]:*?/\\]/g, ' ').trim().slice(0, 31) || `Sheet${i + 1}`;
    let name = base;
    for (let n = 2; used.has(name.toLowerCase()); n++) name = `${base.slice(0, 28)} ${n}`;
    used.add(name.toLowerCase());
    return name;
  });
}

export function buildXlsx(sheets: Sheet[]): Uint8Array {
  if (sheets.length === 0) throw new Error('At least one sheet is needed');
  const names = sheetNames(sheets);
  const files: Record<string, Uint8Array> = {
    '[Content_Types].xml': strToU8(
      `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">` +
        `<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>` +
        `<Default Extension="xml" ContentType="application/xml"/>` +
        `<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>` +
        `<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>` +
        sheets
          .map((_, i) => `<Override PartName="/xl/worksheets/sheet${i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`)
          .join('') +
        `</Types>`,
    ),
    '_rels/.rels': strToU8(
      `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        `<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>` +
        `</Relationships>`,
    ),
    'xl/workbook.xml': strToU8(
      `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">` +
        `<sheets>${names.map((n, i) => `<sheet name="${esc(n)}" sheetId="${i + 1}" r:id="rId${i + 1}"/>`).join('')}</sheets>` +
        `<definedNames>${sheets
          .map((s, i) => {
            const header = (s.title?.length ? s.title.length + 1 : 0) + 1;
            const last = colName(Math.max(s.columns.length - 1, 0));
            return `<definedName name="_xlnm._FilterDatabase" localSheetId="${i}" hidden="1">'${esc(names[i].replace(/'/g, "''"))}'!$A$${header}:$${last}$${header + s.rows.length}</definedName>`;
          })
          .join('')}</definedNames>` +
        `</workbook>`,
    ),
    'xl/_rels/workbook.xml.rels': strToU8(
      `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">` +
        sheets
          .map((_, i) => `<Relationship Id="rId${i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${i + 1}.xml"/>`)
          .join('') +
        `<Relationship Id="rId${sheets.length + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>` +
        `</Relationships>`,
    ),
    'xl/styles.xml': strToU8(stylesXml),
  };
  sheets.forEach((s, i) => {
    files[`xl/worksheets/sheet${i + 1}.xml`] = strToU8(sheetXml(s));
  });
  return zipSync(files, { level: 6 });
}

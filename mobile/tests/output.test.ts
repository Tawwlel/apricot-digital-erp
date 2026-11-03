import assert from 'node:assert/strict';
import { test } from 'node:test';
import { strFromU8, unzipSync } from 'fflate';
import { PDFDocument, rgb } from 'pdf-lib';
import { amountInWords } from '../src/lib/amountWords.ts';
import { dayBookSheet, documentSheet, fileName, khataSheet, registerSheet, trialBalanceSheet } from '../src/lib/exports.ts';
import { buildDocumentPdf, pdfSafe, samplePrintData, type PrintData } from '../src/lib/invoicePdf.ts';
import { buildXlsx, excelDate } from '../src/lib/xlsx.ts';

test('amount in words uses lakh and crore', () => {
  assert.equal(amountInWords(0), 'Rupees Zero Only');
  assert.equal(amountInWords(115), 'Rupees One Hundred Fifteen Only');
  assert.equal(amountInWords(125000), 'Rupees One Lakh Twenty Five Thousand Only');
  assert.equal(amountInWords(163900.5), 'Rupees One Lakh Sixty Three Thousand Nine Hundred and Fifty Paisa Only');
  assert.equal(amountInWords(25_00_00_000), 'Rupees Twenty Five Crore Only');
  assert.equal(amountInWords(1_23_45_67_890), 'Rupees One Arab Twenty Three Crore Forty Five Lakh Sixty Seven Thousand Eight Hundred Ninety Only');
});

test('text the PDF fonts cannot draw is replaced, not crashed on', () => {
  assert.equal(pdfSafe('Rafiq “Steel” – Lahore'), 'Rafiq "Steel" - Lahore');
  assert.equal(pdfSafe('علی ٹریڈرز'), '??? ??????');
  assert.equal(pdfSafe(null), '');
});

test('plain invoice renders as a one-page A4 PDF', async () => {
  const bytes = await buildDocumentPdf(samplePrintData('Alpha Steel'));
  const pdf = await PDFDocument.load(bytes);
  assert.equal(pdf.getPageCount(), 1);
  assert.equal(Math.round(pdf.getPage(0).getWidth()), 595);
  assert.match(pdf.getTitle() ?? '', /SALES INVOICE INV-SAMPLE-0001/);
});

test('long invoices flow onto more pages', async () => {
  const data = samplePrintData('Alpha Steel');
  data.lines = Array.from({ length: 90 }, (_, i) => ({
    ...data.lines[0],
    line_no: i + 1,
    description: i % 7 === 0 ? 'A very long item description that has to wrap onto a second line in the item column of the table' : `Item ${i + 1}`,
  }));
  const pdf = await PDFDocument.load(await buildDocumentPdf(data));
  assert.ok(pdf.getPageCount() >= 3, `expected at least 3 pages, got ${pdf.getPageCount()}`);
});

test('prints on top of the company letterhead, page size included', async () => {
  // A fake letterhead: Letter size with a coloured header band.
  const lh = await PDFDocument.create();
  const page = lh.addPage([612, 792]);
  page.drawRectangle({ x: 0, y: 692, width: 612, height: 100, color: rgb(0.1, 0.3, 0.6) });
  const letterhead = await lh.save();

  const data = samplePrintData('Alpha Steel', { top: 130, bottom: 70 });
  data.lines = Array.from({ length: 40 }, (_, i) => ({ ...data.lines[1], line_no: i + 1 }));
  const pdf = await PDFDocument.load(await buildDocumentPdf(data, letterhead));
  assert.ok(pdf.getPageCount() >= 2);
  for (const p of pdf.getPages()) assert.equal(p.getWidth(), 612);
});

test('cancelled documents and names in Urdu still render', async () => {
  const data: PrintData = samplePrintData('علی سٹیل');
  data.document.status = 'cancelled';
  data.document.cancel_reason = 'Wrong rate';
  data.partner = { name: 'کراچی ٹریڈرز' };
  const pdf = await PDFDocument.load(await buildDocumentPdf(data));
  assert.equal(pdf.getPageCount(), 1);
});

test('excel dates are day serials from 1899-12-30', () => {
  assert.equal(excelDate('1900-01-01'), 2);
  assert.equal(excelDate('2026-11-03'), 46329);
  assert.equal(excelDate('bad'), null);
});

test('xlsx contains the workbook parts, typed cells and escaped text', () => {
  const sheet = khataSheet('Alpha Steel', 'Gulberg <Hardware> & Co', [
    { entry_date: '2026-11-01', reference: 'INV-2611-00001', description: 'Sale', debit: 31000, credit: 0, balance: 31000 },
    { entry_date: '2026-11-02', reference: 'PAY-1', description: 'Received cash', debit: 0, credit: 5000, balance: 26000 },
  ]);
  const files = unzipSync(buildXlsx([sheet, { ...sheet, name: 'Khata' }]));
  for (const part of ['[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', 'xl/styles.xml', 'xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml']) {
    assert.ok(files[part], `missing ${part}`);
  }
  const xml = strFromU8(files['xl/worksheets/sheet1.xml']);
  assert.match(xml, /Gulberg &lt;Hardware&gt; &amp; Co/);
  assert.match(xml, /<c r="A5" s="4"><v>46327<\/v><\/c>/); // first data row: 2 title rows, a spacer, then the header
  assert.match(xml, /<c r="F6" s="3"><v>26000<\/v><\/c>/);
  assert.match(xml, /<c r="D7" s="5"><v>31000<\/v><\/c>/); // bold totals
  const wb = strFromU8(files['xl/workbook.xml']);
  assert.match(wb, /name="Khata"/);
  assert.match(wb, /name="Khata 2"/); // duplicate sheet names are made unique
});

test('register totals leave out cancelled documents', () => {
  const row = (n: string, total: number, status = 'posted') => ({
    doc_type: 'sale_invoice' as const, doc_number: n, status, issue_date: '2026-11-03', partner_name: 'X',
    item_count: 1, subtotal_amount: total, tax_total: 0, logistics_charge: 0, discount_amount: 0, grand_total: total,
  });
  const s = registerSheet('Alpha', 'Sales', [row('1', 1000), row('2', 500, 'cancelled'), row('3', 250.25)], 'Nov 2026');
  assert.equal(s.footer?.[9], 1250.25);
  assert.equal(s.footer?.[3], 'Total (2 documents)');
});

test('document sheet and file names', () => {
  const s = documentSheet(samplePrintData('Alpha Steel'));
  assert.equal(s.rows.length, 4); // 2 items + delivery + discount
  assert.equal(s.footer?.[7], 163900);
  assert.equal(fileName('INV-2611-00001', 'Gulberg/Hardware: "Main"'), 'INV-2611-00001 Gulberg-Hardware- -Main-');
});

test('trial balance and day book sheets total both sides', () => {
  const tb = trialBalanceSheet('Alpha', '2026-11-03', [
    { code: '1000', name: 'Cash', kind: 'asset', debit_balance: 26000, credit_balance: 0 },
    { code: '4000', name: 'Sales', kind: 'income', debit_balance: 0, credit_balance: 26000 },
  ], true);
  assert.deepEqual(tb.footer?.slice(3), [26000, 26000]);
  assert.match(tb.title?.[2] ?? '', /Vault/);
  const day = dayBookSheet('Alpha', '03 Nov 2026', [
    { entry_date: '2026-11-03', reference: 'INV-1', description: 'Sale', account_code: '1100', account_name: 'Receivable', partner_name: 'X', debit: 100.1, credit: 0 },
    { entry_date: '2026-11-03', reference: 'INV-1', description: 'Sale', account_code: '4000', account_name: 'Sales', partner_name: null, debit: 0, credit: 100.1 },
  ]);
  assert.deepEqual(day.footer?.slice(5), [100.1, 100.1]);
  assert.equal(day.rows[0][3], '1100 Receivable');
});

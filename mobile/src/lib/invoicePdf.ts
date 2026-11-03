/**
 * Draws a trade document as a PDF, on the device.
 *
 * With a letterhead, every page is a copy of the company's own blank
 * letterhead and we write only inside the margins they chose, so their
 * logo, address and footer stay exactly as printed today. Without one we
 * draw a clean header from the business details.
 *
 * Pure TypeScript (pdf-lib), so the same code runs on Android, iOS, the
 * desktop app and in unit tests, with or without a connection.
 */
import { degrees, PDFDocument, rgb, StandardFonts, type PDFFont, type PDFPage } from 'pdf-lib';
import { amountInWords } from './amountWords.ts';
import { formatPKR } from './format.ts';

export type DocType = 'sale_invoice' | 'purchase_invoice' | 'purchase_order' | 'quotation' | 'credit_note' | 'debit_note';

export type PrintLine = {
  line_no: number;
  description: string;
  brand?: string | null;
  unit_of_measure: string;
  quantity: number;
  unit_price: number;
  discount_amount: number;
  tax_rate_percent: number;
  line_total: number;
  tax_amount: number;
  batch_code?: string | null;
};

export type PrintLayout = { top?: number; bottom?: number; left?: number; right?: number };

export type PrintData = {
  document: {
    id: string;
    doc_type: DocType;
    doc_number: string | null;
    status: 'draft' | 'posted' | 'cancelled';
    tax_mode: 'commercial_kacha' | 'formal_fbr_gst';
    issue_date: string;
    due_date?: string | null;
    eta_date?: string | null;
    bilty_number?: string | null;
    logistics_charge: number;
    discount_amount: number;
    shortage_deduction: number;
    subtotal_amount: number;
    tax_total: number;
    grand_total: number;
    notes?: string | null;
    cancel_reason?: string | null;
  };
  lines: PrintLine[];
  business: { name: string; city?: string | null; ntn?: string | null; strn?: string | null; phone?: string | null; address?: string | null };
  partner: {
    name: string;
    phone_whatsapp?: string | null;
    area_location?: string | null;
    city?: string | null;
    ntn?: string | null;
    strn?: string | null;
  } | null;
  partner_balance?: number | null;
  template?: { field_layout?: PrintLayout | null; font_size?: number | null } | null;
};

export const docTitles: Record<DocType, string> = {
  sale_invoice: 'SALES INVOICE',
  purchase_invoice: 'PURCHASE BILL',
  purchase_order: 'PURCHASE ORDER',
  quotation: 'QUOTATION',
  credit_note: 'CREDIT NOTE (SALES RETURN)',
  debit_note: 'DEBIT NOTE (PURCHASE RETURN)',
};

const isSaleSide = (t: DocType) => t === 'sale_invoice' || t === 'quotation' || t === 'credit_note';

const A4: [number, number] = [595.28, 841.89];
const ink = rgb(0.11, 0.11, 0.13);
const muted = rgb(0.42, 0.42, 0.46);
const rule = rgb(0.85, 0.85, 0.87);
const band = rgb(0.95, 0.95, 0.96);
const accent = rgb(0.93, 0.47, 0.18); // apricot

/** Standard PDF fonts only cover Latin-1. Replace anything else so a name in Urdu script never breaks a print. */
export function pdfSafe(text: string | null | undefined): string {
  return (text ?? '')
    .replace(/[‘’]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/[–—]/g, '-')
    .replace(/…/g, '...')
    .replace(/[\t\r]/g, ' ')
    .replace(/[^\n\x20-\x7E -ÿ]/g, '?');
}

const money = (n: number) => formatPKR(n).replace('Rs ', '');
const qty = (n: number) => String(Math.round(n * 1000) / 1000);

export function formatDocDate(iso: string | null | undefined): string {
  if (!iso) return '';
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${String(d).padStart(2, '0')} ${months[m - 1]} ${y}`;
}

/** Greedy word wrap to a width; very long words are split. */
export function wrapText(text: string, font: PDFFont, size: number, width: number): string[] {
  const out: string[] = [];
  for (const para of pdfSafe(text).split('\n')) {
    let line = '';
    for (const word of para.split(/\s+/).filter(Boolean)) {
      const candidate = line ? `${line} ${word}` : word;
      if (font.widthOfTextAtSize(candidate, size) <= width) {
        line = candidate;
        continue;
      }
      if (line) out.push(line);
      let rest = word;
      while (font.widthOfTextAtSize(rest, size) > width && rest.length > 1) {
        let cut = rest.length - 1;
        while (cut > 1 && font.widthOfTextAtSize(rest.slice(0, cut), size) > width) cut--;
        out.push(rest.slice(0, cut));
        rest = rest.slice(cut);
      }
      line = rest;
    }
    out.push(line);
  }
  return out.length ? out : [''];
}

type Ctx = {
  pdf: PDFDocument;
  font: PDFFont;
  bold: PDFFont;
  size: number;
  width: number;
  height: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
  letterhead: PDFDocument | null;
  pages: PDFPage[];
};

async function newPage(c: Ctx): Promise<PDFPage> {
  let page: PDFPage;
  if (c.letterhead) {
    const [copy] = await c.pdf.copyPages(c.letterhead, [0]);
    page = c.pdf.addPage(copy);
  } else {
    page = c.pdf.addPage([c.width, c.height]);
  }
  c.pages.push(page);
  return page;
}

function text(page: PDFPage, s: string, x: number, y: number, font: PDFFont, size: number, color = ink) {
  page.drawText(pdfSafe(s), { x, y, font, size, color });
}

function textRight(page: PDFPage, s: string, xRight: number, y: number, font: PDFFont, size: number, color = ink) {
  const safe = pdfSafe(s);
  page.drawText(safe, { x: xRight - font.widthOfTextAtSize(safe, size), y, font, size, color });
}

/**
 * Build the PDF. Pass the blank letterhead file to print on it; leave it
 * out for the plain Apricot layout.
 */
export async function buildDocumentPdf(data: PrintData, letterheadBytes?: Uint8Array | ArrayBuffer | null): Promise<Uint8Array> {
  const pdf = await PDFDocument.create();
  const letterhead = letterheadBytes ? await PDFDocument.load(letterheadBytes, { ignoreEncryption: true }) : null;
  const [width, height] = letterhead ? (() => {
    const p = letterhead.getPage(0);
    return [p.getWidth(), p.getHeight()] as [number, number];
  })() : A4;

  const layout = data.template?.field_layout ?? {};
  const c: Ctx = {
    pdf,
    font: await pdf.embedFont(StandardFonts.Helvetica),
    bold: await pdf.embedFont(StandardFonts.HelveticaBold),
    size: Math.min(Math.max(data.template?.font_size ?? 10, 7), 14),
    width,
    height,
    left: layout.left ?? 40,
    right: width - (layout.right ?? 40),
    top: height - (layout.top ?? (letterhead ? 150 : 40)),
    bottom: layout.bottom ?? (letterhead ? 80 : 40),
    letterhead,
    pages: [],
  };

  const doc = data.document;
  const title = doc.doc_type === 'sale_invoice' && doc.tax_mode === 'formal_fbr_gst' ? 'SALES TAX INVOICE' : docTitles[doc.doc_type];
  pdf.setTitle(`${title} ${doc.doc_number ?? ''}`.trim());
  pdf.setAuthor(pdfSafe(data.business.name));
  pdf.setCreator('Apricot');
  pdf.setProducer('Apricot');

  let page = await newPage(c);
  let y = c.top;
  const s = c.size;

  // ---- Header -------------------------------------------------------------
  if (!letterhead) {
    text(page, data.business.name, c.left, y - 18, c.bold, 18);
    let hy = y - 32;
    const contact = [data.business.address, data.business.city].filter(Boolean).join(', ');
    if (contact) { text(page, contact, c.left, hy, c.font, s - 1, muted); hy -= s + 2; }
    if (data.business.phone) { text(page, `Phone: ${data.business.phone}`, c.left, hy, c.font, s - 1, muted); hy -= s + 2; }
    const tax = [data.business.ntn && `NTN ${data.business.ntn}`, data.business.strn && `STRN ${data.business.strn}`].filter(Boolean).join('   ');
    if (tax) { text(page, tax, c.left, hy, c.font, s - 1, muted); hy -= s + 2; }
    textRight(page, title, c.right, y - 18, c.bold, 14, accent);
    y = Math.min(hy, y - 40) - 6;
    page.drawLine({ start: { x: c.left, y }, end: { x: c.right, y }, thickness: 1, color: rule });
    y -= 18;
  } else {
    textRight(page, title, c.right, y - 14, c.bold, 14, accent);
    y -= 30;
  }

  // ---- Party and document details -----------------------------------------
  const metaRows: [string, string][] = [
    [doc.doc_type === 'quotation' ? 'Quotation no.' : doc.doc_type === 'purchase_order' ? 'PO no.' : 'Number', doc.doc_number ?? 'Draft'],
    ['Date', formatDocDate(doc.issue_date)],
  ];
  if (doc.due_date) metaRows.push(['Due date', formatDocDate(doc.due_date)]);
  if (doc.eta_date) metaRows.push(['Delivery by', formatDocDate(doc.eta_date)]);
  if (doc.bilty_number) metaRows.push(['Bilty no.', doc.bilty_number]);

  const startY = y;
  text(page, isSaleSide(doc.doc_type) ? 'BILL TO' : 'SUPPLIER', c.left, y, c.bold, s - 2, muted);
  y -= s + 4;
  const p = data.partner;
  const partnerLines = [
    p?.area_location && p?.city ? `${p.area_location}, ${p.city}` : p?.area_location || p?.city,
    p?.phone_whatsapp && `Phone: ${p.phone_whatsapp}`,
    [p?.ntn && `NTN ${p.ntn}`, p?.strn && `STRN ${p.strn}`].filter(Boolean).join('   '),
  ].filter(Boolean) as string[];
  for (const l of wrapText(p?.name ?? 'Walk-in customer', c.bold, s + 2, (c.right - c.left) * 0.55)) {
    text(page, l, c.left, y, c.bold, s + 2);
    y -= s + 5;
  }
  for (const l of partnerLines) {
    text(page, l, c.left, y, c.font, s - 1, muted);
    y -= s + 2;
  }

  let my = startY;
  const labelX = c.right - 190;
  for (const [k, v] of metaRows) {
    text(page, k, labelX, my, c.font, s - 1, muted);
    textRight(page, v, c.right, my, c.bold, s);
    my -= s + 5;
  }
  y = Math.min(y, my) - 14;

  // ---- Lines table --------------------------------------------------------
  const hasTax = data.lines.some((l) => l.tax_amount > 0);
  const hasDiscount = data.lines.some((l) => l.discount_amount > 0);
  const w = c.right - c.left;
  // right edges of the numeric columns
  const cols = {
    no: c.left + 6,
    item: c.left + 26,
    amount: c.right - 6,
    tax: c.right - 6 - 78,
    disc: c.right - 6 - 78 - (hasTax ? 62 : 0),
    rate: c.right - 6 - 78 - (hasTax ? 62 : 0) - (hasDiscount ? 56 : 0),
    unit: 0,
    qty: 0,
  };
  cols.unit = cols.rate - 72;
  cols.qty = cols.unit - 44;
  const itemWidth = cols.qty - 52 - cols.item;
  const rowPad = 5;
  const lh = s + 3;
  const footerReserve = s + 8; // page number line

  const drawHead = (pg: PDFPage, yy: number) => {
    pg.drawRectangle({ x: c.left, y: yy - 6, width: w, height: s + 12, color: band });
    const hs = s - 1;
    text(pg, '#', cols.no, yy, c.bold, hs, muted);
    text(pg, 'Item', cols.item, yy, c.bold, hs, muted);
    textRight(pg, 'Qty', cols.qty, yy, c.bold, hs, muted);
    text(pg, 'Unit', cols.qty + 6, yy, c.bold, hs, muted);
    textRight(pg, 'Rate', cols.rate, yy, c.bold, hs, muted);
    if (hasDiscount) textRight(pg, 'Disc.', cols.disc, yy, c.bold, hs, muted);
    if (hasTax) textRight(pg, 'Tax', cols.tax, yy, c.bold, hs, muted);
    textRight(pg, 'Amount', cols.amount, yy, c.bold, hs, muted);
    return yy - 8;
  };

  y = drawHead(page, y);
  let n = 0;
  for (const l of data.lines) {
    n++;
    const desc = [l.description, l.brand && `(${l.brand})`, l.batch_code && `Batch ${l.batch_code}`].filter(Boolean).join(' ');
    const wrapped = wrapText(desc, c.font, s, itemWidth);
    const rowH = wrapped.length * lh + rowPad * 2 - 3;
    if (y - rowH < c.bottom + footerReserve) {
      page = await newPage(c);
      y = drawHead(page, c.top - 4);
    }
    const base = y - rowPad - s + 3;
    text(page, String(n), cols.no, base, c.font, s, muted);
    wrapped.forEach((t, i) => text(page, t, cols.item, base - i * lh, c.font, s));
    textRight(page, qty(l.quantity), cols.qty, base, c.font, s);
    text(page, l.unit_of_measure, cols.qty + 6, base, c.font, s - 1, muted);
    textRight(page, money(l.unit_price), cols.rate, base, c.font, s);
    if (hasDiscount) textRight(page, l.discount_amount ? money(l.discount_amount) : '', cols.disc, base, c.font, s);
    if (hasTax) textRight(page, l.tax_amount ? `${money(l.tax_amount)}` : '', cols.tax, base, c.font, s);
    textRight(page, money(l.line_total + l.tax_amount), cols.amount, base, c.bold, s);
    y -= rowH;
    page.drawLine({ start: { x: c.left, y }, end: { x: c.right, y }, thickness: 0.5, color: rule });
  }

  // ---- Totals -------------------------------------------------------------
  const totals: [string, number, boolean?][] = [['Subtotal', doc.subtotal_amount]];
  if (doc.tax_total) totals.push([doc.tax_mode === 'formal_fbr_gst' ? 'Sales tax (GST)' : 'Tax', doc.tax_total]);
  if (doc.logistics_charge) totals.push(['Delivery / freight', doc.logistics_charge]);
  if (doc.discount_amount) totals.push(['Discount', -doc.discount_amount]);
  if (doc.shortage_deduction) totals.push(['Shortage deduction', -doc.shortage_deduction]);
  totals.push(['Total', doc.grand_total, true]);

  const showBalance = doc.doc_type === 'sale_invoice' && doc.status === 'posted' && data.partner_balance != null;
  const words = wrapText(amountInWords(doc.grand_total), c.font, s - 1, w * 0.5);
  const notes = doc.notes ? wrapText(doc.notes, c.font, s - 1, w * 0.5) : [];
  const blockH = Math.max(totals.length * (s + 7) + 10 + (showBalance ? s + 14 : 0), (words.length + notes.length + 2) * (s + 3));
  if (y - blockH - 20 < c.bottom + footerReserve) {
    page = await newPage(c);
    y = c.top - 4;
  }
  y -= 14;
  const tLabel = c.right - 200;
  let ty = y;
  for (const [label, value, strong] of totals) {
    if (strong) {
      ty -= 6;
      page.drawRectangle({ x: tLabel - 8, y: ty - 6, width: c.right - tLabel + 8, height: s + 12, color: band });
      text(page, label, tLabel, ty, c.bold, s + 1);
      textRight(page, formatPKR(value), cols.amount, ty, c.bold, s + 2);
    } else {
      text(page, label, tLabel, ty, c.font, s, muted);
      textRight(page, value < 0 ? `- ${money(-value)}` : money(value), cols.amount, ty, c.font, s);
    }
    ty -= s + 7;
  }
  if (showBalance) {
    ty -= 6;
    const bal = data.partner_balance!;
    text(page, 'Khata balance', tLabel, ty, c.font, s, muted);
    textRight(page, `${formatPKR(Math.abs(bal))} ${bal >= 0 ? 'due' : 'advance'}`, cols.amount, ty, c.bold, s);
    ty -= s + 7;
  }

  let wy = y;
  text(page, 'Amount in words', c.left, wy, c.bold, s - 2, muted);
  wy -= s + 2;
  for (const l of words) { text(page, l, c.left, wy, c.font, s - 1); wy -= s + 2; }
  if (notes.length) {
    wy -= 6;
    text(page, 'Notes', c.left, wy, c.bold, s - 2, muted);
    wy -= s + 2;
    for (const l of notes) { text(page, l, c.left, wy, c.font, s - 1); wy -= s + 2; }
  }
  y = Math.min(ty, wy) - 10;

  if (!letterhead && y - 50 > c.bottom + footerReserve) {
    // Signature line on the plain layout; a letterhead usually has its own.
    const sy = c.bottom + footerReserve + 30;
    page.drawLine({ start: { x: c.right - 160, y: sy }, end: { x: c.right, y: sy }, thickness: 0.5, color: muted });
    textRight(page, 'Authorised signature', c.right, sy - s - 2, c.font, s - 2, muted);
  }

  // ---- Every page: watermark and page numbers --------------------------------
  const stamp = doc.status === 'cancelled' ? 'CANCELLED' : doc.status === 'draft' ? 'DRAFT' : null;
  c.pages.forEach((pg, i) => {
    if (stamp) {
      const size = 90;
      const tw = c.bold.widthOfTextAtSize(stamp, size);
      pg.drawText(stamp, {
        x: c.width / 2 - (tw / 2) * Math.cos(Math.PI / 6),
        y: c.height / 2 - (tw / 2) * Math.sin(Math.PI / 6),
        size,
        font: c.bold,
        color: doc.status === 'cancelled' ? rgb(0.85, 0.2, 0.2) : muted,
        opacity: 0.15,
        rotate: degrees(30),
      });
    }
    const label = c.pages.length > 1 ? `Page ${i + 1} of ${c.pages.length}` : '';
    const left = `${doc.doc_number ?? 'Draft'}${stamp === 'CANCELLED' && doc.cancel_reason ? ` - cancelled: ${doc.cancel_reason}` : ''}`;
    text(pg, left, c.left, c.bottom, c.font, s - 2, muted);
    if (label) textRight(pg, label, c.right, c.bottom, c.font, s - 2, muted);
  });

  return pdf.save();
}

/** A realistic two-item invoice, for previewing a letterhead before any real sale. */
export function samplePrintData(businessName: string, layout?: PrintLayout): PrintData {
  const today = new Date().toISOString().slice(0, 10);
  return {
    document: {
      id: 'sample',
      doc_type: 'sale_invoice',
      doc_number: 'INV-SAMPLE-0001',
      status: 'posted',
      tax_mode: 'commercial_kacha',
      issue_date: today,
      logistics_charge: 2000,
      discount_amount: 500,
      shortage_deduction: 0,
      subtotal_amount: 162400,
      tax_total: 0,
      grand_total: 163900,
      notes: 'Goods once sold will not be taken back. Payment within 15 days.',
    },
    lines: [
      { line_no: 1, description: 'Steel Bar 12mm Grade 60', unit_of_measure: 'ton', quantity: 0.5, unit_price: 260000, discount_amount: 0, tax_rate_percent: 0, line_total: 130000, tax_amount: 0 },
      { line_no: 2, description: 'Angle Iron 2"', unit_of_measure: 'kg', quantity: 108, unit_price: 300, discount_amount: 0, tax_rate_percent: 0, line_total: 32400, tax_amount: 0 },
    ],
    business: { name: businessName, city: 'Lahore' },
    partner: { name: 'Sample Customer Traders', area_location: 'Badami Bagh', city: 'Lahore', phone_whatsapp: '+923001234567' },
    partner_balance: 163900,
    template: { field_layout: layout ?? null },
  };
}

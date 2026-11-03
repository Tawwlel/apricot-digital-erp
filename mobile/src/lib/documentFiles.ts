/** Builds a document's PDF and Excel files and the WhatsApp message that goes with them. */
import type { PrintDocument } from './api';
import { documentSheet, fileName } from './exports';
import { formatPKR } from './format';
import { buildDocumentPdf, docTitles } from './invoicePdf';
import { loadLetterhead } from './output';
import { buildXlsx } from './xlsx';

export type RenderedPdf = { bytes: Uint8Array; usedLetterhead: boolean; letterheadError?: string };

/** Uses the company letterhead when there is one; falls back to the plain layout if it cannot be loaded. */
export async function renderDocumentPdf(data: PrintDocument): Promise<RenderedPdf> {
  if (data.template?.blank_pdf_path) {
    try {
      const letterhead = await loadLetterhead(data.template.blank_pdf_path);
      return { bytes: await buildDocumentPdf(data, letterhead), usedLetterhead: true };
    } catch (e) {
      const bytes = await buildDocumentPdf({ ...data, template: null });
      return { bytes, usedLetterhead: false, letterheadError: e instanceof Error ? e.message : String(e) };
    }
  }
  return { bytes: await buildDocumentPdf(data), usedLetterhead: false };
}

export function documentFileName(data: PrintDocument, ext: 'pdf' | 'xlsx'): string {
  return `${fileName(data.document.doc_number ?? 'Draft', data.partner?.name)}.${ext}`;
}

export function documentXlsx(data: PrintDocument): Uint8Array {
  return buildXlsx([documentSheet(data)]);
}

/** Polite, short and in the format people already send by hand. */
export function whatsappMessage(data: PrintDocument, link?: string): string {
  const d = data.document;
  const title = docTitles[d.doc_type].toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
  const lines = [
    `Assalam o Alaikum${data.partner?.name ? ` ${data.partner.name}` : ''},`,
    '',
    `${title} ${d.doc_number ?? ''} from ${data.business.name}`.replace(/\s+/g, ' ').trim(),
    `Amount: ${formatPKR(d.grand_total)}`,
  ];
  if (d.doc_type === 'sale_invoice' && data.partner_balance != null && data.partner_balance > 0) {
    lines.push(`Total balance due: ${formatPKR(data.partner_balance)}`);
  }
  if (link) lines.push('', `View or download the PDF: ${link}`);
  lines.push('', 'Shukriya');
  return lines.join('\n');
}

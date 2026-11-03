/** Turns app data into Excel sheets. Pure, so it is unit tested. */
import { docTitles, type DocType, type PrintData } from './invoicePdf.ts';
import type { Sheet } from './xlsx.ts';

type KhataRow = { entry_date: string | null; reference: string; description: string; debit: number; credit: number; balance: number };
type RegisterRow = {
  doc_type: DocType;
  doc_number: string | null;
  status: string;
  issue_date: string;
  partner_name: string | null;
  item_count: number;
  subtotal_amount: number;
  tax_total: number;
  logistics_charge: number;
  discount_amount: number;
  grand_total: number;
};
type StockRow = {
  name: string;
  product_type: string;
  brand_company_name: string | null;
  unit_of_measure: string;
  on_hand: number;
  default_sale_price: number | null;
  last_order_rate: number | null;
  last_order_date: string | null;
  last_supplier_name: string | null;
};

const round2 = (n: number) => Math.round(n * 100) / 100;
const sum = <T>(rows: T[], f: (r: T) => number) => round2(rows.reduce((a, r) => a + f(r), 0));

export function khataSheet(business: string, partner: string, rows: KhataRow[], period?: string): Sheet {
  const last = rows[rows.length - 1];
  return {
    name: 'Khata',
    title: [business, `Khata: ${partner}`, ...(period ? [period] : [])],
    columns: [
      { header: 'Date', kind: 'date' },
      { header: 'Reference' },
      { header: 'Details' },
      { header: 'Debit (Lena)', kind: 'money' },
      { header: 'Credit (Dena)', kind: 'money' },
      { header: 'Balance', kind: 'money' },
    ],
    rows: rows.map((r) => [r.entry_date, r.reference, r.description, r.debit || null, r.credit || null, r.balance]),
    footer: ['', '', 'Total', sum(rows, (r) => r.debit), sum(rows, (r) => r.credit), last ? last.balance : 0],
  };
}

export function registerSheet(business: string, title: string, rows: RegisterRow[], period: string): Sheet {
  const live = rows.filter((r) => r.status !== 'cancelled');
  return {
    name: title,
    title: [business, title, period],
    columns: [
      { header: 'Date', kind: 'date' },
      { header: 'Number' },
      { header: 'Type' },
      { header: 'Party' },
      { header: 'Items', kind: 'number' },
      { header: 'Subtotal', kind: 'money' },
      { header: 'Tax', kind: 'money' },
      { header: 'Delivery', kind: 'money' },
      { header: 'Discount', kind: 'money' },
      { header: 'Total', kind: 'money' },
      { header: 'Status' },
    ],
    rows: rows.map((r) => [
      r.issue_date,
      r.doc_number,
      docTitles[r.doc_type] ?? r.doc_type,
      r.partner_name,
      r.item_count,
      r.subtotal_amount,
      r.tax_total,
      r.logistics_charge,
      r.discount_amount,
      r.grand_total,
      r.status === 'cancelled' ? 'Cancelled' : 'Posted',
    ]),
    // Cancelled documents are listed but not counted.
    footer: [
      '',
      '',
      '',
      `Total (${live.length} documents)`,
      sum(live, (r) => r.item_count),
      sum(live, (r) => r.subtotal_amount),
      sum(live, (r) => r.tax_total),
      sum(live, (r) => r.logistics_charge),
      sum(live, (r) => r.discount_amount),
      sum(live, (r) => r.grand_total),
      '',
    ],
  };
}

export function stockSheet(business: string, rows: StockRow[]): Sheet {
  return {
    name: 'Stock',
    title: [business, `Stock list, ${new Date().toISOString().slice(0, 10)}`],
    columns: [
      { header: 'Item' },
      { header: 'Type' },
      { header: 'Brand' },
      { header: 'Unit' },
      { header: 'In stock', kind: 'number' },
      { header: 'Sale price', kind: 'money' },
      { header: 'Last purchase rate', kind: 'money' },
      { header: 'Last purchase', kind: 'date' },
      { header: 'Last supplier' },
    ],
    rows: rows.map((r) => [
      r.name,
      r.product_type === 'raw_material' ? 'Raw material' : 'Finished good',
      r.brand_company_name,
      r.unit_of_measure,
      r.on_hand,
      r.default_sale_price,
      r.last_order_rate,
      r.last_order_date,
      r.last_supplier_name,
    ]),
  };
}

export function documentSheet(data: PrintData): Sheet {
  const d = data.document;
  const title = `${docTitles[d.doc_type]} ${d.doc_number ?? 'Draft'}`;
  return {
    name: d.doc_number ?? 'Document',
    title: [data.business.name, title, `${data.partner?.name ?? ''}, ${d.issue_date}`],
    columns: [
      { header: '#', kind: 'number' },
      { header: 'Item' },
      { header: 'Qty', kind: 'number' },
      { header: 'Unit' },
      { header: 'Rate', kind: 'money' },
      { header: 'Discount', kind: 'money' },
      { header: 'Tax', kind: 'money' },
      { header: 'Amount', kind: 'money' },
    ],
    rows: [
      ...data.lines.map((l, i) => [
        i + 1,
        l.description,
        l.quantity,
        l.unit_of_measure,
        l.unit_price,
        l.discount_amount || null,
        l.tax_amount || null,
        round2(l.line_total + l.tax_amount),
      ]),
      ...(d.logistics_charge ? [[null, 'Delivery / freight', null, null, null, null, null, d.logistics_charge]] : []),
      ...(d.discount_amount ? [[null, 'Discount', null, null, null, null, null, -d.discount_amount]] : []),
      ...(d.shortage_deduction ? [[null, 'Shortage deduction', null, null, null, null, null, -d.shortage_deduction]] : []),
    ],
    footer: [null, 'Total', null, null, null, null, null, d.grand_total],
  };
}

type TbRow = { code: string; name: string; kind: string; debit_balance: number; credit_balance: number };
type DayRow = { entry_date: string; reference: string; description: string; account_code: string; account_name: string; partner_name: string | null; debit: number; credit: number };
type AccountLedgerRow = KhataRow & { partner_name: string | null };

const kindLabel: Record<string, string> = { asset: 'Asset', liability: 'Liability', equity: 'Equity', income: 'Income', expense: 'Expense' };

export function trialBalanceSheet(business: string, asOf: string, rows: TbRow[], restricted = false): Sheet {
  return {
    name: 'Trial balance',
    title: [business, `Trial balance as of ${asOf}`, ...(restricted ? ['Some CEO Vault accounts are not included'] : [])],
    columns: [{ header: 'Code' }, { header: 'Account' }, { header: 'Type' }, { header: 'Debit', kind: 'money' }, { header: 'Credit', kind: 'money' }],
    rows: rows.map((r) => [r.code, r.name, kindLabel[r.kind] ?? r.kind, r.debit_balance || null, r.credit_balance || null]),
    footer: ['', 'Total', '', sum(rows, (r) => r.debit_balance), sum(rows, (r) => r.credit_balance)],
  };
}

export function dayBookSheet(business: string, period: string, rows: DayRow[]): Sheet {
  return {
    name: 'Day book',
    title: [business, `Day book (Roznamcha), ${period}`],
    columns: [
      { header: 'Date', kind: 'date' },
      { header: 'Reference' },
      { header: 'Details' },
      { header: 'Account' },
      { header: 'Party' },
      { header: 'Debit', kind: 'money' },
      { header: 'Credit', kind: 'money' },
    ],
    rows: rows.map((r) => [r.entry_date, r.reference, r.description, `${r.account_code} ${r.account_name}`, r.partner_name, r.debit || null, r.credit || null]),
    footer: ['', '', '', '', 'Total', sum(rows, (r) => r.debit), sum(rows, (r) => r.credit)],
  };
}

export function accountLedgerSheet(business: string, account: string, rows: AccountLedgerRow[], period?: string): Sheet {
  const last = rows[rows.length - 1];
  return {
    name: 'Ledger',
    title: [business, `Ledger: ${account}`, ...(period ? [period] : [])],
    columns: [
      { header: 'Date', kind: 'date' },
      { header: 'Reference' },
      { header: 'Details' },
      { header: 'Party' },
      { header: 'Debit', kind: 'money' },
      { header: 'Credit', kind: 'money' },
      { header: 'Balance (Dr +)', kind: 'money' },
    ],
    rows: rows.map((r) => [r.entry_date, r.reference, r.description, r.partner_name, r.debit || null, r.credit || null, r.balance]),
    footer: ['', '', '', 'Total', sum(rows, (r) => r.debit), sum(rows, (r) => r.credit), last ? last.balance : 0],
  };
}

/** Safe file names: "INV-2611-00001 Gulberg Hardware.pdf" */
export function fileName(...parts: (string | null | undefined)[]): string {
  return parts
    .filter(Boolean)
    .join(' ')
    .replace(/[\\/:*?"<>|\u0000-\u001F]+/g, '-')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 120);
}

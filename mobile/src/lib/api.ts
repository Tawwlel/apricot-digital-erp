/**
 * Apricot API v1 client.
 *
 * Every call that changes money, stock or status goes through a server
 * function (RPC), never a raw table write, so the business rules live in one
 * place and the same calls can be exposed to integrators later.
 * Writes carry a client_ref generated on the phone, which makes retries safe:
 * the server returns the original record instead of creating a duplicate.
 */
import { randomUUID } from 'expo-crypto';
import { toAppError } from './errors';
import type { PrintData, PrintLayout } from './invoicePdf';
import type { Role } from './permissions';
import { supabase } from './supabase';

export type Workspace = {
  business_id: string;
  name: string;
  is_demo: boolean;
  verified: boolean;
  roles: Role[];
  vault_access_until: string | null;
  industry_preset: string;
  size_mode: string;
};

export type BusinessInput = {
  name: string;
  business_role: 'manufacturer' | 'supplier' | 'customer' | 'hybrid';
  size_mode?: 'lite_small' | 'standard_medium' | 'enterprise_large';
  industry_preset?: 'general' | 'steel' | 'textiles' | 'fmcg' | 'electronics';
  business_stage?: 'new_business' | 'existing_business';
  city?: string;
};

export type DocumentLineInput = {
  product_id?: string;
  description?: string;
  unit_of_measure?: string;
  quantity: number;
  unit_price: number;
  discount_amount?: number;
  tax_rate_percent?: number;
  batch_code?: string;
  weight_kg?: number;
};

export type DocumentInput = {
  business_id: string;
  doc_type: 'sale_invoice' | 'purchase_invoice' | 'purchase_order' | 'quotation' | 'credit_note' | 'debit_note';
  partner_id: string;
  lines: DocumentLineInput[];
  issue_date?: string;
  tax_mode?: 'commercial_kacha' | 'formal_fbr_gst';
  logistics_type?: 'in_house' | 'outsourced' | 'none';
  logistics_charge?: number;
  logistics_cost?: number;
  discount_amount?: number;
  notes?: string;
  post?: boolean;
  credit_override_reason?: string;
  client_ref?: string;
};

export type PaymentInput = {
  business_id: string;
  direction: 'money_in' | 'money_out';
  payment_method: 'physical_cash_galla' | 'bank_transfer' | 'mobile_wallet_raast' | 'pdc_cheque';
  partner_id: string;
  amount: number;
  account_id?: string;
  document_id?: string;
  transaction_tid?: string;
  cheque_number?: string;
  pdc_clearance_date?: string;
  notes?: string;
  client_ref?: string;
};

export type PartnerRow = {
  partner_id: string;
  name: string;
  partner_type: 'customer' | 'supplier' | 'both';
  phone_whatsapp: string | null;
  area_location: string | null;
  balance: number;
  is_credit_hold: boolean;
  credit_limit: number;
  last_traded: string | null;
};

export type ProductRow = {
  product_id: string;
  name: string;
  product_type: 'raw_material' | 'finished_good';
  unit_of_measure: string;
  brand_company_name: string | null;
  on_hand: number;
  below_reorder: boolean;
  default_sale_price: number | null;
  default_purchase_price: number | null;
  last_order_date: string | null;
  last_order_rate: number | null;
  last_order_qty: number | null;
  last_supplier_name: string | null;
};

export type LedgerRow = {
  entry_date: string | null;
  entry_id: string | null;
  source_type: 'opening' | 'document' | 'payment' | 'reversal' | string;
  source_id: string | null;
  reference: string;
  description: string;
  debit: number;
  credit: number;
  balance: number;
};

export type DocumentRow = {
  document_id: string;
  doc_type: DocumentInput['doc_type'];
  doc_number: string | null;
  status: 'draft' | 'posted' | 'cancelled';
  partner_id: string | null;
  partner_name: string | null;
  issue_date: string;
  grand_total: number;
  shared_whatsapp_at: string | null;
};

export type PostedDocument = { id: string; doc_number: string | null; grand_total: number; status: string; partner_id: string };

export type QuickDealInput = Omit<DocumentInput, 'partner_id' | 'lines'> & {
  partner_id?: string;
  partner_name?: string;
  partner_phone?: string;
  lines: (DocumentLineInput & { product_name?: string })[];
};

export type PrintDocument = PrintData & {
  document: PrintData['document'] & { pdf_path: string | null; shared_whatsapp_at: string | null };
  partner: (NonNullable<PrintData['partner']> & { id: string }) | null;
  template: { id: string; name: string; blank_pdf_path: string; field_layout: PrintLayout; font_size: number } | null;
};

export type LetterheadTemplate = NonNullable<PrintDocument['template']>;

export type RegisterRow = {
  document_id: string;
  doc_type: DocumentInput['doc_type'];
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

export type AccountRow = { account_id: string; code: string; name: string; kind: string; subtype: string; is_vault_only: boolean; balance: number };

export type TrialBalance = {
  as_of: string;
  accounts: { account_id: string; code: string; name: string; kind: string; subtype: string; total_debit: number; total_credit: number; debit_balance: number; credit_balance: number }[];
  total_debit: number;
  total_credit: number;
  /** Some CEO Vault accounts were left out for this reader, so the totals will not match. */
  restricted: boolean;
};

export type DayBookRow = {
  entry_date: string;
  entry_id: string;
  posted_at: string;
  source_type: string;
  source_id: string | null;
  reference: string;
  description: string;
  account_code: string;
  account_name: string;
  partner_name: string | null;
  debit: number;
  credit: number;
};

export type AccountLedgerRow = LedgerRow & { partner_name: string | null };

export type PocketAccount = { id: string; name: string; subtype: 'cash_galla' | 'bank' | 'mobile_wallet' | 'pdc_in_hand' };

// Supabase returns NUMERIC as strings; convert the fields we do maths on.
const num = (v: unknown) => (v == null ? null : Number(v));
function numbers<T extends Record<string, unknown>>(row: T, keys: (keyof T)[]): T {
  const out = { ...row };
  for (const k of keys) (out as Record<keyof T, unknown>)[k] = num(row[k]);
  return out;
}

async function rpc<T>(fn: string, args: Record<string, unknown>): Promise<T> {
  const { data, error } = await supabase.rpc(fn, args);
  if (error) throw toAppError(error);
  return data as T;
}

export const api = {
  myWorkspaces: () => rpc<Workspace[]>('my_workspaces', {}),

  createBusiness: (input: BusinessInput) => rpc<{ id: string }>('create_business', { p_payload: input }),

  createDemoBusiness: (industry: BusinessInput['industry_preset'] = 'general') =>
    rpc<{ id: string }>('create_demo_business', { p_industry: industry }),

  featureFlags: async (businessId: string) => {
    const rows = await rpc<{ flag_key: string; enabled: boolean }[]>('get_feature_flags', { p_business: businessId });
    return Object.fromEntries(rows.map((r) => [r.flag_key, r.enabled])) as Record<string, boolean>;
  },

  addMember: (businessId: string, contact: string, roles: Role[]) =>
    rpc('add_member', { p_business: businessId, p_contact: contact, p_roles: roles }),

  /** Create (and by default post) a document in one idempotent call. */
  submitDocument: (input: DocumentInput) =>
    rpc<{ id: string; doc_number: string | null; grand_total: number; status: string }>('submit_document', {
      p_payload: { ...input, client_ref: input.client_ref ?? randomUUID() },
    }),

  postDocument: (documentId: string, creditOverrideReason?: string) =>
    rpc('post_document', { p_document: documentId, p_credit_override_reason: creditOverrideReason ?? null }),

  cancelDocument: (documentId: string, reason: string) =>
    rpc('cancel_document', { p_document: documentId, p_reason: reason }),

  recordPayment: (input: PaymentInput) =>
    rpc('record_payment', { p_payload: { ...input, client_ref: input.client_ref ?? randomUUID() } }),

  reversePayment: (paymentId: string, reason: string) =>
    rpc('reverse_payment', { p_payment: paymentId, p_reason: reason }),

  /** Quick Deal: names in, posted invoice out. Creates new clients/items on the fly. */
  submitQuickDeal: (input: QuickDealInput) =>
    rpc<PostedDocument>('submit_quick_deal', {
      p_payload: { ...input, client_ref: input.client_ref ?? randomUUID() },
    }),

  searchPartners: async (businessId: string, query = '', limit = 30) =>
    (await rpc<PartnerRow[]>('search_partners', { p_business: businessId, p_query: query, p_limit: limit })).map((r) =>
      numbers(r, ['balance', 'credit_limit']),
    ),

  searchProducts: async (businessId: string, query = '', limit = 50) =>
    (await rpc<ProductRow[]>('search_products', { p_business: businessId, p_query: query, p_limit: limit })).map((r) =>
      numbers(r, ['on_hand', 'default_sale_price', 'default_purchase_price', 'last_order_rate', 'last_order_qty']),
    ),

  priceHint: async (partnerId: string, productId: string, docType: DocumentInput['doc_type'] = 'sale_invoice') => {
    const rows = await rpc<{ unit_price: number | null; source: string; last_date: string | null; last_quantity: number | null }[]>(
      'price_hint',
      { p_partner: partnerId, p_product: productId, p_doc_type: docType },
    );
    const r = rows[0];
    return r ? numbers(r, ['unit_price', 'last_quantity']) : null;
  },

  partyLedger: async (partnerId: string, from?: string, to?: string) =>
    (await rpc<LedgerRow[]>('party_ledger', { p_partner: partnerId, p_from: from ?? null, p_to: to ?? null })).map((r) =>
      numbers(r, ['debit', 'credit', 'balance']),
    ),

  recentDocuments: async (businessId: string, docTypes?: DocumentInput['doc_type'][], limit = 50) =>
    (await rpc<DocumentRow[]>('recent_documents', { p_business: businessId, p_doc_types: docTypes ?? null, p_limit: limit })).map(
      (r) => numbers(r, ['grand_total']),
    ),

  /** One snapshot with everything needed to draw a document as PDF or Excel. */
  documentForPrint: (documentId: string) => rpc<PrintDocument>('document_for_print', { p_document: documentId }),

  markDocumentOutput: (documentId: string, channel: 'pdf' | 'whatsapp' | 'email' | 'excel' | 'print', pdfPath?: string) =>
    rpc<void>('mark_document_output', { p_document: documentId, p_channel: channel, p_pdf_path: pdfPath ?? null }),

  currentLetterhead: (businessId: string) => rpc<LetterheadTemplate | null>('current_pdf_template', { p_business: businessId }),

  saveLetterhead: (input: { business_id: string; blank_pdf_path: string; field_layout: PrintLayout; page_width_pt?: number; page_height_pt?: number; name?: string }) =>
    rpc<string>('save_pdf_template', { p_payload: { ...input, is_default: true } }),

  clearLetterhead: (businessId: string) => rpc<void>('clear_pdf_template', { p_business: businessId }),

  documentRegister: async (businessId: string, docTypes: DocumentInput['doc_type'][], from: string, to: string) =>
    (await rpc<RegisterRow[]>('document_register', { p_business: businessId, p_doc_types: docTypes, p_from: from, p_to: to })).map((r) =>
      numbers(r, ['subtotal_amount', 'tax_total', 'logistics_charge', 'discount_amount', 'grand_total']),
    ),

  chartOfAccounts: async (businessId: string) =>
    (await rpc<AccountRow[]>('chart_of_accounts', { p_business: businessId })).map((r) => numbers(r, ['balance'])),

  trialBalance: (businessId: string, asOf?: string) =>
    rpc<TrialBalance>('trial_balance', { p_business: businessId, p_as_of: asOf ?? new Date().toISOString().slice(0, 10) }),

  dayBook: async (businessId: string, from: string, to?: string) =>
    (await rpc<DayBookRow[]>('day_book', { p_business: businessId, p_from: from, p_to: to ?? from })).map((r) => numbers(r, ['debit', 'credit'])),

  accountLedger: async (accountId: string, from?: string, to?: string) =>
    (await rpc<AccountLedgerRow[]>('account_ledger', { p_account: accountId, p_from: from ?? null, p_to: to ?? null })).map((r) =>
      numbers(r, ['debit', 'credit', 'balance']),
    ),

  pocketAccounts: async (businessId: string) => {
    const { data, error } = await supabase
      .from('ledger_accounts')
      .select('id, name, subtype')
      .eq('business_id', businessId)
      .in('subtype', ['cash_galla', 'bank', 'mobile_wallet'])
      .is('archived_at', null)
      .order('code');
    if (error) throw toAppError(error);
    return data as PocketAccount[];
  },

  createPartner: async (row: {
    business_id: string;
    partner_type: PartnerRow['partner_type'];
    name: string;
    phone_whatsapp?: string;
    area_location?: string;
    city?: string;
    credit_limit?: number;
    payment_terms_days?: number;
  }) => {
    const { data, error } = await supabase.from('trade_partners').insert(row).select('id').single();
    if (error) throw toAppError(error);
    return data as { id: string };
  },

  /** Finance staff "blind upload": insert without reading anything back. */
  uploadExpense: async (row: {
    business_id: string;
    category: string;
    amount: number;
    billing_month: string;
    units_consumed?: number;
    unit_label?: string;
    bill_path?: string;
    notes?: string;
  }) => {
    const { data: auth } = await supabase.auth.getUser();
    const { error } = await supabase
      .from('expenses')
      .insert({ ...row, client_ref: randomUUID(), uploaded_by: auth.user?.id });
    if (error) throw toAppError(error);
  },
};

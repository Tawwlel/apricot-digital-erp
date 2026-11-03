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

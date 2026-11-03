/**
 * What each role can do, for the UI only: hiding buttons a person can't use.
 * The real enforcement is in the database (RLS policies and RPC role checks
 * in supabase/migrations). Keep the two in step when roles change.
 */
export type Role = 'co_ceo' | 'finance_manager' | 'warehouse_manager' | 'sales_buyer';

export type Capability =
  | 'partners.write'
  | 'products.write'
  | 'documents.create'
  | 'documents.cancel_posted'
  | 'credit.override'
  | 'payments.receive'
  | 'payments.pay'
  | 'books.read'
  | 'expenses.upload'
  | 'vault.open'
  | 'team.manage'
  | 'letterhead.manage';

const matrix: Record<Capability, Role[]> = {
  'partners.write': ['co_ceo', 'finance_manager', 'sales_buyer'],
  'products.write': ['co_ceo', 'sales_buyer', 'warehouse_manager'],
  'documents.create': ['co_ceo', 'sales_buyer', 'finance_manager', 'warehouse_manager'],
  'documents.cancel_posted': ['co_ceo', 'finance_manager'],
  'credit.override': ['co_ceo'],
  'payments.receive': ['co_ceo', 'finance_manager', 'sales_buyer'],
  'payments.pay': ['co_ceo', 'finance_manager'],
  'books.read': ['co_ceo', 'finance_manager'],
  'expenses.upload': ['co_ceo', 'finance_manager'],
  // Opening the Vault also needs a 2FA session; see canOpenVault().
  'vault.open': ['co_ceo'],
  'team.manage': ['co_ceo'],
  'letterhead.manage': ['co_ceo', 'sales_buyer'],
};

export function can(roles: readonly Role[], capability: Capability): boolean {
  return matrix[capability].some((r) => roles.includes(r));
}

export function canOpenVault(roles: readonly Role[], vaultAccessUntil: string | null, now = new Date()): boolean {
  if (can(roles, 'vault.open')) return true;
  return vaultAccessUntil != null && new Date(vaultAccessUntil).getTime() > now.getTime();
}

export type HomeCard = 'products' | 'orders' | 'receipts' | 'sales' | 'warehouse' | 'fixed_costs';

const cardRoles: Record<HomeCard, Role[]> = {
  products: ['co_ceo', 'sales_buyer', 'warehouse_manager', 'finance_manager'],
  orders: ['co_ceo', 'sales_buyer', 'warehouse_manager', 'finance_manager'],
  receipts: ['co_ceo', 'finance_manager', 'sales_buyer'],
  sales: ['co_ceo', 'sales_buyer', 'finance_manager'],
  warehouse: ['co_ceo', 'warehouse_manager'],
  fixed_costs: ['co_ceo', 'finance_manager'],
};

/** The 6-card home grid shows only the cards this person's roles allow. */
export function visibleHomeCards(roles: readonly Role[]): HomeCard[] {
  return (Object.keys(cardRoles) as HomeCard[]).filter((c) => cardRoles[c].some((r) => roles.includes(r)));
}

/** Pure Quick Deal maths, shared by the screen and unit tests. */
export type DealLine = {
  key: string;
  product_id?: string;
  product_name: string;
  unit_of_measure: string;
  quantity: string;
  unit_price: string;
};

/** "1,25,000" or " 310.5 " -> number; anything else -> 0. */
export function parseAmount(input: string | undefined | null): number {
  if (!input) return 0;
  const n = Number(String(input).replace(/[,\s]/g, ''));
  return Number.isFinite(n) && n > 0 ? n : 0;
}

const round2 = (n: number) => Math.round(n * 100) / 100;

/**
 * Preview totals before tax. The server recalculates everything on save;
 * this is only what the person sees while typing.
 */
export function dealTotals(lines: DealLine[], logistics: string, discount: string) {
  let subtotal = 0;
  let validLines = 0;
  for (const l of lines) {
    const q = parseAmount(l.quantity);
    const p = parseAmount(l.unit_price);
    if (l.product_name.trim() && q > 0 && p > 0) {
      validLines++;
      subtotal += round2(q * p);
    }
  }
  subtotal = round2(subtotal);
  const total = round2(subtotal + parseAmount(logistics) - parseAmount(discount));
  return { subtotal, total, validLines };
}

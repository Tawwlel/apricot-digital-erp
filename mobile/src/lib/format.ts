/** Pakistani number format: 12,50,000 (lakh/crore grouping). */
export function formatPKR(amount: number): string {
  const sign = amount < 0 ? '-' : '';
  const [whole, frac] = Math.abs(amount).toFixed(2).split('.');
  const last3 = whole.slice(-3);
  const rest = whole.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',');
  const grouped = rest ? `${rest},${last3}` : last3;
  return `${sign}Rs ${grouped}${frac === '00' ? '' : `.${frac}`}`;
}

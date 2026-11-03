/**
 * Rupees in words, Pakistani style (thousand, lakh, crore, arab):
 * 125000.5 -> "Rupees One Lakh Twenty Five Thousand and Fifty Paisa Only"
 */
const ones = [
  '', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten',
  'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen',
];
const tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety'];

function belowHundred(n: number): string {
  if (n < 20) return ones[n];
  return [tens[Math.floor(n / 10)], ones[n % 10]].filter(Boolean).join(' ');
}

function belowThousand(n: number): string {
  const h = Math.floor(n / 100);
  const rest = n % 100;
  return [h ? `${ones[h]} Hundred` : '', rest ? belowHundred(rest) : ''].filter(Boolean).join(' ');
}

function wholeWords(n: number): string {
  if (n === 0) return 'Zero';
  const parts: string[] = [];
  const units: [number, string][] = [
    [1_000_000_000, 'Arab'],
    [10_000_000, 'Crore'],
    [100_000, 'Lakh'],
    [1_000, 'Thousand'],
  ];
  let rest = n;
  for (const [size, name] of units) {
    if (rest >= size) {
      const count = Math.floor(rest / size);
      // Above 99 arab we just keep counting arab (e.g. "One Hundred Arab").
      parts.push(`${size === 1_000_000_000 ? wholeWords(count) : belowHundred(count)} ${name}`);
      rest %= size;
    }
  }
  if (rest) parts.push(belowThousand(rest));
  return parts.join(' ');
}

export function amountInWords(amount: number): string {
  if (!Number.isFinite(amount)) return '';
  const negative = amount < 0;
  const paisaTotal = Math.round(Math.abs(amount) * 100);
  const rupees = Math.floor(paisaTotal / 100);
  const paisa = paisaTotal % 100;
  let text = `Rupees ${wholeWords(rupees)}`;
  if (paisa) text += ` and ${belowHundred(paisa)} Paisa`;
  return `${negative ? 'Minus ' : ''}${text} Only`;
}

/** Normalise Pakistani numbers to E.164: 0300 1234567 -> +923001234567 */
export function toE164(input: string): string | null {
  const digits = input.replace(/\D/g, '');
  if (/^03\d{9}$/.test(digits)) return `+92${digits.slice(1)}`;
  if (/^923\d{9}$/.test(digits)) return `+${digits}`;
  if (/^3\d{9}$/.test(digits)) return `+92${digits}`;
  return null;
}

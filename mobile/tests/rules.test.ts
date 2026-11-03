// Unit tests for pure business rules (no React Native needed).
// Run with: npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { toAppError } from '../src/lib/errors.ts';
import { formatPKR } from '../src/lib/format.ts';
import { can, canOpenVault, visibleHomeCards } from '../src/lib/permissions.ts';
import { toE164 } from '../src/lib/phone.ts';
import { evaluateVersion } from '../src/lib/version.ts';

test('formats rupees with lakh/crore grouping', () => {
  assert.equal(formatPKR(0), 'Rs 0');
  assert.equal(formatPKR(999), 'Rs 999');
  assert.equal(formatPKR(131000), 'Rs 1,31,000');
  assert.equal(formatPKR(12500000.5), 'Rs 1,25,00,000.50');
  assert.equal(formatPKR(-2832000), '-Rs 28,32,000');
});

test('normalises Pakistani mobile numbers', () => {
  assert.equal(toE164('0300 1234567'), '+923001234567');
  assert.equal(toE164('+92 300-1234567'), '+923001234567');
  assert.equal(toE164('3001234567'), '+923001234567');
  assert.equal(toE164('042 1234567'), null);
  assert.equal(toE164('12345'), null);
});

test('role capabilities mirror the database rules', () => {
  assert.ok(can(['sales_buyer'], 'payments.receive'));
  assert.ok(!can(['sales_buyer'], 'payments.pay'));
  assert.ok(!can(['warehouse_manager'], 'books.read'));
  assert.ok(can(['co_ceo'], 'credit.override'));
  assert.ok(!can(['finance_manager'], 'credit.override'));
});

test('vault access: CEO always, others only with a live grant', () => {
  const now = new Date('2026-11-03T10:00:00Z');
  assert.ok(canOpenVault(['co_ceo'], null, now));
  assert.ok(!canOpenVault(['finance_manager'], null, now));
  assert.ok(canOpenVault(['finance_manager'], '2026-11-03T12:00:00Z', now));
  assert.ok(!canOpenVault(['finance_manager'], '2026-11-03T09:00:00Z', now));
});

test('home grid shows only allowed cards', () => {
  assert.deepEqual(visibleHomeCards(['warehouse_manager']), ['products', 'orders', 'warehouse']);
  assert.equal(visibleHomeCards(['co_ceo']).length, 6);
  assert.ok(!visibleHomeCards(['sales_buyer']).includes('fixed_costs'));
});

test('maps coded server errors to friendly errors', () => {
  const e = toAppError({ message: 'CREDIT_BLOCKED: Lahore Builders is on credit hold' });
  assert.equal(e.code, 'CREDIT_BLOCKED');
  assert.equal(e.message, 'Lahore Builders is on credit hold');
  assert.equal(toAppError({ message: 'new row violates row-level security policy' }).code, 'NOT_ALLOWED');
  assert.equal(toAppError(new TypeError('Network request failed')).code, 'OFFLINE');
});

test('forces a store update only below the minimum build', () => {
  assert.equal(evaluateVersion(5, 5), 'ok');
  assert.equal(evaluateVersion(4, 5), 'store_update_required');
});

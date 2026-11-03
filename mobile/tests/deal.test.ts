import assert from 'node:assert/strict';
import { test } from 'node:test';
import { dealTotals, parseAmount, type DealLine } from '../src/lib/deal.ts';

const line = (name: string, quantity: string, unit_price: string): DealLine => ({
  key: name + quantity, product_name: name, unit_of_measure: 'kg', quantity, unit_price,
});

test('parses amounts typed with commas and spaces', () => {
  assert.equal(parseAmount('1,25,000'), 125000);
  assert.equal(parseAmount(' 310.5 '), 310.5);
  assert.equal(parseAmount(''), 0);
  assert.equal(parseAmount('abc'), 0);
  assert.equal(parseAmount('-5'), 0);
});

test('totals match the server formula before tax', () => {
  const t = dealTotals([line('Bar 12mm', '0.5', '260,000'), line('Angle', '100', '310')], '2000', '1000');
  assert.equal(t.subtotal, 161000);
  assert.equal(t.total, 162000);
  assert.equal(t.validLines, 2);
});

test('incomplete lines are not counted', () => {
  const t = dealTotals([line('Bar', '', '100'), line('', '5', '10'), line('Ok', '3', '33.33')], '', '');
  assert.equal(t.validLines, 1);
  assert.equal(t.subtotal, 99.99);
});

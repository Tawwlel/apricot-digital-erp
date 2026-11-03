-- =====================================================================
-- Phase 1: Quick Deal, khata statement, hints and search
-- Runs after 10_security_and_ledger.sql and reuses its users/businesses.
-- =====================================================================
\set ON_ERROR_STOP 1
\pset tuples_only on
\pset format unaligned

SELECT id AS biz_a FROM public.businesses WHERE name = 'Alpha Steel' \gset
SELECT id AS biz_b FROM public.businesses WHERE name = 'Beta Textiles' \gset

SET ROLE authenticated;
SELECT tests.login('00000000-0000-0000-0000-0000000000a3'); -- sales

-- Quick Deal with a brand-new client and item, by name only
SELECT id AS qd1, doc_number AS qd1_no, grand_total AS qd1_total, partner_id AS gulberg
  FROM public.submit_quick_deal(jsonb_build_object(
    'business_id', :'biz_a', 'client_ref', '33333333-0000-0000-0000-000000000001',
    'partner_name', '  Gulberg   Hardware ', 'partner_phone', '03214567890',
    'lines', jsonb_build_array(jsonb_build_object('product_name', 'Angle Iron 2"', 'unit_of_measure', 'kg',
                                                   'quantity', 100, 'unit_price', 310)))) \gset
SELECT tests.ok(:'qd1_no' ~ '^INV-', 'quick deal posts a numbered invoice');
SELECT tests.ok(:'qd1_total'::numeric = 31000, 'quick deal total 100 x 310');
SELECT tests.ok((SELECT name FROM public.trade_partners WHERE id = :'gulberg') = 'Gulberg Hardware',
  'new client is created with a tidied name');
SELECT tests.ok((SELECT unit_of_measure = 'kg' AND default_sale_price = 310 FROM public.products WHERE name = 'Angle Iron 2"'),
  'new item is created with its unit and price');

-- Second deal with the same names reuses them (case-insensitive)
SELECT FROM public.submit_quick_deal(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', gen_random_uuid(), 'partner_name', 'gulberg hardware',
  'lines', jsonb_build_array(jsonb_build_object('product_name', 'ANGLE IRON 2"', 'quantity', 50, 'unit_price', 300))));
SELECT tests.ok((SELECT count(*) FROM public.trade_partners WHERE business_id = :'biz_a' AND lower(name) = 'gulberg hardware') = 1,
  'same client name does not create a duplicate');
SELECT tests.ok((SELECT count(*) FROM public.products WHERE business_id = :'biz_a' AND lower(name) = 'angle iron 2"') = 1,
  'same item name does not create a duplicate');

-- Retry with the same client_ref returns the first invoice
SELECT tests.ok((SELECT id FROM public.submit_quick_deal(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', '33333333-0000-0000-0000-000000000001', 'partner_name', 'Someone Else',
  'lines', jsonb_build_array(jsonb_build_object('product_name', 'X', 'quantity', 1, 'unit_price', 1))))) = :'qd1',
  'quick deal retry returns the original invoice');
SELECT tests.ok(NOT EXISTS (SELECT 1 FROM public.trade_partners WHERE name = 'Someone Else'),
  'retry did not create the new client');

-- Price hint: last price to this client
SELECT id AS angle FROM public.products WHERE business_id = :'biz_a' AND name = 'Angle Iron 2"' \gset
SELECT tests.ok((SELECT unit_price = 300 AND source = 'last_to_partner' FROM public.price_hint(:'gulberg', :'angle')),
  'price hint is the last price sold to this client');
SELECT id AS lahore FROM public.trade_partners WHERE business_id = :'biz_a' AND name = 'Lahore Builders' \gset
SELECT tests.ok((SELECT unit_price = 310 AND source = 'default' FROM public.price_hint(:'lahore', :'angle')),
  'price hint falls back to the product default');

-- Payment then khata statement
SELECT FROM public.record_payment(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', gen_random_uuid(), 'direction', 'money_in',
  'payment_method', 'physical_cash_galla', 'partner_id', :'gulberg', 'amount', 20000));
SELECT tests.ok((SELECT count(*) FROM public.party_ledger(:'gulberg')) = 3, 'khata has 2 invoices + 1 payment');
SELECT tests.ok((SELECT balance FROM public.party_ledger(:'gulberg') ORDER BY entry_date DESC, balance LIMIT 1) IS NOT NULL, 'khata rows carry a balance');
SELECT tests.ok((SELECT array_agg(balance ORDER BY rn) FROM (
    SELECT balance, row_number() OVER () rn FROM public.party_ledger(:'gulberg')) x) = ARRAY[31000, 46000, 26000]::numeric[],
  'khata running balance 31,000 -> 46,000 -> 26,000');
SELECT tests.ok((SELECT description FROM public.party_ledger(:'gulberg') WHERE source_type = 'payment') LIKE 'Received%',
  'payment row is described as Received');
SELECT tests.ok((SELECT balance FROM public.party_ledger(:'gulberg', current_date + 1) WHERE source_type = 'opening') = 26000,
  'statement from a later date opens with the carried balance');

-- Search
SELECT tests.ok((SELECT name FROM public.search_partners(:'biz_a', 'gulb')) = 'Gulberg Hardware', 'partner search by name');
SELECT tests.ok((SELECT balance FROM public.search_partners(:'biz_a', '0321')) = 26000, 'partner search by phone shows balance');
SELECT tests.ok((SELECT on_hand FROM public.search_products(:'biz_a', 'angle')) = -150, 'product search shows stock on hand');
SELECT tests.ok((SELECT count(*) FROM public.recent_documents(:'biz_a', ARRAY['sale_invoice'])) >= 3, 'recent sales list');

-- Warehouse staff can't see a khata; other businesses can't see anything
SELECT tests.login('00000000-0000-0000-0000-0000000000a4');
SELECT tests.throws($$SELECT * FROM public.party_ledger('$$ || :'gulberg' || $$')$$, 'Not allowed', 'warehouse cannot read khata');
SELECT tests.login('00000000-0000-0000-0000-0000000000b1');
SELECT tests.throws($$SELECT * FROM public.party_ledger('$$ || :'gulberg' || $$')$$, 'Not allowed', 'other business cannot read khata');
SELECT tests.throws($$SELECT * FROM public.search_partners('$$ || :'biz_a' || $$')$$, 'Not allowed', 'other business cannot search partners');
SELECT tests.throws($$SELECT * FROM public.submit_quick_deal(jsonb_build_object('business_id','$$ || :'biz_a' || $$','client_ref',gen_random_uuid(),'partner_name','Spy','lines','[]'::jsonb))$$,
  'Not allowed', 'other business cannot submit a quick deal');

RESET ROLE;
\echo '✓ quick deal and khata suite passed'

-- =====================================================================
-- Security + ledger test suite
-- Plain SQL so it runs on any Postgres (with the shim) and in CI.
-- Every assertion raises on failure, which stops psql with exit code 3.
-- =====================================================================
\set ON_ERROR_STOP 1
\pset tuples_only on
\pset format unaligned

CREATE SCHEMA IF NOT EXISTS tests;
GRANT USAGE ON SCHEMA tests TO authenticated, anon;

CREATE OR REPLACE FUNCTION tests.ok(cond boolean, msg text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  IF cond IS NOT TRUE THEN RAISE EXCEPTION 'FAIL: %', msg; END IF;
  RAISE NOTICE 'ok - %', msg;
END $$;

CREATE OR REPLACE FUNCTION tests.throws(stmt text, pattern text, msg text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  BEGIN
    EXECUTE stmt;
  EXCEPTION WHEN others THEN
    IF SQLERRM !~* pattern THEN
      RAISE EXCEPTION 'FAIL: % (wrong error: %)', msg, SQLERRM;
    END IF;
    RAISE NOTICE 'ok - %', msg;
    RETURN;
  END;
  RAISE EXCEPTION 'FAIL: % (no error raised)', msg;
END $$;

CREATE OR REPLACE FUNCTION tests.login(p_user uuid, p_aal text DEFAULT 'aal1') RETURNS void
LANGUAGE sql AS $$
  SELECT set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated', 'aal', p_aal)::text, false);
$$;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA tests TO authenticated, anon;

-- ---------------------------------------------------------------------
-- Fixtures: users
-- ---------------------------------------------------------------------
INSERT INTO auth.users (id, email, phone, raw_user_meta_data) VALUES
  ('00000000-0000-0000-0000-0000000000a1', 'ceo@a.pk',       '923000000001', '{"full_name":"Ayesha CEO"}'),
  ('00000000-0000-0000-0000-0000000000a2', 'finance@a.pk',   '923000000002', '{"full_name":"Bilal Finance"}'),
  ('00000000-0000-0000-0000-0000000000a3', 'sales@a.pk',     '923000000003', '{"full_name":"Sana Sales"}'),
  ('00000000-0000-0000-0000-0000000000a4', 'warehouse@a.pk', '923000000004', '{"full_name":"Wasim Warehouse"}'),
  ('00000000-0000-0000-0000-0000000000b1', 'ceo@b.pk',       '923000000005', '{"full_name":"Bushra CEO"}'),
  ('00000000-0000-0000-0000-0000000000c1', 'nobody@c.pk',    '923000000006', '{}');

SELECT tests.ok((SELECT count(*) FROM public.profiles) = 6, 'profiles are created on signup');

-- ---------------------------------------------------------------------
-- Onboarding
-- ---------------------------------------------------------------------
SET ROLE authenticated;
SELECT tests.login('00000000-0000-0000-0000-0000000000a1');
SELECT id AS biz_a FROM public.create_business('{"name":"Alpha Steel","business_role":"manufacturer","industry_preset":"steel"}') \gset
SELECT tests.ok((SELECT count(*) FROM public.ledger_accounts WHERE business_id = :'biz_a') = 8,
  'CEO without 2FA sees the 8 non-vault accounts (2 vault-only hidden)');
SELECT FROM public.add_member(:'biz_a', 'finance@a.pk',   ARRAY['finance_manager']);
SELECT FROM public.add_member(:'biz_a', '+92 300 0000003', ARRAY['sales_buyer']);
SELECT FROM public.add_member(:'biz_a', 'warehouse@a.pk', ARRAY['warehouse_manager']);
SELECT tests.throws($$SELECT public.add_member('$$ || :'biz_a' || $$', 'ghost@x.pk', ARRAY['sales_buyer'])$$,
  'USER_NOT_FOUND', 'adding an unknown contact fails clearly');

SELECT tests.login('00000000-0000-0000-0000-0000000000b1');
SELECT id AS biz_b FROM public.create_business('{"name":"Beta Textiles","business_role":"supplier"}') \gset

-- ---------------------------------------------------------------------
-- Tenant isolation
-- ---------------------------------------------------------------------
SELECT tests.ok((SELECT count(*) FROM public.businesses) = 1, 'CEO B sees only their own business');
SELECT tests.ok((SELECT count(*) FROM public.trade_partners WHERE business_id = :'biz_a') = 0, 'CEO B cannot read A''s partners');
SELECT tests.throws($$INSERT INTO public.trade_partners (business_id, partner_type, name) VALUES ('$$ || :'biz_a' || $$', 'customer', 'Spy')$$,
  'row-level security', 'CEO B cannot insert into A');
SELECT tests.throws($$SELECT public.add_member('$$ || :'biz_a' || $$', 'ceo@b.pk', ARRAY['co_ceo'])$$,
  'Only a co-CEO', 'CEO B cannot add themselves to A');

SELECT tests.login('00000000-0000-0000-0000-0000000000c1');
SELECT tests.ok((SELECT count(*) FROM public.businesses) = 0, 'outsider sees no businesses');
SELECT tests.ok((SELECT count(*) FROM public.products) = 0, 'outsider sees no products');
SELECT tests.ok((SELECT count(*) FROM public.partner_balances) = 0, 'outsider sees no balances');
SELECT tests.throws($$INSERT INTO public.businesses (name, business_role) VALUES ('Direct', 'supplier')$$,
  'row-level security', 'businesses cannot be inserted directly');

RESET ROLE;
SET ROLE anon;
SELECT FROM set_config('request.jwt.claims', '{"role":"anon"}', false);
SELECT tests.ok((SELECT count(*) FROM public.app_config) = 3, 'anonymous app can read app_config (version check)');
SELECT tests.ok((SELECT count(*) FROM public.documents) = 0 AND (SELECT count(*) FROM public.businesses) = 0,
  'anonymous sees no business data');
SELECT tests.throws($$SELECT public.create_business('{"name":"Anon Co","business_role":"supplier"}')$$, 'Sign in first|permission denied', 'anonymous cannot create a business');
RESET ROLE;

-- ---------------------------------------------------------------------
-- Roles inside one business
-- ---------------------------------------------------------------------
SET ROLE authenticated;
SELECT tests.login('00000000-0000-0000-0000-0000000000a4'); -- warehouse
SELECT tests.throws($$INSERT INTO public.trade_partners (business_id, partner_type, name) VALUES ('$$ || :'biz_a' || $$', 'customer', 'X')$$,
  'row-level security', 'warehouse manager cannot create customers');
SELECT tests.ok((SELECT count(*) FROM public.journal_lines) = 0 AND (SELECT count(*) FROM public.ledger_accounts) = 0,
  'warehouse manager cannot see the books');

SELECT tests.login('00000000-0000-0000-0000-0000000000a3'); -- sales
INSERT INTO public.trade_partners (business_id, partner_type, name, credit_limit)
VALUES (:'biz_a', 'customer', 'Lahore Builders', 100000) RETURNING id AS cust \gset
INSERT INTO public.trade_partners (business_id, partner_type, name)
VALUES (:'biz_a', 'supplier', 'Karachi Billets') RETURNING id AS supp \gset
INSERT INTO public.products (business_id, product_type, name, unit_of_measure, default_sale_price)
VALUES (:'biz_a', 'finished_good', 'Bar 12mm', 'ton', 260000) RETURNING id AS prod \gset
DELETE FROM public.products WHERE id = :'prod';
SELECT tests.ok(EXISTS (SELECT 1 FROM public.products WHERE id = :'prod'), 'products cannot be hard-deleted');
SELECT tests.throws($$SELECT public.record_payment(jsonb_build_object('business_id','$$ || :'biz_a' || $$','client_ref',gen_random_uuid(),'direction','money_out','payment_method','physical_cash_galla','partner_id','$$ || :'supp' || $$','amount',10))$$,
  'Not allowed', 'sales cannot pay money out');

-- ---------------------------------------------------------------------
-- Purchase -> stock + payable
-- ---------------------------------------------------------------------
SELECT tests.login('00000000-0000-0000-0000-0000000000a2'); -- finance
SELECT id AS pi, doc_number AS pi_no, grand_total AS pi_total FROM public.submit_document(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', '11111111-0000-0000-0000-000000000001', 'doc_type', 'purchase_invoice',
  'partner_id', :'supp', 'lines', jsonb_build_array(
     jsonb_build_object('product_id', :'prod', 'quantity', 10, 'unit_price', 240000, 'tax_rate_percent', 18)))) \gset
SELECT tests.ok(:'pi_total'::numeric = 2832000, 'purchase total = 10 x 240,000 + 18% tax');
SELECT tests.ok(:'pi_no' ~ '^PI-\d{4}-00001$', 'purchase gets a server-assigned number');
SELECT tests.ok((SELECT on_hand FROM public.product_stock WHERE product_id = :'prod') = 10, 'stock is 10 after purchase');
SELECT tests.ok((SELECT balance FROM public.partner_balances WHERE partner_id = :'supp') = -2832000, 'we owe the supplier');

-- Idempotency: the same client_ref returns the same document, no double posting
SELECT tests.ok((SELECT id FROM public.submit_document(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', '11111111-0000-0000-0000-000000000001', 'doc_type', 'purchase_invoice',
  'partner_id', :'supp', 'lines', '[]'::jsonb))) = :'pi', 'retrying submit_document returns the original');
SELECT tests.ok((SELECT on_hand FROM public.product_stock WHERE product_id = :'prod') = 10, 'retry did not double the stock');

-- Posted documents are frozen
SELECT tests.throws($$UPDATE public.documents SET notes = 'changed', discount_amount = 1 WHERE id = '$$ || :'pi' || $$'$$,
  'cannot be edited', 'posted document cannot be edited');
UPDATE public.documents SET shared_whatsapp_at = now() WHERE id = :'pi';
SELECT tests.ok((SELECT shared_whatsapp_at IS NOT NULL FROM public.documents WHERE id = :'pi'), 'share timestamp can still be set');
SELECT tests.throws($$INSERT INTO public.document_lines (document_id, business_id, description_snapshot, quantity, unit_price) VALUES ('$$ || :'pi' || $$', '$$ || :'biz_a' || $$', 'sneaky', 1, 1)$$,
  'cannot be changed', 'lines of a posted document are frozen');
UPDATE public.journal_lines SET debit = debit + 1;
SELECT tests.ok(NOT EXISTS (SELECT 1 FROM public.journal_lines GROUP BY entry_id HAVING sum(debit) <> sum(credit)),
  'journal cannot be edited by the app');
RESET ROLE;
SELECT tests.throws($$UPDATE public.journal_lines SET debit = debit + 1$$, 'append-only', 'journal is append-only even for admins');
SET ROLE authenticated;

-- ---------------------------------------------------------------------
-- Sales: drafts, totals, credit control
-- ---------------------------------------------------------------------
SELECT tests.login('00000000-0000-0000-0000-0000000000a3'); -- sales
SELECT tests.throws($$INSERT INTO public.documents (business_id, doc_type, partner_id, status, doc_number) VALUES ('$$ || :'biz_a' || $$', 'sale_invoice', '$$ || :'cust' || $$', 'posted', 'FAKE-1')$$,
  'row-level security|drafts', 'cannot insert an already-posted document');

-- Draft written directly by the app (works offline, synced later)
INSERT INTO public.documents (business_id, doc_type, partner_id, logistics_charge, grand_total)
VALUES (:'biz_a', 'sale_invoice', :'cust', 2000, 1) RETURNING id AS draft \gset
INSERT INTO public.document_lines (document_id, business_id, product_id, description_snapshot, quantity, unit_price, discount_amount)
VALUES (:'draft', :'biz_a', :'prod', 'Bar 12mm', 0.5, 260000, 1000);
SELECT tests.ok((SELECT grand_total FROM public.documents WHERE id = :'draft') = 131000,
  'draft total is recalculated on the server (0.5 x 260,000 - 1,000 + 2,000 logistics)');
UPDATE public.documents SET grand_total = 5, status = 'posted' WHERE id = :'draft';
SELECT tests.ok((SELECT grand_total = 131000 AND status = 'draft' FROM public.documents WHERE id = :'draft'),
  'client cannot fake totals or status');

-- Credit limit 100,000: this 131,000 invoice is blocked for sales staff
SELECT tests.throws($$SELECT public.post_document('$$ || :'draft' || $$')$$, 'CREDIT_BLOCKED', 'over-limit sale is blocked');
SELECT tests.throws($$SELECT public.post_document('$$ || :'draft' || $$', 'customer promised cash')$$,
  'CREDIT_BLOCKED', 'sales staff cannot override credit');

SELECT tests.login('00000000-0000-0000-0000-0000000000a1'); -- CEO
SELECT doc_number AS inv_no FROM public.post_document(:'draft', 'Long-time customer, approved by phone') \gset
SELECT tests.ok(:'inv_no' ~ '^INV-\d{4}-00001$', 'CEO override posts the invoice with a number');
SELECT tests.ok((SELECT balance FROM public.partner_balances WHERE partner_id = :'cust') = 131000, 'customer owes 131,000');
SELECT tests.ok((SELECT on_hand FROM public.product_stock WHERE product_id = :'prod') = 9.5, 'stock reduced to 9.5');
SELECT tests.ok(NOT EXISTS (
  SELECT 1 FROM public.journal_lines GROUP BY entry_id HAVING sum(debit) <> sum(credit)), 'every journal entry balances');

-- Alerts are in the Vault: CEO without 2FA sees nothing, with 2FA sees the override
SELECT tests.ok((SELECT count(*) FROM public.alerts) = 0, 'alerts hidden without 2FA');
SELECT tests.login('00000000-0000-0000-0000-0000000000a1', 'aal2');
SELECT tests.ok((SELECT count(*) FROM public.alerts WHERE title LIKE 'Credit hold overridden%') = 1, 'override alert visible in the Vault');
SELECT tests.ok((SELECT count(*) FROM public.audit_log WHERE table_name = 'documents') > 0, 'audit log records document changes');
DELETE FROM public.audit_log;
SELECT tests.ok((SELECT count(*) FROM public.audit_log) > 0, 'audit log cannot be deleted by the app');
RESET ROLE;
SELECT tests.throws($$DELETE FROM public.audit_log$$, 'append-only', 'audit log is append-only even for admins');
SET ROLE authenticated;

-- ---------------------------------------------------------------------
-- Payments
-- ---------------------------------------------------------------------
SELECT tests.login('00000000-0000-0000-0000-0000000000a3'); -- sales collects cash
SELECT id AS pay1 FROM public.record_payment(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', '22222222-0000-0000-0000-000000000001', 'direction', 'money_in',
  'payment_method', 'physical_cash_galla', 'partner_id', :'cust', 'amount', 31000)) \gset
SELECT tests.ok((SELECT balance FROM public.partner_balances WHERE partner_id = :'cust') = 100000, 'customer balance down to 100,000');

SELECT tests.login('00000000-0000-0000-0000-0000000000a2'); -- finance
SELECT id AS bank FROM public.ledger_accounts WHERE business_id = :'biz_a' AND subtype = 'cash_galla' \gset
SELECT tests.throws($$SELECT public.record_payment(jsonb_build_object('business_id','$$ || :'biz_a' || $$','client_ref',gen_random_uuid(),'direction','money_in','payment_method','bank_transfer','account_id','$$ || :'bank' || $$','partner_id','$$ || :'cust' || $$','amount',1))$$,
  'bank, or wallet|cash, bank or wallet', 'payment must go to a valid pocket');

RESET ROLE;
INSERT INTO public.ledger_accounts (business_id, code, name, kind, subtype, bank_name)
VALUES (:'biz_a', '1010', 'Meezan Bank', 'asset', 'bank', 'Meezan') RETURNING id AS meezan \gset
SET ROLE authenticated;
SELECT FROM public.record_payment(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', gen_random_uuid(), 'direction', 'money_in', 'payment_method', 'bank_transfer',
  'account_id', :'meezan', 'partner_id', :'cust', 'amount', 50000, 'transaction_tid', 'TID-778899'));
SELECT tests.throws($$SELECT public.record_payment(jsonb_build_object('business_id','$$ || :'biz_a' || $$','client_ref',gen_random_uuid(),'direction','money_in','payment_method','bank_transfer','account_id','$$ || :'meezan' || $$','partner_id','$$ || :'cust' || $$','amount',50000,'transaction_tid','tid-778899'))$$,
  'DUPLICATE_TID', 'the same bank slip TID cannot be booked twice');
SELECT tests.throws($$UPDATE public.payments SET amount = 1 WHERE id = '$$ || :'pay1' || $$'$$,
  'cannot be edited', 'payments cannot be edited');

-- PDC cheque: received now, cleared later
SELECT id AS pdc FROM public.record_payment(jsonb_build_object(
  'business_id', :'biz_a', 'client_ref', gen_random_uuid(), 'direction', 'money_in', 'payment_method', 'pdc_cheque',
  'partner_id', :'cust', 'amount', 20000, 'cheque_number', '000123', 'pdc_clearance_date', current_date + 30)) \gset
SELECT FROM public.clear_pdc(:'pdc', :'meezan');
SELECT tests.ok((SELECT balance FROM public.account_balances WHERE account_id = :'meezan') = 70000, 'bank holds 50,000 transfer + 20,000 cleared cheque');
SELECT tests.ok((SELECT balance FROM public.partner_balances WHERE partner_id = :'cust') = 30000, 'customer now owes 30,000');

-- Reversal
SELECT FROM public.reverse_payment(:'pay1', 'Cash was counterfeit');
SELECT tests.ok((SELECT balance FROM public.partner_balances WHERE partner_id = :'cust') = 61000, 'reversal restores the balance');

-- Cancel the purchase: stock and payable roll back
SELECT FROM public.cancel_document(:'pi', 'Wrong supplier selected');
SELECT tests.ok((SELECT on_hand FROM public.product_stock WHERE product_id = :'prod') = -0.5, 'cancelled purchase removes its stock');
SELECT tests.ok((SELECT balance FROM public.partner_balances WHERE partner_id = :'supp') = 0, 'cancelled purchase clears the payable');

-- ---------------------------------------------------------------------
-- CEO Vault: blind upload
-- ---------------------------------------------------------------------
INSERT INTO public.expenses (business_id, category, amount, units_consumed, unit_label, billing_month)
VALUES (:'biz_a', 'electricity', 185000, 4200, 'kwh', date_trunc('month', current_date));
SELECT tests.ok((SELECT count(*) FROM public.expenses) = 0, 'finance manager can upload but not read expenses');
SELECT tests.ok((SELECT uploaded FROM public.expense_upload_status(:'biz_a', current_date) WHERE category = 'electricity'),
  'finance manager can see that electricity is uploaded (no amounts)');
SELECT tests.login('00000000-0000-0000-0000-0000000000a2', 'aal2');
SELECT tests.ok((SELECT count(*) FROM public.expenses) = 0, '2FA alone does not open the Vault for finance');

SELECT tests.login('00000000-0000-0000-0000-0000000000a1', 'aal1');
SELECT id AS fin_m FROM public.memberships WHERE user_id = '00000000-0000-0000-0000-0000000000a2' \gset
SELECT tests.throws($$SELECT public.grant_vault_access('$$ || :'fin_m' || $$', 4)$$, '2FA', 'granting Vault access needs the CEO''s 2FA');
SELECT tests.ok((SELECT count(*) FROM public.expenses) = 0, 'CEO without 2FA cannot read expenses');
SELECT tests.login('00000000-0000-0000-0000-0000000000a1', 'aal2');
SELECT tests.ok((SELECT sum(amount) FROM public.expenses) = 185000, 'CEO with 2FA reads expenses');
SELECT FROM public.grant_vault_access(:'fin_m', 4);
SELECT tests.login('00000000-0000-0000-0000-0000000000a2', 'aal2');
SELECT tests.ok((SELECT count(*) FROM public.expenses) = 1, 'finance with a temporary grant + 2FA reads expenses');

-- ---------------------------------------------------------------------
-- Membership safety, admin fields, demo, flags
-- ---------------------------------------------------------------------
SELECT tests.login('00000000-0000-0000-0000-0000000000a1');
SELECT tests.throws($$UPDATE public.memberships SET status = 'revoked' WHERE user_id = '00000000-0000-0000-0000-0000000000a1'$$,
  'at least one active co-CEO', 'the last co-CEO cannot be removed');
SELECT tests.throws($$UPDATE public.businesses SET verified_at = now() WHERE id = '$$ || :'biz_a' || $$'$$,
  'Apricot staff', 'a business cannot verify itself');

SELECT id AS demo FROM public.create_demo_business('steel') \gset
SELECT tests.ok((SELECT is_demo FROM public.businesses WHERE id = :'demo'), 'demo business is created separately');
SELECT tests.ok((SELECT id FROM public.create_demo_business('steel')) = :'demo', 'demo is created only once');
SELECT tests.ok((SELECT count(*) FROM public.documents WHERE business_id = :'demo' AND status = 'posted') = 2, 'demo has sample invoices');
SELECT tests.ok((SELECT count(*) FROM public.my_workspaces()) = 2, 'CEO A has a real and a demo workspace');

SELECT tests.ok((SELECT enabled FROM public.get_feature_flags(:'biz_a') WHERE flag_key = 'quick_deal'), 'quick_deal flag is on by default');
SELECT tests.ok(NOT (SELECT enabled FROM public.get_feature_flags(:'biz_a') WHERE flag_key = 'ceo_vault'), 'ceo_vault flag is off by default');
RESET ROLE;
INSERT INTO public.business_features VALUES (:'biz_a', 'ceo_vault', true, now());
SET ROLE authenticated;
SELECT tests.ok((SELECT enabled FROM public.get_feature_flags(:'biz_a') WHERE flag_key = 'ceo_vault'), 'per-business override turns a flag on');
SELECT tests.login('00000000-0000-0000-0000-0000000000b1');
SELECT tests.throws($$SELECT * FROM public.get_feature_flags('$$ || :'biz_a' || $$')$$, 'Not a member', 'flags of another business are private');

RESET ROLE;
\echo '✓ security and ledger suite passed'

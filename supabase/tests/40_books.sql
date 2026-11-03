-- =====================================================================
-- Books: account ledger, day book, trial balance, chart of accounts
-- Runs after the earlier suites and reuses their postings.
-- =====================================================================
\set ON_ERROR_STOP 1
\pset tuples_only on
\pset format unaligned

SELECT id AS biz_a FROM public.businesses WHERE name = 'Alpha Steel' \gset
SELECT id AS cash FROM public.ledger_accounts WHERE business_id = :'biz_a' AND code = '1000' \gset
SELECT id AS recv FROM public.ledger_accounts WHERE business_id = :'biz_a' AND code = '1100' \gset
SELECT id AS vault_acct FROM public.ledger_accounts WHERE business_id = :'biz_a' AND is_vault_only LIMIT 1 \gset

-- Put something in a vault-only account so "restricted" has something to hide.
SELECT app.post_journal(:'biz_a', 'manual', NULL, 'Owner capital',
  jsonb_build_array(jsonb_build_object('account_id', :'cash', 'debit', 500000),
                    jsonb_build_object('account_id', :'vault_acct', 'credit', 500000))) AS je \gset

SET ROLE authenticated;

-- CEO with 2FA: sees everything and the trial balance balances
SELECT tests.login('00000000-0000-0000-0000-0000000000a1', 'aal2');
SELECT public.trial_balance(:'biz_a') AS tb \gset
SELECT tests.ok((:'tb'::jsonb->>'total_debit')::numeric = (:'tb'::jsonb->>'total_credit')::numeric,
  'trial balance: total debits equal total credits');
SELECT tests.ok((:'tb'::jsonb->>'total_debit')::numeric > 0, 'trial balance is not empty');
SELECT tests.ok(NOT (:'tb'::jsonb->>'restricted')::boolean, 'CEO with the Vault open sees every account');
SELECT tests.ok(EXISTS (SELECT 1 FROM jsonb_array_elements(:'tb'::jsonb->'accounts') x WHERE (x->>'account_id')::uuid = :'vault_acct'),
  'vault account is listed for the CEO');
SELECT tests.ok((public.trial_balance(:'biz_a', current_date - 1)->>'total_debit')::numeric = 0,
  'trial balance as of yesterday excludes today''s postings');

-- Account ledger: running balance equals the trial balance figure
SELECT tests.ok(
  (SELECT balance FROM (SELECT balance, row_number() OVER () rn FROM public.account_ledger(:'cash')) x ORDER BY rn DESC LIMIT 1)
  = (SELECT (x->>'debit_balance')::numeric - (x->>'credit_balance')::numeric
       FROM jsonb_array_elements(:'tb'::jsonb->'accounts') x WHERE (x->>'account_id')::uuid = :'cash'),
  'cash ledger closing balance matches the trial balance');
SELECT tests.ok((SELECT count(*) FROM public.account_ledger(:'recv') WHERE description LIKE 'Sale Invoice · %') > 0,
  'receivable ledger names the invoice and the party');
SELECT tests.ok((SELECT source_type = 'opening' AND balance = 0 FROM public.account_ledger(:'cash', current_date) LIMIT 1),
  'ledger from today opens with yesterday''s balance');

-- Day book: each entry's lines balance
SELECT tests.ok(NOT EXISTS (
  SELECT entry_id FROM public.day_book(:'biz_a', current_date) GROUP BY entry_id HAVING sum(debit) <> sum(credit)),
  'every day book entry balances for the CEO');
SELECT tests.ok((SELECT count(DISTINCT entry_id) FROM public.day_book(:'biz_a', current_date)) > 3, 'day book lists today''s entries');
SELECT tests.throws($$SELECT * FROM public.day_book('$$ || :'biz_a' || $$', '2026-01-01', '2026-12-31')$$, 'up to 3 months', 'day book range is capped');

-- Chart of accounts
SELECT tests.ok((SELECT count(*) FROM public.chart_of_accounts(:'biz_a')) >= 10, 'chart of accounts lists the system accounts');

-- Finance without the Vault: books yes, vault accounts no, and the TB says it is incomplete
SELECT tests.login('00000000-0000-0000-0000-0000000000a2');
SELECT public.trial_balance(:'biz_a') AS tb2 \gset
SELECT tests.ok((:'tb2'::jsonb->>'restricted')::boolean, 'finance trial balance is marked restricted');
SELECT tests.ok(NOT EXISTS (SELECT 1 FROM jsonb_array_elements(:'tb2'::jsonb->'accounts') x WHERE (x->>'account_id')::uuid = :'vault_acct'),
  'vault account is hidden from finance');
SELECT tests.ok(NOT EXISTS (SELECT 1 FROM public.day_book(:'biz_a', current_date) WHERE account_code = (SELECT code FROM public.ledger_accounts WHERE id = :'vault_acct')),
  'day book hides vault lines from finance');
SELECT tests.throws($$SELECT * FROM public.account_ledger('$$ || :'vault_acct' || $$')$$, 'CEO Vault', 'finance cannot open a vault account ledger');
SELECT tests.ok((SELECT count(*) FROM public.chart_of_accounts(:'biz_a') WHERE account_id = :'vault_acct') = 0, 'chart hides vault accounts from finance');

-- Sales and other businesses: no books
SELECT tests.login('00000000-0000-0000-0000-0000000000a3');
SELECT tests.throws($$SELECT public.trial_balance('$$ || :'biz_a' || $$')$$, 'Not allowed', 'sales cannot read the trial balance');
SELECT tests.throws($$SELECT * FROM public.account_ledger('$$ || :'cash' || $$')$$, 'Not allowed', 'sales cannot read the cash ledger');
SELECT tests.login('00000000-0000-0000-0000-0000000000b1');
SELECT tests.throws($$SELECT * FROM public.day_book('$$ || :'biz_a' || $$', current_date)$$, 'Not allowed', 'other business cannot read the day book');
SELECT tests.throws($$SELECT * FROM public.chart_of_accounts('$$ || :'biz_a' || $$')$$, 'Not allowed', 'other business cannot read the chart');

RESET ROLE;
\echo '✓ books suite passed'

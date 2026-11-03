-- =====================================================================
-- 1200 Books: account ledger, day book (Roznamcha) and trial balance
-- =====================================================================
-- Read-only views over the journal. CEOs and finance managers can read the
-- books; accounts marked vault-only (owner equity, private expenses) stay
-- hidden unless the CEO Vault is unlocked, and reports say when that makes
-- them incomplete instead of silently showing totals that don't add up.

-- Human reference and description for a journal entry, shared by all reports.
CREATE OR REPLACE FUNCTION app.entry_reference(p_source_type text, p_source_id uuid, p_memo text)
RETURNS TABLE (reference text, description text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT
    CASE p_source_type
      WHEN 'document' THEN coalesce(d.doc_number, 'Draft')
      WHEN 'payment'  THEN coalesce(py.transaction_tid, py.cheque_number, 'Payment')
      WHEN 'reversal' THEN 'Reversal'
      ELSE initcap(p_source_type)
    END,
    CASE p_source_type
      WHEN 'document' THEN replace(initcap(d.doc_type), '_', ' ') || coalesce(' · ' || coalesce(d.partner_name_snapshot, tp.name), '')
      WHEN 'payment'  THEN CASE py.direction WHEN 'money_in' THEN 'Received' ELSE 'Paid' END
                           || ' · ' || replace(py.payment_method, '_', ' ') || coalesce(' · ' || pp.name, '')
      ELSE coalesce(p_memo, '')
    END
  FROM (SELECT 1) one
  LEFT JOIN documents d       ON p_source_type = 'document' AND d.id = p_source_id
  LEFT JOIN trade_partners tp ON tp.id = d.partner_id
  LEFT JOIN payments py       ON p_source_type = 'payment' AND py.id = p_source_id
  LEFT JOIN trade_partners pp ON pp.id = py.partner_id
$$;
REVOKE EXECUTE ON FUNCTION app.entry_reference(text, uuid, text) FROM PUBLIC, anon, authenticated;

CREATE OR REPLACE FUNCTION app.require_books(p_business uuid) RETURNS void
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF p_business IS NULL OR NOT app.has_any_role(p_business, ARRAY['co_ceo','finance_manager']) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
END $$;

-- Ledger of one account with running balance (debit positive).
CREATE OR REPLACE FUNCTION public.account_ledger(p_account uuid, p_from date DEFAULT NULL, p_to date DEFAULT NULL)
RETURNS TABLE (entry_date date, entry_id uuid, source_type text, source_id uuid, reference text,
               description text, partner_name text, debit numeric, credit numeric, balance numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE a ledger_accounts%ROWTYPE; v_opening numeric := 0;
BEGIN
  SELECT * INTO a FROM ledger_accounts WHERE id = p_account;
  PERFORM app.require_books(a.business_id);
  IF a.is_vault_only AND NOT app.vault_unlocked(a.business_id) THEN
    RAISE EXCEPTION 'Not allowed: this account is in the CEO Vault' USING ERRCODE = 'insufficient_privilege';
  END IF;

  IF p_from IS NOT NULL THEN
    SELECT coalesce(sum(jl.debit - jl.credit), 0) INTO v_opening
      FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id
     WHERE jl.account_id = a.id AND je.entry_date < p_from;
  END IF;

  RETURN QUERY
  SELECT u.entry_date, u.entry_id, u.source_type, u.source_id, u.reference, u.description, u.partner_name,
         u.debit, u.credit, u.balance
    FROM (
      SELECT p_from AS entry_date, NULL::uuid AS entry_id, 'opening'::text AS source_type, NULL::uuid AS source_id,
             'Opening'::text AS reference, 'Opening balance'::text AS description, NULL::text AS partner_name,
             0::numeric AS debit, 0::numeric AS credit, v_opening AS balance, 0 AS g, NULL::timestamptz AS created_at
       WHERE p_from IS NOT NULL
      UNION ALL
      SELECT je.entry_date, je.id, je.source_type, je.source_id, r.reference, r.description, tp.name,
             sum(jl.debit), sum(jl.credit),
             v_opening + sum(sum(jl.debit - jl.credit)) OVER (ORDER BY je.entry_date, je.created_at, je.id),
             1, je.created_at
        FROM journal_lines jl
        JOIN journal_entries je ON je.id = jl.entry_id
        LEFT JOIN trade_partners tp ON tp.id = jl.partner_id
        CROSS JOIN LATERAL app.entry_reference(je.source_type, je.source_id, je.memo) r
       WHERE jl.account_id = a.id
         AND (p_from IS NULL OR je.entry_date >= p_from)
         AND (p_to IS NULL OR je.entry_date <= p_to)
       GROUP BY je.id, r.reference, r.description, tp.name
    ) u
   ORDER BY u.g, u.entry_date, u.created_at, u.entry_id;
END $$;

-- Day book (Roznamcha): every posting in a date range, line by line.
CREATE OR REPLACE FUNCTION public.day_book(p_business uuid, p_from date, p_to date DEFAULT NULL)
RETURNS TABLE (entry_date date, entry_id uuid, posted_at timestamptz, source_type text, source_id uuid,
               reference text, description text, account_code text, account_name text, partner_name text,
               debit numeric, credit numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_vault boolean;
BEGIN
  PERFORM app.require_books(p_business);
  IF coalesce(p_to, p_from) - p_from > 92 OR p_to < p_from THEN
    RAISE EXCEPTION 'Pick a range of up to 3 months';
  END IF;
  v_vault := app.vault_unlocked(p_business);
  RETURN QUERY
    SELECT je.entry_date, je.id, je.created_at, je.source_type, je.source_id, r.reference, r.description,
           a.code, a.name, tp.name, jl.debit, jl.credit
      FROM journal_entries je
      JOIN journal_lines jl ON jl.entry_id = je.id
      JOIN ledger_accounts a ON a.id = jl.account_id
      LEFT JOIN trade_partners tp ON tp.id = jl.partner_id
      CROSS JOIN LATERAL app.entry_reference(je.source_type, je.source_id, je.memo) r
     WHERE je.business_id = p_business
       AND je.entry_date BETWEEN p_from AND coalesce(p_to, p_from)
       AND (v_vault OR NOT a.is_vault_only)
     ORDER BY je.entry_date, je.created_at, je.id, jl.debit DESC, a.code;
END $$;

-- Trial balance as of a date. 'restricted' = some vault-only accounts were left out,
-- so the two totals are not expected to match for this reader.
CREATE OR REPLACE FUNCTION public.trial_balance(p_business uuid, p_as_of date DEFAULT current_date)
RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_vault boolean; v_rows jsonb; v_restricted boolean;
BEGIN
  PERFORM app.require_books(p_business);
  v_vault := app.vault_unlocked(p_business);

  WITH bal AS (
    SELECT a.id, a.code, a.name, a.kind, a.subtype, a.is_vault_only,
           coalesce(sum(jl.debit), 0) AS dr, coalesce(sum(jl.credit), 0) AS cr
      FROM ledger_accounts a
      LEFT JOIN journal_lines jl ON jl.account_id = a.id
      LEFT JOIN journal_entries je ON je.id = jl.entry_id
     WHERE a.business_id = p_business
       AND (je.id IS NULL OR je.entry_date <= p_as_of)
     GROUP BY a.id
  )
  SELECT coalesce(jsonb_agg(jsonb_build_object(
           'account_id', id, 'code', code, 'name', name, 'kind', kind, 'subtype', subtype,
           'total_debit', dr, 'total_credit', cr,
           'debit_balance', greatest(dr - cr, 0), 'credit_balance', greatest(cr - dr, 0))
           ORDER BY code) FILTER (WHERE (dr <> 0 OR cr <> 0) AND (v_vault OR NOT is_vault_only)), '[]'::jsonb),
         bool_or(is_vault_only AND (dr <> 0 OR cr <> 0)) AND NOT v_vault
    INTO v_rows, v_restricted
    FROM bal;

  RETURN jsonb_build_object(
    'as_of', p_as_of,
    'accounts', v_rows,
    'total_debit',  (SELECT coalesce(sum((x->>'debit_balance')::numeric), 0)  FROM jsonb_array_elements(v_rows) x),
    'total_credit', (SELECT coalesce(sum((x->>'credit_balance')::numeric), 0) FROM jsonb_array_elements(v_rows) x),
    'restricted', coalesce(v_restricted, false));
END $$;

-- Chart of accounts with balances, for the Books screen's account list.
CREATE OR REPLACE FUNCTION public.chart_of_accounts(p_business uuid)
RETURNS TABLE (account_id uuid, code text, name text, kind text, subtype text, is_vault_only boolean, balance numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM app.require_books(p_business);
  RETURN QUERY
    SELECT a.id, a.code, a.name, a.kind, a.subtype, a.is_vault_only,
           coalesce((SELECT sum(jl.debit - jl.credit) FROM journal_lines jl WHERE jl.account_id = a.id), 0)::numeric
      FROM ledger_accounts a
     WHERE a.business_id = p_business AND a.archived_at IS NULL
       AND (NOT a.is_vault_only OR app.vault_unlocked(p_business))
     ORDER BY a.code;
END $$;

REVOKE EXECUTE ON FUNCTION public.account_ledger(uuid, date, date), public.day_book(uuid, date, date),
  public.trial_balance(uuid, date), public.chart_of_accounts(uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.account_ledger(uuid, date, date), public.day_book(uuid, date, date),
  public.trial_balance(uuid, date), public.chart_of_accounts(uuid) TO authenticated, service_role;

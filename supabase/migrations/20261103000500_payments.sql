-- =====================================================================
-- 0500 Payments: money in / money out across pockets, PDC cheques
-- =====================================================================
CREATE TABLE public.payments (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id       uuid NOT NULL REFERENCES public.businesses(id),
  client_ref        uuid NOT NULL,      -- idempotency key from the device
  direction         text NOT NULL CHECK (direction IN ('money_in','money_out')),
  payment_method    text NOT NULL CHECK (payment_method IN ('physical_cash_galla','bank_transfer','mobile_wallet_raast','pdc_cheque')),
  account_id        uuid NOT NULL REFERENCES public.ledger_accounts(id),  -- which pocket
  partner_id        uuid NOT NULL REFERENCES public.trade_partners(id),
  document_id       uuid REFERENCES public.documents(id),                 -- optional: which invoice it settles
  amount            numeric(15,2) NOT NULL CHECK (amount > 0),
  payment_date      date NOT NULL DEFAULT current_date,
  transaction_tid   text,               -- bank / wallet transaction ID from the slip
  cheque_number     text,
  cheque_bank       text,
  pdc_clearance_date date,
  pdc_status        text CHECK (pdc_status IN ('pending','cleared','bounced')),
  slip_path         text,               -- storage path in the 'slips' bucket
  notes             text,
  status            text NOT NULL DEFAULT 'recorded' CHECK (status IN ('recorded','reversed')),
  journal_entry_id  uuid REFERENCES public.journal_entries(id),
  reversed_at       timestamptz,
  reversed_by       uuid REFERENCES auth.users(id),
  reverse_reason    text,
  is_reconciled     boolean NOT NULL DEFAULT false,
  created_by        uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  version           bigint NOT NULL DEFAULT 1,
  CHECK (payment_method <> 'pdc_cheque' OR (pdc_clearance_date IS NOT NULL AND pdc_status IS NOT NULL))
);
CREATE UNIQUE INDEX payments_client_ref_uidx ON public.payments (business_id, client_ref);
-- The same slip TID can't be booked twice for the same channel in one business.
CREATE UNIQUE INDEX payments_tid_uidx ON public.payments (business_id, payment_method, lower(transaction_tid))
  WHERE transaction_tid IS NOT NULL AND status = 'recorded';
CREATE INDEX payments_business_idx ON public.payments (business_id, updated_at);
CREATE INDEX payments_partner_idx ON public.payments (business_id, partner_id, payment_date DESC);
CREATE INDEX payments_pdc_idx ON public.payments (business_id, pdc_clearance_date) WHERE pdc_status = 'pending';
CREATE TRIGGER payments_touch BEFORE UPDATE ON public.payments FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER payments_no_delete BEFORE DELETE ON public.payments FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();
CREATE TRIGGER audit_payments AFTER INSERT OR UPDATE ON public.payments FOR EACH ROW EXECUTE FUNCTION app.audit_row();

-- Only functions write payments; the app may only attach a slip or mark reconciled.
CREATE OR REPLACE FUNCTION app.payments_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE allowed text[] := ARRAY['slip_path','notes','is_reconciled','updated_at','version'];
BEGIN
  IF NOT app.posting_in_progress() AND (to_jsonb(NEW) - allowed) IS DISTINCT FROM (to_jsonb(OLD) - allowed) THEN
    RAISE EXCEPTION 'Payments cannot be edited. Reverse it and record a new one.' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER payments_guard BEFORE UPDATE ON public.payments FOR EACH ROW EXECUTE FUNCTION app.payments_guard();

-- p_payload: {business_id, client_ref, direction, payment_method, account_id?, partner_id, document_id?,
--             amount, payment_date?, transaction_tid?, cheque_number?, cheque_bank?, pdc_clearance_date?,
--             slip_path?, notes?}
CREATE OR REPLACE FUNCTION public.record_payment(p_payload jsonb)
RETURNS public.payments
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_biz uuid := (p_payload->>'business_id')::uuid;
  v_ref uuid := nullif(p_payload->>'client_ref','')::uuid;
  v_method text := p_payload->>'payment_method';
  v_dir text := p_payload->>'direction';
  v_account uuid := nullif(p_payload->>'account_id','')::uuid;
  v_partner uuid := (p_payload->>'partner_id')::uuid;
  v_amount numeric := (p_payload->>'amount')::numeric;
  v_tid text := nullif(trim(p_payload->>'transaction_tid'), '');
  v_dup payments;
  a ledger_accounts;
  pay payments;
  v_entry uuid;
  v_partner_acct uuid;
BEGIN
  PERFORM app.require_role(v_biz, CASE WHEN v_dir = 'money_in'
    THEN ARRAY['co_ceo','finance_manager','sales_buyer'] ELSE ARRAY['co_ceo','finance_manager'] END);
  IF v_ref IS NULL THEN RAISE EXCEPTION 'client_ref is required'; END IF;

  SELECT * INTO pay FROM payments WHERE business_id = v_biz AND client_ref = v_ref;
  IF pay.id IS NOT NULL THEN RETURN pay; END IF;   -- idempotent retry

  IF NOT EXISTS (SELECT 1 FROM trade_partners WHERE id = v_partner AND business_id = v_biz AND deleted_at IS NULL) THEN
    RAISE EXCEPTION 'Partner not found';
  END IF;

  -- Duplicate slip check (friendly error before the unique index fires).
  -- Note: an alert raised here would roll back with the error, so the
  -- Phase 3 slip-OCR Edge Function logs rejected attempts in its own transaction.
  IF v_tid IS NOT NULL THEN
    SELECT * INTO v_dup FROM payments
     WHERE business_id = v_biz AND payment_method = v_method AND lower(transaction_tid) = lower(v_tid) AND status = 'recorded';
    IF v_dup.id IS NOT NULL THEN
      RAISE EXCEPTION 'DUPLICATE_TID: transaction % was already recorded on %', v_tid, v_dup.payment_date
        USING ERRCODE = 'unique_violation';
    END IF;
  END IF;

  -- Pick or validate the pocket
  IF v_method = 'pdc_cheque' THEN
    v_account := app.system_account(v_biz, 'pdc_in_hand');
  ELSIF v_account IS NULL AND v_method = 'physical_cash_galla' THEN
    v_account := app.system_account(v_biz, 'cash_galla');
  END IF;
  SELECT * INTO a FROM ledger_accounts WHERE id = v_account AND business_id = v_biz AND archived_at IS NULL;
  IF a.id IS NULL OR a.subtype <> ALL (CASE v_method
       WHEN 'physical_cash_galla' THEN ARRAY['cash_galla']
       WHEN 'bank_transfer'       THEN ARRAY['bank']
       WHEN 'mobile_wallet_raast' THEN ARRAY['bank','mobile_wallet']   -- Raast lands in banks or wallets
       WHEN 'pdc_cheque'          THEN ARRAY['pdc_in_hand'] END) THEN
    RAISE EXCEPTION 'Choose a cash, bank or wallet account that matches the payment method';
  END IF;
  IF v_method = 'pdc_cheque' AND v_dir = 'money_out' THEN
    RAISE EXCEPTION 'Issued post-dated cheques are not supported yet; record them when they clear';
  END IF;

  PERFORM set_config('app.posting', 'on', true);

  INSERT INTO payments (business_id, client_ref, direction, payment_method, account_id, partner_id, document_id,
                        amount, payment_date, transaction_tid, cheque_number, cheque_bank, pdc_clearance_date,
                        pdc_status, slip_path, notes)
  VALUES (v_biz, v_ref, v_dir, v_method, a.id, v_partner, nullif(p_payload->>'document_id','')::uuid,
          v_amount, coalesce((p_payload->>'payment_date')::date, current_date), v_tid,
          p_payload->>'cheque_number', p_payload->>'cheque_bank', (p_payload->>'pdc_clearance_date')::date,
          CASE WHEN v_method = 'pdc_cheque' THEN 'pending' END,
          p_payload->>'slip_path', p_payload->>'notes')
  RETURNING * INTO pay;

  IF v_dir = 'money_in' THEN
    v_partner_acct := app.system_account(v_biz, 'receivable');
    v_entry := app.post_journal(v_biz, 'payment', pay.id, 'Received from partner', jsonb_build_array(
      jsonb_build_object('account_id', a.id, 'debit', v_amount),
      jsonb_build_object('account_id', v_partner_acct, 'partner_id', v_partner, 'credit', v_amount)), pay.payment_date);
  ELSE
    v_partner_acct := app.system_account(v_biz, 'payable');
    v_entry := app.post_journal(v_biz, 'payment', pay.id, 'Paid to partner', jsonb_build_array(
      jsonb_build_object('account_id', v_partner_acct, 'partner_id', v_partner, 'debit', v_amount),
      jsonb_build_object('account_id', a.id, 'credit', v_amount)), pay.payment_date);
  END IF;

  UPDATE payments SET journal_entry_id = v_entry WHERE id = pay.id RETURNING * INTO pay;
  PERFORM set_config('app.posting', 'off', true);
  RETURN pay;
END $$;

CREATE OR REPLACE FUNCTION public.reverse_payment(p_payment uuid, p_reason text)
RETURNS public.payments
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE pay payments;
BEGIN
  SELECT * INTO pay FROM payments WHERE id = p_payment FOR UPDATE;
  IF pay.id IS NULL OR NOT app.is_member(pay.business_id) THEN RAISE EXCEPTION 'Payment not found'; END IF;
  PERFORM app.require_role(pay.business_id, ARRAY['co_ceo','finance_manager']);
  IF pay.status = 'reversed' THEN RETURN pay; END IF;
  IF p_reason IS NULL OR length(trim(p_reason)) < 5 THEN RAISE EXCEPTION 'Give a reason for reversing'; END IF;

  PERFORM set_config('app.posting', 'on', true);
  PERFORM app.reverse_journal(je.id, 'Reversed payment: ' || p_reason)
     FROM journal_entries je
    WHERE je.source_type = 'payment' AND je.source_id = pay.id
      AND NOT EXISTS (SELECT 1 FROM journal_entries r WHERE r.reverses_entry_id = je.id);
  UPDATE payments SET status = 'reversed', reversed_at = now(), reversed_by = auth.uid(), reverse_reason = p_reason,
         pdc_status = CASE WHEN pdc_status = 'pending' THEN 'bounced' ELSE pdc_status END
   WHERE id = pay.id RETURNING * INTO pay;
  PERFORM app.raise_alert(pay.business_id, 'finance', 'warning', 'Payment reversed',
    jsonb_build_object('amount', pay.amount, 'reason', p_reason, 'tid', pay.transaction_tid), 'payments', pay.id);
  PERFORM set_config('app.posting', 'off', true);
  RETURN pay;
END $$;

-- A post-dated cheque cleared: move it from "PDC in hand" into a bank account.
CREATE OR REPLACE FUNCTION public.clear_pdc(p_payment uuid, p_bank_account uuid)
RETURNS public.payments
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE pay payments; b ledger_accounts;
BEGIN
  SELECT * INTO pay FROM payments WHERE id = p_payment FOR UPDATE;
  IF pay.id IS NULL OR NOT app.is_member(pay.business_id) THEN RAISE EXCEPTION 'Payment not found'; END IF;
  PERFORM app.require_role(pay.business_id, ARRAY['co_ceo','finance_manager']);
  IF pay.pdc_status IS DISTINCT FROM 'pending' OR pay.status <> 'recorded' THEN
    RAISE EXCEPTION 'Only pending cheques can be cleared';
  END IF;
  SELECT * INTO b FROM ledger_accounts WHERE id = p_bank_account AND business_id = pay.business_id AND subtype = 'bank';
  IF b.id IS NULL THEN RAISE EXCEPTION 'Choose a bank account'; END IF;

  PERFORM set_config('app.posting', 'on', true);
  PERFORM app.post_journal(pay.business_id, 'payment', pay.id, 'PDC cleared ' || coalesce(pay.cheque_number, ''),
    jsonb_build_array(jsonb_build_object('account_id', b.id, 'debit', pay.amount),
                      jsonb_build_object('account_id', pay.account_id, 'credit', pay.amount)));
  UPDATE payments SET pdc_status = 'cleared' WHERE id = pay.id RETURNING * INTO pay;
  PERFORM set_config('app.posting', 'off', true);
  RETURN pay;
END $$;

ALTER TABLE public.payments ENABLE ROW LEVEL SECURITY;
CREATE POLICY payments_select ON public.payments FOR SELECT TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager','sales_buyer']));
CREATE POLICY payments_update ON public.payments FOR UPDATE TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager']))
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager']));
-- No INSERT policy: record_payment() is the only way in.

REVOKE EXECUTE ON FUNCTION public.record_payment(jsonb), public.reverse_payment(uuid, text),
  public.clear_pdc(uuid, uuid) FROM anon;

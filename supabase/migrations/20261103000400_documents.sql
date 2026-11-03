-- =====================================================================
-- 0400 Trade documents: invoices, purchase orders, quotations, returns
-- =====================================================================
-- Lifecycle: draft  --post_document()-->  posted  --cancel_document()-->  cancelled
--   * Drafts can be created and edited offline by the app (plain table writes).
--   * Posting happens on the server only: it assigns the number, checks credit,
--     writes the ledger and stock, and freezes the document.
--   * Posted documents are never edited. Mistakes are fixed by cancelling
--     (which writes reversals) or by a credit/debit note.

CREATE TABLE public.document_counters (
  business_id uuid NOT NULL REFERENCES public.businesses(id),
  doc_type    text NOT NULL,
  prefix      text NOT NULL,
  next_value  bigint NOT NULL DEFAULT 1,
  PRIMARY KEY (business_id, doc_type)
);
ALTER TABLE public.document_counters ENABLE ROW LEVEL SECURITY;
CREATE POLICY document_counters_select ON public.document_counters FOR SELECT TO authenticated
  USING (app.is_member(business_id));
CREATE POLICY document_counters_update ON public.document_counters FOR UPDATE TO authenticated
  USING (app.is_ceo(business_id)) WITH CHECK (app.is_ceo(business_id));

CREATE TABLE public.documents (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id         uuid NOT NULL REFERENCES public.businesses(id),
  client_ref          uuid,     -- idempotency key generated on the device
  doc_type            text NOT NULL CHECK (doc_type IN (
                        'sale_invoice','purchase_invoice','purchase_order','quotation','credit_note','debit_note')),
  doc_number          text,     -- assigned when posted
  status              text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','posted','cancelled')),
  tax_mode            text NOT NULL DEFAULT 'commercial_kacha' CHECK (tax_mode IN ('commercial_kacha','formal_fbr_gst')),
  partner_id          uuid REFERENCES public.trade_partners(id),
  partner_name_snapshot text,
  related_document_id uuid REFERENCES public.documents(id), -- e.g. credit note -> invoice, invoice -> quotation
  issue_date          date NOT NULL DEFAULT current_date,
  due_date            date,
  eta_date            date,
  logistics_type      text NOT NULL DEFAULT 'none' CHECK (logistics_type IN ('in_house','outsourced','none')),
  logistics_charge    numeric(15,2) NOT NULL DEFAULT 0 CHECK (logistics_charge >= 0),  -- billed to the partner
  logistics_cost      numeric(15,2) NOT NULL DEFAULT 0 CHECK (logistics_cost >= 0),    -- our cost (bilty), for reports
  bilty_number        text,
  total_weight_kg     numeric(18,3),
  discount_amount     numeric(15,2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
  shortage_deduction  numeric(15,2) NOT NULL DEFAULT 0 CHECK (shortage_deduction >= 0),
  subtotal_amount     numeric(15,2) NOT NULL DEFAULT 0,  -- maintained by trigger from lines
  tax_total           numeric(15,2) NOT NULL DEFAULT 0,  -- maintained by trigger from lines
  grand_total         numeric(15,2) NOT NULL DEFAULT 0,  -- maintained by trigger
  notes               text,
  pdf_path            text,     -- storage path in the 'documents' bucket
  pdf_template_id     uuid,
  shared_whatsapp_at  timestamptz,
  shared_email_at     timestamptz,
  exported_at         timestamptz,
  custom_attributes   jsonb NOT NULL DEFAULT '{}'::jsonb,
  credit_override_reason text,
  posted_at           timestamptz,
  posted_by           uuid REFERENCES auth.users(id),
  cancelled_at        timestamptz,
  cancelled_by        uuid REFERENCES auth.users(id),
  cancel_reason       text,
  created_by          uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at          timestamptz NOT NULL DEFAULT now(),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  deleted_at          timestamptz,
  version             bigint NOT NULL DEFAULT 1,
  CHECK (status = 'draft' OR doc_number IS NOT NULL)
);
CREATE UNIQUE INDEX documents_number_uidx ON public.documents (business_id, doc_type, doc_number) WHERE doc_number IS NOT NULL;
CREATE UNIQUE INDEX documents_client_ref_uidx ON public.documents (business_id, client_ref) WHERE client_ref IS NOT NULL;
CREATE INDEX documents_business_idx ON public.documents (business_id, updated_at);
CREATE INDEX documents_partner_idx ON public.documents (business_id, partner_id, issue_date DESC);

CREATE TABLE public.document_lines (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id           uuid NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
  business_id           uuid NOT NULL REFERENCES public.businesses(id),
  line_no               int NOT NULL DEFAULT 1,
  product_id            uuid REFERENCES public.products(id),
  description_snapshot  text NOT NULL,
  brand_snapshot        text,
  unit_of_measure       text NOT NULL DEFAULT 'units',
  quantity              numeric(18,3) NOT NULL CHECK (quantity > 0),
  unit_price            numeric(15,2) NOT NULL CHECK (unit_price >= 0),
  discount_amount       numeric(15,2) NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
  tax_rate_percent      numeric(5,2) NOT NULL DEFAULT 0 CHECK (tax_rate_percent BETWEEN 0 AND 100),
  line_total            numeric(15,2) NOT NULL DEFAULT 0,  -- qty x price - discount (excl. tax), by trigger
  tax_amount            numeric(15,2) NOT NULL DEFAULT 0,  -- by trigger
  batch_code            text,     -- optional; required only when the product tracks batches
  weight_kg             numeric(18,3),
  created_at            timestamptz NOT NULL DEFAULT now(),
  updated_at            timestamptz NOT NULL DEFAULT now(),
  version               bigint NOT NULL DEFAULT 1
);
CREATE INDEX document_lines_document_idx ON public.document_lines (document_id, line_no);
CREATE INDEX document_lines_product_idx ON public.document_lines (business_id, product_id);

-- ---------------------------------------------------------------------
-- Integrity triggers
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.posting_in_progress() RETURNS boolean
LANGUAGE sql STABLE AS $$ SELECT coalesce(current_setting('app.posting', true), '') = 'on' $$;

-- Keep the document's row fields consistent and frozen after posting.
CREATE OR REPLACE FUNCTION app.documents_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  -- fields the app may still update on a posted document
  allowed text[] := ARRAY['pdf_path','pdf_template_id','shared_whatsapp_at','shared_email_at','exported_at',
                          'eta_date','bilty_number','updated_at','version'];
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'draft' AND NOT app.posting_in_progress() THEN
      RAISE EXCEPTION 'Documents must be created as drafts and posted with post_document()';
    END IF;
    NEW.subtotal_amount := 0; NEW.tax_total := 0;
    NEW.grand_total := NEW.logistics_charge - NEW.discount_amount - NEW.shortage_deduction;
    NEW.doc_number := CASE WHEN app.posting_in_progress() THEN NEW.doc_number END;
    RETURN NEW;
  END IF;

  IF OLD.status <> 'draft' AND NOT app.posting_in_progress() THEN
    IF (to_jsonb(NEW) - allowed) IS DISTINCT FROM (to_jsonb(OLD) - allowed) THEN
      RAISE EXCEPTION 'Document % is %: it cannot be edited. Cancel it or issue a credit/debit note.',
        coalesce(OLD.doc_number, OLD.id::text), OLD.status USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;

  IF NOT app.posting_in_progress() THEN
    -- status, numbers and totals are server-controlled
    NEW.status := OLD.status; NEW.doc_number := OLD.doc_number;
    NEW.posted_at := OLD.posted_at; NEW.posted_by := OLD.posted_by;
    NEW.cancelled_at := OLD.cancelled_at; NEW.cancelled_by := OLD.cancelled_by;
    NEW.business_id := OLD.business_id; NEW.doc_type := OLD.doc_type;
  END IF;
  SELECT coalesce(sum(line_total), 0), coalesce(sum(tax_amount), 0)
    INTO NEW.subtotal_amount, NEW.tax_total
    FROM public.document_lines WHERE document_id = NEW.id;
  NEW.grand_total := NEW.subtotal_amount + NEW.tax_total + NEW.logistics_charge
                     - NEW.discount_amount - NEW.shortage_deduction;
  RETURN NEW;
END $$;
CREATE TRIGGER documents_guard BEFORE INSERT OR UPDATE ON public.documents
  FOR EACH ROW EXECUTE FUNCTION app.documents_guard();
CREATE TRIGGER documents_touch BEFORE UPDATE ON public.documents
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER documents_no_delete BEFORE DELETE ON public.documents
  FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();

CREATE OR REPLACE FUNCTION app.document_lines_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE d record; r record;
BEGIN
  r := CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
  SELECT status, business_id INTO d FROM public.documents WHERE id = r.document_id;
  IF d.status IS NULL THEN
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END; -- parent being cascaded
  END IF;
  IF d.status <> 'draft' AND NOT app.posting_in_progress() THEN
    RAISE EXCEPTION 'Lines of a % document cannot be changed', d.status USING ERRCODE = 'check_violation';
  END IF;
  IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
  IF NEW.business_id <> d.business_id THEN
    RAISE EXCEPTION 'Line business does not match its document';
  END IF;
  IF NEW.product_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM public.products p WHERE p.id = NEW.product_id AND p.business_id = NEW.business_id) THEN
    RAISE EXCEPTION 'Product belongs to another business';
  END IF;
  NEW.line_total := round(NEW.quantity * NEW.unit_price - NEW.discount_amount, 2);
  IF NEW.line_total < 0 THEN RAISE EXCEPTION 'Line discount is larger than the line amount'; END IF;
  NEW.tax_amount := round(NEW.line_total * NEW.tax_rate_percent / 100, 2);
  IF TG_OP = 'UPDATE' THEN
    NEW.updated_at := now(); NEW.version := OLD.version + 1;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER document_lines_guard BEFORE INSERT OR UPDATE OR DELETE ON public.document_lines
  FOR EACH ROW EXECUTE FUNCTION app.document_lines_guard();

-- After any line change, touch the parent so its totals recalculate.
CREATE OR REPLACE FUNCTION app.document_lines_rollup() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  UPDATE public.documents SET updated_at = now()
   WHERE id = CASE WHEN TG_OP = 'DELETE' THEN OLD.document_id ELSE NEW.document_id END
     AND status = 'draft';
  RETURN NULL;
END $$;
CREATE TRIGGER document_lines_rollup AFTER INSERT OR UPDATE OR DELETE ON public.document_lines
  FOR EACH ROW EXECUTE FUNCTION app.document_lines_rollup();

CREATE OR REPLACE FUNCTION app.documents_partner_tenancy() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.partner_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM public.trade_partners p WHERE p.id = NEW.partner_id AND p.business_id = NEW.business_id) THEN
    RAISE EXCEPTION 'Partner belongs to another business';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER documents_partner_tenancy BEFORE INSERT OR UPDATE OF partner_id ON public.documents
  FOR EACH ROW EXECUTE FUNCTION app.documents_partner_tenancy();

CREATE TRIGGER audit_documents AFTER INSERT OR UPDATE OR DELETE ON public.documents
  FOR EACH ROW EXECUTE FUNCTION app.audit_row();

-- ---------------------------------------------------------------------
-- Numbering
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.next_document_number(p_business uuid, p_doc_type text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_prefix text; v_n bigint;
BEGIN
  INSERT INTO document_counters (business_id, doc_type, prefix)
  VALUES (p_business, p_doc_type, CASE p_doc_type
            WHEN 'sale_invoice' THEN 'INV' WHEN 'purchase_invoice' THEN 'PI'
            WHEN 'purchase_order' THEN 'PO' WHEN 'quotation' THEN 'QT'
            WHEN 'credit_note' THEN 'CN' WHEN 'debit_note' THEN 'DN' END)
  ON CONFLICT DO NOTHING;
  UPDATE document_counters SET next_value = next_value + 1
   WHERE business_id = p_business AND doc_type = p_doc_type
   RETURNING prefix, next_value - 1 INTO v_prefix, v_n;
  RETURN v_prefix || '-' || to_char(current_date, 'YYMM') || '-' || lpad(v_n::text, 5, '0');
END $$;
REVOKE ALL ON FUNCTION app.next_document_number(uuid, text) FROM PUBLIC, authenticated, anon;

-- ---------------------------------------------------------------------
-- Posting
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.post_document(p_document uuid, p_credit_override_reason text DEFAULT NULL)
RETURNS public.documents
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  d documents;
  p trade_partners;
  v_balance numeric;
  v_override boolean := false;
  v_net numeric;
  v_lines int;
  l record;
  v_sign int;
  v_move text;
BEGIN
  SELECT * INTO d FROM documents WHERE id = p_document FOR UPDATE;
  IF d.id IS NULL OR NOT app.is_member(d.business_id) THEN
    RAISE EXCEPTION 'Document not found' USING ERRCODE = 'no_data_found';
  END IF;
  IF d.status = 'posted' THEN RETURN d; END IF;  -- idempotent: a retried request is harmless
  IF d.status <> 'draft' OR d.deleted_at IS NOT NULL THEN
    RAISE EXCEPTION 'Only drafts can be posted (document is %)', d.status;
  END IF;

  PERFORM app.require_role(d.business_id, CASE
    WHEN d.doc_type IN ('sale_invoice','quotation','credit_note') THEN ARRAY['co_ceo','sales_buyer','finance_manager']
    ELSE ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager'] END);

  SELECT count(*) INTO v_lines FROM document_lines WHERE document_id = d.id;
  IF v_lines = 0 THEN RAISE EXCEPTION 'Add at least one line before posting'; END IF;
  IF d.partner_id IS NULL THEN RAISE EXCEPTION 'Choose a customer or supplier before posting'; END IF;
  IF d.grand_total < 0 THEN RAISE EXCEPTION 'Grand total cannot be negative'; END IF;

  IF EXISTS (SELECT 1 FROM document_lines dl JOIN products pr ON pr.id = dl.product_id
              WHERE dl.document_id = d.id AND pr.tracks_batches AND dl.batch_code IS NULL
                AND d.doc_type IN ('sale_invoice','purchase_invoice','credit_note','debit_note')) THEN
    RAISE EXCEPTION 'A batch/serial number is required for batch-tracked products';
  END IF;

  SELECT * INTO p FROM trade_partners WHERE id = d.partner_id;

  -- Credit control for sales
  IF d.doc_type = 'sale_invoice' THEN
    SELECT coalesce(sum(jl.debit - jl.credit), 0) INTO v_balance
      FROM journal_lines jl JOIN ledger_accounts a ON a.id = jl.account_id
     WHERE jl.partner_id = p.id AND a.subtype IN ('receivable','payable');
    IF p.is_credit_hold OR (p.credit_limit > 0 AND v_balance + d.grand_total > p.credit_limit) THEN
      IF p_credit_override_reason IS NULL OR length(trim(p_credit_override_reason)) < 5
         OR NOT app.is_ceo(d.business_id) THEN
        RAISE EXCEPTION 'CREDIT_BLOCKED: % is on credit hold or over the limit (balance %, limit %). A co-CEO can override with a reason.',
          p.name, v_balance, p.credit_limit USING ERRCODE = 'check_violation';
      END IF;
      v_override := true;
    END IF;
  END IF;

  PERFORM set_config('app.posting', 'on', true);

  UPDATE documents SET
    status = 'posted',
    doc_number = app.next_document_number(d.business_id, d.doc_type),
    partner_name_snapshot = coalesce(d.partner_name_snapshot, p.name),
    due_date = coalesce(d.due_date, d.issue_date + p.payment_terms_days),
    credit_override_reason = CASE WHEN v_override THEN p_credit_override_reason END,
    posted_at = now(), posted_by = auth.uid()
  WHERE id = d.id
  RETURNING * INTO d;

  -- Ledger
  v_net := d.grand_total - d.tax_total;
  IF d.doc_type = 'sale_invoice' THEN
    PERFORM app.post_journal(d.business_id, 'document', d.id, 'Sale ' || d.doc_number, jsonb_build_array(
      jsonb_build_object('account_id', app.system_account(d.business_id, 'receivable'), 'partner_id', p.id, 'debit', d.grand_total),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'sales'), 'credit', v_net),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'tax_payable'), 'credit', d.tax_total)), d.issue_date);
  ELSIF d.doc_type = 'purchase_invoice' THEN
    PERFORM app.post_journal(d.business_id, 'document', d.id, 'Purchase ' || d.doc_number, jsonb_build_array(
      jsonb_build_object('account_id', app.system_account(d.business_id, 'purchases'), 'debit', v_net),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'tax_payable'), 'debit', d.tax_total),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'payable'), 'partner_id', p.id, 'credit', d.grand_total)), d.issue_date);
  ELSIF d.doc_type = 'credit_note' THEN
    PERFORM app.post_journal(d.business_id, 'document', d.id, 'Credit note ' || d.doc_number, jsonb_build_array(
      jsonb_build_object('account_id', app.system_account(d.business_id, 'sales'), 'debit', v_net),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'tax_payable'), 'debit', d.tax_total),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'receivable'), 'partner_id', p.id, 'credit', d.grand_total)), d.issue_date);
  ELSIF d.doc_type = 'debit_note' THEN
    PERFORM app.post_journal(d.business_id, 'document', d.id, 'Debit note ' || d.doc_number, jsonb_build_array(
      jsonb_build_object('account_id', app.system_account(d.business_id, 'payable'), 'partner_id', p.id, 'debit', d.grand_total),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'purchases'), 'credit', v_net),
      jsonb_build_object('account_id', app.system_account(d.business_id, 'tax_payable'), 'credit', d.tax_total)), d.issue_date);
  END IF;

  -- Stock
  v_sign := CASE d.doc_type WHEN 'sale_invoice' THEN -1 WHEN 'purchase_invoice' THEN 1
                            WHEN 'credit_note' THEN 1 WHEN 'debit_note' THEN -1 ELSE 0 END;
  v_move := CASE d.doc_type WHEN 'sale_invoice' THEN 'sale_out' WHEN 'purchase_invoice' THEN 'purchase_in'
                            WHEN 'credit_note' THEN 'return_in' WHEN 'debit_note' THEN 'return_out' END;
  IF v_sign <> 0 THEN
    FOR l IN SELECT * FROM document_lines WHERE document_id = d.id AND product_id IS NOT NULL LOOP
      INSERT INTO stock_movements (business_id, product_id, movement_type, quantity, unit_cost, batch_code, source_type, source_id)
      VALUES (d.business_id, l.product_id, v_move, v_sign * l.quantity,
              CASE WHEN d.doc_type = 'purchase_invoice' THEN l.unit_price END, l.batch_code, 'document', d.id);
    END LOOP;
  END IF;

  IF v_override THEN
    PERFORM app.raise_alert(d.business_id, 'sales', 'warning', 'Credit hold overridden on ' || d.doc_number,
      jsonb_build_object('partner', p.name, 'balance_before', v_balance, 'credit_limit', p.credit_limit,
                         'invoice_total', d.grand_total, 'reason', p_credit_override_reason),
      'documents', d.id);
  END IF;

  PERFORM set_config('app.posting', 'off', true);
  RETURN d;
END $$;

CREATE OR REPLACE FUNCTION public.cancel_document(p_document uuid, p_reason text)
RETURNS public.documents
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE d documents; e record; m record;
BEGIN
  SELECT * INTO d FROM documents WHERE id = p_document FOR UPDATE;
  IF d.id IS NULL OR NOT app.is_member(d.business_id) THEN
    RAISE EXCEPTION 'Document not found' USING ERRCODE = 'no_data_found';
  END IF;
  IF d.status = 'cancelled' THEN RETURN d; END IF;
  IF p_reason IS NULL OR length(trim(p_reason)) < 5 THEN
    RAISE EXCEPTION 'Give a reason (at least 5 characters) for cancelling';
  END IF;
  IF d.status = 'draft' THEN
    PERFORM app.require_role(d.business_id, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']);
  ELSE
    PERFORM app.require_role(d.business_id, ARRAY['co_ceo','finance_manager']);
  END IF;

  PERFORM set_config('app.posting', 'on', true);

  FOR e IN SELECT je.id FROM journal_entries je
            WHERE je.business_id = d.business_id AND je.source_type = 'document' AND je.source_id = d.id
              AND NOT EXISTS (SELECT 1 FROM journal_entries r WHERE r.reverses_entry_id = je.id) LOOP
    PERFORM app.reverse_journal(e.id, 'Cancelled ' || coalesce(d.doc_number, 'draft') || ': ' || p_reason);
  END LOOP;

  FOR m IN SELECT * FROM stock_movements sm
            WHERE sm.source_type = 'document' AND sm.source_id = d.id
              AND NOT EXISTS (SELECT 1 FROM stock_movements r WHERE r.reverses_movement_id = sm.id) LOOP
    INSERT INTO stock_movements (business_id, product_id, movement_type, quantity, batch_code,
                                 source_type, source_id, reverses_movement_id, note)
    VALUES (m.business_id, m.product_id, 'reversal', -m.quantity, m.batch_code, 'reversal', d.id, m.id, p_reason);
  END LOOP;

  UPDATE documents SET status = 'cancelled', cancelled_at = now(), cancelled_by = auth.uid(),
         cancel_reason = p_reason,
         doc_number = coalesce(doc_number, 'VOID-' || left(id::text, 8))
   WHERE id = d.id RETURNING * INTO d;

  IF d.posted_at IS NOT NULL THEN
    PERFORM app.raise_alert(d.business_id, 'finance', 'info', 'Posted document cancelled: ' || d.doc_number,
      jsonb_build_object('reason', p_reason, 'grand_total', d.grand_total), 'documents', d.id);
  END IF;

  PERFORM set_config('app.posting', 'off', true);
  RETURN d;
END $$;

-- One-call API for the Quick Deal pad: create + lines + post, idempotent on client_ref.
-- p_payload: {business_id, client_ref, doc_type, partner_id, issue_date?, tax_mode?, logistics_*?,
--             discount_amount?, notes?, post?:bool, credit_override_reason?,
--             lines:[{product_id?, description, unit_of_measure?, quantity, unit_price,
--                     discount_amount?, tax_rate_percent?, batch_code?, weight_kg?}]}
CREATE OR REPLACE FUNCTION public.submit_document(p_payload jsonb)
RETURNS public.documents
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_biz uuid := (p_payload->>'business_id')::uuid;
  v_ref uuid := nullif(p_payload->>'client_ref','')::uuid;
  d documents;
  l jsonb;
  i int := 0;
BEGIN
  IF NOT app.has_any_role(v_biz, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v_ref IS NULL THEN RAISE EXCEPTION 'client_ref is required'; END IF;

  SELECT * INTO d FROM documents WHERE business_id = v_biz AND client_ref = v_ref;
  IF d.id IS NOT NULL THEN
    RETURN d;  -- already received (retry after a dropped connection)
  END IF;

  INSERT INTO documents (business_id, client_ref, doc_type, partner_id, issue_date, tax_mode,
                         logistics_type, logistics_charge, logistics_cost, bilty_number,
                         discount_amount, shortage_deduction, notes, eta_date, related_document_id, pdf_template_id)
  VALUES (v_biz, v_ref, p_payload->>'doc_type', (p_payload->>'partner_id')::uuid,
          coalesce((p_payload->>'issue_date')::date, current_date),
          coalesce(p_payload->>'tax_mode', 'commercial_kacha'),
          coalesce(p_payload->>'logistics_type', 'none'),
          coalesce((p_payload->>'logistics_charge')::numeric, 0),
          coalesce((p_payload->>'logistics_cost')::numeric, 0),
          p_payload->>'bilty_number',
          coalesce((p_payload->>'discount_amount')::numeric, 0),
          coalesce((p_payload->>'shortage_deduction')::numeric, 0),
          p_payload->>'notes', (p_payload->>'eta_date')::date,
          nullif(p_payload->>'related_document_id','')::uuid,
          nullif(p_payload->>'pdf_template_id','')::uuid)
  RETURNING * INTO d;

  FOR l IN SELECT * FROM jsonb_array_elements(coalesce(p_payload->'lines', '[]'::jsonb)) LOOP
    i := i + 1;
    INSERT INTO document_lines (document_id, business_id, line_no, product_id, description_snapshot, brand_snapshot,
                                unit_of_measure, quantity, unit_price, discount_amount, tax_rate_percent, batch_code, weight_kg)
    SELECT d.id, v_biz, i, nullif(l->>'product_id','')::uuid,
           coalesce(l->>'description', pr.name, 'Item'), coalesce(l->>'brand', pr.brand_company_name),
           coalesce(l->>'unit_of_measure', pr.unit_of_measure, 'units'),
           (l->>'quantity')::numeric, (l->>'unit_price')::numeric,
           coalesce((l->>'discount_amount')::numeric, 0),
           coalesce((l->>'tax_rate_percent')::numeric, pr.tax_rate_percent, 0),
           l->>'batch_code', (l->>'weight_kg')::numeric
      FROM (SELECT 1) one
      LEFT JOIN products pr ON pr.id = nullif(l->>'product_id','')::uuid AND pr.business_id = v_biz;
  END LOOP;

  IF coalesce((p_payload->>'post')::boolean, true) THEN
    d := public.post_document(d.id, p_payload->>'credit_override_reason');
  ELSE
    SELECT * INTO d FROM documents WHERE id = d.id;
  END IF;
  RETURN d;
END $$;

-- ---------------------------------------------------------------------
-- "Last order" pop-up: most recent posted purchase line per product
-- ---------------------------------------------------------------------
CREATE VIEW public.product_last_purchase WITH (security_invoker = true) AS
  SELECT DISTINCT ON (dl.product_id)
         d.business_id, dl.product_id, d.issue_date AS last_order_date, dl.quantity AS last_order_qty,
         dl.unit_price AS last_order_rate, d.partner_id AS last_supplier_id,
         d.partner_name_snapshot AS last_supplier_name, d.id AS document_id, d.doc_number
    FROM public.document_lines dl
    JOIN public.documents d ON d.id = dl.document_id
   WHERE d.status = 'posted' AND d.doc_type IN ('purchase_invoice','purchase_order') AND dl.product_id IS NOT NULL
   ORDER BY dl.product_id, d.issue_date DESC, d.posted_at DESC;

-- ---------------------------------------------------------------------
-- RLS
-- ---------------------------------------------------------------------
ALTER TABLE public.documents      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.document_lines ENABLE ROW LEVEL SECURITY;

CREATE POLICY documents_select ON public.documents FOR SELECT TO authenticated
  USING (app.is_member(business_id));
CREATE POLICY documents_insert ON public.documents FOR INSERT TO authenticated
  WITH CHECK (status = 'draft' AND app.has_any_role(business_id,
    ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']));
CREATE POLICY documents_update ON public.documents FOR UPDATE TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']))
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']));

CREATE POLICY document_lines_select ON public.document_lines FOR SELECT TO authenticated
  USING (app.is_member(business_id));
CREATE POLICY document_lines_write ON public.document_lines FOR ALL TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']))
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']));

REVOKE EXECUTE ON FUNCTION public.post_document(uuid, text), public.cancel_document(uuid, text),
  public.submit_document(jsonb) FROM anon;

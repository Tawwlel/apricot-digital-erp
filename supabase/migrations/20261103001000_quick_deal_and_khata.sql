-- =====================================================================
-- 1000 Phase 1: Quick Deal (one-call invoice with auto-create),
--      khata statement, price hints and search
-- =====================================================================

-- Find a partner by name (case/space-insensitive) or create it.
CREATE OR REPLACE FUNCTION app.find_or_create_partner(
  p_business uuid, p_name text, p_type text, p_phone text DEFAULT NULL)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v uuid; v_name text := regexp_replace(trim(p_name), '\s+', ' ', 'g');
BEGIN
  IF v_name IS NULL OR v_name = '' THEN RAISE EXCEPTION 'Customer/supplier name is required'; END IF;
  SELECT id INTO v FROM trade_partners
   WHERE business_id = p_business AND deleted_at IS NULL AND lower(name) = lower(v_name)
   ORDER BY created_at LIMIT 1;
  IF v IS NOT NULL THEN
    -- A customer who now also supplies (or vice versa) becomes 'both'.
    UPDATE trade_partners SET partner_type = 'both'
     WHERE id = v AND partner_type <> 'both' AND partner_type <> p_type;
    RETURN v;
  END IF;
  INSERT INTO trade_partners (business_id, partner_type, name, phone_whatsapp, created_by)
  VALUES (p_business, p_type, v_name, nullif(trim(p_phone), ''), auth.uid())
  RETURNING id INTO v;
  RETURN v;
END $$;
REVOKE ALL ON FUNCTION app.find_or_create_partner(uuid, text, text, text) FROM PUBLIC, authenticated, anon;

CREATE OR REPLACE FUNCTION app.find_or_create_product(
  p_business uuid, p_name text, p_unit text, p_type text, p_price numeric)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v uuid; v_name text := regexp_replace(trim(p_name), '\s+', ' ', 'g');
BEGIN
  IF v_name IS NULL OR v_name = '' THEN RAISE EXCEPTION 'Item name is required'; END IF;
  SELECT id INTO v FROM products
   WHERE business_id = p_business AND deleted_at IS NULL AND lower(name) = lower(v_name)
   ORDER BY created_at LIMIT 1;
  IF v IS NOT NULL THEN RETURN v; END IF;
  INSERT INTO products (business_id, product_type, name, unit_of_measure,
                        default_sale_price, default_purchase_price, created_by)
  VALUES (p_business, p_type, v_name, coalesce(p_unit, 'units'),
          CASE WHEN p_type = 'finished_good' THEN p_price END,
          CASE WHEN p_type = 'raw_material' THEN p_price END, auth.uid())
  RETURNING id INTO v;
  RETURN v;
END $$;
REVOKE ALL ON FUNCTION app.find_or_create_product(uuid, text, text, text, numeric) FROM PUBLIC, authenticated, anon;

-- The 3-second Quick Deal: names in, posted invoice out.
-- p_payload: {business_id, client_ref, doc_type ('sale_invoice' | 'purchase_invoice' | 'quotation' | 'purchase_order'),
--             partner_id? | partner_name + partner_phone?,
--             lines: [{product_id? | product_name, unit_of_measure?, quantity, unit_price, ...}],
--             ...any other submit_document field}
CREATE OR REPLACE FUNCTION public.submit_quick_deal(p_payload jsonb)
RETURNS public.documents
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  v_biz uuid := (p_payload->>'business_id')::uuid;
  v_type text := coalesce(p_payload->>'doc_type', 'sale_invoice');
  v_is_sale boolean := v_type IN ('sale_invoice','quotation','credit_note');
  v_partner uuid := nullif(p_payload->>'partner_id','')::uuid;
  v_lines jsonb := '[]'::jsonb;
  l jsonb;
  d documents;
BEGIN
  IF NOT app.has_any_role(v_biz, ARRAY['co_ceo','sales_buyer','finance_manager','warehouse_manager']) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;

  -- Retried request: hand back what we already saved, create nothing.
  SELECT * INTO d FROM documents
   WHERE business_id = v_biz AND client_ref = nullif(p_payload->>'client_ref','')::uuid;
  IF d.id IS NOT NULL THEN RETURN d; END IF;

  IF v_partner IS NULL THEN
    v_partner := app.find_or_create_partner(v_biz, p_payload->>'partner_name',
                   CASE WHEN v_is_sale THEN 'customer' ELSE 'supplier' END, p_payload->>'partner_phone');
  END IF;

  FOR l IN SELECT * FROM jsonb_array_elements(coalesce(p_payload->'lines', '[]'::jsonb)) LOOP
    IF nullif(l->>'product_id','') IS NULL AND nullif(trim(l->>'product_name'),'') IS NOT NULL THEN
      l := l || jsonb_build_object('product_id', app.find_or_create_product(
             v_biz, l->>'product_name', l->>'unit_of_measure',
             CASE WHEN v_is_sale THEN 'finished_good' ELSE 'raw_material' END,
             (l->>'unit_price')::numeric));
    END IF;
    v_lines := v_lines || jsonb_build_array(l);
  END LOOP;

  RETURN public.submit_document(p_payload
    || jsonb_build_object('doc_type', v_type, 'partner_id', v_partner, 'lines', v_lines));
END $$;

-- ---------------------------------------------------------------------
-- Khata statement: every entry for one partner with a running balance.
-- Positive balance = they owe us; negative = we owe them.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.party_ledger(p_partner uuid, p_from date DEFAULT NULL, p_to date DEFAULT NULL)
RETURNS TABLE (
  entry_date date, entry_id uuid, source_type text, source_id uuid, reference text,
  description text, debit numeric, credit numeric, balance numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_biz uuid; v_opening numeric;
BEGIN
  SELECT business_id INTO v_biz FROM trade_partners WHERE id = p_partner;
  IF v_biz IS NULL OR NOT app.has_any_role(v_biz, ARRAY['co_ceo','finance_manager','sales_buyer']) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;

  SELECT coalesce(sum(jl.debit - jl.credit), 0) INTO v_opening
    FROM journal_lines jl
    JOIN journal_entries je ON je.id = jl.entry_id
    JOIN ledger_accounts a ON a.id = jl.account_id
   WHERE jl.partner_id = p_partner AND a.subtype IN ('receivable','payable')
     AND p_from IS NOT NULL AND je.entry_date < p_from;

  RETURN QUERY
  WITH rows AS (
    SELECT je.entry_date, je.id AS entry_id, je.source_type, je.source_id, je.created_at,
           CASE
             WHEN je.source_type = 'document' THEN d.doc_number
             WHEN je.source_type = 'payment' THEN coalesce(py.transaction_tid, py.cheque_number, 'Payment')
             WHEN je.source_type = 'reversal' THEN 'Reversal'
             ELSE initcap(je.source_type)
           END AS reference,
           CASE
             WHEN je.source_type = 'document' THEN replace(initcap(d.doc_type), '_', ' ')
             WHEN je.source_type = 'payment' THEN
               CASE py.direction WHEN 'money_in' THEN 'Received' ELSE 'Paid' END || ' · ' ||
               replace(py.payment_method, '_', ' ')
             ELSE coalesce(je.memo, '')
           END AS description,
           sum(jl.debit)::numeric AS debit, sum(jl.credit)::numeric AS credit
      FROM journal_lines jl
      JOIN journal_entries je ON je.id = jl.entry_id
      JOIN ledger_accounts a ON a.id = jl.account_id
      LEFT JOIN documents d ON je.source_type = 'document' AND d.id = je.source_id
      LEFT JOIN payments py ON je.source_type = 'payment' AND py.id = je.source_id
     WHERE jl.partner_id = p_partner AND a.subtype IN ('receivable','payable')
       AND (p_from IS NULL OR je.entry_date >= p_from)
       AND (p_to IS NULL OR je.entry_date <= p_to)
     GROUP BY je.id, d.doc_number, d.doc_type, py.transaction_tid, py.cheque_number, py.direction, py.payment_method
  )
  SELECT u.entry_date, u.entry_id, u.source_type, u.source_id, u.reference, u.description,
         u.debit, u.credit, u.balance
    FROM (
      SELECT p_from AS entry_date, NULL::uuid AS entry_id, 'opening'::text AS source_type, NULL::uuid AS source_id,
             'Opening'::text AS reference, 'Opening balance'::text AS description,
             0::numeric AS debit, 0::numeric AS credit, v_opening AS balance,
             0 AS sort_group, NULL::timestamptz AS created_at
       WHERE p_from IS NOT NULL
      UNION ALL
      SELECT r.entry_date, r.entry_id, r.source_type, r.source_id, r.reference, r.description, r.debit, r.credit,
             (v_opening + sum(r.debit - r.credit) OVER (ORDER BY r.entry_date, r.created_at, r.entry_id))::numeric,
             1, r.created_at
        FROM rows r
    ) u
   ORDER BY u.sort_group, u.entry_date, u.created_at, u.entry_id;
END $$;

-- ---------------------------------------------------------------------
-- Smart defaults for the Quick Deal pad
-- ---------------------------------------------------------------------
-- Price to suggest: last price this partner paid for this product,
-- else the product's default price.
CREATE OR REPLACE FUNCTION public.price_hint(p_partner uuid, p_product uuid, p_doc_type text DEFAULT 'sale_invoice')
RETURNS TABLE (unit_price numeric, source text, last_date date, last_quantity numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_biz uuid;
BEGIN
  SELECT business_id INTO v_biz FROM products WHERE id = p_product;
  IF v_biz IS NULL OR NOT app.is_member(v_biz) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN QUERY
    SELECT dl.unit_price, 'last_to_partner'::text, d.issue_date, dl.quantity
      FROM document_lines dl JOIN documents d ON d.id = dl.document_id
     WHERE dl.product_id = p_product AND d.partner_id = p_partner AND d.status = 'posted'
       AND d.doc_type = p_doc_type
     ORDER BY d.issue_date DESC, d.posted_at DESC LIMIT 1;
  IF FOUND THEN RETURN; END IF;
  RETURN QUERY
    SELECT CASE WHEN p_doc_type IN ('purchase_invoice','purchase_order') THEN p.default_purchase_price
                ELSE p.default_sale_price END,
           'default'::text, NULL::date, NULL::numeric
      FROM products p WHERE p.id = p_product;
END $$;

-- Recent and matching partners for the Quick Deal name field: most recently
-- traded first, then alphabetical. Includes the khata balance.
CREATE OR REPLACE FUNCTION public.search_partners(p_business uuid, p_query text DEFAULT '', p_limit int DEFAULT 20)
RETURNS TABLE (partner_id uuid, name text, partner_type text, phone_whatsapp text, area_location text,
               balance numeric, is_credit_hold boolean, credit_limit numeric, last_traded date)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app.is_member(p_business) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN QUERY
    SELECT pb.partner_id, pb.name, pb.partner_type, p.phone_whatsapp, p.area_location,
           pb.balance, pb.is_credit_hold, pb.credit_limit,
           (SELECT max(d.issue_date) FROM documents d WHERE d.partner_id = p.id AND d.status = 'posted')
      FROM partner_balances pb JOIN trade_partners p ON p.id = pb.partner_id
     WHERE pb.business_id = p_business
       AND (coalesce(p_query, '') = '' OR p.name ILIKE '%' || p_query || '%'
            OR p.phone_whatsapp ILIKE '%' || p_query || '%')
     ORDER BY 9 DESC NULLS LAST, lower(pb.name)
     LIMIT least(greatest(p_limit, 1), 100);
END $$;

CREATE OR REPLACE FUNCTION public.search_products(p_business uuid, p_query text DEFAULT '', p_limit int DEFAULT 30)
RETURNS TABLE (product_id uuid, name text, product_type text, unit_of_measure text, brand_company_name text,
               on_hand numeric, below_reorder boolean, default_sale_price numeric, default_purchase_price numeric,
               last_order_date date, last_order_rate numeric, last_order_qty numeric, last_supplier_name text)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app.is_member(p_business) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN QUERY
    SELECT p.id, p.name, p.product_type, p.unit_of_measure, p.brand_company_name,
           s.on_hand, s.below_reorder, p.default_sale_price, p.default_purchase_price,
           lp.last_order_date, lp.last_order_rate, lp.last_order_qty, lp.last_supplier_name
      FROM products p
      JOIN product_stock s ON s.product_id = p.id
      LEFT JOIN product_last_purchase lp ON lp.product_id = p.id
     WHERE p.business_id = p_business AND p.deleted_at IS NULL
       AND (coalesce(p_query, '') = '' OR p.name ILIKE '%' || p_query || '%'
            OR p.sku ILIKE '%' || p_query || '%' OR p.brand_company_name ILIKE '%' || p_query || '%')
     ORDER BY lower(p.name)
     LIMIT least(greatest(p_limit, 1), 200);
END $$;

-- Recent documents for the Orders/Sales lists.
CREATE OR REPLACE FUNCTION public.recent_documents(p_business uuid, p_doc_types text[] DEFAULT NULL, p_limit int DEFAULT 50)
RETURNS TABLE (document_id uuid, doc_type text, doc_number text, status text, partner_id uuid, partner_name text,
               issue_date date, grand_total numeric, shared_whatsapp_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app.is_member(p_business) THEN
    RAISE EXCEPTION 'Not allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN QUERY
    SELECT d.id, d.doc_type, d.doc_number, d.status, d.partner_id,
           coalesce(d.partner_name_snapshot, p.name), d.issue_date, d.grand_total, d.shared_whatsapp_at
      FROM documents d LEFT JOIN trade_partners p ON p.id = d.partner_id
     WHERE d.business_id = p_business AND d.deleted_at IS NULL
       AND (p_doc_types IS NULL OR d.doc_type = ANY (p_doc_types))
     ORDER BY d.created_at DESC
     LIMIT least(greatest(p_limit, 1), 200);
END $$;

REVOKE EXECUTE ON FUNCTION public.submit_quick_deal(jsonb), public.party_ledger(uuid, date, date),
  public.price_hint(uuid, uuid, text), public.search_partners(uuid, text, int),
  public.search_products(uuid, text, int), public.recent_documents(uuid, text[], int) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.submit_quick_deal(jsonb), public.party_ledger(uuid, date, date),
  public.price_hint(uuid, uuid, text), public.search_partners(uuid, text, int),
  public.search_products(uuid, text, int), public.recent_documents(uuid, text[], int) TO authenticated, service_role;

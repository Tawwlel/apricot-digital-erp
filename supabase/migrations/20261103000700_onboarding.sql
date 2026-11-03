-- =====================================================================
-- 0700 Onboarding: create a business (real or demo), add team members
-- =====================================================================

-- Seed the chart of accounts every business needs.
CREATE OR REPLACE FUNCTION app.seed_business(p_business uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  INSERT INTO ledger_accounts (business_id, code, name, kind, subtype, is_system, is_vault_only) VALUES
    (p_business, '1000', 'Cash (Galla)',            'asset',     'cash_galla',    true,  false),
    (p_business, '1050', 'Post-dated cheques in hand','asset',   'pdc_in_hand',   true,  false),
    (p_business, '1100', 'Accounts receivable',     'asset',     'receivable',    true,  false),
    (p_business, '1200', 'Inventory',               'asset',     'inventory',     true,  false),
    (p_business, '2000', 'Accounts payable',        'liability', 'payable',       true,  false),
    (p_business, '2100', 'Sales tax payable',       'liability', 'tax_payable',   true,  false),
    (p_business, '3000', 'Owner equity',            'equity',    'owner_equity',  true,  true),
    (p_business, '4000', 'Sales',                   'income',    'sales',         true,  false),
    (p_business, '5000', 'Purchases',               'expense',   'purchases',     true,  false),
    (p_business, '6000', 'Operating expenses',      'expense',   'expense',       true,  true);

  INSERT INTO document_counters (business_id, doc_type, prefix) VALUES
    (p_business, 'sale_invoice', 'INV'), (p_business, 'purchase_invoice', 'PI'),
    (p_business, 'purchase_order', 'PO'), (p_business, 'quotation', 'QT'),
    (p_business, 'credit_note', 'CN'), (p_business, 'debit_note', 'DN');

  INSERT INTO trade_partners (business_id, partner_type, name, created_by)
  VALUES (p_business, 'customer', 'Walk-in Customer', auth.uid());
END $$;
REVOKE ALL ON FUNCTION app.seed_business(uuid) FROM PUBLIC, authenticated, anon;

-- p_payload: {name, business_role, size_mode?, industry_preset?, business_stage?, city?, ntn?, strn?}
CREATE OR REPLACE FUNCTION public.create_business(p_payload jsonb)
RETURNS public.businesses
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE b businesses; v_count int;
BEGIN
  IF auth.uid() IS NULL THEN RAISE EXCEPTION 'Sign in first' USING ERRCODE = 'insufficient_privilege'; END IF;

  -- simple abuse guard: at most 5 real businesses created per user
  SELECT count(*) INTO v_count FROM businesses WHERE created_by = auth.uid() AND NOT is_demo;
  IF v_count >= 5 THEN RAISE EXCEPTION 'Business limit reached; contact Apricot support'; END IF;

  INSERT INTO businesses (name, business_role, size_mode, industry_preset, business_stage, city, ntn, strn, created_by)
  VALUES (trim(p_payload->>'name'), p_payload->>'business_role',
          coalesce(p_payload->>'size_mode', 'lite_small'),
          coalesce(p_payload->>'industry_preset', 'general'),
          coalesce(p_payload->>'business_stage', 'new_business'),
          p_payload->>'city', p_payload->>'ntn', p_payload->>'strn', auth.uid())
  RETURNING * INTO b;

  INSERT INTO memberships (business_id, user_id, roles, status, invited_by)
  VALUES (b.id, auth.uid(), ARRAY['co_ceo'], 'active', auth.uid());

  PERFORM app.seed_business(b.id);
  RETURN b;
END $$;

-- A separate sandbox business filled with sample data. "Go live" simply
-- means creating a real business; the demo can be archived at any time.
CREATE OR REPLACE FUNCTION public.create_demo_business(p_industry text DEFAULT 'general')
RETURNS public.businesses
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE b businesses; c1 uuid; s1 uuid; p1 uuid; p2 uuid;
BEGIN
  IF auth.uid() IS NULL THEN RAISE EXCEPTION 'Sign in first' USING ERRCODE = 'insufficient_privilege'; END IF;

  SELECT bz.* INTO b FROM businesses bz JOIN memberships m ON m.business_id = bz.id
   WHERE bz.is_demo AND bz.created_by = auth.uid() AND bz.deleted_at IS NULL AND m.user_id = auth.uid()
   LIMIT 1;
  IF b.id IS NOT NULL THEN RETURN b; END IF;

  INSERT INTO businesses (name, business_role, industry_preset, is_demo, created_by)
  VALUES ('Demo Traders (Sample)', 'hybrid', coalesce(p_industry, 'general'), true, auth.uid())
  RETURNING * INTO b;
  INSERT INTO memberships (business_id, user_id, roles, status, invited_by)
  VALUES (b.id, auth.uid(), ARRAY['co_ceo'], 'active', auth.uid());
  PERFORM app.seed_business(b.id);

  INSERT INTO trade_partners (business_id, partner_type, name, phone_whatsapp, area_location, city, credit_limit, payment_terms_days)
  VALUES (b.id, 'customer', 'Al-Madina Hardware', '+923001234567', 'Shah Alam Market', 'Lahore', 500000, 15)
  RETURNING id INTO c1;
  INSERT INTO trade_partners (business_id, partner_type, name, phone_whatsapp, area_location, city, payment_terms_days)
  VALUES (b.id, 'supplier', 'Karachi Steel Mills Supply', '+922134567890', 'SITE Area', 'Karachi', 30)
  RETURNING id INTO s1;
  INSERT INTO products (business_id, product_type, name, category, brand_company_name, unit_of_measure, reorder_level, default_sale_price, default_purchase_price)
  VALUES (b.id, 'finished_good', 'Steel Bar 12mm', 'Steel', 'Demo Brand', 'ton', 5, 265000, 248000)
  RETURNING id INTO p1;
  INSERT INTO products (business_id, product_type, name, category, unit_of_measure, reorder_level, default_sale_price, default_purchase_price)
  VALUES (b.id, 'raw_material', 'Billet Grade 60', 'Raw material', 'ton', 10, NULL, 210000)
  RETURNING id INTO p2;

  PERFORM public.submit_document(jsonb_build_object(
    'business_id', b.id, 'client_ref', gen_random_uuid(), 'doc_type', 'purchase_invoice', 'partner_id', s1,
    'issue_date', current_date - 10,
    'lines', jsonb_build_array(jsonb_build_object('product_id', p1, 'quantity', 20, 'unit_price', 248000))));
  PERFORM public.submit_document(jsonb_build_object(
    'business_id', b.id, 'client_ref', gen_random_uuid(), 'doc_type', 'sale_invoice', 'partner_id', c1,
    'issue_date', current_date - 3, 'logistics_type', 'outsourced', 'logistics_charge', 4500,
    'lines', jsonb_build_array(jsonb_build_object('product_id', p1, 'quantity', 1.5, 'unit_price', 265000))));
  PERFORM public.record_payment(jsonb_build_object(
    'business_id', b.id, 'client_ref', gen_random_uuid(), 'direction', 'money_in',
    'payment_method', 'physical_cash_galla', 'partner_id', c1, 'amount', 150000, 'payment_date', current_date - 1));
  RETURN b;
END $$;

-- Add an existing Apricot user to the team by phone or email.
-- (Inviting someone who has never signed up goes through the invite Edge Function.)
CREATE OR REPLACE FUNCTION public.add_member(p_business uuid, p_contact text, p_roles text[])
RETURNS public.memberships
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_user uuid; m memberships;
BEGIN
  IF NOT app.is_ceo(p_business) THEN
    RAISE EXCEPTION 'Only a co-CEO can add team members' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT id INTO v_user FROM auth.users
   WHERE lower(email) = lower(trim(p_contact))
      OR regexp_replace(phone, '\D', '', 'g') = regexp_replace(p_contact, '\D', '', 'g')
   LIMIT 1;
  IF v_user IS NULL THEN
    RAISE EXCEPTION 'USER_NOT_FOUND: ask them to install Apricot and sign up first' USING ERRCODE = 'no_data_found';
  END IF;
  INSERT INTO memberships (business_id, user_id, roles, status, invited_by)
  VALUES (p_business, v_user, p_roles, 'active', auth.uid())
  ON CONFLICT (business_id, user_id) DO UPDATE SET roles = EXCLUDED.roles, status = 'active'
  RETURNING * INTO m;
  RETURN m;
END $$;

-- Everything the app needs right after login, in one round trip.
CREATE OR REPLACE FUNCTION public.my_workspaces()
RETURNS TABLE (business_id uuid, name text, is_demo boolean, verified boolean, roles text[],
               vault_access_until timestamptz, industry_preset text, size_mode text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT b.id, b.name, b.is_demo, b.verified_at IS NOT NULL, m.roles, m.vault_access_until,
         b.industry_preset, b.size_mode
    FROM memberships m JOIN businesses b ON b.id = m.business_id
   WHERE m.user_id = auth.uid() AND m.status = 'active' AND b.status = 'active' AND b.deleted_at IS NULL
   ORDER BY b.is_demo, b.created_at;
$$;

REVOKE EXECUTE ON FUNCTION public.create_business(jsonb), public.create_demo_business(text),
  public.add_member(uuid, text, text[]), public.my_workspaces() FROM anon;

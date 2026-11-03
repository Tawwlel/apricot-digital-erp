-- =====================================================================
-- 0300 Master data (partners, products) and the double-entry ledger
-- =====================================================================

-- ---------------------------------------------------------------------
-- Trade partners: suppliers and B2B customers (private to each business)
-- Balances are NOT stored here; they come from the ledger (partner_balances).
-- ---------------------------------------------------------------------
CREATE TABLE public.trade_partners (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id        uuid NOT NULL REFERENCES public.businesses(id),
  partner_type       text NOT NULL CHECK (partner_type IN ('supplier','customer','both')),
  name               text NOT NULL CHECK (length(trim(name)) > 0),
  phone_whatsapp     text,
  email              text,
  area_location      text,
  city               text,
  ntn                text,
  strn               text,
  credit_limit       numeric(15,2) NOT NULL DEFAULT 0 CHECK (credit_limit >= 0), -- 0 = no limit
  payment_terms_days int NOT NULL DEFAULT 0 CHECK (payment_terms_days >= 0),
  is_credit_hold     boolean NOT NULL DEFAULT false,
  rating             numeric(3,2) CHECK (rating BETWEEN 0 AND 5),
  custom_pricing     jsonb NOT NULL DEFAULT '{}'::jsonb,
  custom_attributes  jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_by         uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  deleted_at         timestamptz,
  version            bigint NOT NULL DEFAULT 1
);
CREATE INDEX trade_partners_business_idx ON public.trade_partners (business_id, updated_at);
CREATE INDEX trade_partners_name_idx ON public.trade_partners (business_id, lower(name));
CREATE TRIGGER trade_partners_touch BEFORE UPDATE ON public.trade_partners
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER trade_partners_no_delete BEFORE DELETE ON public.trade_partners
  FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();

-- ---------------------------------------------------------------------
-- Products: raw materials and finished goods
-- Stock is NOT stored here; it comes from stock_movements (product_stock).
-- ---------------------------------------------------------------------
CREATE TABLE public.products (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id            uuid NOT NULL REFERENCES public.businesses(id),
  product_type           text NOT NULL CHECK (product_type IN ('raw_material','finished_good')),
  name                   text NOT NULL CHECK (length(trim(name)) > 0),
  sku                    text,
  category               text,
  brand_company_name     text,
  unit_of_measure        text NOT NULL DEFAULT 'units'
                           CHECK (unit_of_measure IN ('units','pcs','kg','ton','meter','yard','liter','carton','bag','roll','dozen')),
  tracks_batches         boolean NOT NULL DEFAULT false,
  reorder_level          numeric(18,3) NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
  default_sale_price     numeric(15,2) CHECK (default_sale_price >= 0),
  default_purchase_price numeric(15,2) CHECK (default_purchase_price >= 0),
  tax_rate_percent       numeric(5,2) NOT NULL DEFAULT 0 CHECK (tax_rate_percent BETWEEN 0 AND 100),
  custom_attributes      jsonb NOT NULL DEFAULT '{}'::jsonb, -- grade, GSM, expiry, IMEI...
  created_by             uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at             timestamptz NOT NULL DEFAULT now(),
  updated_at             timestamptz NOT NULL DEFAULT now(),
  deleted_at             timestamptz,
  version                bigint NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX products_sku_uidx ON public.products (business_id, sku) WHERE sku IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX products_business_idx ON public.products (business_id, updated_at);
CREATE TRIGGER products_touch BEFORE UPDATE ON public.products
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER products_no_delete BEFORE DELETE ON public.products
  FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();

-- ---------------------------------------------------------------------
-- Ledger accounts ("pockets" and books)
-- ---------------------------------------------------------------------
CREATE TABLE public.ledger_accounts (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id   uuid NOT NULL REFERENCES public.businesses(id),
  code          text NOT NULL,
  name          text NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('asset','liability','equity','income','expense')),
  subtype       text NOT NULL CHECK (subtype IN (
                  'cash_galla','bank','mobile_wallet','pdc_in_hand',     -- money pockets
                  'receivable','payable','inventory','tax_payable',
                  'sales','purchases','expense','owner_equity','other')),
  is_system     boolean NOT NULL DEFAULT false,  -- created by Apricot; cannot be archived
  is_vault_only boolean NOT NULL DEFAULT false,  -- visible only in the CEO Vault
  bank_name     text,
  account_number_last4 text,
  archived_at   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  version       bigint NOT NULL DEFAULT 1,
  UNIQUE (business_id, code)
);
CREATE TRIGGER ledger_accounts_touch BEFORE UPDATE ON public.ledger_accounts
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER ledger_accounts_no_delete BEFORE DELETE ON public.ledger_accounts
  FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();

-- Look up the single system account of a subtype (e.g. 'receivable').
CREATE OR REPLACE FUNCTION app.system_account(p_business uuid, p_subtype text) RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v uuid;
BEGIN
  SELECT id INTO v FROM ledger_accounts
   WHERE business_id = p_business AND subtype = p_subtype AND is_system
   ORDER BY code LIMIT 1;
  IF v IS NULL THEN
    RAISE EXCEPTION 'Business % has no system account of type %', p_business, p_subtype;
  END IF;
  RETURN v;
END $$;

-- ---------------------------------------------------------------------
-- Journal: append-only double entry
-- ---------------------------------------------------------------------
CREATE TABLE public.journal_entries (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id       uuid NOT NULL REFERENCES public.businesses(id),
  entry_date        date NOT NULL DEFAULT current_date,
  source_type       text NOT NULL CHECK (source_type IN ('document','payment','expense','opening','manual','reversal')),
  source_id         uuid,
  memo              text,
  reverses_entry_id uuid REFERENCES public.journal_entries(id),
  created_by        uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX journal_entries_source_idx ON public.journal_entries (business_id, source_type, source_id);
CREATE UNIQUE INDEX journal_entries_one_reversal ON public.journal_entries (reverses_entry_id) WHERE reverses_entry_id IS NOT NULL;

CREATE TABLE public.journal_lines (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  entry_id    uuid NOT NULL REFERENCES public.journal_entries(id),
  business_id uuid NOT NULL REFERENCES public.businesses(id),
  account_id  uuid NOT NULL REFERENCES public.ledger_accounts(id),
  partner_id  uuid REFERENCES public.trade_partners(id),
  debit       numeric(15,2) NOT NULL DEFAULT 0 CHECK (debit  >= 0),
  credit      numeric(15,2) NOT NULL DEFAULT 0 CHECK (credit >= 0),
  CHECK ((debit > 0) <> (credit > 0))
);
CREATE INDEX journal_lines_entry_idx   ON public.journal_lines (entry_id);
CREATE INDEX journal_lines_account_idx ON public.journal_lines (business_id, account_id);
CREATE INDEX journal_lines_partner_idx ON public.journal_lines (business_id, partner_id) WHERE partner_id IS NOT NULL;

CREATE TRIGGER journal_entries_append_only BEFORE UPDATE OR DELETE ON public.journal_entries
  FOR EACH ROW EXECUTE FUNCTION app.forbid_change();
CREATE TRIGGER journal_lines_append_only BEFORE UPDATE OR DELETE ON public.journal_lines
  FOR EACH ROW EXECUTE FUNCTION app.forbid_change();

-- Every entry must balance, checked at commit so lines can be inserted one by one.
-- SECURITY DEFINER: deferred triggers fire at COMMIT as the session user,
-- who may not be allowed to read journal_lines.
CREATE OR REPLACE FUNCTION app.check_entry_balanced() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE d numeric; c numeric; n int;
BEGIN
  SELECT coalesce(sum(debit),0), coalesce(sum(credit),0), count(*)
    INTO d, c, n FROM public.journal_lines WHERE entry_id = NEW.entry_id;
  IF n < 2 OR d <> c THEN
    RAISE EXCEPTION 'Journal entry % does not balance (debit %, credit %, % lines)', NEW.entry_id, d, c, n;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER journal_lines_balanced AFTER INSERT ON public.journal_lines
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.check_entry_balanced();

-- Line must belong to the same business as its entry, account and partner.
CREATE OR REPLACE FUNCTION app.check_line_tenancy() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.journal_entries e WHERE e.id = NEW.entry_id AND e.business_id = NEW.business_id)
     OR NOT EXISTS (SELECT 1 FROM public.ledger_accounts a WHERE a.id = NEW.account_id AND a.business_id = NEW.business_id)
     OR (NEW.partner_id IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM public.trade_partners p WHERE p.id = NEW.partner_id AND p.business_id = NEW.business_id)) THEN
    RAISE EXCEPTION 'Journal line references rows from another business';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER journal_lines_tenancy BEFORE INSERT ON public.journal_lines
  FOR EACH ROW EXECUTE FUNCTION app.check_line_tenancy();

-- Internal helper used by posting functions. p_lines is a JSON array of
-- {account_id, partner_id?, debit?, credit?}.
CREATE OR REPLACE FUNCTION app.post_journal(
  p_business uuid, p_source_type text, p_source_id uuid, p_memo text, p_lines jsonb,
  p_entry_date date DEFAULT current_date, p_reverses uuid DEFAULT NULL)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_entry uuid; l jsonb;
BEGIN
  INSERT INTO journal_entries (business_id, entry_date, source_type, source_id, memo, reverses_entry_id)
  VALUES (p_business, p_entry_date, p_source_type, p_source_id, p_memo, p_reverses)
  RETURNING id INTO v_entry;
  FOR l IN SELECT * FROM jsonb_array_elements(p_lines) LOOP
    IF coalesce((l->>'debit')::numeric, 0) = 0 AND coalesce((l->>'credit')::numeric, 0) = 0 THEN
      CONTINUE; -- skip zero lines (e.g. no tax)
    END IF;
    INSERT INTO journal_lines (entry_id, business_id, account_id, partner_id, debit, credit)
    VALUES (v_entry, p_business, (l->>'account_id')::uuid, nullif(l->>'partner_id','')::uuid,
            coalesce((l->>'debit')::numeric, 0), coalesce((l->>'credit')::numeric, 0));
  END LOOP;
  RETURN v_entry;
END $$;
REVOKE ALL ON FUNCTION app.post_journal(uuid, text, uuid, text, jsonb, date, uuid) FROM PUBLIC, authenticated, anon;

-- Reverse an entry with a mirror entry (never edit or delete).
CREATE OR REPLACE FUNCTION app.reverse_journal(p_entry uuid, p_memo text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE v_biz uuid; v_lines jsonb;
BEGIN
  SELECT business_id INTO v_biz FROM journal_entries WHERE id = p_entry;
  SELECT jsonb_agg(jsonb_build_object('account_id', account_id, 'partner_id', partner_id,
                                      'debit', credit, 'credit', debit))
    INTO v_lines FROM journal_lines WHERE entry_id = p_entry;
  RETURN app.post_journal(v_biz, 'reversal', p_entry, p_memo, v_lines, current_date, p_entry);
END $$;
REVOKE ALL ON FUNCTION app.reverse_journal(uuid, text) FROM PUBLIC, authenticated, anon;

-- ---------------------------------------------------------------------
-- Stock movements: append-only; stock level = sum of movements
-- ---------------------------------------------------------------------
CREATE TABLE public.stock_movements (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id   uuid NOT NULL REFERENCES public.businesses(id),
  product_id    uuid NOT NULL REFERENCES public.products(id),
  movement_type text NOT NULL CHECK (movement_type IN (
                  'opening','purchase_in','sale_out','return_in','return_out',
                  'adjustment_in','adjustment_out','production_in','production_out','reversal')),
  quantity      numeric(18,3) NOT NULL CHECK (quantity <> 0), -- positive = in, negative = out
  unit_cost     numeric(15,2),
  batch_code    text,
  location_label text,                -- free text until the Phase 2 rack map
  source_type   text,                 -- 'document' | 'manual' | 'reversal'
  source_id     uuid,
  reverses_movement_id uuid REFERENCES public.stock_movements(id),
  note          text,
  created_by    uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX stock_movements_product_idx ON public.stock_movements (business_id, product_id);
CREATE INDEX stock_movements_source_idx  ON public.stock_movements (source_type, source_id);
CREATE TRIGGER stock_movements_append_only BEFORE UPDATE OR DELETE ON public.stock_movements
  FOR EACH ROW EXECUTE FUNCTION app.forbid_change();

-- ---------------------------------------------------------------------
-- Derived views (security_invoker so RLS of the caller applies)
-- ---------------------------------------------------------------------
CREATE VIEW public.product_stock WITH (security_invoker = true) AS
  SELECT p.business_id, p.id AS product_id, p.name, p.unit_of_measure, p.reorder_level,
         coalesce(sum(m.quantity), 0)::numeric(18,3) AS on_hand,
         coalesce(sum(m.quantity), 0) <= p.reorder_level AS below_reorder
    FROM public.products p
    LEFT JOIN public.stock_movements m ON m.product_id = p.id
   WHERE p.deleted_at IS NULL
   GROUP BY p.id;

-- Positive balance = partner owes us (receivable); negative = we owe partner.
-- Runs with the view owner's rights (so sales staff can see a customer's
-- khata balance without reading the journal), filtered to the caller's
-- businesses explicitly.
CREATE VIEW public.partner_balances AS
  SELECT p.business_id, p.id AS partner_id, p.name, p.partner_type, p.credit_limit, p.is_credit_hold,
         coalesce((
           SELECT sum(l.debit - l.credit)
             FROM public.journal_lines l
             JOIN public.ledger_accounts a ON a.id = l.account_id
            WHERE l.partner_id = p.id AND a.subtype IN ('receivable','payable')
         ), 0)::numeric(15,2) AS balance
    FROM public.trade_partners p
   WHERE p.deleted_at IS NULL AND app.is_member(p.business_id);

CREATE VIEW public.account_balances WITH (security_invoker = true) AS
  SELECT a.business_id, a.id AS account_id, a.code, a.name, a.kind, a.subtype,
         coalesce(sum(l.debit - l.credit), 0)::numeric(15,2) AS balance
    FROM public.ledger_accounts a
    LEFT JOIN public.journal_lines l ON l.account_id = a.id
   GROUP BY a.id;

-- Last purchase per product (powers the "Last Order" pop-up) is defined with
-- documents in 0400.

-- ---------------------------------------------------------------------
-- RLS
-- ---------------------------------------------------------------------
ALTER TABLE public.trade_partners  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.products        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ledger_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.journal_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.journal_lines   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.stock_movements ENABLE ROW LEVEL SECURITY;

CREATE POLICY trade_partners_select ON public.trade_partners FOR SELECT TO authenticated
  USING (app.is_member(business_id));
CREATE POLICY trade_partners_insert ON public.trade_partners FOR INSERT TO authenticated
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager','sales_buyer']));
CREATE POLICY trade_partners_update ON public.trade_partners FOR UPDATE TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager','sales_buyer']))
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager','sales_buyer']));

CREATE POLICY products_select ON public.products FOR SELECT TO authenticated
  USING (app.is_member(business_id));
CREATE POLICY products_insert ON public.products FOR INSERT TO authenticated
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','warehouse_manager']));
CREATE POLICY products_update ON public.products FOR UPDATE TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','warehouse_manager']))
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer','warehouse_manager']));

CREATE POLICY ledger_accounts_select ON public.ledger_accounts FOR SELECT TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager','sales_buyer'])
         AND (NOT is_vault_only OR app.vault_unlocked(business_id)));
CREATE POLICY ledger_accounts_insert ON public.ledger_accounts FOR INSERT TO authenticated
  WITH CHECK (app.is_ceo(business_id) AND NOT is_system);
CREATE POLICY ledger_accounts_update ON public.ledger_accounts FOR UPDATE TO authenticated
  USING (app.is_ceo(business_id) AND NOT is_system)
  WITH CHECK (app.is_ceo(business_id) AND NOT is_system);

-- Books are readable by CEOs and finance; nobody writes directly (functions only).
CREATE POLICY journal_entries_select ON public.journal_entries FOR SELECT TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager']));
CREATE POLICY journal_lines_select ON public.journal_lines FOR SELECT TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager']));

CREATE POLICY stock_movements_select ON public.stock_movements FOR SELECT TO authenticated
  USING (app.is_member(business_id));

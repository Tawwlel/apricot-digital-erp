-- =====================================================================
-- 0600 CEO Vault expenses (blind upload), PDF templates, storage buckets
-- =====================================================================

-- ---------------------------------------------------------------------
-- Fixed expenses & utilities: finance staff can ADD, only the Vault can READ
-- ---------------------------------------------------------------------
CREATE TABLE public.expenses (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id        uuid NOT NULL REFERENCES public.businesses(id),
  client_ref         uuid,
  category           text NOT NULL CHECK (category IN (
                       'rent','fixtures','electricity','water','gas','petrol','generator_fuel','travelling',
                       'salaries','dihari_labour','refreshments','maintenance','internet_phone','custom')),
  custom_label       text,
  amount             numeric(15,2) NOT NULL CHECK (amount >= 0),
  units_consumed     numeric(18,3),          -- kWh, generator hours, fuel litres
  unit_label         text CHECK (unit_label IN ('kwh','hours','liters','cubic_m','days','other')),
  billing_month      date NOT NULL CHECK (extract(day FROM billing_month) = 1),
  next_reminder_date date,
  bill_path          text,                   -- storage path in the 'vault-bills' bucket
  notes              text,
  is_anomaly_flagged boolean NOT NULL DEFAULT false,
  uploaded_by        uuid REFERENCES auth.users(id) DEFAULT auth.uid(),
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  deleted_at         timestamptz,
  version            bigint NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX expenses_client_ref_uidx ON public.expenses (business_id, client_ref) WHERE client_ref IS NOT NULL;
CREATE INDEX expenses_business_month_idx ON public.expenses (business_id, billing_month);
CREATE TRIGGER expenses_touch BEFORE UPDATE ON public.expenses FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER expenses_no_delete BEFORE DELETE ON public.expenses FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();
CREATE TRIGGER audit_expenses AFTER INSERT OR UPDATE ON public.expenses FOR EACH ROW EXECUTE FUNCTION app.audit_row();

ALTER TABLE public.expenses ENABLE ROW LEVEL SECURITY;
-- Blind upload: insert allowed, but no SELECT unless the Vault is unlocked.
-- (The app inserts with `Prefer: return=minimal` so nothing is read back.)
CREATE POLICY expenses_insert ON public.expenses FOR INSERT TO authenticated
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','finance_manager']) AND uploaded_by = auth.uid());
CREATE POLICY expenses_select ON public.expenses FOR SELECT TO authenticated
  USING (app.vault_unlocked(business_id));
CREATE POLICY expenses_update ON public.expenses FOR UPDATE TO authenticated
  USING (app.vault_unlocked(business_id)) WITH CHECK (app.vault_unlocked(business_id));

-- What a finance manager may see: which months/categories still need a bill. No amounts.
CREATE OR REPLACE FUNCTION public.expense_upload_status(p_business uuid, p_month date)
RETURNS TABLE (category text, uploaded boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  PERFORM app.require_role(p_business, ARRAY['co_ceo','finance_manager']);
  RETURN QUERY
    SELECT c.cat, EXISTS (SELECT 1 FROM expenses e WHERE e.business_id = p_business
                            AND e.billing_month = date_trunc('month', p_month)::date
                            AND e.category = c.cat AND e.deleted_at IS NULL)
      FROM unnest(ARRAY['rent','electricity','water','gas','petrol','generator_fuel','salaries','dihari_labour']) AS c(cat);
END $$;

-- Grant a non-CEO temporary Vault access (needs the CEO's own 2FA session).
CREATE OR REPLACE FUNCTION public.grant_vault_access(p_membership uuid, p_hours int)
RETURNS public.memberships
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE m memberships;
BEGIN
  SELECT * INTO m FROM memberships WHERE id = p_membership;
  IF m.id IS NULL OR NOT app.is_ceo(m.business_id) OR NOT app.has_mfa() THEN
    RAISE EXCEPTION 'Only a co-CEO with 2FA can grant Vault access' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_hours NOT BETWEEN 0 AND 24 * 31 THEN RAISE EXCEPTION 'Grant must be 0 to 744 hours'; END IF;
  UPDATE memberships SET vault_access_until = CASE WHEN p_hours = 0 THEN NULL ELSE now() + make_interval(hours => p_hours) END
   WHERE id = m.id RETURNING * INTO m;
  RETURN m;
END $$;

-- ---------------------------------------------------------------------
-- Letterhead PDF templates (field X/Y positions for the overlay engine)
-- ---------------------------------------------------------------------
CREATE TABLE public.pdf_templates (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id   uuid NOT NULL REFERENCES public.businesses(id),
  name          text NOT NULL DEFAULT 'Company Letterhead',
  doc_types     text[] NOT NULL DEFAULT ARRAY['sale_invoice'],
  blank_pdf_path text NOT NULL,      -- storage path in the 'templates' bucket
  page_width_pt  numeric(8,2),
  page_height_pt numeric(8,2),
  -- {"partner_name":{"x":72,"y":640,"size":11}, ..., "lines":{"x":40,"y":520,"row_height":18,"max_rows":15,"columns":{...}}}
  field_layout  jsonb NOT NULL,
  font_size     int NOT NULL DEFAULT 11 CHECK (font_size BETWEEN 6 AND 24),
  is_default    boolean NOT NULL DEFAULT false,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  deleted_at    timestamptz,
  version       bigint NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX pdf_templates_one_default ON public.pdf_templates (business_id) WHERE is_default AND deleted_at IS NULL;
CREATE TRIGGER pdf_templates_touch BEFORE UPDATE ON public.pdf_templates FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER pdf_templates_no_delete BEFORE DELETE ON public.pdf_templates FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();
ALTER TABLE public.documents ADD CONSTRAINT documents_pdf_template_fk FOREIGN KEY (pdf_template_id) REFERENCES public.pdf_templates(id);

ALTER TABLE public.pdf_templates ENABLE ROW LEVEL SECURITY;
CREATE POLICY pdf_templates_select ON public.pdf_templates FOR SELECT TO authenticated
  USING (app.is_member(business_id));
CREATE POLICY pdf_templates_insert ON public.pdf_templates FOR INSERT TO authenticated
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer']));
CREATE POLICY pdf_templates_update ON public.pdf_templates FOR UPDATE TO authenticated
  USING (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer']))
  WITH CHECK (app.has_any_role(business_id, ARRAY['co_ceo','sales_buyer']));

-- ---------------------------------------------------------------------
-- Private storage buckets. Object paths always start with the business id:
--   <business_id>/<anything>
-- ---------------------------------------------------------------------
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types) VALUES
  ('templates',   'templates',   false, 10485760, ARRAY['application/pdf']),
  ('documents',   'documents',   false, 10485760, ARRAY['application/pdf','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet']),
  ('slips',       'slips',       false,  8388608, ARRAY['image/jpeg','image/png','image/webp','application/pdf']),
  ('vault-bills', 'vault-bills', false,  8388608, ARRAY['image/jpeg','image/png','image/webp','application/pdf'])
ON CONFLICT (id) DO NOTHING;

CREATE OR REPLACE FUNCTION app.path_business(p_name text) RETURNS uuid
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  RETURN (storage.foldername(p_name))[1]::uuid;
EXCEPTION WHEN others THEN
  RETURN NULL;
END $$;

CREATE POLICY storage_member_read ON storage.objects FOR SELECT TO authenticated
  USING (bucket_id IN ('templates','documents','slips') AND app.is_member(app.path_business(name)));
CREATE POLICY storage_member_write ON storage.objects FOR INSERT TO authenticated
  WITH CHECK (bucket_id IN ('templates','documents','slips') AND app.is_member(app.path_business(name)));
CREATE POLICY storage_member_update ON storage.objects FOR UPDATE TO authenticated
  USING (bucket_id IN ('templates','documents') AND app.is_member(app.path_business(name)));

-- Vault bills: blind upload for finance, read only with the Vault unlocked.
CREATE POLICY storage_vault_upload ON storage.objects FOR INSERT TO authenticated
  WITH CHECK (bucket_id = 'vault-bills'
              AND app.has_any_role(app.path_business(name), ARRAY['co_ceo','finance_manager']));
CREATE POLICY storage_vault_read ON storage.objects FOR SELECT TO authenticated
  USING (bucket_id = 'vault-bills' AND app.vault_unlocked(app.path_business(name)));

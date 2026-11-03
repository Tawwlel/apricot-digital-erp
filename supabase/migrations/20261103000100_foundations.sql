-- =====================================================================
-- 0100 Foundations: helper schema, sync columns, tenancy, memberships
-- =====================================================================
-- Conventions used throughout:
--   * Every tenant table carries business_id and has RLS enabled.
--   * Mutable synced tables carry created_at, updated_at, deleted_at, version
--     so offline clients (PowerSync / SQLite) can pull changes since a point.
--   * Rows are never hard-deleted by clients: they set deleted_at.
--   * Financial and stock history is append-only; corrections are reversals.
--   * Quantities NUMERIC(18,3); money NUMERIC(15,2).

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS app;
GRANT USAGE ON SCHEMA app TO authenticated, service_role;

-- ---------------------------------------------------------------------
-- Generic triggers
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.touch_row() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  NEW.version := coalesce(OLD.version, 0) + 1;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION app.forbid_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% on % is not allowed: this table is append-only', TG_OP, TG_TABLE_NAME
    USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE OR REPLACE FUNCTION app.forbid_hard_delete() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Hard delete on % is not allowed: set deleted_at instead', TG_TABLE_NAME
    USING ERRCODE = 'insufficient_privilege';
END $$;

-- ---------------------------------------------------------------------
-- Businesses (tenants)
-- ---------------------------------------------------------------------
CREATE TABLE public.businesses (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name             text NOT NULL CHECK (length(trim(name)) BETWEEN 2 AND 120),
  business_role    text NOT NULL CHECK (business_role IN ('manufacturer','supplier','customer','hybrid')),
  business_stage   text NOT NULL DEFAULT 'new_business' CHECK (business_stage IN ('new_business','existing_business')),
  size_mode        text NOT NULL DEFAULT 'lite_small' CHECK (size_mode IN ('lite_small','standard_medium','enterprise_large')),
  industry_preset  text NOT NULL DEFAULT 'general' CHECK (industry_preset IN ('general','steel','textiles','fmcg','electronics')),
  is_demo          boolean NOT NULL DEFAULT false,
  status           text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
  verified_at      timestamptz,             -- set by Apricot staff: "Verified Business" badge
  ntn              text,                    -- National Tax Number
  strn             text,                    -- Sales Tax Registration Number
  city             text,
  base_currency    text NOT NULL DEFAULT 'PKR',
  settings         jsonb NOT NULL DEFAULT '{}'::jsonb,
  custom_attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_by       uuid REFERENCES auth.users(id),
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  deleted_at       timestamptz,
  version          bigint NOT NULL DEFAULT 1
);
CREATE TRIGGER businesses_touch BEFORE UPDATE ON public.businesses
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER businesses_no_delete BEFORE DELETE ON public.businesses
  FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();

-- ---------------------------------------------------------------------
-- Profiles: one per auth user (Supabase Auth owns identity)
-- ---------------------------------------------------------------------
CREATE TABLE public.profiles (
  id                 uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  full_name          text NOT NULL DEFAULT '',
  phone_whatsapp     text,
  preferred_language text NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en','ur','roman_ur')),
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  version            bigint NOT NULL DEFAULT 1
);
CREATE TRIGGER profiles_touch BEFORE UPDATE ON public.profiles
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();

-- Create a profile automatically when someone signs up.
CREATE OR REPLACE FUNCTION app.handle_new_user() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  INSERT INTO public.profiles (id, full_name, phone_whatsapp)
  VALUES (NEW.id,
          coalesce(NEW.raw_user_meta_data ->> 'full_name', ''),
          coalesce(NEW.phone, NEW.raw_user_meta_data ->> 'phone'))
  ON CONFLICT (id) DO NOTHING;
  RETURN NEW;
END $$;

CREATE TRIGGER on_auth_user_created AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION app.handle_new_user();

-- ---------------------------------------------------------------------
-- Memberships: a user can belong to many businesses with many roles
-- ---------------------------------------------------------------------
CREATE TABLE public.memberships (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id        uuid NOT NULL REFERENCES public.businesses(id),
  user_id            uuid NOT NULL REFERENCES auth.users(id),
  roles              text[] NOT NULL CHECK (
                       cardinality(roles) > 0 AND
                       roles <@ ARRAY['co_ceo','finance_manager','warehouse_manager','sales_buyer']::text[]),
  status             text NOT NULL DEFAULT 'active' CHECK (status IN ('invited','active','revoked')),
  vault_access_until timestamptz,   -- temporary CEO Vault grant for a non-CEO (e.g. finance manager)
  invited_by         uuid REFERENCES auth.users(id),
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  version            bigint NOT NULL DEFAULT 1,
  UNIQUE (business_id, user_id)
);
CREATE INDEX memberships_user_idx ON public.memberships (user_id) WHERE status = 'active';
CREATE TRIGGER memberships_touch BEFORE UPDATE ON public.memberships
  FOR EACH ROW EXECUTE FUNCTION app.touch_row();

-- ---------------------------------------------------------------------
-- Access helpers (SECURITY DEFINER so policies don't recurse into RLS)
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app.is_member(p_business uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (
    SELECT 1 FROM memberships m JOIN businesses b ON b.id = m.business_id
    WHERE m.business_id = p_business AND m.user_id = auth.uid()
      AND m.status = 'active' AND b.status = 'active' AND b.deleted_at IS NULL)
$$;

CREATE OR REPLACE FUNCTION app.has_any_role(p_business uuid, p_roles text[]) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT EXISTS (
    SELECT 1 FROM memberships m JOIN businesses b ON b.id = m.business_id
    WHERE m.business_id = p_business AND m.user_id = auth.uid()
      AND m.status = 'active' AND b.status = 'active' AND b.deleted_at IS NULL
      AND m.roles && p_roles)
$$;

CREATE OR REPLACE FUNCTION app.is_ceo(p_business uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$ SELECT app.has_any_role(p_business, ARRAY['co_ceo']) $$;

-- Multi-factor: Supabase puts aal2 in the JWT after a successful TOTP challenge.
CREATE OR REPLACE FUNCTION app.has_mfa() RETURNS boolean
LANGUAGE sql STABLE AS $$ SELECT coalesce(auth.jwt() ->> 'aal', 'aal1') = 'aal2' $$;

-- CEO Vault: co-CEOs, or someone with a live temporary grant, AND a 2FA session.
CREATE OR REPLACE FUNCTION app.vault_unlocked(p_business uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT app.has_mfa() AND EXISTS (
    SELECT 1 FROM memberships m JOIN businesses b ON b.id = m.business_id
    WHERE m.business_id = p_business AND m.user_id = auth.uid()
      AND m.status = 'active' AND b.status = 'active' AND b.deleted_at IS NULL
      AND ('co_ceo' = ANY (m.roles) OR m.vault_access_until > now()))
$$;

CREATE OR REPLACE FUNCTION app.require_role(p_business uuid, p_roles text[]) RETURNS void
LANGUAGE plpgsql STABLE AS $$
BEGIN
  IF NOT app.has_any_role(p_business, p_roles) THEN
    RAISE EXCEPTION 'Not allowed: requires one of %', p_roles USING ERRCODE = 'insufficient_privilege';
  END IF;
END $$;

-- Never leave a business without an active co-CEO.
CREATE OR REPLACE FUNCTION app.keep_one_ceo() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE remaining int;
BEGIN
  SELECT count(*) INTO remaining FROM memberships
   WHERE business_id = OLD.business_id AND status = 'active' AND 'co_ceo' = ANY (roles)
     AND id <> OLD.id;
  IF TG_OP = 'UPDATE' AND NEW.status = 'active' AND 'co_ceo' = ANY (NEW.roles) THEN
    RETURN NEW;
  END IF;
  IF 'co_ceo' = ANY (OLD.roles) AND OLD.status = 'active' AND remaining = 0 THEN
    RAISE EXCEPTION 'A business must keep at least one active co-CEO';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER memberships_keep_ceo BEFORE UPDATE OR DELETE ON public.memberships
  FOR EACH ROW EXECUTE FUNCTION app.keep_one_ceo();

-- Only Apricot staff (service role) may change the verification badge or suspend.
CREATE OR REPLACE FUNCTION app.protect_business_admin_fields() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF coalesce(auth.role(), '') <> 'service_role' AND current_user NOT IN ('postgres','service_role') THEN
    IF NEW.verified_at IS DISTINCT FROM OLD.verified_at
       OR NEW.status IS DISTINCT FROM OLD.status
       OR NEW.is_demo IS DISTINCT FROM OLD.is_demo THEN
      RAISE EXCEPTION 'verified_at, status and is_demo can only be changed by Apricot staff'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER businesses_protect_admin BEFORE UPDATE ON public.businesses
  FOR EACH ROW EXECUTE FUNCTION app.protect_business_admin_fields();

-- ---------------------------------------------------------------------
-- RLS
-- ---------------------------------------------------------------------
ALTER TABLE public.businesses  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.profiles    ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.memberships ENABLE ROW LEVEL SECURITY;

CREATE POLICY businesses_select ON public.businesses FOR SELECT TO authenticated
  USING (app.is_member(id));
CREATE POLICY businesses_update ON public.businesses FOR UPDATE TO authenticated
  USING (app.is_ceo(id)) WITH CHECK (app.is_ceo(id));
-- No INSERT policy: businesses are created through app.create_business().

CREATE POLICY profiles_select ON public.profiles FOR SELECT TO authenticated
  USING (id = auth.uid() OR EXISTS (
    SELECT 1 FROM public.memberships m
    WHERE m.user_id = profiles.id AND app.is_member(m.business_id)));
CREATE POLICY profiles_update ON public.profiles FOR UPDATE TO authenticated
  USING (id = auth.uid()) WITH CHECK (id = auth.uid());

CREATE POLICY memberships_select ON public.memberships FOR SELECT TO authenticated
  USING (user_id = auth.uid() OR app.is_member(business_id));
CREATE POLICY memberships_insert ON public.memberships FOR INSERT TO authenticated
  WITH CHECK (app.is_ceo(business_id));
CREATE POLICY memberships_update ON public.memberships FOR UPDATE TO authenticated
  USING (app.is_ceo(business_id)) WITH CHECK (app.is_ceo(business_id));

-- =====================================================================
-- 0350 Append-only audit log and CEO alerts
-- =====================================================================
-- audit_log: who changed what, when; nobody (not even a CEO) can edit it.
-- alerts:    things a human must look at (credit-hold overrides, bot findings).

CREATE TABLE public.audit_log (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  business_id uuid NOT NULL REFERENCES public.businesses(id),
  table_name  text NOT NULL,
  row_id      uuid,
  action      text NOT NULL CHECK (action IN ('INSERT','UPDATE','DELETE','RPC')),
  actor_id    uuid DEFAULT auth.uid(),
  old_data    jsonb,
  new_data    jsonb,
  changed_keys text[],
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_business_idx ON public.audit_log (business_id, created_at DESC);
CREATE INDEX audit_log_row_idx ON public.audit_log (table_name, row_id);
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON public.audit_log
  FOR EACH ROW EXECUTE FUNCTION app.forbid_change();

CREATE OR REPLACE FUNCTION app.audit_row() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  o jsonb := CASE WHEN TG_OP IN ('UPDATE','DELETE') THEN to_jsonb(OLD) END;
  n jsonb := CASE WHEN TG_OP IN ('INSERT','UPDATE') THEN to_jsonb(NEW) END;
  biz uuid;
  keys text[];
BEGIN
  biz := coalesce(n ->> 'business_id', o ->> 'business_id',
                  CASE WHEN TG_TABLE_NAME = 'businesses' THEN coalesce(n ->> 'id', o ->> 'id') END)::uuid;
  IF TG_OP = 'UPDATE' THEN
    SELECT array_agg(k ORDER BY k) INTO keys
      FROM jsonb_object_keys(n) k
     WHERE k NOT IN ('updated_at','version') AND (n -> k) IS DISTINCT FROM (o -> k);
    IF keys IS NULL THEN RETURN NEW; END IF;  -- nothing meaningful changed
  END IF;
  INSERT INTO audit_log (business_id, table_name, row_id, action, old_data, new_data, changed_keys)
  VALUES (biz, TG_TABLE_NAME, coalesce(n ->> 'id', o ->> 'id')::uuid, TG_OP, o, n, keys);
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;

CREATE OR REPLACE FUNCTION app.audit_note(p_business uuid, p_table text, p_row uuid, p_note text, p_data jsonb DEFAULT NULL)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  INSERT INTO audit_log (business_id, table_name, row_id, action, new_data, note)
  VALUES (p_business, p_table, p_row, 'RPC', p_data, p_note);
$$;
REVOKE ALL ON FUNCTION app.audit_note(uuid, text, uuid, text, jsonb) FROM PUBLIC, authenticated, anon;

-- Attach to the tables that exist so far; later migrations attach their own.
CREATE TRIGGER audit_businesses      AFTER INSERT OR UPDATE OR DELETE ON public.businesses      FOR EACH ROW EXECUTE FUNCTION app.audit_row();
CREATE TRIGGER audit_memberships     AFTER INSERT OR UPDATE OR DELETE ON public.memberships     FOR EACH ROW EXECUTE FUNCTION app.audit_row();
CREATE TRIGGER audit_trade_partners  AFTER INSERT OR UPDATE OR DELETE ON public.trade_partners  FOR EACH ROW EXECUTE FUNCTION app.audit_row();
CREATE TRIGGER audit_products        AFTER INSERT OR UPDATE OR DELETE ON public.products        FOR EACH ROW EXECUTE FUNCTION app.audit_row();
CREATE TRIGGER audit_ledger_accounts AFTER INSERT OR UPDATE OR DELETE ON public.ledger_accounts FOR EACH ROW EXECUTE FUNCTION app.audit_row();

CREATE TABLE public.alerts (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  business_id  uuid NOT NULL REFERENCES public.businesses(id),
  department   text NOT NULL CHECK (department IN ('procurement','warehouse','production','sales','logistics','finance','system')),
  severity     text NOT NULL DEFAULT 'info' CHECK (severity IN ('info','warning','critical')),
  title        text NOT NULL,
  details      jsonb NOT NULL DEFAULT '{}'::jsonb,
  reference_table text,
  reference_id uuid,
  status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open','frozen','explanation_requested','resolved')),
  raised_by    text NOT NULL DEFAULT 'system',   -- 'system', a bot name, or 'user'
  resolved_by  uuid REFERENCES auth.users(id),
  resolved_at  timestamptz,
  resolution_note text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  version      bigint NOT NULL DEFAULT 1
);
CREATE INDEX alerts_business_idx ON public.alerts (business_id, status, created_at DESC);
CREATE TRIGGER alerts_touch BEFORE UPDATE ON public.alerts FOR EACH ROW EXECUTE FUNCTION app.touch_row();
CREATE TRIGGER alerts_no_delete BEFORE DELETE ON public.alerts FOR EACH ROW EXECUTE FUNCTION app.forbid_hard_delete();
CREATE TRIGGER audit_alerts AFTER INSERT OR UPDATE ON public.alerts FOR EACH ROW EXECUTE FUNCTION app.audit_row();

CREATE OR REPLACE FUNCTION app.raise_alert(
  p_business uuid, p_department text, p_severity text, p_title text,
  p_details jsonb, p_ref_table text, p_ref_id uuid, p_raised_by text DEFAULT 'system')
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
  INSERT INTO alerts (business_id, department, severity, title, details, reference_table, reference_id, raised_by)
  VALUES (p_business, p_department, p_severity, p_title, p_details, p_ref_table, p_ref_id, p_raised_by)
  RETURNING id;
$$;
REVOKE ALL ON FUNCTION app.raise_alert(uuid, text, text, text, jsonb, text, uuid, text) FROM PUBLIC, authenticated, anon;

ALTER TABLE public.audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.alerts    ENABLE ROW LEVEL SECURITY;

-- Both live inside the CEO Vault: co-CEO (or temporary grant) with a 2FA session.
CREATE POLICY audit_log_select ON public.audit_log FOR SELECT TO authenticated
  USING (app.vault_unlocked(business_id));
CREATE POLICY alerts_select ON public.alerts FOR SELECT TO authenticated
  USING (app.vault_unlocked(business_id));
CREATE POLICY alerts_update ON public.alerts FOR UPDATE TO authenticated
  USING (app.vault_unlocked(business_id)) WITH CHECK (app.vault_unlocked(business_id));

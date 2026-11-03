-- =====================================================================
-- 0200 Remote app config + feature flags
-- =====================================================================
-- app_config: read by the app on launch (even before login) to decide
-- whether this build is still allowed, and to show maintenance notices.
CREATE TABLE public.app_config (
  platform            text PRIMARY KEY CHECK (platform IN ('android','ios','web')),
  min_supported_build int  NOT NULL DEFAULT 1,  -- builds below this must update from the store
  latest_build        int  NOT NULL DEFAULT 1,
  store_url           text,
  notice_en           text,
  notice_ur           text,
  updated_at          timestamptz NOT NULL DEFAULT now()
);
INSERT INTO public.app_config (platform) VALUES ('android'), ('ios'), ('web');
ALTER TABLE public.app_config ENABLE ROW LEVEL SECURITY;
CREATE POLICY app_config_read ON public.app_config FOR SELECT TO anon, authenticated USING (true);

-- Feature flags: global default, optional per-plan default, per-business override.
CREATE TABLE public.feature_flags (
  key             text PRIMARY KEY CHECK (key ~ '^[a-z][a-z0-9_.]*$'),
  description     text NOT NULL,
  default_enabled boolean NOT NULL DEFAULT false,
  rollout_percent int NOT NULL DEFAULT 0 CHECK (rollout_percent BETWEEN 0 AND 100),
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE public.business_features (
  business_id uuid NOT NULL REFERENCES public.businesses(id),
  flag_key    text NOT NULL REFERENCES public.feature_flags(key),
  enabled     boolean NOT NULL,
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (business_id, flag_key)
);

ALTER TABLE public.feature_flags     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.business_features ENABLE ROW LEVEL SECURITY;
CREATE POLICY feature_flags_read ON public.feature_flags FOR SELECT TO authenticated USING (true);
CREATE POLICY business_features_read ON public.business_features FOR SELECT TO authenticated
  USING (app.is_member(business_id));
-- Writes only by Apricot staff through the service role / admin console.

-- Deterministic percentage rollout: the same business always lands in the same bucket.
CREATE OR REPLACE FUNCTION app.feature_enabled(p_business uuid, p_key text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT coalesce(
    (SELECT bf.enabled FROM business_features bf WHERE bf.business_id = p_business AND bf.flag_key = p_key),
    (SELECT f.default_enabled
            OR (abs(hashtext(p_business::text || ':' || f.key)) % 100) < f.rollout_percent
       FROM feature_flags f WHERE f.key = p_key),
    false)
$$;

-- One call for the app: every flag resolved for one business.
CREATE OR REPLACE FUNCTION public.get_feature_flags(p_business uuid)
RETURNS TABLE (flag_key text, enabled boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF NOT app.is_member(p_business) THEN
    RAISE EXCEPTION 'Not a member of this business' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN QUERY SELECT f.key, app.feature_enabled(p_business, f.key) FROM feature_flags f ORDER BY f.key;
END $$;

INSERT INTO public.feature_flags (key, description, default_enabled) VALUES
  ('quick_deal',          'Quick Deal pad and invoice PDF overlay',           true),
  ('offline_sync',        'Offline-first local database with background sync', true),
  ('ceo_vault',           'Fixed costs, utilities and the 2FA CEO Vault',     false),
  ('warehouse_map',       'Rack/bin map, batches and gate passes',            false),
  ('treasury',            'Multi-pocket treasury and Roznamcha',              false),
  ('fbr_gst_invoice',     'Formal FBR GST invoice mode',                      false),
  ('ai_voice_orders',     'Voice note to order (Urdu, Roman Urdu, English)',  false),
  ('ai_slip_ocr',         'Bank slip OCR with TID duplicate checks',          false),
  ('whatsapp_automation', 'WhatsApp reminders and digests',                   false),
  ('audit_bots',          'Departmental audit bots in the CEO Vault',         false);

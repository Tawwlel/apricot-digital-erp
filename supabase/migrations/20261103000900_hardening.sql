-- =====================================================================
-- 0900 Hardening: function execute rights
-- =====================================================================
-- Postgres lets PUBLIC execute every new function by default. Lock all of our
-- functions down to signed-in users, and keep internal helpers private.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, anon;
GRANT  EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO authenticated, service_role;

-- app.* helpers are called by RLS policies (as the signed-in user), so the
-- read-only checks stay executable; the writers were revoked where defined.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA app FROM PUBLIC, anon;
GRANT  EXECUTE ON FUNCTION
  app.is_member(uuid), app.has_any_role(uuid, text[]), app.is_ceo(uuid), app.has_mfa(),
  app.vault_unlocked(uuid), app.require_role(uuid, text[]), app.feature_enabled(uuid, text),
  app.posting_in_progress(), app.path_business(text)
TO authenticated, service_role;
-- Trigger functions run as the table owner context and need no grant.

-- Future functions created by the migration role start locked as well.
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon;
ALTER DEFAULT PRIVILEGES IN SCHEMA app    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC, anon;

-- Belt and braces: auth.uid() must exist for every business-changing RPC.
-- (create_business / create_demo_business already raise 'Sign in first'.)

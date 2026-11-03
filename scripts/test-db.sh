#!/usr/bin/env bash
# Runs every migration and the database test suite against a throwaway Postgres.
#
#   DATABASE_URL=postgres://... scripts/test-db.sh   # use an existing empty database (CI)
#   scripts/test-db.sh                               # start a temporary local cluster
#
# The Supabase shim (supabase/tests/00_supabase_shim.sql) stands in for the
# auth and storage schemas that a real Supabase project provides.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP=""
AS=()

cleanup() {
  if [[ -n "$TMP" ]]; then
    "${AS[@]}" "$PGBIN/pg_ctl" -D "$TMP/data" -m immediate stop >/dev/null 2>&1 || true
    rm -rf "$TMP"
  fi
}
trap cleanup EXIT

if [[ -z "${DATABASE_URL:-}" ]]; then
  PGBIN="${PGBIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}"
  [[ -x "$PGBIN/initdb" ]] || { echo "Postgres binaries not found; set PGBIN or DATABASE_URL" >&2; exit 1; }
  TMP="$(mktemp -d)"
  PORT="${PGPORT_TEST:-54329}"
  AS=()
  if [[ $EUID -eq 0 ]]; then chown postgres "$TMP"; AS=(runuser -u postgres --); fi
  "${AS[@]}" "$PGBIN/initdb" -D "$TMP/data" -U postgres --auth=trust >/dev/null
  "${AS[@]}" "$PGBIN/pg_ctl" -D "$TMP/data" -o "-p $PORT -k $TMP -c listen_addresses=''" -l "$TMP/log" -w start >/dev/null
  DATABASE_URL="postgresql://postgres@/postgres?host=$TMP&port=$PORT"
fi

PSQL=(psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -q -X)

echo "→ Supabase shim"
"${PSQL[@]}" -f "$ROOT/supabase/tests/00_supabase_shim.sql" >/dev/null

for f in "$ROOT"/supabase/migrations/*.sql; do
  echo "→ migrate $(basename "$f")"
  "${PSQL[@]}" -f "$f" >/dev/null
done

status=0
for f in "$ROOT"/supabase/tests/[1-9]*.sql; do
  echo "→ test $(basename "$f")"
  if ! "${PSQL[@]}" -f "$f"; then status=1; fi
done

if [[ $status -eq 0 ]]; then echo "✓ all database tests passed"; else echo "✗ database tests failed"; fi
exit $status

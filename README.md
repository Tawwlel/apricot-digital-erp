# Apricot

B2B supply chain and ERP app for Pakistani manufacturers, suppliers and B2B buyers.
One React Native (Expo) codebase on top of Supabase (Postgres, Auth, Storage), shipped as:

- **Android and iPhone** apps (Expo native builds)
- **Windows and macOS** installed apps (the same screens built with React Native Web and
  wrapped in a Tauri desktop shell; wide layouts and keyboard shortcuts on desktop)

This is **Phase 0: foundations**. It contains the database (schema, security rules,
ledger, posting logic), the automated tests that prove the security rules hold,
and the mobile app shell (sign-in, onboarding, demo business, role-based home).
Phase 1 builds the Quick Deal pad, PDF letterhead invoices and offline sync on top of it.

## Layout

```
supabase/
  migrations/     Database schema, RLS policies and server functions (run in order)
  tests/          Security + ledger test suite (plain SQL, runs on any Postgres)
  config.toml     Local Supabase settings (phone OTP, TOTP 2FA)
mobile/           Expo app (Expo Router, TypeScript)
  src/app/        Screens (every file is a route)
  src/lib/        Supabase client, API v1 wrappers, permissions, formatting
  src/stores/     Session / workspace / feature-flag state (zustand)
  tests/          Unit tests for pure business rules
scripts/test-db.sh  Applies every migration to a throwaway Postgres and runs the tests
.github/workflows/  CI (every PR) and Deploy (staging on merge, production on approval)
```

## Run the checks

```bash
./scripts/test-db.sh              # needs Postgres 15+ binaries, or set DATABASE_URL
cd mobile && npm install && npm run typecheck && npm test
```

## Run the app locally

```bash
npx supabase start                # local Supabase in Docker; prints the anon key
npx supabase db reset             # applies supabase/migrations
cd mobile
cp .env.example .env.local        # paste the anon key
npx expo start
```

Local sign-in uses the test numbers in `supabase/config.toml` (code `123456`).

## Windows desktop app

The first release target is Windows. `desktop/` is a Tauri shell around the same bundle the phone apps will use (`mobile/`, exported for the web), so there is one codebase.

- Local run: `cd desktop && npm install && npm run dev` (needs Rust and, on Windows, the WebView2 runtime that ships with Windows 10/11).
- Installer: the "Windows app" workflow builds a setup `.exe` and an `.msi` on every pull request (download them from the run's artifacts). Pushing a tag `desktop-v0.1.0` builds a release and attaches the installers to a draft GitHub release.
- Native extras: "Save as" dialogs, WhatsApp links open in the default browser, PDFs open in the default viewer, one window per PC, and an in-app banner for signed updates.
- Auto-updates switch on once the repository has `DESKTOP_UPDATE_PUBKEY` and `DESKTOP_UPDATE_URL` variables and the `DESKTOP_UPDATE_PRIVATE_KEY` secret (generate with `npx tauri signer generate`). Until then builds work without updates.
- Without a code-signing certificate Windows shows an "unknown publisher" prompt once at install. Fine for pilots; add a certificate before a wide launch.

## Invoices, letterheads and exports

- PDFs are drawn on the device with `pdf-lib` (`mobile/src/lib/invoicePdf.ts`), so printing works offline and on the desktop app. With a letterhead, each page is a copy of the company's own blank letterhead PDF and the invoice is written between the header and footer margins set in the Letterhead screen.
- Standard PDF fonts cover Latin script only; names typed in Urdu script print as `?`. Embedding an Urdu font is a later step.
- WhatsApp: the PDF is saved to the private `documents` bucket and the customer gets a 7-day signed link in a ready-typed message. On phones, "Share PDF file" attaches the file itself.
- Excel files are written by `mobile/src/lib/xlsx.ts` (no spreadsheet dependency): khata statements, monthly sales and purchase registers, the stock list and single documents.
- The server only supplies the data (`document_for_print`, `document_register`) and records what was shared or exported (`mark_document_output`).

## How the database protects the business

- **Every table has Row Level Security.** A user only ever sees rows of businesses
  they are an active member of. Tested for cross-business reads, writes and invites.
- **Roles are enforced in the database**, not just hidden in the app:
  `co_ceo`, `finance_manager`, `warehouse_manager`, `sales_buyer` (a person can hold several).
- **Money and stock are append-only.** Balances are calculated from the journal and
  stock movements; nobody (not even an admin) can edit or delete history. Mistakes
  are fixed with cancellations and reversals, which are themselves logged.
- **Posting happens on the server.** The app writes drafts; `post_document()` assigns
  the number, checks credit holds and limits, writes the double-entry journal and the
  stock movements in one transaction. Client-supplied totals and statuses are ignored.
- **CEO Vault needs 2FA.** Expenses, alerts and the audit log require a co-CEO (or a
  temporary grant) *and* a session upgraded with TOTP (`aal2`). Finance staff can
  upload bills blind: insert allowed, read denied.
- **Idempotent writes.** Every write from the phone carries a `client_ref`; retrying
  after a dropped connection returns the original record instead of a duplicate.
- **Duplicate slip protection.** A bank/wallet TID can be recorded once per channel.
- **Only Apricot staff** (service role) can set the Verified badge, suspend a business
  or change feature flags.

## Shipping changes without stopping operations

| Change | How it ships |
| --- | --- |
| Screens, text, logic | `eas update` (over the air) to the `staging` channel, then `production` |
| Native modules, permissions, SDK | New store build (`eas build`), staged rollout in the stores |
| Database | Migration in `supabase/migrations`, applied by the Deploy workflow |
| New feature | Ship behind a flag in `feature_flags`, enable per business, then for everyone |

Rules for zero-downtime database changes (old app versions keep working):

1. **Expand, then contract.** Add columns/tables first (nullable or with defaults).
   Remove or rename only after every supported app build has stopped using them.
2. **Never change a function's arguments in place.** Add a new function
   (e.g. `submit_document_v2`) and keep the old one until old builds are gone.
3. **Backfill in small batches**, not in one long locking transaction.
4. **Raise `app_config.min_supported_build`** only when an old build would be unsafe.

## Environments

| | Supabase project | OTA channel | Bundle id |
| --- | --- | --- | --- |
| development | local (`supabase start`) | development | `xyz.apricotdigital.app.dev` |
| staging | Apricot Staging | staging | `xyz.apricotdigital.app.staging` |
| production | Apricot Production | production | `xyz.apricotdigital.app` |

The Deploy workflow needs these secrets on each GitHub environment (`staging`, `production`):
`SUPABASE_ACCESS_TOKEN`, `SUPABASE_PROJECT_REF`, `SUPABASE_DB_PASSWORD`, `SUPABASE_URL`,
`SUPABASE_ANON_KEY`, `EXPO_TOKEN`, `EAS_PROJECT_ID`, `EAS_UPDATE_URL`.
Add required reviewers to the `production` environment so a person approves every release.

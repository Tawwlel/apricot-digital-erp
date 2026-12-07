# Apricot Digital ERP (Apricot One)

**A Windows ERP for small and mid-size Pakistani businesses: sales, stock, finance, HR and payroll in one offline-first desktop app, with built-in audit bots that catch mistakes before they cost money.**

Most small distributors and manufacturers in Pakistan still run on Excel sheets and a paper *roznamcha* (day book). Apricot One replaces that with one installable app that works without internet, keeps every rupee traceable, and flags problems such as selling below cost, overdue payments or missing stock as they happen.

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](#tech-stack)
[![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)](#tech-stack)
[![SQLite](https://img.shields.io/badge/SQLite-offline-003B57?logo=sqlite&logoColor=white)](#tech-stack)
[![Supabase](https://img.shields.io/badge/Supabase-cloud%20option-3FCF8E?logo=supabase&logoColor=white)](#tech-stack)
[![Tests](https://img.shields.io/badge/tests-44%20passing-brightgreen)](#run-the-tests)
[![Version](https://img.shields.io/badge/release-3.7.13-orange)](#release-history)

**Try it:** download the Windows installer from [apricotdigital.xyz/erp](https://apricotdigital.xyz/erp). Every install starts with a **14-day free trial**, with no card and no sign-up.

---

## Key features

| Area | What it does |
|------|--------------|
| **Sales and invoicing** | Quotations, orders, multi-line invoices, partial payments, credit notes, recurring orders, per-customer prices. Import past sales straight from Excel. |
| **Stock and warehouses** | Every stock change is a ledger entry. Batch tracing from raw material to customer, several warehouses, stock counts, bills of materials and production runs. |
| **Finance** | Receivables and payables derived from payments, bank lines, budgets, fixed expenses, supplier bills. Pakistan sales tax, NTN/STRN and FBR fields on invoices. |
| **HR and payroll** | Employees, attendance and payroll runs, with five roles (Co-CEO, finance, warehouse, sales, HR). |
| **Audit bots** | Six rule-based reviewers (procurement, warehouse, sales, logistics and finance, production, system) run every 20 minutes. They only *recommend*: they write findings and never edit or delete data. |
| **AI agents (optional)** | CrewAI workers draft supplier RFQs, write the daily executive briefing and explain findings in plain language. A Co-CEO controls them: kill switch, local-only AI mode, daily call limit, name redaction. Without an AI model the agents still run on rules. |
| **Business Coach** | Answers questions about the business's own customers and numbers, and learns answers the owner teaches it. |
| **Inbox and mail** | Customer requests from WhatsApp, email and a customer portal land in one queue. Up to 5 mailboxes per person over IMAP/SMTP or OAuth. |
| **Co-CEO vault** | Sensitive screens (policies, money totals, unfreezing orders) need a second PIN on top of the password. Every change is written to an append-only audit trail. |
| **Licensing and updates** | Offline licence keys and update packages are signed with Ed25519 and checked against public keys in the app. No client data leaves the computer. |
| **MCP server** | 16 tools let Claude Desktop, Claude Code or any MCP client operate the business through the same API, roles and audit trail as a person. |

## Demo and screenshots

> Screenshots coming soon. Drop images into `docs/screenshots/` and link them here.

| Dashboard | Sales invoice | Audit findings |
|-----------|---------------|----------------|
| ![Dashboard](docs/screenshots/dashboard.png) | ![Invoice](docs/screenshots/invoice.png) | ![Findings](docs/screenshots/findings.png) |

- **Live product page:** [apricotdigital.xyz/erp](https://apricotdigital.xyz/erp)
- **User guide:** [`docs/user-guide.html`](docs/user-guide.html) (open in a browser)
- **Original plan and spec review:** [`docs/plan-and-spec-review.pdf`](docs/plan-and-spec-review.pdf)

## Tech stack

| Layer | Technology |
|-------|------------|
| Backend API | Python, FastAPI, Pydantic, Uvicorn (211 endpoints) |
| Storage | SQLite on the device (default, zero setup) or Supabase/PostgreSQL. 45 tables, migrated automatically on start-up. |
| Security | PyJWT sessions, hashed passwords and PINs, role checks on every route, login rate limits, Ed25519 signatures |
| AI | CrewAI with Claude or a local Ollama model, both optional |
| Desktop | pywebview window around the local API, Inno Setup installer, signed auto-updates |
| Frontend | React, TypeScript, Vite, Tailwind (the UI source is not part of this repository; the installer ships the built app) |
| Integrations | MCP server (FastMCP), IMAP/SMTP, WhatsApp webhook, Excel import |

## Architecture

```
 Windows PC
 ┌──────────────────────────────────────────────────────────────┐
 │  launcher.py ── opens a desktop window (pywebview)          │
 │        │                                                     │
 │        ▼                                                     │
 │  FastAPI app (backend/app)                                   │
 │   ├─ main.py          routes, roles, PIN vault               │
 │   ├─ services.py      orders, payments, ledgers              │
 │   ├─ stock.py, hr.py, money.py, commerce.py                  │
 │   ├─ audits.py        6 rule-based audit bots (every 20 min) │
 │   ├─ agents.py        CrewAI workers, guarded by policy.py   │
 │   ├─ licensing.py     offline signed licence + 14-day trial  │
 │   └─ updater.py       signed update packages                 │
 │        │                                                     │
 │        ▼                                                     │
 │  store.py ── SQLite file in %LOCALAPPDATA%  (or Supabase)    │
 └──────────────────────────────────────────────────────────────┘
        ▲
        │ same REST API
 mcp_server/server.py ── Claude Desktop / Claude Code / other agents
```

**Design choices**

- **Rules first, AI second.** Audits are plain Python: instant, free, repeatable and explainable to an auditor. Language models are used only where language is the job.
- **Agents cannot touch money.** `policy.guard()` runs before every agent action. Payments, deletes and edits are hard limits, and a Co-CEO can pause every agent at once.
- **Ledgers stay append-only.** Stock and audit tables are never deleted from, so every balance can be rebuilt from its history.
- **Offline by default.** Licences, updates and data all work without an account or internet. The update check is a plain GET of `version.json`.

## Quick start

Requires Python 3.11 or newer (tested on 3.14).

```bash
git clone https://github.com/Tawwlel/apricot-digital-erp.git
cd apricot-digital-erp/backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs for the interactive API. Create a business with demo data:

```bash
curl -X POST http://127.0.0.1:8000/api/onboarding -H "content-type: application/json" -d "{\"business_name\":\"Demo Textiles\",\"business_role\":\"manufacturer\",\"size_mode\":\"small\",\"founders_count\":2,\"owner_name\":\"Owner One\",\"email\":\"ceo@example.com\",\"password\":\"choose-a-password\",\"pin\":\"4321\",\"mode\":\"demo\"}"
```

Optional extras:

```bash
pip install -r requirements-agents.txt    # CrewAI agents (set CREW_LLM_MODEL, see .env.example)
pip install -r requirements-desktop.txt   # desktop window: python launcher.py
```

Settings live in `backend/.env` (copy `.env.example`). With no Supabase keys the app uses a local SQLite file.

### Run the tests

```bash
cd backend
python -m pytest
```

44 tests cover onboarding, roles, the PIN vault, payments, stock, agent boundaries, Pakistan tax rules and the database schema.

### Use it from Claude (MCP)

```bash
pip install -r mcp_server/requirements.txt
# with the API running:
python mcp_server/smoke_test.py http://127.0.0.1:8000 ceo@example.com choose-a-password 4321
```

## Release history

Built and shipped in November 2026. From 2.7.12 on, every release went out as a signed auto-update.

| Version | Date | Highlights |
|---------|------|------------|
| 2.7.11 | 4 Nov | First public Windows installer with offline licence keys |
| 2.7.12 | 5 Nov | Signed auto-update feed |
| 3.3.0 | 5 Nov | Renamed Apricot One; new installer, updates itself on every launch |
| 3.4.0 | 5 Nov | Publisher admin portal; downloads work inside the desktop window |
| 3.7.6 | 6 Nov | Invoice design, data transfer, cost prices, faster start-up |
| 3.7.7 | 6 Nov | Personal mailboxes (up to 5, OAuth ready), weekly CEO summary |
| 3.7.9 | 8 Nov | Business Coach, daily gas rate, invoice editor, sign-in tracking |
| 3.7.10 | 8 Nov | Sales import from Excel, easier email setup, in-window browser |
| 3.7.12 | 9 Nov | Invoice PDF editor with fonts |
| 3.7.13 | 9 Nov | LPG business guide with calculators, guided software tour, feature finder |

## Project layout

```
backend/
  app/            FastAPI application (36 modules, ~10k lines)
  tests/          pytest suite
  scripts/        gen_schema.py: writes database/schema.sql from the code
  launcher.py     desktop entry point
database/
  schema.sql      Supabase/PostgreSQL schema (generated)
mcp_server/       MCP server and its end-to-end smoke test
docs/             user guide, plan and spec review, design studies
```

## License

Copyright © 2026 Apricot Digital. All rights reserved. The source is published so it can be read and reviewed. Using the software needs a licence after the 14-day trial: see [apricotdigital.xyz/erp](https://apricotdigital.xyz/erp).

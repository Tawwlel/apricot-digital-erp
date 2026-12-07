"""Tiny data layer with two interchangeable back ends.

  * SqliteStore   - zero setup local file (default)
  * SupabaseStore - PostgreSQL through Supabase (set SUPABASE_URL + SUPABASE_SERVICE_KEY)

All business logic talks only to the five methods of `Store`, so moving from
local testing to Supabase needs no code changes.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from . import config

# column -> type. Types: text, num, int, bool, ts, date, json
TABLES: dict[str, dict[str, str]] = {
    "businesses": dict(id="text", business_name="text", business_role="text", size_mode="text",
                       currency="text", is_trial_mode="bool", is_verified="bool", founders_count="int",
                       ntn="text", strn="text", address="text", phone="text", sales_tax_enabled="bool",
                       default_tax_rate="num", uses_bom="bool", fbr_pos_id="text", whatsapp="text", whatsapp_secret="text", block_overdue_days="int",
                       sector="text", ui_mode="text", logo="text", bank_details="text", invoice_footer="text", setup_hidden="bool", pay_link="text", lpg_basis="text", business_kind="text", invoice_style="text",
                       created_at="ts"),
    "users": dict(id="text", business_id="text", auth_user_id="text", full_name="text", email="text",
                  role="text", job_title="text", password_hash="text", pin_hash="text", can_view_ceo_vault="bool",
                  active="bool", party_id="text", phone="text", created_at="ts"),
    "parties": dict(id="text", business_id="text", party_type="text", name="text", location="text",
                    phone="text", email="text", credit_days="int", credit_limit="num", ntn="text", strn="text", address="text",
                    archived="bool", created_at="ts"),
    "products": dict(id="text", business_id="text", product_type="text", name="text", brand_company="text",
                     unit="text", current_stock="num", moq_threshold="num", cost_price="num",
                     sale_price="num", tax_rate="num", warehouse_rack="text", last_order_date="ts", last_order_rate="num",
                     last_order_qty="num", last_supplier_name="text", barcode="text", lead_days="int", conversion_cost="num",
                     archived="bool", created_at="ts"),
    "orders": dict(id="text", business_id="text", order_number="text", order_type="text", party_id="text",
                   partner_name="text", partner_location="text", batch_serial_number="text",
                   total_weight="num", logistics_type="text", logistics_cost="num", subtotal="num",
                   tax_total="num", grand_total="num", amount_paid="num", payment_method="text", due_date="date",
                   eta_date="date", received_date="date", status="text", fbr_invoice_number="text", pay_link="text", created_by="text", created_at="ts"),
    "order_items": dict(id="text", business_id="text", order_id="text", product_id="text",
                        product_name="text", quantity="num", unit_price="num", unit_cost="num",
                        line_total="num", tax_rate="num", tax_amount="num", source_batch="text",
                        received_qty="num", cyl_out="num", cyl_back="num", cyl_size="num", kg_gross="num", kg_tare="num", kg_back="num", created_at="ts"),
    "payments": dict(id="text", business_id="text", order_id="text", bill_id="text", direction="text", amount="num",
                     method="text", note="text", created_at="ts"),
    "stock_movements": dict(id="text", business_id="text", product_id="text", movement_type="text",
                            quantity="num", batch_serial_number="text", order_id="text", run_id="text", warehouse_id="text", note="text",
                            created_by="text", created_at="ts"),
    "fixed_expenses": dict(id="text", business_id="text", category="text", amount="num",
                           units_consumed="num", billing_month="date", uploaded_by="text",
                           is_flagged_by_ai="bool", created_at="ts"),
    "ai_agent_logs": dict(id="text", business_id="text", agent_name="text", department="text",
                          severity="text", title="text", action_taken_or_finding="text", status="text",
                          related_order_id="text", dedupe_key="text", created_at="ts"),
    "audit_trail": dict(id="text", business_id="text", user_id="text", action="text", entity="text",
                        entity_id="text", detail="text", created_at="ts"),
    "issue_reports": dict(id="text", business_id="text", user_id="text", user_name="text", category="text", subject="text",
                          body="text", phone="text", include_diag="bool", sent="bool", portal_status="text", reply="text", created_at="ts"),
    "app_errors": dict(id="text", business_id="text", source="text", message="text", stack="text",
                       context="text", status="text", created_at="ts"),
    "bom_items": dict(id="text", business_id="text", finished_product_id="text", raw_product_id="text",
                      qty_per_unit="num", allowance_pct="num", created_at="ts"),
    "production_runs": dict(id="text", business_id="text", finished_product_id="text", quantity="num",
                            batch_serial_number="text", details="text", created_by="text", created_at="ts"),
    "credit_notes": dict(id="text", business_id="text", note_number="text", note_type="text", order_id="text",
                         reason="text", body="text", items="text", subtotal="num", tax_total="num", total="num",
                         restock="bool", status="text", created_by="text", created_at="ts"),
    "mail_accounts": dict(id="text", business_id="text", user_id="text", address="text", label="text", provider="text", username="text",
                          secret="text", imap_host="text", imap_port="int", imap_ssl="bool", smtp_host="text", smtp_port="int",
                          smtp_security="text", auth="text", active="bool", last_sync="text", last_error="text", created_at="ts"),
    "mail_messages": dict(id="text", business_id="text", account_id="text", user_id="text", folder="text", uid="text", message_id="text",
                          subject="text", from_name="text", from_addr="text", to_addr="text", cc="text", reply_to="text", refs="text",
                          sent_at="text", snippet="text", body_text="text", body_html="text", has_attach="bool", attach_names="text",
                          is_read="bool", is_starred="bool", hidden="bool", created_at="ts"),
    "browser_bookmarks": dict(id="text", business_id="text", user_id="text", title="text", url="text", created_at="ts"),
    "invoice_fonts": dict(id="text", business_id="text", name="text", data="text", created_at="ts"),
    "lpg_rates": dict(id="text", business_id="text", product_id="text", product_name="text", rate="num", cost="num", day="text",
                      set_by="text", note="text", created_at="ts"),
    "coach_questions": dict(id="text", business_id="text", user_id="text", question="text", qkey="text", route="text",
                            answered="bool", count="int", last_asked="text", created_at="ts"),
    "coach_taught": dict(id="text", business_id="text", question="text", answer="text", route="text", created_by="text", created_at="ts"),
    "login_sessions": dict(id="text", business_id="text", user_id="text", user_name="text", role="text", last_seen="text",
                           signed_out="text", ended="text", created_at="ts"),
    "order_requests": dict(id="text", business_id="text", party_id="text", party_name="text", source="text",
                           status="text", items="text", note="text", raw_text="text", order_id="text",
                           decided_by="text", reason="text", created_at="ts"),
    "customer_rules": dict(id="text", business_id="text", party_id="text", product_id="text", product_name="text",
                           on_hand="num", min_qty="num", restock_every="text", restock_qty="num", next_due="date",
                           last_alert="text", created_at="ts"),
    "hr_employees": dict(id="text", business_id="text", full_name="text", designation="text", phone="text",
                         join_date="date", monthly_salary="num", user_id="text", active="bool", created_at="ts"),
    "attendance": dict(id="text", business_id="text", employee_id="text", day="date", status="text",
                       overtime_hours="num", note="text", created_at="ts"),
    "payroll_runs": dict(id="text", business_id="text", month="text", status="text", total_net="num",
                         created_by="text", created_at="ts"),
    "payroll_lines": dict(id="text", business_id="text", run_id="text", employee_id="text", name="text",
                          base_salary="num", days_in_month="int", absent_days="num", paid_leave_days="num",
                          overtime_hours="num", deduction="num", overtime_pay="num", bonus="num", advance="num",
                          net="num", note="text", created_at="ts"),
    "quotations": dict(id="text", business_id="text", number="text", party_id="text", party_name="text",
                       items="text", notes="text", valid_until="date", status="text", order_id="text",
                       created_by="text", created_at="ts"),
    "customer_prices": dict(id="text", business_id="text", party_id="text", product_id="text", price="num",
                            created_at="ts"),
    "recurring_orders": dict(id="text", business_id="text", party_id="text", party_name="text", items="text",
                             every="text", next_run="date", last_run="date", active="bool", created_at="ts"),
    "notifications": dict(id="text", business_id="text", user_id="text", kind="text", title="text", body="text",
                          entity="text", entity_id="text", is_read="bool", created_at="ts"),
    "bank_lines": dict(id="text", business_id="text", day="date", description="text", amount="num", status="text",
                       payment_id="text", created_at="ts"),
    "supplier_bills": dict(id="text", business_id="text", party_id="text", party_name="text", bill_number="text",
                           bill_date="date", due_date="date", amount="num", paid="num", status="text", note="text",
                           last_notified="text", created_at="ts"),
    "reminder_log": dict(id="text", business_id="text", party_id="text", party_name="text", channel="text",
                         level="text", amount="num", created_by="text", created_at="ts"),
    "budgets": dict(id="text", business_id="text", category="text", monthly_limit="num", last_alert="text",
                    created_at="ts"),
    "warehouses": dict(id="text", business_id="text", name="text", kind="text", is_default="bool", active="bool",
                       created_at="ts"),
    "stock_counts": dict(id="text", business_id="text", number="text", warehouse_id="text", status="text", note="text",
                         created_by="text", posted_at="ts", created_at="ts"),
    "stock_count_lines": dict(id="text", business_id="text", count_id="text", product_id="text", product_name="text",
                              expected="num", counted="num", reason="text", created_at="ts"),
    "batch_info": dict(id="text", business_id="text", product_id="text", batch="text", expiry_date="date",
                       mfg_date="date", last_alert="text", created_at="ts"),
    "import_batches": dict(id="text", business_id="text", kind="text", ids="text", summary="text", undone="bool", created_at="ts"),
    "activities": dict(id="text", business_id="text", title="text", due_date="date", party_name="text", done="bool",
                       created_by="text", created_at="ts"),
    "agent_policies": dict(id="text", business_id="text", agents_enabled="bool", llm_mode="text",
                           redact_names="bool", auto_freeze_orders="bool", max_llm_calls_per_day="int",
                           updated_by="text", created_at="ts"),
}

DEFAULTS: dict[str, dict[str, Any]] = {
    "import_batches": dict(undone=False),
    "activities": dict(done=False),
    "businesses": dict(size_mode="small", currency="PKR", is_trial_mode=True, is_verified=False, founders_count=1,
                       sales_tax_enabled=False, default_tax_rate=18, uses_bom=False,
                       sector="trading", ui_mode="full", setup_hidden=False),
    "users": dict(can_view_ceo_vault=False, active=True),
    "notifications": dict(kind="info", is_read=False),
    "quotations": dict(items="[]", status="draft"),
    "hr_employees": dict(monthly_salary=0, active=True),
    "attendance": dict(status="present", overtime_hours=0),
    "payroll_runs": dict(status="draft", total_net=0),
    "payroll_lines": dict(base_salary=0, absent_days=0, paid_leave_days=0, overtime_hours=0, deduction=0, overtime_pay=0, bonus=0, advance=0, net=0),
    "recurring_orders": dict(items="[]", every="monthly", active=True),
    "order_requests": dict(status="new", items="[]", source="portal"),
    "mail_accounts": dict(active=True, imap_ssl=True, imap_port=993, smtp_port=465, smtp_security="ssl", auth="password", label="", last_error=""),
    "mail_messages": dict(is_read=False, is_starred=False, hidden=False, has_attach=False, folder="INBOX"),
    "customer_rules": dict(on_hand=0, min_qty=0, restock_every="none", restock_qty=0),
    "parties": dict(credit_days=0, credit_limit=0),
    "products": dict(unit="units", current_stock=0, moq_threshold=10, cost_price=0, sale_price=0,
                     warehouse_rack="Rack-A1", lead_days=7, conversion_cost=0),
    "orders": dict(total_weight=0, logistics_type="none", logistics_cost=0, subtotal=0, tax_total=0, grand_total=0,
                   amount_paid=0, payment_method="cash", status="confirmed"),
    "order_items": dict(unit_cost=0, tax_rate=0, tax_amount=0, received_qty=0, cyl_out=0, cyl_back=0, cyl_size=0, kg_gross=0, kg_tare=0, kg_back=0),
    "payments": dict(method="cash"),
    "stock_movements": dict(),
    "fixed_expenses": dict(units_consumed=0, is_flagged_by_ai=False),
    "ai_agent_logs": dict(severity="info", status="open"),
    "audit_trail": dict(),
    "app_errors": dict(status="open"),
    "issue_reports": dict(include_diag=True, sent=False, portal_status="new", reply=""),
    "bom_items": dict(allowance_pct=2),
    "production_runs": dict(),
    "credit_notes": dict(subtotal=0, tax_total=0, total=0, restock=True, status="draft", items="[]"),
    "bank_lines": dict(status="unmatched", amount=0),
    "supplier_bills": dict(amount=0, paid=0, status="open"),
    "reminder_log": dict(channel="whatsapp", level="gentle"),
    "budgets": dict(monthly_limit=0),
    "warehouses": dict(kind="normal", is_default=False, active=True),
    "stock_counts": dict(status="open"),
    "stock_count_lines": dict(expected=0),
    "agent_policies": dict(agents_enabled=True, llm_mode="local_only", redact_names=True,
                           auto_freeze_orders=False, max_llm_calls_per_day=50),
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _coerce_out(table: str, row: dict | None) -> dict | None:
    if row is None:
        return None
    cols = TABLES[table]
    out = dict(row)
    for k, v in out.items():
        t = cols.get(k)
        if v is None:
            continue
        if t == "num":
            out[k] = float(v)
        elif t == "int":
            out[k] = int(v)
        elif t == "bool":
            out[k] = bool(v) if not isinstance(v, str) else v.lower() in ("1", "true", "t")
        elif t in ("ts", "date") and not isinstance(v, str):
            out[k] = v.isoformat()
    return out


def atomic(fn):
    """Run a service function (first argument = the store) as one all-or-nothing transaction."""
    import functools

    @functools.wraps(fn)
    def wrapper(store, *a, **k):
        tx = getattr(store, "transaction", None)
        if tx is None:
            return fn(store, *a, **k)
        with tx():
            return fn(store, *a, **k)
    return wrapper


class Store:
    def select(self, table: str, where: dict | None = None, order_by: str | None = None,
               desc: bool = False, limit: int | None = None) -> list[dict]:
        raise NotImplementedError

    def get(self, table: str, row_id: str) -> dict | None:
        rows = self.select(table, {"id": row_id}, limit=1)
        return rows[0] if rows else None

    def insert(self, table: str, row: dict) -> dict:
        raise NotImplementedError

    def update(self, table: str, row_id: str, patch: dict) -> dict | None:
        raise NotImplementedError

    DELETABLE = ("bom_items", "users", "notifications", "mail_accounts", "mail_messages", "browser_bookmarks", "invoice_fonts", "coach_questions", "coach_taught", "orders", "order_items", "payments")  # ledger and audit tables stay append-only; accounts can be removed (PIN-checked in main.py)

    def delete(self, table: str, row_id: str) -> None:
        raise NotImplementedError

    def _prepare(self, table: str, row: dict) -> dict:
        data = {**DEFAULTS.get(table, {}), **row}
        data.setdefault("id", str(uuid.uuid4()))
        if "created_at" in TABLES[table]:
            data.setdefault("created_at", now_iso())
        unknown = set(data) - set(TABLES[table])
        if unknown:
            raise ValueError(f"Unknown column(s) for {table}: {sorted(unknown)}")
        return data


class SqliteStore(Store):
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # WAL + NORMAL: far fewer disk syncs (a sale writes ~20 rows) and readers never block the writer.
        # An app crash loses nothing; only a power cut can lose the last instant, and the file never corrupts.
        for pragma in ("journal_mode=WAL", "synchronous=NORMAL", "busy_timeout=5000", "temp_store=MEMORY", "foreign_keys=OFF"):
            try:
                self._conn.execute(f"PRAGMA {pragma}")
            except sqlite3.DatabaseError:
                pass
        self._create_tables()

    def _create_tables(self) -> None:
        sql_types = {"text": "TEXT", "num": "REAL", "int": "INTEGER", "bool": "INTEGER",
                     "ts": "TEXT", "date": "TEXT", "json": "TEXT"}
        with self._lock:
            for table, cols in TABLES.items():
                defs = ", ".join(
                    f"{c} {sql_types[t]}" + (" PRIMARY KEY" if c == "id" else "") for c, t in cols.items()
                )
                self._conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({defs})")
                # Updates: add any column a newer version introduced, so existing data keeps working.
                have = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                for c, t in cols.items():
                    if c not in have:
                        self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {c} {sql_types[t]}")
            self._conn.execute("CREATE INDEX IF NOT EXISTS i_o ON orders(business_id, order_type)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS i_m ON stock_movements(product_id)")
            self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS i_u ON users(email)")
            for table, cols in TABLES.items():  # lookups by owner / parent stay fast as the data grows
                for c in ("business_id", "product_id", "order_id", "party_id", "employee_id"):
                    if c in cols and c != "id":
                        self._conn.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_{c} ON {table}({c})")
            self._conn.commit()

    def restore_from(self, path: str) -> None:
        """Replace everything in this database with the contents of another database file (a transfer from another computer)."""
        src = sqlite3.connect(path)
        try:
            with self._lock:
                self._conn.commit()
                src.backup(self._conn)
                self._conn.row_factory = sqlite3.Row
                self._create_tables()      # a file from an older version gets any newer columns
        finally:
            src.close()

    def _commit(self) -> None:
        self.writes = getattr(self, "writes", 0) + 1     # a cheap "has anything changed" signal for caches
        if getattr(self, "_tx", 0) == 0:  # inside transaction(): the commit happens once, at the end
            self._conn.commit()

    def transaction(self):
        """All writes inside the block become ONE commit (much faster, and all-or-nothing)."""
        from contextlib import contextmanager

        @contextmanager
        def cm():
            with self._lock:
                self._tx = getattr(self, "_tx", 0) + 1
                try:
                    yield
                except BaseException:
                    self._tx -= 1
                    if self._tx == 0:
                        self._conn.rollback()
                    raise
                self._tx -= 1
                if self._tx == 0:
                    self._conn.commit()
        return cm()

    @staticmethod
    def _to_db(v: Any) -> Any:
        return int(v) if isinstance(v, bool) else v

    def select(self, table, where=None, order_by=None, desc=False, limit=None):
        sql, params = f"SELECT * FROM {table}", []
        if where:
            parts = []
            for k, v in where.items():
                if k not in TABLES[table]:
                    raise ValueError(f"Unknown column {k} for {table}")
                if isinstance(v, (list, tuple)):
                    parts.append(f"{k} IN ({','.join('?' * len(v)) or 'NULL'})")
                    params.extend(self._to_db(x) for x in v)
                elif v is None:
                    parts.append(f"{k} IS NULL")
                else:
                    parts.append(f"{k} = ?")
                    params.append(self._to_db(v))
            sql += " WHERE " + " AND ".join(parts)
        if order_by:
            if order_by not in TABLES[table]:
                raise ValueError(f"Unknown column {order_by} for {table}")
            sql += f" ORDER BY {order_by} {'DESC' if desc else 'ASC'}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_coerce_out(table, dict(r)) for r in rows]

    def insert(self, table, row):
        data = self._prepare(table, row)
        cols = list(data)
        with self._lock:
            self._conn.execute(
                f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [self._to_db(data[c]) for c in cols],
            )
            self._commit()
        return _coerce_out(table, data)

    def update(self, table, row_id, patch):
        if not patch:
            return self.get(table, row_id)
        for k in patch:
            if k not in TABLES[table]:
                raise ValueError(f"Unknown column {k} for {table}")
        sets = ", ".join(f"{k} = ?" for k in patch)
        with self._lock:
            self._conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?",
                               [self._to_db(v) for v in patch.values()] + [row_id])
            self._commit()
        return self.get(table, row_id)

    def delete(self, table, row_id):
        if table not in self.DELETABLE:
            raise ValueError(f"Rows in {table} cannot be deleted.")
        with self._lock:
            self._conn.execute(f"DELETE FROM {table} WHERE id = ?", [row_id])
            self._commit()


class SupabaseStore(Store):
    def __init__(self, url: str, key: str):
        from supabase import create_client  # imported lazily so SQLite mode needs no package

        self.client = create_client(url, key)

    def select(self, table, where=None, order_by=None, desc=False, limit=None):
        q = self.client.table(table).select("*")
        for k, v in (where or {}).items():
            if isinstance(v, (list, tuple)):
                q = q.in_(k, list(v))
            elif v is None:
                q = q.is_(k, "null")
            else:
                q = q.eq(k, v)
        if order_by:
            q = q.order(order_by, desc=desc)
        if limit:
            q = q.limit(limit)
        return [_coerce_out(table, r) for r in q.execute().data]

    def insert(self, table, row):
        data = self._prepare(table, row)
        res = self.client.table(table).insert(data).execute()
        return _coerce_out(table, res.data[0])

    def update(self, table, row_id, patch):
        if not patch:
            return self.get(table, row_id)
        res = self.client.table(table).update(patch).eq("id", row_id).execute()
        return _coerce_out(table, res.data[0]) if res.data else None

    def delete(self, table, row_id):
        if table not in self.DELETABLE:
            raise ValueError(f"Rows in {table} cannot be deleted.")
        self.client.table(table).delete().eq("id", row_id).execute()


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        if config.SUPABASE_URL and config.SUPABASE_SERVICE_KEY:
            _store = SupabaseStore(config.SUPABASE_URL, config.SUPABASE_SERVICE_KEY)
        else:
            _store = SqliteStore(config.SQLITE_PATH)
    return _store


def set_store(store: Store | None) -> None:
    """Used by tests to inject a temporary store."""
    global _store
    _store = store


def store_mode() -> str:
    return "supabase" if isinstance(get_store(), SupabaseStore) else "sqlite"

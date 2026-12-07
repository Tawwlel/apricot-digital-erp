"""Write database/schema.sql (Supabase / PostgreSQL) from the table list in app/store.py.

The SQLite store creates and migrates its own tables; this file is only for Supabase mode.
Run from the backend folder:  python -m scripts.gen_schema
"""
from pathlib import Path

from app.store import TABLES

PG_TYPES = {"text": "text", "num": "numeric", "int": "integer", "bool": "boolean",
            "ts": "timestamptz", "date": "date", "json": "jsonb"}
OUT = Path(__file__).resolve().parents[2] / "database" / "schema.sql"


def render() -> str:
    lines = [
        "-- Apricot Digital ERP: Supabase (PostgreSQL) schema",
        "-- Generated from backend/app/store.py by backend/scripts/gen_schema.py. Do not edit by hand.",
        "-- Paste into Supabase > SQL Editor > Run. Safe to re-run.",
        "-- Row level security is switched on with no policies: only the backend's service key can read or write.",
        "",
    ]
    for table, cols in TABLES.items():
        defs = ",\n".join(f"  {c} {PG_TYPES[t]}" + (" primary key" if c == "id" else "") for c, t in cols.items())
        lines.append(f"create table if not exists {table} (\n{defs}\n);")
        for c, t in cols.items():
            if c != "id":
                lines.append(f"alter table {table} add column if not exists {c} {PG_TYPES[t]};")
        lines.append(f"alter table {table} enable row level security;")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8", newline="\n")
    print(f"Wrote {OUT} ({len(TABLES)} tables)")

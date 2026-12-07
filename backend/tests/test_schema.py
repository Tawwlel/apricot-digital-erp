"""database/schema.sql must match the tables the backend uses."""
from scripts.gen_schema import OUT, render


def test_schema_sql_is_up_to_date():
    assert OUT.read_text(encoding="utf-8") == render(), "Run: python -m scripts.gen_schema"

"""Local backups of the client's own database (never uploaded anywhere)."""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from .licensing import data_dir

KEEP = 14


def backup_dir() -> Path:
    p = data_dir() / "backups"
    p.mkdir(parents=True, exist_ok=True)
    return p


def backup_now(db_path: str) -> str:
    dest = backup_dir() / f"supplychain-{datetime.now():%Y%m%d-%H%M%S}.db"
    src = sqlite3.connect(db_path)
    try:
        out = sqlite3.connect(str(dest))
        with out:
            src.backup(out)
        out.close()
    finally:
        src.close()
    for old in sorted(backup_dir().glob("supplychain-*.db"))[:-KEEP]:
        old.unlink(missing_ok=True)
    return str(dest)


def latest() -> str | None:
    files = sorted(backup_dir().glob("supplychain-*.db"))
    return files[-1].name if files else None


def start_daily(db_path: str) -> None:
    def loop():
        time.sleep(20)
        while True:
            try:
                files = sorted(backup_dir().glob("supplychain-*.db"))
                if not files or time.time() - files[-1].stat().st_mtime > 22 * 3600:
                    backup_now(db_path)
            except Exception:
                pass
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True).start()

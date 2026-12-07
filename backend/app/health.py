"""The system health bot: plain checks, no AI and no network. Returns one short summary.

Runs when the app pings the publisher and (soon) on its own every 6 hours to email the CEO. Each check is wrapped,
so a failing check shows as a finding and never stops the others.
"""
from __future__ import annotations

import shutil
import time
from datetime import date, datetime, timedelta

from . import backup, licensing


def findings(store) -> list[tuple[str, str]]:
    """(severity, text) pairs. severity is "warn" or "bad"."""
    out: list[tuple[str, str]] = []

    def check(fn):
        try:
            fn()
        except Exception as e:  # a check that cannot run is itself worth knowing about
            out.append(("warn", f"A health check could not run ({type(e).__name__})."))

    def disk():
        free = shutil.disk_usage(licensing.data_dir()).free / 1e9
        if free < 0.5:
            out.append(("bad", f"Only {free:.1f} GB of disk space is left."))
        elif free < 2:
            out.append(("warn", f"Disk space is getting low ({free:.1f} GB left)."))

    def backups():
        name = backup.latest()
        if not name:
            out.append(("warn", "No backup has been made yet."))
            return
        age = (time.time() - (backup.backup_dir() / name).stat().st_mtime) / 86400
        if age > 3:
            out.append(("warn", f"The last backup is {int(age)} days old."))

    def licence():
        st = licensing.status()
        state = st.get("state")
        if state == "readonly":
            out.append(("bad", "The licence has ended: the app is read-only."))
        elif state == "grace":
            out.append(("warn", "The licence has ended and the app is in its grace period."))
        elif st.get("expires") and state in ("trial", "active"):
            try:
                left = (date.fromisoformat(st["expires"]) - date.today()).days
                if 0 <= left <= 7:
                    out.append(("warn", f"The {state} period ends in {left} day(s)."))
            except ValueError:
                pass

    def errors():
        since = (datetime.utcnow() - timedelta(hours=24)).isoformat()
        rows = [e for e in store.select("app_errors", None) if e.get("status") == "open" and str(e.get("created_at") or "") >= since]
        if not rows:
            return
        out.append(("bad" if len(rows) >= 5 else "warn", f"{len(rows)} software error(s) in the last 24 hours:"))
        groups: dict[tuple, int] = {}
        for e in rows:
            k = (str(e.get("message") or "unknown")[:110], str(e.get("context") or e.get("source") or "")[:50])
            groups[k] = groups.get(k, 0) + 1
        for (msg, where), n in sorted(groups.items(), key=lambda kv: -kv[1])[:4]:
            out.append(("warn", f"   {n}x {msg}" + (f" (in {where})" if where else "")))

    def database():
        store.select("businesses", None, limit=1)

    for fn in (database, disk, backups, licence, errors):
        check(fn)
    return out


def summary(store) -> dict:
    f = findings(store)
    status = "bad" if any(s == "bad" for s, _ in f) else "warn" if f else "ok"
    return dict(status=status, issues=[t for _, t in f][:8])

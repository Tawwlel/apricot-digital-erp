"""Who is signed in, and when people signed in and out. Seen only by the Co-CEO.

A session row is opened when someone signs in. The app pings every minute while it is open; pressing Sign out
closes the row. If a window is simply closed (or the computer sleeps) the session counts as ended at the last
ping, so the history never shows someone online for ever.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .store import Store

ONLINE_SECONDS = 150          # a ping is sent every 60 s; two missed pings and the person is shown as away
_FMT = "%Y-%m-%d %H:%M:%S"


def _now(now: datetime | None = None) -> datetime:
    return (now or datetime.now()).replace(microsecond=0)


def _s(dt: datetime) -> str:
    return dt.strftime(_FMT)


def _p(v: str | None) -> datetime | None:
    try:
        return datetime.strptime(v, _FMT) if v else None
    except ValueError:
        return None


def _open_rows(store: Store, user_id: str) -> list[dict]:
    return [r for r in store.select("login_sessions", {"user_id": user_id}) if not r.get("signed_out")]


def sign_in(store: Store, user: dict, now: datetime | None = None) -> dict:
    n = _now(now)
    for r in _open_rows(store, user["id"]):      # an earlier window that never signed out ends where it was last seen
        store.update("login_sessions", r["id"], dict(signed_out=r.get("last_seen") or _s(n), ended="timeout"))
    return store.insert("login_sessions", dict(business_id=user["business_id"], user_id=user["id"], user_name=user.get("full_name", ""),
                                               role=user.get("role", ""), last_seen=_s(n), signed_out="", ended=""))


def ping(store: Store, user: dict, now: datetime | None = None) -> None:
    n = _now(now)
    rows = _open_rows(store, user["id"])
    if not rows:                                  # the sign-in survived an app restart: start a session at this moment
        sign_in(store, user, n)
        return
    store.update("login_sessions", rows[-1]["id"], dict(last_seen=_s(n)))


def sign_out(store: Store, user: dict, now: datetime | None = None) -> None:
    n = _now(now)
    for r in _open_rows(store, user["id"]):
        store.update("login_sessions", r["id"], dict(signed_out=_s(n), ended="logout", last_seen=_s(n)))


def _row_view(r: dict, now: datetime) -> dict:
    seen = _p(r.get("last_seen")) or _p(r.get("created_at", "")[:19].replace("T", " "))
    start = r.get("created_at", "")[:19].replace("T", " ")
    out = r.get("signed_out") or ""
    ended = r.get("ended") or ""
    online = False
    if not out:
        if seen and (now - seen).total_seconds() <= ONLINE_SECONDS:
            online = True
        else:                                     # window closed or computer asleep: ended at the last ping
            out, ended = (r.get("last_seen") or ""), "closed"
    return dict(id=r["id"], user_id=r["user_id"], user_name=r["user_name"], role=r["role"], signed_in=start, signed_out=out,
                ended=ended, online=online, last_seen=r.get("last_seen") or "")


def activity(store: Store, bid: str, days: int = 14, user_id: str | None = None, now: datetime | None = None) -> dict:
    n = _now(now)
    since = n - timedelta(days=days)
    rows = [r for r in store.select("login_sessions", {"business_id": bid}) if (not user_id or r["user_id"] == user_id)]
    rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    views = [_row_view(r, n) for r in rows]
    views = [v for v in views if (_p(v["signed_in"]) or n) >= since or v["online"]]
    online = {}
    for v in views:
        if v["online"] and v["user_id"] not in online:
            online[v["user_id"]] = dict(user_id=v["user_id"], user_name=v["user_name"], role=v["role"], since=v["signed_in"], last_seen=v["last_seen"])
    for v in views:                               # total time signed in, per person, for the days asked for
        pass
    people: dict[str, dict] = {}
    for v in views:
        a, b = _p(v["signed_in"]), _p(v["signed_out"]) or (n if v["online"] else None)
        secs = max(0, int((b - a).total_seconds())) if a and b else 0
        p = people.setdefault(v["user_id"], dict(user_id=v["user_id"], user_name=v["user_name"], role=v["role"], sessions=0, seconds=0, last_in=v["signed_in"]))
        p["sessions"] += 1; p["seconds"] += secs
        v["seconds"] = secs
    return dict(online=list(online.values()), history=views[:500], people=sorted(people.values(), key=lambda p: -p["seconds"]), days=days)

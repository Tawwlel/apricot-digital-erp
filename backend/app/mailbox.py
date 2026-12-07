"""Personal mailboxes inside Apricot One: each person connects up to 5 of their own email accounts (Gmail, Yahoo,
their company domain...) and reads, searches and answers mail without opening another app.

Privacy: an account belongs to ONE user. Nobody else (not even the Co-CEO) can read it. The mailbox password is
encrypted on this computer and is never sent back to the screen. Mail is fetched over IMAP and sent over SMTP.
"""
from __future__ import annotations

import base64
import os
import re
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

MAX_ACCOUNTS = 5
FETCH_LIMIT = 40            # newest messages read per account on each refresh
MAX_MSG_BYTES = 6_000_000   # bigger messages are listed with their headers only
MAX_SEND_BYTES = 18_000_000
TIMEOUT = 20

# provider presets: imap host/port, smtp host/port/security, and what the person must do first
PROVIDERS: dict[str, dict] = {
    "gmail": dict(name="Gmail", imap="imap.gmail.com", imap_port=993, smtp="smtp.gmail.com", smtp_port=465, smtp_security="ssl",
                  domains=["gmail.com", "googlemail.com"],
                  help="Gmail needs an App password: turn on 2-Step Verification in your Google account, then create an App password (myaccount.google.com/apppasswords) and paste it here. Your normal password will not work."),
    "yahoo": dict(name="Yahoo", imap="imap.mail.yahoo.com", imap_port=993, smtp="smtp.mail.yahoo.com", smtp_port=465, smtp_security="ssl",
                  domains=["yahoo.com", "ymail.com", "rocketmail.com"],
                  help="Yahoo needs an App password: Account security > Generate app password."),
    "outlook": dict(name="Outlook / Hotmail", imap="outlook.office365.com", imap_port=993, smtp="smtp.office365.com", smtp_port=587, smtp_security="starttls",
                    domains=["outlook.com", "hotmail.com", "live.com", "msn.com"],
                    help="Use an App password if your Microsoft account has two-step verification. Some Microsoft and Microsoft 365 accounts have switched off password sign-in; if the test fails, ask your email administrator to allow IMAP."),
    "icloud": dict(name="iCloud", imap="imap.mail.me.com", imap_port=993, smtp="smtp.mail.me.com", smtp_port=587, smtp_security="starttls",
                   domains=["icloud.com", "me.com", "mac.com"], help="iCloud needs an app-specific password from appleid.apple.com."),
    "zoho": dict(name="Zoho Mail", imap="imap.zoho.com", imap_port=993, smtp="smtp.zoho.com", smtp_port=465, smtp_security="ssl",
                 domains=["zoho.com", "zohomail.com"], help="Turn on IMAP in Zoho Mail settings; use an App password if you have 2FA."),
    "spacemail": dict(name="Spaceship Spacemail", imap="mail.spacemail.com", imap_port=993, smtp="mail.spacemail.com", smtp_port=465, smtp_security="ssl",
                      domains=[], help="Use the full email address and its normal mailbox password."),
    "godaddy": dict(name="GoDaddy email", imap="imap.secureserver.net", imap_port=993, smtp="smtpout.secureserver.net", smtp_port=465, smtp_security="ssl",
                    domains=[], help="Use the full email address and its mailbox password."),
    "titan": dict(name="Titan email", imap="imap.titan.email", imap_port=993, smtp="smtp.titan.email", smtp_port=465, smtp_security="ssl",
                  domains=[], help="Use the full email address and its mailbox password."),
    "privateemail": dict(name="Namecheap Private Email", imap="mail.privateemail.com", imap_port=993, smtp="mail.privateemail.com", smtp_port=465, smtp_security="ssl",
                         domains=[], help="Use the full email address and its mailbox password."),
    "other": dict(name="Other (company or own domain)", imap="", imap_port=993, smtp="", smtp_port=465, smtp_security="ssl", domains=[],
                  help="Ask your email provider for the IMAP and SMTP server names. Most company mail uses mail.yourdomain.com."),
}

EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']{2,}$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def detect(address: str) -> str:
    dom = (address or "").rsplit("@", 1)[-1].lower()
    for key, p in PROVIDERS.items():
        if dom in p["domains"]:
            return key
    return "other"


def providers_view() -> list[dict]:
    return [dict(key=k, name=v["name"], imap=v["imap"], imap_port=v["imap_port"], smtp=v["smtp"], smtp_port=v["smtp_port"],
                 smtp_security=v["smtp_security"], help=v["help"]) for k, v in PROVIDERS.items()]


# ------------------------------------------------------------------ finding the right servers for ANY address

# who hosts a domain's mail, read from its MX record
MX_HOSTS = (("google.com", "gmail"), ("googlemail.com", "gmail"), ("outlook.com", "outlook"), ("protection.outlook.com", "outlook"),
            ("spacemail.com", "spacemail"), ("privateemail.com", "privateemail"), ("secureserver.net", "godaddy"),
            ("titan.email", "titan"), ("yahoodns.net", "yahoo"), ("zoho.com", "zoho"), ("zohomail.com", "zoho"), ("icloud.com", "icloud"))


def _mx(domain: str) -> list[str]:
    """MX host names for a domain, over HTTPS DNS (needs no extra library). [] when it cannot be looked up."""
    try:
        import httpx
        r = httpx.get("https://cloudflare-dns.com/dns-query", params={"name": domain, "type": "MX"}, headers={"accept": "application/dns-json"}, timeout=5)
        return [a["data"].split()[-1].rstrip(".").lower() for a in r.json().get("Answer", []) if a.get("type") == 15]
    except Exception:  # noqa: BLE001
        return []


def _ispdb(domain: str) -> dict | None:
    """Mozilla's public list of mail server settings (what Thunderbird uses)."""
    try:
        import httpx
        from xml.etree import ElementTree as ET
        r = httpx.get(f"https://autoconfig.thunderbird.net/v1.1/{domain}", timeout=5)
        if r.status_code != 200:
            return None
        root = ET.fromstring(r.text)
        inc = next((e for e in root.iter("incomingServer") if e.get("type") == "imap"), None)
        out = next((e for e in root.iter("outgoingServer") if e.get("type") == "smtp"), None)
        if inc is None or out is None:
            return None
        g = lambda e, k: (e.findtext(k) or "").strip()  # noqa: E731
        return dict(imap=g(inc, "hostname"), imap_port=int(g(inc, "port") or 993), smtp=g(out, "hostname"), smtp_port=int(g(out, "port") or 465),
                    smtp_security="ssl" if g(out, "socketType").upper() == "SSL" else "starttls")
    except Exception:  # noqa: BLE001
        return None


def _open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def discover(address: str) -> dict:
    """Best guess of the mail servers for an address. Always returns something the person can edit."""
    addr = (address or "").strip().lower()
    dom = addr.rsplit("@", 1)[-1]
    if "@" not in addr or "." not in dom:
        return dict(provider="other", found=False)
    key = detect(addr)
    if key != "other":
        return dict(provider=key, found=True, source="known", **{k: PROVIDERS[key][k] for k in ("imap", "imap_port", "smtp", "smtp_port", "smtp_security")})
    for host in _mx(dom):
        for suffix, k in MX_HOSTS:
            if host == suffix or host.endswith("." + suffix):
                p = PROVIDERS[k]
                note = {"gmail": "This domain uses Google Workspace.", "outlook": "This domain uses Microsoft 365."}.get(k, f"This domain's email is hosted by {p['name']}.")
                return dict(provider=k, found=True, source="mx", note=note, **{x: p[x] for x in ("imap", "imap_port", "smtp", "smtp_port", "smtp_security")})
    found = _ispdb(dom)
    if found:
        return dict(provider="other", found=True, source="list", **found)
    for imap_h in (f"mail.{dom}", f"imap.{dom}", dom):
        if _open(imap_h, 993):
            for smtp_h, port, sec in ((f"smtp.{dom}", 465, "ssl"), (imap_h, 465, "ssl"), (f"smtp.{dom}", 587, "starttls"), (imap_h, 587, "starttls")):
                if _open(smtp_h, port):
                    return dict(provider="other", found=True, source="guess", note="These server names are a guess. If sign-in fails, ask your email provider.",
                                imap=imap_h, imap_port=993, smtp=smtp_h, smtp_port=port, smtp_security=sec)
    return dict(provider="other", found=False, note="Could not find the mail servers for this domain. Ask your email provider for the IMAP and SMTP names.")


# ------------------------------------------------------------------ password protection

_key_lock = threading.Lock()


def _key() -> bytes:
    from cryptography.fernet import Fernet
    root = Path(os.environ.get("SC_DATA_DIR") or Path.home())
    root.mkdir(parents=True, exist_ok=True)
    f = root / "mail.key"
    with _key_lock:
        if not f.exists():
            f.write_bytes(Fernet.generate_key())
            try:
                f.chmod(0o600)
            except OSError:
                pass
        return f.read_bytes().strip()


def lock(secret: str) -> str:
    from cryptography.fernet import Fernet
    return Fernet(_key()).encrypt(secret.encode("utf-8")).decode("ascii")


def unlock(token: str) -> str:
    from cryptography.fernet import Fernet, InvalidToken
    try:
        return Fernet(_key()).decrypt((token or "").encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        raise ValueError("This mailbox password cannot be read on this computer. Remove the account and add it again.") from None


def _need_mail_libs() -> None:
    try:
        import imaplib, smtplib  # noqa: F401,E401
        from email import policy  # noqa: F401
    except ImportError:
        raise ValueError("Email needs the latest Apricot One installer. Please install the newest SupplyChain-Setup.exe from apricotdigital.xyz.") from None


# ------------------------------------------------------------------ errors people can understand

APP_PW_HELP = {
    "gmail": "Gmail did not accept this password. Use the 16-letter App password from myaccount.google.com/apppasswords, not your normal password.",
    "yahoo": "Yahoo did not accept this password. Yahoo needs an App password: Yahoo Account security > Generate app password.",
    "icloud": "iCloud did not accept this password. iCloud needs an app-specific password from appleid.apple.com > Sign-In and Security.",
    "outlook": "Microsoft did not accept this password. If you use two-step verification, create an App password in your Microsoft account security page. Some work accounts switch off password sign-in: ask your administrator to allow IMAP.",
}


def friendly(e: Exception, provider: str = "") -> str:
    t = str(e)
    low = t.lower()
    if isinstance(e, (socket.timeout, TimeoutError)) or "timed out" in low:
        return "The mail server did not answer in time. Check your internet and the server name, then try again."
    if isinstance(e, socket.gaierror) or "name or service not known" in low or "getaddrinfo" in low or "nodename nor servname" in low:
        return "Cannot find that mail server. Check the server name and your internet connection."
    if "application-specific password" in low or "app password" in low or "app-specific" in low or "support.google.com/accounts/answer/185833" in low:
        return APP_PW_HELP.get(provider) or APP_PW_HELP["gmail"]
    if "imap" in low and ("not enabled" in low or "disabled" in low or "access is" in low):
        return "Email access (IMAP) is switched off for this mailbox. Turn on IMAP in your email settings, then try again."
    if "web login required" in low or "webalert" in low or "less secure" in low or "basicauthblocked" in low or "basic authentication" in low:
        return APP_PW_HELP.get(provider) or "This provider blocked the sign-in. Open the mailbox once in your browser to approve it, or use an App password."
    if "too many" in low and ("login" in low or "connection" in low or "attempt" in low):
        return "The mail server says there were too many sign-in attempts. Wait a few minutes and try again."
    if "authenticationfailed" in low or "auth" in low and ("fail" in low or "invalid" in low or "535" in low or "534" in low) or "invalid credentials" in low or "login failed" in low or "[auth" in low:
        return APP_PW_HELP.get(provider) or "The mail server refused the sign-in. Check the address and password (some providers need an App password instead of your normal password)."
    if "ssl" in low or "certificate" in low:
        return "Could not make a secure connection. Check the server name and port."
    if "connection refused" in low or "connectionrefused" in low:
        return "The mail server refused the connection. Check the port number."
    if "network is unreachable" in low or "no route" in low:
        return "No internet connection. Check your connection and try again."
    clean = re.sub(r"^b['\"]|['\"]$", "", t).strip()
    return "Could not reach the mailbox. " + clean[:140] + " (Ask your email provider if this keeps happening.)"


# ------------------------------------------------------------------ connections

_store_getter = None


def set_store_getter(fn) -> None:
    global _store_getter
    _store_getter = fn


def _oauth_string(acct: dict) -> str:
    from . import mailoauth
    token = mailoauth.access_token(acct, _store_getter)
    return f"user={acct['username'] or acct['address']}\x01auth=Bearer {token}\x01\x01"


def _imap(acct: dict):
    import imaplib
    cls = imaplib.IMAP4_SSL if acct.get("imap_ssl", True) else imaplib.IMAP4
    box = cls(acct["imap_host"], int(acct["imap_port"] or 993), timeout=TIMEOUT)
    if (acct.get("auth") or "password").startswith("oauth"):
        box.authenticate("XOAUTH2", lambda _x: _oauth_string(acct).encode())
    else:
        box.login(acct["username"] or acct["address"], unlock(acct["secret"]))
    return box


def _smtp(acct: dict):
    import smtplib
    host, port = acct["smtp_host"], int(acct["smtp_port"] or 465)
    if (acct.get("smtp_security") or "ssl") == "ssl":
        s = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT)
    else:
        s = smtplib.SMTP(host, port, timeout=TIMEOUT)
        s.ehlo()
        s.starttls()
        s.ehlo()
    if (acct.get("auth") or "password").startswith("oauth"):
        s.auth("XOAUTH2", lambda _c=None: _oauth_string(acct), initial_response_ok=True)
    else:
        s.login(acct["username"] or acct["address"], unlock(acct["secret"]))
    return s


def test_connection(acct: dict) -> None:
    """Raises ValueError with a plain message when the account cannot be used."""
    _need_mail_libs()
    try:
        box = _imap(acct)
        box.logout()
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError(friendly(e, acct.get("provider", ""))) from None
    try:
        s = _smtp(acct)
        s.quit()
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError("Sending mail: " + friendly(e, acct.get("provider", ""))) from None


# ------------------------------------------------------------------ reading a message safely

class _Clean(HTMLParser):
    """Keeps harmless formatting only. No scripts, forms, frames or event handlers; remote images are swapped out
    (they would tell the sender you opened the mail) unless the person chose to show them."""
    OK = {"a", "b", "i", "u", "em", "strong", "p", "br", "div", "span", "ul", "ol", "li", "table", "thead", "tbody", "tr", "td", "th",
          "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "code", "hr", "img", "font", "center", "small", "big", "sub", "sup"}
    SKIP = {"script", "style", "iframe", "object", "embed", "form", "head", "title", "svg", "math", "link", "meta", "base", "noscript"}
    ATTR = {"href", "src", "alt", "title", "colspan", "rowspan", "align", "width", "height", "color", "bgcolor", "border", "cellpadding", "cellspacing", "face", "size", "valign"}

    def __init__(self, images: bool):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.images = images
        self.blocked = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip or tag not in self.OK:
            return
        keep = []
        for k, v in attrs:
            v = (v or "").strip()
            if k not in self.ATTR:
                continue
            if k == "href":
                if not re.match(r"^(https?:|mailto:)", v, re.I):
                    continue
                keep.append(' href="%s" target="_blank" rel="noopener noreferrer"' % v.replace('"', "&quot;"))
                continue
            if k == "src":
                if v.lower().startswith("data:image/") and len(v) < 400_000:
                    keep.append(' src="%s"' % v.replace('"', "&quot;"))
                elif self.images and re.match(r"^https?:", v, re.I):
                    keep.append(' src="%s"' % v.replace('"', "&quot;"))
                else:
                    self.blocked += 1
                continue
            keep.append(' %s="%s"' % (k, v.replace('"', "&quot;")[:300]))
        self.out.append("<%s%s>" % (tag, "".join(keep)))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if not self.skip and tag in self.OK and tag not in ("br", "hr", "img"):
            self.out.append("</%s>" % tag)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def clean_html(html: str, images: bool = False) -> tuple[str, int]:
    p = _Clean(images)
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001
        return "", 0
    return "".join(p.out), p.blocked


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3", "blockquote"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, d):
        if not self.skip:
            self.parts.append(d)


def html_to_text(html: str) -> str:
    p = _Text()
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001
        return re.sub(r"<[^>]+>", " ", html or "")
    t = "".join(p.parts)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", t)).strip()


def _iso(msg) -> str:
    from email.utils import parsedate_to_datetime
    try:
        d = parsedate_to_datetime(str(msg.get("Date") or ""))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return datetime.now(timezone.utc).isoformat()


def parse_message(raw: bytes) -> dict:
    """Raw email -> the fields we store."""
    from email import policy
    from email.parser import BytesParser
    from email.utils import getaddresses, parseaddr
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    name, addr = parseaddr(str(msg.get("From") or ""))
    to = ", ".join(a for _, a in getaddresses([str(msg.get("To") or "")]) if a)
    cc = ", ".join(a for _, a in getaddresses([str(msg.get("Cc") or "")]) if a)
    text, html = "", ""
    try:
        body = msg.get_body(preferencelist=("plain", "html"))
        if body is not None:
            content = body.get_content()
            if body.get_content_type() == "text/html":
                html = content
                text = html_to_text(content)
            else:
                text = content
        alt = msg.get_body(preferencelist=("html",))
        if alt is not None and not html:
            html = alt.get_content()
    except Exception:  # noqa: BLE001
        text = text or "(This message could not be shown.)"
    names, n = [], 0
    for part in msg.iter_attachments():
        fn = part.get_filename() or f"attachment-{n + 1}"
        names.append(str(fn)[:120])
        n += 1
    return dict(
        message_id=str(msg.get("Message-ID") or "")[:300],
        subject=str(msg.get("Subject") or "(no subject)")[:300],
        from_name=str(name or "")[:150], from_addr=str(addr or "")[:200].lower(),
        to_addr=to[:500], cc=cc[:500], sent_at=_iso(msg),
        snippet=re.sub(r"\s+", " ", text)[:180],
        body_text=text[:200_000], body_html=html[:600_000],
        has_attach=bool(names), attach_names="\n".join(names[:20]),
        reply_to=parseaddr(str(msg.get("Reply-To") or ""))[1][:200].lower(),
        refs=str(msg.get("References") or "")[:600],
    )


# ------------------------------------------------------------------ refresh (IMAP -> local copy)

def _uid_list(box, folder: str) -> list[bytes]:
    typ, _ = box.select(folder, readonly=True)
    if typ != "OK":
        return []
    typ, data = box.uid("SEARCH", None, "ALL")
    return data[0].split() if typ == "OK" and data and data[0] else []


def refresh_account(store, acct: dict) -> dict:
    """Fetch the newest mail for one account. Returns dict(new=N). Errors are saved on the account, not raised."""
    now = datetime.now(timezone.utc).isoformat()
    try:
        _need_mail_libs()
        box = _imap(acct)
    except Exception as e:  # noqa: BLE001
        msg = str(e) if isinstance(e, ValueError) else friendly(e, acct.get("provider", ""))
        store.update("mail_accounts", acct["id"], dict(last_error=msg[:300], last_sync=now))
        return dict(new=0, error=msg)
    new = 0
    try:
        have = {(m["folder"], m["uid"]) for m in store.select("mail_messages", {"account_id": acct["id"]})}
        for folder_key, imap_name in (("INBOX", "INBOX"),):
            uids = _uid_list(box, imap_name)
            fetch = [u for u in uids[-FETCH_LIMIT:] if (folder_key, u.decode()) not in have]
            for u in reversed(fetch):
                typ, data = box.uid("FETCH", u, "(FLAGS RFC822.SIZE)")
                size, flags = 0, ""
                if typ == "OK" and data and data[0]:
                    meta = data[0].decode("utf-8", "ignore") if isinstance(data[0], bytes) else str(data[0])
                    m = re.search(r"RFC822\.SIZE (\d+)", meta)
                    size = int(m.group(1)) if m else 0
                    flags = meta
                if size > MAX_MSG_BYTES:
                    typ, data = box.uid("FETCH", u, "(BODY.PEEK[HEADER])")
                else:
                    typ, data = box.uid("FETCH", u, "(BODY.PEEK[])")
                raw = b""
                if typ == "OK" and data:
                    for part in data:
                        if isinstance(part, tuple):
                            raw = part[1]
                            break
                if not raw:
                    continue
                row = parse_message(raw)
                if size > MAX_MSG_BYTES:
                    row["body_text"] = "(This message is very large. Open it in your normal email app.)"
                row.update(business_id=acct["business_id"], account_id=acct["id"], user_id=acct["user_id"], folder=folder_key, uid=u.decode(),
                           is_read="\\Seen" in flags, is_starred="\\Flagged" in flags, hidden=False, created_at=now)
                store.insert("mail_messages", row)
                new += 1
        store.update("mail_accounts", acct["id"], dict(last_error="", last_sync=now))
    except Exception as e:  # noqa: BLE001
        msg = friendly(e, acct.get("provider", ""))
        store.update("mail_accounts", acct["id"], dict(last_error=msg[:300], last_sync=now))
        return dict(new=new, error=msg)
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass
    return dict(new=new)


def mark_on_server(acct: dict, uid: str, flag: str, on: bool) -> None:
    """Best effort: keep Seen / Flagged in step with the real mailbox. Never raises."""
    try:
        box = _imap(acct)
        try:
            typ, _ = box.select("INBOX")
            if typ == "OK":
                box.uid("STORE", uid, "+FLAGS" if on else "-FLAGS", f"({flag})")
        finally:
            box.logout()
    except Exception:  # noqa: BLE001
        pass


def fetch_attachment(acct: dict, uid: str, index: int) -> tuple[str, str, bytes]:
    from email import policy
    from email.parser import BytesParser
    box = _imap(acct)
    try:
        typ, _ = box.select("INBOX", readonly=True)
        typ, data = box.uid("FETCH", uid, "(BODY.PEEK[])")
        raw = next((p[1] for p in data or [] if isinstance(p, tuple)), b"")
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    parts = list(msg.iter_attachments())
    if index < 0 or index >= len(parts):
        raise ValueError("That attachment is no longer there.")
    p = parts[index]
    return str(p.get_filename() or "attachment"), p.get_content_type(), p.get_payload(decode=True) or b""


# ------------------------------------------------------------------ sending

def send_message(acct: dict, to: list[str], cc: list[str], subject: str, body: str, attachments: list[dict] | None = None,
                 in_reply_to: str = "", references: str = "") -> str:
    from email.message import EmailMessage
    from email.utils import formataddr, make_msgid
    _need_mail_libs()
    m = EmailMessage()
    m["From"] = formataddr((acct.get("label") or "", acct["address"])) if acct.get("label") else acct["address"]
    m["To"] = ", ".join(to)
    if cc:
        m["Cc"] = ", ".join(cc)
    m["Subject"] = subject
    mid = make_msgid(domain=acct["address"].rsplit("@", 1)[-1])
    m["Message-ID"] = mid
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
        m["References"] = (references + " " + in_reply_to).strip()[-900:]
    m.set_content(body or "")
    total = len(body or "")
    for a in attachments or []:
        try:
            data = base64.b64decode(a.get("data", ""), validate=False)
        except Exception:  # noqa: BLE001
            raise ValueError("An attachment could not be read.") from None
        total += len(data)
        if total > MAX_SEND_BYTES:
            raise ValueError("The attachments are too big (18 MB maximum in total).")
        ctype = (a.get("type") or "application/octet-stream").split("/", 1)
        if len(ctype) != 2:
            ctype = ["application", "octet-stream"]
        m.add_attachment(data, maintype=ctype[0], subtype=ctype[1], filename=str(a.get("name") or "file")[:120])
    try:
        s = _smtp(acct)
        try:
            s.send_message(m, to_addrs=list(dict.fromkeys(to + cc)))
        finally:
            try:
                s.quit()
            except Exception:  # noqa: BLE001
                pass
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError("Could not send: " + friendly(e, acct.get("provider", ""))) from None
    return mid


def split_addresses(text: str) -> list[str]:
    out = [a.strip() for a in re.split(r"[,;\s]+", text or "") if a.strip()]
    bad = [a for a in out if not EMAIL_RE.match(a)]
    if bad:
        raise ValueError(f"'{bad[0]}' is not a valid email address.")
    return list(dict.fromkeys(out))


# ------------------------------------------------------------------ view helpers

def account_view(a: dict, unread: int = 0) -> dict:
    return dict(id=a["id"], address=a["address"], label=a.get("label") or "", provider=a.get("provider") or "other", sign_in=a.get("auth") or "password", active=a.get("active", True),
                last_sync=a.get("last_sync"), last_error=a.get("last_error") or "", unread=unread)


def message_view(m: dict, full: bool = False, images: bool = False) -> dict:
    out = dict(id=m["id"], account_id=m["account_id"], folder=m["folder"], subject=m["subject"], from_name=m["from_name"], from_addr=m["from_addr"],
               to_addr=m["to_addr"], sent_at=m["sent_at"], snippet=m["snippet"], is_read=bool(m["is_read"]), is_starred=bool(m["is_starred"]),
               has_attach=bool(m["has_attach"]))
    if full:
        html, blocked = clean_html(m.get("body_html") or "", images)
        out.update(cc=m["cc"], body_text=m["body_text"], body_html=html, blocked_images=blocked,
                   attachments=[n for n in (m.get("attach_names") or "").split("\n") if n], reply_to=m.get("reply_to") or "")
    return out


# ------------------------------------------------------------------ background refresh

def start_background(store_getter, every_minutes: float = 5) -> None:
    def loop():
        time.sleep(45)
        while True:
            try:
                s = store_getter()
                for a in s.select("mail_accounts", {}):
                    if a.get("active", True):
                        refresh_account(s, a)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(every_minutes * 60)
    threading.Thread(target=loop, daemon=True, name="mail-refresh").start()


def new_id() -> str:
    return secrets.token_hex(8)

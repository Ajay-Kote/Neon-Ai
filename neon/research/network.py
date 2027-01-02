"""Single direct anonymous HTTPS fetch to a validated, pinned public IPv4 address."""
from datetime import datetime, timezone
from email.message import Message
from email.utils import parsedate_to_datetime
import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
from urllib.parse import urlsplit

from .contracts import MAX_BODY, Observation, ResearchError, canonical_url, utc_stamp
from .document import extract

_SPECIAL = tuple(ipaddress.ip_network(x) for x in ("192.0.0.0/24", "192.88.99.0/24"))


def public_ipv4(host, resolver=None):
    try:
        records = (resolver or socket.getaddrinfo)(host, 443, socket.AF_INET,
                                                   socket.SOCK_STREAM, socket.IPPROTO_TCP)
        if not 1 <= len(records) <= 16:
            raise ValueError()
        addresses = []
        for family, kind, proto, _, address in records:
            if (family, kind, proto) != (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP):
                raise ValueError()
            if len(address) != 2 or address[1] != 443:
                raise ValueError()
            ip = ipaddress.IPv4Address(address[0])
            if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_private or
                    ip.is_unspecified or ip.is_loopback or ip.is_link_local or
                    any(ip in prefix for prefix in _SPECIAL)):
                raise ValueError()
            addresses.append(str(ip))
        return addresses[0]
    except (OSError, ValueError, TypeError, IndexError):
        raise ResearchError("dns") from None


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, ip):
        super().__init__(host, port=443, timeout=5, context=ssl.create_default_context())
        self.ip = ip

    def connect(self):
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        try:
            raw.settimeout(self.timeout)
            raw.connect((self.ip, 443))
            if raw.getpeername()[0] != self.ip:
                raise OSError("peer mismatch")
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def _one(response, name):
    values = response.headers.get_all(name, [])
    if len(values) > 1:
        raise ResearchError("response")
    return values[0] if values else None


def observe_response(response, url):
    if 300 <= response.status < 400:
        raise ResearchError("redirect")
    if response.status != 200:
        raise ResearchError("response")
    kind = _one(response, "Content-Type")
    if not kind or kind.split(";", 1)[0].strip().lower() not in {"text/html", "text/plain"}:
        raise ResearchError("response")
    header = Message()
    header["Content-Type"] = kind
    mime = header.get_content_type()
    charset = header.get_content_charset("utf-8")
    if mime not in {"text/html", "text/plain"} or charset not in {"utf-8", "us-ascii", "ascii"}:
        raise ResearchError("response")
    encoding = _one(response, "Content-Encoding")
    if encoding is not None and encoding.strip().lower() != "identity":
        raise ResearchError("response")
    disposition = _one(response, "Content-Disposition")
    if disposition is not None and disposition.strip().lower() != "inline":
        raise ResearchError("response")
    length = _one(response, "Content-Length")
    transfer = _one(response, "Transfer-Encoding")
    if transfer is not None and (transfer.strip().lower() != "chunked" or length is not None):
        raise ResearchError("response")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,12}", length):
            raise ResearchError("response")
        if int(length) > MAX_BODY:
            raise ResearchError("limit")
    raw = response.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        raise ResearchError("limit")
    if length is not None and len(raw) != int(length):
        raise ResearchError("response")
    try:
        decoded = raw.decode(charset, errors="strict")
    except UnicodeError:
        raise ResearchError("response") from None
    title, excerpts, truncated = extract(decoded, mime == "text/html")
    modified = _one(response, "Last-Modified")
    claimed_date = None
    if modified:
        try:
            date = parsedate_to_datetime(modified)
            if date.tzinfo is not None:
                claimed_date = utc_stamp(date)
        except (ValueError, TypeError, OverflowError):
            pass
    return Observation(url, utc_stamp(datetime.now(timezone.utc)), claimed_date, title, excerpts,
                       hashlib.sha256(raw).hexdigest(), truncated)


def fetch(url):
    url = canonical_url(url)
    parts = urlsplit(url)
    host = parts.hostname
    ip = public_ipv4(host)
    conn = None
    try:
        conn = PinnedHTTPS(host, ip)
        conn.request("GET", parts.path, headers={
            "Host": host, "Accept": "text/html,text/plain", "Accept-Encoding": "identity",
            "User-Agent": "NEON-Research/0.1", "Connection": "close",
        })
        return observe_response(conn.getresponse(), url)
    except (OSError, http.client.HTTPException, UnicodeError, ValueError):
        raise ResearchError("network") from None
    finally:
        if conn is not None:
            conn.close()

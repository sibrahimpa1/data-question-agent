"""Outgoing HTTPS to addresses other people type in. A webhook URL must be public HTTPS on the normal port. The name is
resolved at delivery time, every address it resolves to must be public, and the connection goes to the address that was
checked, so a name that changes its answer (DNS rebinding) can't reach the internal network. Redirects aren't followed."""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

MAX_REPLY = 4096


class Blocked(ValueError):
    """The URL points somewhere this service must not call."""


def public(ip):
    a = ipaddress.ip_address(ip.split("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_global and not a.is_multicast


def check_url(url):
    """Everything that can be said about a URL without looking its name up. Returns (host, port, path)."""
    if not isinstance(url, str) or len(url) > 500 or any(c <= " " or c == "\x7f" for c in url):
        raise Blocked("that isn't a URL")
    try:
        u = urlsplit(url)
        host, port = (u.hostname or "").rstrip("."), u.port or 443
    except ValueError:
        raise Blocked("that isn't a URL")
    if u.scheme != "https":
        raise Blocked("webhook URLs must use https")
    if u.username or u.password or "@" in u.netloc:
        raise Blocked("put no user name or password in the URL")
    if port != 443:
        raise Blocked("only the standard https port is allowed")
    try:
        ok = public(host)
    except ValueError:          # a name, not an address. Odd spellings of an address (0x7f.1, 2130706433) are refused here
        last = host.rsplit(".", 1)[-1]
        ok = "." in host and not last.isdigit() and not last.startswith("0x") and last not in ("local", "localhost", "internal")
    if not ok:
        raise Blocked("that address isn't on the public internet")
    return host, port, (u.path or "/") + ("?" + u.query if u.query else "")


def resolve(host, port, lookup=socket.getaddrinfo):
    ips = [r[4][0] for r in lookup(host, port, type=socket.SOCK_STREAM)]
    if not ips or not all(public(ip) for ip in ips):
        raise Blocked("that name points inside a private network")
    return ips[0]


class _Pinned(http.client.HTTPSConnection):
    """Connects to one address but still checks the certificate against the name."""

    def __init__(self, host, ip, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):  # pragma: no cover - needs the network
        self.sock = self._context.wrap_socket(socket.create_connection((self._ip, self.port), self.timeout), server_hostname=self.host)


def post(url, body, headers, timeout=10, lookup=socket.getaddrinfo, connect=_Pinned):
    host, port, path = check_url(url)
    con = connect(host, resolve(host, port, lookup), port, timeout)
    try:
        con.request("POST", path, body=body, headers=dict(headers, **{"Content-Type": "application/json"}))
        r = con.getresponse()
        r.read(MAX_REPLY)
        if not 200 <= r.status < 300:           # a redirect counts as a failure
            raise ConnectionError(f"{host} answered {r.status}")
        return {"status": r.status}
    finally:
        con.close()

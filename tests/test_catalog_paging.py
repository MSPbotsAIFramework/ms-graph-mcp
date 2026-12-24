import base64
import json
import time

import pytest

from graph_mcp.catalog import paging
from graph_mcp.catalog.paging import (
    CursorError, Guard, make_cursor, read_cursor, token_fingerprint,
)

BASE = "https://graph.microsoft.com/v1.0"
LINK = BASE + "/users?$top=10&$skiptoken=abc"
FP = token_fingerprint("tok-a")


def mk(link=LINK, base=BASE, fp=FP):
    return make_cursor(link, base_url=base, operation_id="op1", token_fingerprint=fp)


def rd(c, base=BASE, fp=FP):
    return read_cursor(c, base_url=base, token_fingerprint=fp)


def test_round_trip_and_opaque():
    c = mk()
    assert rd(c) == (LINK, "op1")
    assert "graph.microsoft" not in c and "/" not in c and "+" not in c


def test_tamper():
    c = mk()
    head, tail = c.split(".")
    evil = base64.urlsafe_b64encode(
        json.dumps({"v": 1, "u": "https://x.com/v1.0/a", "o": "op1", "f": FP,
                    "t": int(time.time())}).encode()).decode().rstrip("=")
    for bad in (evil + "." + tail, head + "." + "A" * len(tail), head, "", "x.y", c + "x"):
        with pytest.raises(CursorError):
            rd(bad)


def test_other_token():
    with pytest.raises(CursorError):
        rd(mk(), fp=token_fingerprint("tok-b"))


@pytest.mark.parametrize("link", [
    "https://graph.microsoft.com.evil.com/v1.0/users",
    "https://evil.com/v1.0/users",
    "https://graph.microsoft.com@evil.com/v1.0/users",
    "https://user:pw@graph.microsoft.com/v1.0/users",
    "https://graph.microsoft.com:8443/v1.0/users",
    "https://graph.microsoft.com:444/v1.0/users",
    "http://graph.microsoft.com/v1.0/users",
    "https://graph.microsoft.com/beta/users",
    "https://graph.microsoft.com/v1.0evil/users",
    "https://graph.microsoft.com/v1.0/../beta/users",
    "https://graph.microsoft.com/v1.0/%2e%2e/beta/users",
    "https://graph.microsoft.com/users",
    "https://graph.microsoft.com\\@evil.com/v1.0/users",
    "/v1.0/users",
    "",
])
def test_bad_links_refused_both_ways(link):
    assert mk(link) is None


def test_explicit_default_port_ok_and_case():
    link = "https://GRAPH.microsoft.com:443/v1.0/users"
    assert rd(mk(link))[0] == link


def test_forged_bad_url_rejected_on_read(monkeypatch):
    c = mk()
    with pytest.raises(CursorError):
        rd(c, base="https://graph.microsoft.com/beta")
    with pytest.raises(CursorError):
        rd(c, base="https://graph.microsoft.us/v1.0")


def test_http_only_if_base_http():
    b = "http://127.0.0.1:9999/v1.0"
    l = b + "/users"
    assert rd(mk(l, b), b) == (l, "op1")
    assert mk("http://127.0.0.1:9999/v1.0/users", BASE) is None
    assert mk("http://127.0.0.1:1/v1.0/users", b) is None


def test_long_link():
    assert mk(BASE + "/users?x=" + "a" * 4100) is None
    assert mk(BASE + "/users?x=" + "a" * 3000) is not None


def test_expiry(monkeypatch):
    c = mk()
    now = time.time()
    monkeypatch.setattr(paging.time, "time", lambda: now + 3500)
    rd(c)
    monkeypatch.setattr(paging.time, "time", lambda: now + 3700)
    with pytest.raises(CursorError, match="expired"):
        rd(c)


@pytest.mark.parametrize("base", [
    "https://graph.microsoft.us/v1.0",
    "https://dod-graph.microsoft.us/v1.0",
    "https://microsoftgraph.chinacloudapi.cn/v1.0",
    "https://graph.microsoft.com/v1.0/",
])
def test_sovereign(base):
    link = base.rstrip("/") + "/users?$skiptoken=1"
    assert rd(mk(link, base), base) == (link, "op1")
    assert (mk(LINK, base) is None) == (not base.startswith(BASE))


def test_fingerprint():
    def jwt(claims):
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
        return f"{b({'alg': 'none'})}.{b(claims)}.sig"
    a = jwt({"tid": "t1", "oid": "o1", "exp": 1})
    assert token_fingerprint(a) == token_fingerprint(jwt({"tid": "t1", "oid": "o1", "exp": 2}))
    assert token_fingerprint(a) != token_fingerprint(jwt({"tid": "t1", "oid": "o2"}))
    assert token_fingerprint("opaque") != token_fingerprint("opaque2")
    assert "opaque" not in token_fingerprint("opaque") and len(token_fingerprint(a)) == 16


def test_guard():
    g = Guard()
    assert not g.seen(BASE + "/groups/delta?$deltatoken=1")
    assert not g.seen(BASE + "/groups/delta?$skiptoken=2")
    assert g.seen(BASE + "/groups/delta?$skiptoken=2")
    assert Guard(max_tracked=1).seen("a") is False


def test_cursor_carries_seen_hashes_and_guard_uses_them():
    g = paging.PageLoopGuard()
    assert not g.seen(LINK + "1") and not g.seen(LINK + "2")
    cur = make_cursor(LINK, base_url=BASE, operation_id="op1", token_fingerprint=FP, seen=g.hashes())
    url, op, seen = paging.read_cursor_full(cur, base_url=BASE, token_fingerprint=FP)
    assert (url, op) == (LINK, "op1") and seen == g.hashes()
    assert read_cursor(cur, base_url=BASE, token_fingerprint=FP) == (LINK, "op1")
    g2 = paging.PageLoopGuard(seen=seen)
    assert g2.seen(LINK + "1") and not g2.seen(LINK + "3")
    assert mk() and paging.read_cursor_full(mk(), base_url=BASE, token_fingerprint=FP)[2] == []

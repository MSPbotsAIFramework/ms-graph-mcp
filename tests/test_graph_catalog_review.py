"""Review fixes: withheld navigation refusal, paging, error redaction, text bodies, wording."""

import base64
import json
import logging

import httpx

from graph_mcp.catalog import executor, paging, withheld
from graph_mcp.catalog import get as get_catalog
from graph_mcp.tools import graph_catalog as gc

from test_graph_catalog_tools import (  # noqa: F401
    BASE, DELEGATED, call, client, err, fake, _page,
)


def test_ops_under_withheld_nav_refused(call, fake):
    for op, pp in (("users.ListExtensions", {}), ("users.extensions.GetCount-4b1c", {}),
                   ("users.GetExtensions", {"extension-id": "e1"})):
        res = call("graph_users_read", {"operation_id": op, "path_params": {"user-id": "u1", **pp}})
        assert err(res)["code"] == "invalid_argument" and "property not permitted" in err(res)["message"]
    assert fake.calls == []


def test_nav_refusal_does_not_cover_writes_or_secret_ops():
    cat = get_catalog()
    assert not gc._under_withheld_nav(cat.get("users.CreateExtensions"))
    assert not gc._under_withheld_nav(cat.get("users.DeleteExtensions"))
    assert not gc._under_withheld_nav(cat.get("users.authentication.CreateTemporaryAccessPassMethods"))
    assert not gc._under_withheld_nav(cat.get("directory.GetDeviceLocalCredentials"))
    assert gc._under_withheld_nav(cat.get("users.ListExtensions"))


def test_every_get_under_withheld_nav_is_refused_or_secret():
    for op in get_catalog().ops.values():
        if op.method == "GET" and not op.secret and any(
                s.lower() in withheld.WITHHELD_NAV for s in op.path.split("/") if s and not s.startswith("{")):
            assert gc._under_withheld_nav(op), op.id


def test_cursor_not_issued_from_raw_link_when_rows_dropped(call, fake):
    rows = [{"id": "1"}, {"@odata.type": "#microsoft.graph.passwordCredential", "id": "x"}]
    fake.handler = lambda r: httpx.Response(200, json={"value": rows, "@odata.nextLink": f"{BASE}/users?$skiptoken=a"})
    res = call("graph_users_read", {"operation_id": "users.user.ListUser"})
    assert [r["id"] for r in res["value"]] == ["1"] and "cursor" not in res


def test_max_items_cut_text(call, fake):
    fake.handler = lambda r: httpx.Response(200, json=_page(30))
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "max_items": 10})
    assert "rows 11.. were not returned" in res["note"] and "max 999" in res["note"]
    fake.handler = lambda r: httpx.Response(200, json=_page(1))
    call("graph_users_read", {"operation_id": "users.user.ListUser", "max_items": 7})
    assert fake.calls[-1].url.params["$top"] == "7"
    call("graph_users_read", {"operation_id": "users.user.ListUser", "max_items": 5000})
    assert fake.calls[-1].url.params["$top"] == "999"


def test_error_does_not_echo_submitted_values(call, fake):
    pw = "Sup3r-Secret-Pw!"
    fake.handler = lambda r: httpx.Response(400, json={"error": {"code": "Bad", "message": f"invalid value {pw} for x; filter {pw}"}})
    res = call("graph_users_write", {"operation_id": "users.CreateUser", "body": {"passwordProfile": {"password": pw}}}) \
        if "users.CreateUser" in get_catalog().ops else None
    if res is not None:
        assert pw not in json.dumps(res)
    res = call("graph_applications_read_restricted",
               {"operation_id": "applications.application.addPassword", "path_params": {"application-id": "app-1234"},
                "body": {"passwordCredential": {"displayName": pw}}})
    assert pw not in json.dumps(res) and err(res)
    assert fake.calls and "[redacted]" in err(res)["message"]


def test_redact_helpers():
    vals = executor.collect_strings(body={"a": "abcd1234", "b": ["xy", {"c": "longer value"}]},
                                    params={"$filter": "name eq 'It''s mine'"})
    got = {e.value for e in vals}
    assert "abcd1234" in got and "xy" not in got and "longer value" in got and "It's mine" in got
    assert executor.redact("got ABCD1234 and abcd%31234", vals) == "got [redacted] and abcd%31234"
    assert "[redacted]" in executor.redact("x longer%20value y", vals)


def test_httpx_loggers_quiet():
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_read_next_sends_consistency_level(call, fake):
    fp = paging.token_fingerprint(DELEGATED)
    for q, expect in (("$count=true&$skiptoken=a", True), ("$search=%22a%22&$skiptoken=a", True),
                      ("$filter=startswith(displayName,'a')&$skiptoken=a", False),
                      ("$filter=id%20ne%20'x'&$skiptoken=a", True)):
        cur = paging.make_cursor(f"{BASE}/users?{q}", base_url=BASE, operation_id="users.user.ListUser", token_fingerprint=fp)
        fake.handler = lambda r: httpx.Response(200, json=_page(1))
        call("graph_read_next", {"cursor": cur})
        assert (fake.calls[-1].headers.get("ConsistencyLevel") == "eventual") is expect, q


def test_loop_a_b_a_caught_across_pages(call, fake):
    A, B = f"{BASE}/users?$skiptoken=A", f"{BASE}/users?$skiptoken=B"
    links = {"None": A, "A": B, "B": A}
    fake.handler = lambda r: httpx.Response(200, json=_page(1, links[r.url.params.get("$skiptoken", "None")]))
    res = call("graph_users_read", {"operation_id": "users.user.ListUser"})
    seen = []
    for _ in range(5):
        if "cursor" not in res:
            break
        seen.append(1)
        res = call("graph_read_next", {"cursor": res["cursor"]})
    assert "cursor" not in res and "repeats" in res["note"] and len(seen) == 2


def test_text_json_body_stripped(call, fake):
    import graph_mcp.catalog as c  # noqa: F401
    body = json.dumps({"id": "1", "password": "PW1234", "extensions": [1]})
    for ct in ("text/plain", "text/json", "application/octet-stream"):
        fake.handler = lambda r, ct=ct: httpx.Response(200, content=body.encode(), headers={"content-type": ct})
        res = call("graph_users_read", {"operation_id": "users.user.GetUser", "path_params": {"user-id": "u1"}})
        txt = json.dumps(res)
        assert "PW1234" not in txt and "extensions" not in txt and '\\"id\\":\\"1\\"' in txt, ct
    fake.handler = lambda r: httpx.Response(200, content=b"plain words {not json", headers={"content-type": "text/plain"})
    res = call("graph_users_read", {"operation_id": "users.user.GetUser", "path_params": {"user-id": "u1"}})
    assert res["text"] == "plain words {not json"


def test_describe_wording():
    sec = gc.describe_text(get_catalog().get("applications.application.addPassword"))
    assert sec.startswith("Returns a password / secret in plain text. Returns the")
    dele = gc.describe_text(get_catalog().get("users.DeleteActivities"))
    assert "recycle bin" in dele or "ecoverable" in dele
    for o in get_catalog().ops.values():
        if o.method == "DELETE" and o.risk:
            t = gc.describe_text(o)
            assert "permanent" not in t.replace(o.risk, "") and "Not recoverable unless" not in t, o.id
            break


def test_read_tool_text_on_query_actions():
    ops = get_catalog().by_tool("groups", "read")
    txt = gc.tool_description("groups", "read", ops)
    assert "read-only query actions" in txt and "may change state" not in txt
    assert gc.tool_annotations("read", ops).readOnlyHint is True
    d = gc.tool_description("users", "delete", get_catalog().by_tool("users", "delete"))
    assert "permanent" not in d.lower().replace("not recoverable", "")


def test_withheld_rows_note_has_no_count(call, fake):
    rows = [{"id": "1"}, {"@odata.type": "#microsoft.graph.passwordCredential", "id": "x"}]
    fake.handler = lambda r: httpx.Response(200, json={"value": rows, "@odata.count": 2,
                                                       "@odata.nextLink": f"{BASE}/users?$skiptoken=a"})
    res = call("graph_users_read", {"operation_id": "users.user.ListUser"})
    assert res["note"] == "some rows are withheld; paging is not available for this list"
    assert "@odata.count" not in res and "cursor" not in res


def test_text_json_with_bom_and_whitespace_stripped(call, fake):
    body = "\ufeff \r\n" + json.dumps({"id": "1", "password": "PW1234"})
    fake.handler = lambda r: httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/plain"})
    res = call("graph_users_read", {"operation_id": "users.user.GetUser", "path_params": {"user-id": "u1"}})
    assert "PW1234" not in json.dumps(res)
    out = gc._strip_file({"content_type": "text/plain", "base64": base64.b64encode(body.encode("utf-8")).decode()},
                         frozenset())
    assert "PW1234" not in out["text"]


def test_search_scope_checks_every_segment():
    from graph_mcp.catalog import query
    for bad in ('"owner/password:x"', '"a.password:x"', '"password/a:x"'):
        try:
            query._search(bad)
        except query.QueryRefused:
            continue
        raise AssertionError(bad)
    assert query._search('"displayName:abc"') == '"displayName:abc"'


def test_body_property_casing(call, fake):
    fake.handler = lambda r: httpx.Response(204)
    res = call("graph_mail_write", {"operation_id": "users.user.sendMail", "path_params": {"user-id": "u1"},
                                    "body": {"message": {"subject": "hi"}, "saveToSentItems": False}})
    assert "error" not in res, res
    sent = json.loads(fake.calls[-1].content)
    schema = get_catalog().schema(get_catalog().get("users.user.sendMail").body_schema)
    assert set(sent) == {k for k in schema["p"] if k.lower() in ("message", "savetosentitems")}
    res = call("graph_mail_write", {"operation_id": "users.user.sendMail", "path_params": {"user-id": "u1"},
                                    "body": {"message": {}, "Message": {}}})
    assert "more than once" in err(res)["message"]


def test_max_items_999_note_and_refusal(call, fake):
    fake.handler = lambda r: httpx.Response(200, json=_page(1200))
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "max_items": 999})
    assert "max_items" not in res["note"]
    n = len(fake.calls)
    for bad in (0, -3):
        res = call("graph_users_read", {"operation_id": "users.user.ListUser", "max_items": bad})
        assert "max_items must be at least 1" in err(res)["message"]
    assert len(fake.calls) == n

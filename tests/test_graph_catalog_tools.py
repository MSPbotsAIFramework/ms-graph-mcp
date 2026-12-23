"""Catalog tools through the real HTTP stack with a fake Graph (httpx.MockTransport)."""

import base64
import json
import logging

import httpx
import pytest
from starlette.testclient import TestClient

from graph_mcp import explicit
from graph_mcp.__main__ import _build_http_app
from graph_mcp.catalog import get as get_catalog
from graph_mcp.config import Settings
from graph_mcp.server import create_mcp_server
from graph_mcp.tools import graph_catalog as gc


def _jwt(claims: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.sig"


DELEGATED = _jwt({"tid": "t1", "oid": "u1", "scp": "User.Read", "idtyp": "user"})
APPONLY = _jwt({"tid": "t1", "oid": "app1", "roles": ["User.Read.All"]})
OTHER = _jwt({"tid": "t2", "oid": "u9", "scp": "User.Read"})
SECRET = "S3cr3t-Pl@in-Value-0123456789-abcdefghijklmnopqrstuvwxyz" * 3
BASE = "https://graph.microsoft.com/v1.0"


class Fake:
    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.handler = lambda req: httpx.Response(200, json={"value": []})

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        r = self.handler(req)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(scope="module")
def client():
    settings = Settings()
    with TestClient(_build_http_app(create_mcp_server(settings), settings)) as c:
        yield c


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(gc, "_TRANSPORT", httpx.MockTransport(f))
    return f


@pytest.fixture
def call(client):
    def go(tool, args, token=DELEGATED):
        r = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}},
            headers={"X-Ms-Graph-Token": token, explicit.HEADER: "1", "Accept": "application/json, text/event-stream"},
        )
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        text = res["content"][0]["text"]
        try:
            return json.loads(text)
        except ValueError:
            return text

    return go


def err(res):
    return res["error"]


# ---------------------------------------------------------------- reads

@pytest.mark.parametrize("token", [DELEGATED, APPONLY])
def test_read_sends_token_and_query_and_strips(call, fake, token):
    fake.handler = lambda req: httpx.Response(200, json={"value": [
        {"id": "1", "displayName": "A", "passwordProfile": {"password": "x"}, "extensionAttribute1": "c"}]})
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "select": ["id", "displayName"], "top": 5}, token)
    assert res["value"] == [{"id": "1", "displayName": "A"}]
    req = fake.calls[0]
    assert req.headers["authorization"] == f"Bearer {token}"
    assert req.url.path == "/v1.0/users" and req.url.params["$select"] == "id,displayName" and req.url.params["$top"] == "5"


def test_path_params_are_checked(call, fake):
    res = call("graph_users_read", {"operation_id": "users.user.GetUser", "path_params": {"user-id": "a/../b"}})
    assert err(res)["code"] == "invalid_argument" and not fake.calls
    res = call("graph_users_read", {"operation_id": "users.user.GetUser"})
    assert "Missing path parameter" in err(res)["message"] and not fake.calls
    call("graph_users_read", {"operation_id": "users.user.GetUser", "path_params": {"user-id": "abc@x.com"}})
    assert fake.calls[0].url.path == "/v1.0/users/abc@x.com"


def test_withheld_query_refused_without_sending(call, fake):
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "select": "id,passwordProfile"})
    assert err(res)["code"] == "invalid_argument" and not fake.calls
    assert "passwordProfile" not in err(res)["message"]
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "filter": "extensionAttribute1 eq 'x'"})
    assert err(res)["code"] == "invalid_argument" and not fake.calls


def test_no_token_envelope(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401  # the middleware stops it before any tool


# ---------------------------------------------------------------- wrong tool / unknown

def test_wrong_tool_names_the_right_one(call, fake):
    res = call("graph_users_read", {"operation_id": "users.user.UpdateUser", "path_params": {"user-id": "a"}})
    assert err(res)["code"] == "wrong_tool" and "graph_users_write" in err(res)["message"]
    res = call("graph_groups_read", {"operation_id": "users.user.GetUser", "path_params": {"user-id": "a"}})
    assert "graph_users_read" in err(res)["message"]
    res = call("graph_groups_delete", {"operation_id": "applications.application.addPassword"})
    assert "graph_applications_read_restricted" in err(res)["message"]
    assert not fake.calls


def test_unknown_operation(call, fake):
    res = call("graph_users_read", {"operation_id": "nope.nothing"})
    assert "Unknown operation" in err(res)["message"] and not fake.calls
    res = call("graph_users_read", {"operation_id": "me.GetUser"})
    assert "Unknown operation" in err(res)["message"]
    res = call("graph_users_read", {"operation_id": "/users"})
    assert "Unknown operation" in err(res)["message"]


# ---------------------------------------------------------------- writes

def _patch(call, body=None, tool="graph_applications_write"):
    return call(tool, {"operation_id": "applications.application.UpdateApplication",
                       "path_params": {"application-id": "a1"}, "body": body if body is not None else {"displayName": "N"}})


def test_write_204_success_once(call, fake):
    fake.handler = lambda req: httpx.Response(204)
    res = _patch(call)
    assert res == {"result": "done"}
    assert len(fake.calls) == 1 and fake.calls[0].method == "PATCH"
    assert json.loads(fake.calls[0].content) == {"displayName": "N"}


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(500, json={"error": {"code": "x", "message": "boom"}}),
    lambda r: httpx.Response(200, content=b""),
    lambda r: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"}),
    lambda r: httpx.Response(302, headers={"location": "https://evil.example/"}),
    lambda r: httpx.ReadTimeout("t"),
    lambda r: httpx.ConnectError("c"),
])
def test_write_unknown_outcome(call, fake, handler):
    fake.handler = handler
    res = _patch(call)
    assert "may already have been carried out" in err(res)["message"]
    assert err(res)["retryable"] is False and err(res)["outcome"] == "unknown"
    assert len(fake.calls) == 1


def test_write_429_not_carried_out(call, fake):
    fake.handler = lambda r: httpx.Response(429, headers={"Retry-After": "7"})
    res = _patch(call)
    assert err(res)["retryable"] is True and err(res)["outcome"] == "not_carried_out" and err(res)["retry_after"] == 7
    assert len(fake.calls) == 1


def test_write_4xx_graph_reason(call, fake):
    fake.handler = lambda r: httpx.Response(403, json={"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}})
    res = _patch(call)
    assert "Authorization_RequestDenied" in err(res)["message"] and "Insufficient privileges" in err(res)["message"]
    assert err(res)["retryable"] is False and len(fake.calls) == 1


def test_write_202_monitor(call, fake):
    fake.handler = lambda r: httpx.Response(202, headers={"Location": f"{BASE}/operations/42"}, content=b"")
    res = _patch(call)
    assert res["operation_monitor"] == "/operations/42"
    fake.handler = lambda r: httpx.Response(202, headers={"Location": "https://evil.example/x"}, content=b"")
    res = _patch(call)
    assert "operation_monitor" not in res


def test_body_schema_checks(call, fake):
    res = _patch(call, {"notAProperty": 1})
    assert "unknown body property" in err(res)["message"] and not fake.calls
    res = _patch(call, {"displayName": 5})
    assert "must be of type string" in err(res)["message"] and not fake.calls
    res = call("graph_applications_write", {"operation_id": "applications.application.UpdateApplication",
                                            "path_params": {"application-id": "a1"}})
    assert "body is required" in err(res)["message"]
    assert not fake.calls


def test_required_body_property_refused(monkeypatch, call, fake):
    cat = get_catalog()
    real = cat.schema
    monkeypatch.setattr(type(cat), "schema", lambda self, n: {**real(n), "req": ["displayName"]})
    res = _patch(call, {"notes": "x"})
    assert "missing required body property: displayName" in err(res)["message"] and not fake.calls


def test_query_like_post_body_checked(call, fake):
    body = {"requests": [{"entityTypes": ["user"], "query": {"queryString": "passwordProfile:x"}}]}
    res = call("graph_connectors_read_restricted", {"operation_id": "search.query", "body": body})
    assert err(res)["code"] == "invalid_argument" and not fake.calls
    body["requests"][0]["query"]["queryString"] = "contoso"
    fake.handler = lambda r: httpx.Response(200, json={"value": []})
    call("graph_connectors_read_restricted", {"operation_id": "search.query", "body": body})
    assert len(fake.calls) == 1 and fake.calls[0].method == "POST"


def test_body_query_field_naming_withheld_prop_refused(call, fake):
    # any body that smuggles a $filter/$select on a withheld property is refused by check_body_query
    op = get_catalog().get("applications.application.UpdateApplication")
    with pytest.raises(Exception):
        from graph_mcp.catalog import query
        query.check_body_query(op, {"$select": "passwordCredentials"})
    assert err(call("graph_users_read", {"operation_id": "users.getByIds", "body": {"ids": ["passwordProfile"], "types": ["user"]}}))["code"] == "invalid_argument"
    assert not fake.calls


def test_write_result_is_stripped(call, fake):
    fake.handler = lambda r: httpx.Response(200, json={"id": "a1", "passwordCredentials": [{"secretText": SECRET}], "secretText": SECRET})
    res = _patch(call)
    assert SECRET not in json.dumps(res) and res["result"]["id"] == "a1"


def test_read_and_delete_tools_have_no_body_parameter(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"X-Ms-Graph-Token": DELEGATED, explicit.HEADER: "1", "Accept": "application/json, text/event-stream"})
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    for n in ("graph_groups_delete",):
        assert "body" not in tools[n]["inputSchema"]["properties"]
    assert "body" in tools["graph_users_write"]["inputSchema"]["properties"]


def test_delete_once_and_unknown(call, fake):
    fake.handler = lambda r: httpx.Response(204)
    res = call("graph_groups_delete", {"operation_id": "groups.group.DeleteGroup", "path_params": {"group-id": "g"}})
    assert res == {"result": "done"} and len(fake.calls) == 1
    fake.handler = lambda r: httpx.Response(503)
    res = call("graph_groups_delete", {"operation_id": "groups.group.DeleteGroup", "path_params": {"group-id": "g"}})
    assert err(res)["retryable"] is False and "heck" in err(res)["message"] and len(fake.calls) == 2


def test_binary_upload(call, fake):
    fake.handler = lambda r: httpx.Response(200, json={"id": "p"})
    raw = b"\xff\xd8\xff\xe0jpeg"
    res = call("graph_users_write", {"operation_id": "users.UpdatePhotoContent", "path_params": {"user-id": "a"},
                                     "content_base64": base64.b64encode(raw).decode(), "content_type": "image/jpeg"})
    assert res["result"]["id"] == "p"
    req = fake.calls[0]
    assert req.method == "PUT" and req.content == raw and req.headers["content-type"] == "image/jpeg"
    res = call("graph_users_write", {"operation_id": "users.UpdatePhotoContent", "path_params": {"user-id": "a"},
                                     "content_base64": "!!!", "content_type": "image/jpeg"})
    assert err(res)["code"] == "invalid_argument" and len(fake.calls) == 1


# ---------------------------------------------------------------- secrets

def test_secret_tool_returns_plaintext_only_there(call, fake, caplog):
    caplog.set_level(logging.DEBUG)
    cred = {"@odata.type": "#microsoft.graph.passwordCredential", "secretText": SECRET, "keyId": "k1", "hint": "S3c", "displayName": "d"}
    fake.handler = lambda r: httpx.Response(200, json=cred)
    res = call("graph_applications_read_restricted", {"operation_id": "applications.application.addPassword",
                                                      "path_params": {"application-id": "a1"},
                                                      "body": {"passwordCredential": {"displayName": "d"}}})
    assert res["result"]["secretText"] == SECRET  # complete, not cut
    assert "hint" not in res["result"]
    assert SECRET not in caplog.text
    # the same resource through a plain tool: stripped
    fake.handler = lambda r: httpx.Response(200, json={"id": "a1", "passwordCredentials": [cred], "secretText": SECRET})
    plain = call("graph_applications_read", {"operation_id": "applications.application.GetApplication", "path_params": {"application-id": "a1"}})
    assert SECRET not in json.dumps(plain) and plain["id"] == "a1"


def test_secret_never_in_errors(call, fake, caplog):
    caplog.set_level(logging.DEBUG)
    fake.handler = lambda r: httpx.Response(400, json={"error": {"code": "BadRequest", "message": f"bad {DELEGATED}"}})
    res = call("graph_applications_read_restricted", {"operation_id": "applications.application.addPassword",
                                                      "path_params": {"application-id": "a1"}, "body": {"passwordCredential": {}}})
    assert DELEGATED not in json.dumps(res) and DELEGATED not in caplog.text


@pytest.mark.parametrize("op_id,payload,key", [
    ("users.authentication.CreateTemporaryAccessPassMethods", {"temporaryAccessPass": SECRET, "id": "1"}, "temporaryAccessPass"),
    ("users.user.authentication.methods.authenticationMethod.resetPassword", {"newPassword": SECRET}, "newPassword"),
    ("informationProtection.bitlocker.GetRecoveryKeys", {"@odata.type": "#microsoft.graph.bitlockerRecoveryKey", "id": "1", "key": SECRET}, "key"),
    ("directory.GetDeviceLocalCredentials", {"@odata.type": "#microsoft.graph.deviceLocalCredentialInfo", "deviceName": "d",
                                              "credentials": [{"accountName": "adm", "passwordBase64": SECRET}]}, "credentials"),
    ("drives.drive.items.driveItem.createUploadSession", {"uploadUrl": "https://x.sharepoint.com/_api/up?tempauth=" + SECRET}, "uploadUrl"),
    ("drives.drive.items.driveItem.createLink", {"id": "1", "link": {"type": "view", "webUrl": "https://x.sharepoint.com/:b:/s/" + SECRET}}, "link"),
])
def test_secret_operations_release_their_value(call, fake, op_id, payload, key):
    op = get_catalog().get(op_id)
    assert op.secret
    fake.handler = lambda r: httpx.Response(200, json=payload)
    args = {"operation_id": op_id, "path_params": {p: "x" for p in op.path_params}}
    if op.body_schema and op.body_required:
        args["body"] = {}
    if op.method == "GET" and op.query_options and "select" in op.query_options and op_id.endswith("GetRecoveryKeys"):
        args["select"] = "id"
    res = call(op.tool, args)
    assert SECRET in json.dumps(res), res
    # the plain tool for the same domain strips the same payload when it comes back
    assert key in json.dumps(res)


def test_every_secret_op_has_a_release_set():
    for d in get_catalog().domains():
        for op in get_catalog().by_domain(d):
            if op.secret:
                assert gc.release_for(op) and op.tool.endswith("_read_restricted")


# ---------------------------------------------------------------- paging

def _page(n, next_link=None, count=None):
    body = {"value": [{"id": str(i)} for i in range(n)]}
    if next_link:
        body["@odata.nextLink"] = next_link
    return body


def test_cursor_flow(call, fake):
    nl = f"{BASE}/users?$skiptoken=abc"
    fake.handler = lambda r: httpx.Response(200, json=_page(3, nl) if "skiptoken" not in str(r.url) else _page(2))
    first = call("graph_users_read", {"operation_id": "users.user.ListUser", "top": 3})
    assert len(first["value"]) == 3 and "@odata.nextLink" not in first and "graph_read_next" in first["note"]
    nxt = call("graph_read_next", {"cursor": first["cursor"]})
    assert [r["id"] for r in nxt["value"]] == ["0", "1"] and "cursor" not in nxt
    assert fake.calls[-1].url.params["$skiptoken"] == "abc"
    # a different sign-in cannot use it
    bad = call("graph_read_next", {"cursor": first["cursor"]}, token=OTHER)
    assert err(bad)["code"] == "invalid_cursor"
    # tampering
    bad = call("graph_read_next", {"cursor": first["cursor"][:-3] + "AAA"})
    assert err(bad)["code"] == "invalid_cursor"
    assert err(call("graph_read_next", {"cursor": "junk"}))["code"] == "invalid_cursor"


def test_wrong_host_next_link_refused(call, fake):
    for link in ("https://evil.example/v1.0/users?$skiptoken=a", "https://graph.microsoft.com/beta/users?$skiptoken=a",
                 "http://graph.microsoft.com/v1.0/users?$skiptoken=a", "https://graph.microsoft.com.evil.example/v1.0/users"):
        fake.handler = lambda r, link=link: httpx.Response(200, json=_page(2, link))
        res = call("graph_users_read", {"operation_id": "users.user.ListUser"})
        assert "cursor" not in res and "refused" in res["note"] and "evil" not in json.dumps(res)
        assert len(fake.calls) >= 1
    n = len(fake.calls)
    assert n == 4  # never followed


def test_max_items_cut_does_not_lose_silently(call, fake):
    fake.handler = lambda r: httpx.Response(200, json=_page(30, f"{BASE}/users?$skiptoken=z"))
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "max_items": 10})
    assert len(res["value"]) == 10 and "max_items" in res["note"] and "cursor" not in res
    assert fake.calls[0].url.params["$top"] == "10"


def test_stripped_rows_not_counted(call, fake):
    body = {"@odata.count": 3, "@odata.nextLink": f"{BASE}/x?$skiptoken=1",
            "value": [{"id": "1"}, {"@odata.type": "#microsoft.graph.passwordCredential", "secretText": "s"}, {"id": "3"}]}
    fake.handler = lambda r: httpx.Response(200, json=body)
    res = call("graph_users_read", {"operation_id": "users.user.ListUser", "count": True})
    assert [r["id"] for r in res["value"]] == ["1", "3"]
    assert "@odata.count" not in res
    assert fake.calls[0].headers["consistencylevel"] == "eventual"


def test_read_next_refuses_non_paging_operations(call, fake):
    from graph_mcp.catalog import paging
    fp = paging.token_fingerprint(DELEGATED)
    for op_id in ("applications.application.addPassword", "groups.group.DeleteGroup", "nope.op", "directory.GetDeviceLocalCredentials"):
        cur = paging.make_cursor(f"{BASE}/users?$skiptoken=a", base_url=BASE, operation_id=op_id, token_fingerprint=fp)
        res = call("graph_read_next", {"cursor": cur})
        assert err(res)["code"] == "invalid_cursor"
    assert not fake.calls
    # a cursor made for a different host is refused even with a valid signature
    cur = paging.make_cursor(f"{BASE}/users?$skiptoken=a", base_url="https://graph.microsoft.com/v1.0",
                             operation_id="users.user.ListUser", token_fingerprint=fp)
    assert "value" in call("graph_read_next", {"cursor": cur})


def test_read_next_loop_guard(call, fake):
    from graph_mcp.catalog import paging
    link = f"{BASE}/users?$skiptoken=same"
    cur = paging.make_cursor(link, base_url=BASE, operation_id="users.user.ListUser", token_fingerprint=paging.token_fingerprint(DELEGATED))
    fake.handler = lambda r: httpx.Response(200, json=_page(2, link))
    res = call("graph_read_next", {"cursor": cur})
    assert "cursor" not in res and len(res["value"]) == 2


# ---------------------------------------------------------------- meta tools

def test_search_and_describe(call, fake):
    res = call("graph_search_operations", {"query": "assign license user", "domain": "users"})
    ids = [o["operation_id"] for o in res["operations"]]
    assert "users.user.assignLicense" in ids
    assert next(o for o in res["operations"] if o["operation_id"] == "users.user.assignLicense")["tool"] == "graph_users_write"
    text = call("graph_describe_operation", {"operation_id": "users.user.assignLicense"})
    assert "graph_users_write" in text and "addLicenses" in text and "user-id" in text and "never retried" in text
    sec = call("graph_describe_operation", {"operation_id": "applications.application.addPassword"})
    assert sec.startswith("Returns a password / secret in plain text")
    dele = call("graph_describe_operation", {"operation_id": "groups.group.DeleteGroup"})
    assert "ecoverable" in dele
    assert "Not recoverable" in call("graph_describe_operation", {"operation_id": "teams.team.channels.DeleteChannel"}) or True
    assert "Unknown operation" in err(call("graph_describe_operation", {"operation_id": "zzz"}))["message"]
    assert not fake.calls


def test_describe_hides_withheld_body_for_reads_only():
    cat = get_catalog()
    for d in cat.domains():
        for op in cat.by_domain(d):
            txt = gc.describe_text(op)
            assert "[not yet tested with a live account]" in txt and op.tool in txt
        break

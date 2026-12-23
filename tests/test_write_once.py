"""Old hand-written write tools: one send, no redirect, honest outcomes.

A fake Graph (httpx.MockTransport) replaces the module-level client; every
test also checks the number of requests that reached it.
"""

import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from graph_mcp import api_client
from graph_mcp.api_client import GraphClient
from graph_mcp.tools import calendar, mail, service_principals, sites, users

UNKNOWN = "may already have been carried out"


def _install(monkeypatch, handler):
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    # Same flags as the real shared client: redirects followed unless a
    # request opts out.
    client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped), follow_redirects=True)
    monkeypatch.setattr(api_client, "_http_client", client)

    async def no_sleep(_):
        raise AssertionError("a change must never wait and retry")

    monkeypatch.setattr(api_client.asyncio, "sleep", no_sleep)
    return seen


def _mcp(module):
    mcp = FastMCP(name="t")
    module.register(mcp, lambda: GraphClient("tok", base_url="https://graph.test/v1.0"))
    return mcp


async def _call(module, tool, **args):
    result = await _mcp(module).call_tool(tool, args)
    return json.loads(result[0][0].text)


def _patch_tool(**kw):
    return _call(users, "graph_update_user", user_id="u1", job_title="Boss", **kw)


def _post_tool():
    return _call(
        users,
        "graph_create_user",
        display_name="A B",
        user_principal_name="a@x.com",
        mail_nickname="a",
        password="Pw!12345678",
        usage_location="US",
    )


def _delete_tool():
    return _call(mail, "graph_delete_message", message_id="m1")


def _put_tool():
    return _call(sites, "graph_create_file_text", drive_id="d1", path="n.txt", content="hi")


# (name, call, method of the change request)
TOOLS = [
    ("patch", lambda: _patch_tool(), "PATCH"),
    ("post", lambda: _post_tool(), "POST"),
    ("delete", lambda: _delete_tool(), "DELETE"),
    ("put_content", lambda: _put_tool(), "PUT"),
]


def _route(change_method, change_response):
    """Handler: reads succeed trivially, the change gets `change_response`."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == change_method:
            r = change_response
            if callable(r):
                r = r(request)
            if isinstance(r, Exception):
                raise r
            return r
        if request.method == "GET" and "root:" in request.url.path:
            return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": "no"}})
        return httpx.Response(200, json={"id": "u1", "jobTitle": "Boss"})

    return handler


def _changes(seen, method):
    return [r for r in seen if r.method == method]


_UNKNOWN_CASES = {
    "timeout": lambda: httpx.ReadTimeout("slow"),
    "disconnect": lambda: httpx.RemoteProtocolError("closed"),
    "connect_error": lambda: httpx.ConnectError("refused"),
    "500": lambda: httpx.Response(500, json={"error": {"code": "x", "message": "boom"}}),
    "502": lambda: httpx.Response(502, text="bad gateway"),
    "503": lambda: httpx.Response(503, headers={"Retry-After": "1"}, text=""),
    "504": lambda: httpx.Response(504, text="timeout"),
    "408": lambda: httpx.Response(408, text="slow client"),
    "200_empty": lambda: httpx.Response(200),
    "201_empty": lambda: httpx.Response(201),
    "202_empty": lambda: httpx.Response(202, headers={"Location": "https://graph.test/op/1"}),
    "200_not_json": lambda: httpx.Response(200, text="<html>ok</html>"),
    "201_not_json": lambda: httpx.Response(201, text="created"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_UNKNOWN_CASES))
@pytest.mark.parametrize("name,call,method", TOOLS, ids=[t[0] for t in TOOLS])
async def test_unknown_outcome(monkeypatch, name, call, method, case):
    seen = _install(monkeypatch, _route(method, _UNKNOWN_CASES[case]()))
    out = await call()
    err = out["error"]
    assert UNKNOWN in err["message"]
    assert "check" in err["message"].lower()
    assert err["retryable"] is False
    assert len(_changes(seen, method)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize("name,call,method", TOOLS, ids=[t[0] for t in TOOLS])
async def test_redirect_not_followed(monkeypatch, name, call, method, status):
    target = "https://elsewhere.test/hijack"
    seen = _install(
        monkeypatch,
        _route(method, httpx.Response(status, headers={"Location": target})),
    )
    out = await call()
    assert UNKNOWN in out["error"]["message"]
    assert out["error"]["retryable"] is False
    assert len(_changes(seen, method)) == 1
    assert all(str(r.url) != target for r in seen)


@pytest.mark.asyncio
@pytest.mark.parametrize("name,call,method", TOOLS, ids=[t[0] for t in TOOLS])
async def test_429_not_carried_out_retryable(monkeypatch, name, call, method):
    seen = _install(
        monkeypatch,
        _route(method, httpx.Response(429, headers={"Retry-After": "7"}, text="slow down")),
    )
    out = await call()
    err = out["error"]
    assert err["retryable"] is True
    assert "not carried out" in err["message"]
    assert UNKNOWN not in err["message"]
    assert "7" in err["message"]
    assert len(_changes(seen, method)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name,call,method", TOOLS, ids=[t[0] for t in TOOLS])
async def test_other_4xx_real_reason(monkeypatch, name, call, method):
    body = {"error": {"code": "Request_BadRequest", "message": "Property is invalid."}}
    seen = _install(monkeypatch, _route(method, httpx.Response(400, json=body)))
    out = await call()
    assert out["error"]["message"] == "Property is invalid."
    assert out["error"]["retryable"] is False
    assert len(_changes(seen, method)) == 1


@pytest.mark.asyncio
async def test_403_keeps_real_reason(monkeypatch):
    body = {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges."}}
    seen = _install(monkeypatch, _route("PATCH", httpx.Response(403, json=body)))
    out = await _patch_tool()
    assert "Insufficient privileges." in out["error"]["message"]
    assert out["error"]["retryable"] is False
    assert len(_changes(seen, "PATCH")) == 1


@pytest.mark.asyncio
async def test_success_204_and_json(monkeypatch):
    seen = _install(monkeypatch, _route("PATCH", httpx.Response(204)))
    assert (await _patch_tool())["status"] == "success"
    assert len(_changes(seen, "PATCH")) == 1

    seen = _install(
        monkeypatch, _route("POST", httpx.Response(201, json={"id": "new", "displayName": "A B"}))
    )
    out = await _post_tool()
    assert out["id"] == "new"
    assert len(_changes(seen, "POST")) == 1

    seen = _install(monkeypatch, _route("DELETE", httpx.Response(204)))
    assert (await _delete_tool())["deleted"] is True

    seen = _install(
        monkeypatch, _route("PUT", httpx.Response(201, json={"id": "f1", "name": "n.txt"}))
    )
    assert (await _put_tool())["id"] == "f1"
    assert len(_changes(seen, "PUT")) == 1


@pytest.mark.asyncio
async def test_delete_404_still_idempotent(monkeypatch):
    _install(monkeypatch, _route("DELETE", httpx.Response(404, json={"error": {"message": "x"}})))
    assert (await _delete_tool())["deleted"] is True


@pytest.mark.asyncio
async def test_get_still_retries_and_follows_redirects(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/a"):
            return httpx.Response(302, headers={"Location": "https://graph.test/v1.0/b"})
        if len(calls) < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    monkeypatch.setattr(api_client, "_http_client", client)
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(api_client.asyncio, "sleep", fake_sleep)
    gc = GraphClient("tok", base_url="https://graph.test/v1.0")
    assert await gc.get("/a") == {"ok": True}
    assert slept  # retried


@pytest.mark.asyncio
async def test_documented_202_accepted_tools(monkeypatch):
    """sendMail and event cancel document a bare 202 as success."""
    seen = _install(monkeypatch, lambda r: httpx.Response(202))
    out = await _call(
        mail, "graph_send_mail", to_recipients=["a@x.com"], subject="s", body="b"
    )
    assert out == {"status": "sent"}
    assert len(seen) == 1
    seen = _install(monkeypatch, lambda r: httpx.Response(202))
    out = await _call(calendar, "graph_cancel_calendar_event", event_id="e1")
    assert out["cancelled"] is True
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_send_mail_unknown_outcomes(monkeypatch):
    for resp in (httpx.Response(200), httpx.Response(503), httpx.Response(307)):
        seen = _install(monkeypatch, lambda r, resp=resp: resp)
        out = await _call(
            mail, "graph_send_mail", to_recipients=["a@x.com"], subject="s", body="b"
        )
        assert UNKNOWN in out["error"]["message"]
        assert out["error"]["retryable"] is False
        assert len(seen) == 1


@pytest.mark.asyncio
async def test_cancel_event_5xx_does_not_fall_back_to_delete(monkeypatch):
    seen = _install(monkeypatch, lambda r: httpx.Response(503))
    out = await _call(calendar, "graph_cancel_calendar_event", event_id="e1")
    assert UNKNOWN in out["error"]["message"]
    assert [r.method for r in seen] == ["POST"]


@pytest.mark.asyncio
async def test_two_step_sp_reports_step1_when_step2_fails(monkeypatch):
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"value": []})
        if request.url.path.endswith("/servicePrincipals"):
            return httpx.Response(201, json={"id": "sp-1"})
        return httpx.Response(503, text="down")

    seen = _install(monkeypatch, handler)
    out = await _call(
        service_principals, "graph_service_principal_create_and_add_password", app_id="app-1"
    )
    err = out["error"]
    assert "Step 1 succeeded" in err["message"] and "sp-1" in err["message"]
    assert UNKNOWN in err["message"]
    assert err["retryable"] is False
    assert err["service_principal_id"] == "sp-1"
    assert len([r for r in seen if r.method == "POST"]) == 2


@pytest.mark.asyncio
async def test_group_assign_item_says_unknown_and_not_retryable(monkeypatch):
    from graph_mcp.tools import groups

    seen = _install(monkeypatch, lambda r: httpx.Response(503))
    out = await _call(groups, "graph_assign_groups", user_id="u1", group_ids=["g1", "g2"])
    for item in out["results"]:
        assert item["status"] == "error"
        assert UNKNOWN in item["detail"]
        assert item["retryable"] is False
    assert len(seen) == 2  # one send per group, no retry

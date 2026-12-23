import asyncio
import base64
import json

import httpx
import pytest

from graph_mcp.catalog import executor as ex
from graph_mcp.catalog.executor import Outcome, RequestError, Sender, build_path, error_json, error_text

BASE = "https://graph.microsoft.com/v1.0"
DELEGATED = "eyJhbGciOiJSUzI1NiJ9.eyJzY3AiOiJVc2VyLlJlYWQiLCJpZHR5cCI6InVzZXIifQ.sigDELEG"
APPONLY = "eyJhbGciOiJSUzI1NiJ9.eyJyb2xlcyI6WyJVc2VyLlJlYWQuQWxsIl19.sigAPP"
SECRET = "S3cr3tV@lue-xyz"


def run(coro):
    return asyncio.run(coro)


def sender(handler, token=DELEGATED):
    calls = []

    def h(req):
        calls.append(req)
        r = handler(req)
        if isinstance(r, Exception):
            raise r
        return r

    return Sender(token, BASE, transport=httpx.MockTransport(h)), calls


def do(handler, method, path="/users/x", token=DELEGATED, **kw):
    async def go():
        s, calls = sender(handler, token)
        async with s:
            return await s.send(method, path, **kw), calls

    return run(go())


def J(status=200, body=None, **kw):
    return httpx.Response(status, json=body if body is not None else {"id": "1"}, **kw)


# ---- change outcomes
@pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
def test_204_success(method):
    o, calls = do(lambda r: httpx.Response(204), method, json_body=None if method == "DELETE" else {"a": 1})
    assert o.kind == "success" and o.status == 204 and len(calls) == 1


@pytest.mark.parametrize("status", [200, 201, 202])
def test_json_success(status):
    o, _ = do(lambda r: J(status), "POST", json_body={})
    assert o.kind == "success" and o.data == {"id": "1"}


@pytest.mark.parametrize("token", [DELEGATED, APPONLY])
def test_token_opaque_and_sent(token):
    o, calls = do(lambda r: J(), "POST", token=token, json_body={})
    assert o.ok and calls[0].headers["authorization"] == f"Bearer {token}"


def test_202_location_monitor():
    o, _ = do(lambda r: httpx.Response(202, headers={"Location": BASE + "/teams/abc/operations/9?x=1"}), "POST", json_body={})
    assert o.kind == "success" and o.monitor_url == "/teams/abc/operations/9?x=1"


def test_202_foreign_location_is_unknown():
    for loc in ["https://evil.example/v1.0/x", "https://graph.microsoft.com/beta/x", "https://graph.microsoft.com.evil.io/v1.0/x"]:
        o, _ = do(lambda r: httpx.Response(202, headers={"Location": loc}), "POST", json_body={})
        assert o.kind == "unknown", loc


def test_202_empty_no_location_unknown():
    o, _ = do(lambda r: httpx.Response(202), "POST", json_body={})
    assert o.kind == "unknown" and not o.retryable
    assert "may already have been carried out" in error_text(o) and "do not run it again" in error_text(o)


@pytest.mark.parametrize("resp", [
    httpx.Response(200), httpx.Response(201, content=b"  "),
    httpx.Response(200, content=b"<html>ok</html>", headers={"content-type": "text/html"}),
    httpx.Response(200, content=b"ok", headers={"content-type": "application/json"}),
    httpx.Response(200, content=b"null", headers={"content-type": "application/json"}),
    httpx.Response(205), httpx.Response(500), httpx.Response(502), httpx.Response(503), httpx.Response(408),
    httpx.Response(302, headers={"Location": "https://graph.microsoft.com/v1.0/other"}),
])
def test_unknown_rows(resp):
    o, calls = do(lambda r: resp, "PATCH", json_body={"a": 1})
    assert o.kind == "unknown" and o.retryable is False and len(calls) == 1
    assert json.loads(error_json(o))["error"]["retryable"] is False


@pytest.mark.parametrize("exc", [
    httpx.ReadTimeout("t"), httpx.ConnectTimeout("t"), httpx.ConnectError("c"),
    httpx.RemoteProtocolError("d"), httpx.WriteError("w"),
])
def test_exceptions_unknown_no_retry(exc):
    o, calls = do(lambda r: exc, "POST", json_body={})
    assert o.kind == "unknown" and not o.retryable and len(calls) == 1


def test_redirect_not_followed():
    def h(r):
        assert r.url.host == "graph.microsoft.com" and "other" not in r.url.path
        return httpx.Response(302, headers={"Location": "https://graph.microsoft.com/v1.0/other"})

    o, calls = do(h, "POST", json_body={})
    assert o.kind == "unknown" and len(calls) == 1
    o, calls = do(h, "GET")
    assert o.kind == "failed" and len(calls) == 1
    assert "other" not in o.message


def test_429_write():
    o, calls = do(lambda r: httpx.Response(429, headers={"Retry-After": "7"}), "POST", json_body={})
    assert o.kind == "not_carried_out" and o.retryable and o.retry_after == 7 and len(calls) == 1
    assert "Not carried out" in error_text(o) and "Retry-After: 7" in error_text(o)
    assert json.loads(error_json(o))["error"]["retryable"] is True


def test_4xx_refused():
    body = {"error": {"code": "Request_BadRequest", "message": "Property displayName is required."}}
    for st in (400, 401, 403, 404, 409, 412):
        o, calls = do(lambda r: httpx.Response(st, json=body), "POST", json_body={})
        assert o.kind == "refused" and not o.retryable and o.code == "Request_BadRequest"
        assert "Property displayName is required." in error_text(o) and len(calls) == 1


def test_no_retry_writes_on_503_429():
    for st in (429, 503):
        for m in ("POST", "PATCH", "PUT", "DELETE"):
            kw = {} if m == "DELETE" else {"json_body": {}}
            o, calls = do(lambda r: httpx.Response(st, headers={"Retry-After": "0"}), m, **kw)
            assert len(calls) == 1


# ---- secrets
def test_secrets_not_in_messages():
    body = {"error": {"code": "Bad", "message": f"bad token {DELEGATED} Bearer abcdefghijkl1234"}}
    o, _ = do(lambda r: httpx.Response(400, json=body), "POST", path="/users/x/addPassword", json_body={"p": SECRET})
    txt = error_text(o) + error_json(o)
    assert DELEGATED not in txt and "abcdefghijkl1234" not in txt and SECRET not in txt
    for exc in (httpx.ReadTimeout(f"{DELEGATED} {SECRET}"), httpx.ConnectError(SECRET)):
        o, _ = do(lambda r: exc, "POST", json_body={"p": SECRET}, path="/users/x/addPassword")
        assert DELEGATED not in error_text(o) and SECRET not in error_text(o) and SECRET not in repr(o)


# ---- GET
def test_get_json():
    o, _ = do(lambda r: J(200, {"value": [1]}), "GET", params={"$top": 5, "$select": ["id", "displayName"]})
    assert o.data == {"value": [1]}


def test_get_query_encoding_and_consistency():
    o, calls = do(lambda r: J(), "GET", params={"$filter": "startswith(displayName,'a b')", "$count": True, "$top": 3})
    u = str(calls[0].url)
    assert "%24filter=" not in u and "$filter=startswith(displayName,'a%20b')" in u and "$count=true" in u
    assert calls[0].headers["consistencylevel"] == "eventual"
    o, calls = do(lambda r: J(), "GET", params={"$filter": "accountEnabled eq true", "$top": 3})
    assert "consistencylevel" not in calls[0].headers
    o, calls = do(lambda r: J(), "GET", params={"$filter": "accountEnabled ne false"})
    assert "consistencylevel" in calls[0].headers
    o, calls = do(lambda r: J(), "GET", params={"$search": '"displayName:a"'})
    assert "consistencylevel" in calls[0].headers
    o, calls = do(lambda r: J(), "GET", path="/users", params={"$filter": "a eq 1", "$orderby": "displayName"})
    assert "consistencylevel" in calls[0].headers
    o, calls = do(lambda r: J(), "GET", path="/sites/x/lists", params={"$filter": "a eq 1", "$orderby": "name"})
    assert "consistencylevel" not in calls[0].headers


def test_get_param_name_injection():
    o, calls = do(lambda r: J(), "GET", params={"a=b&c": "x"})
    assert o.kind == "refused" and not calls


def test_get_retry_once_429(monkeypatch):
    slept = []

    async def fake(d):
        slept.append(d)

    monkeypatch.setattr(ex.asyncio, "sleep", fake)
    seq = iter([httpx.Response(429, headers={"Retry-After": "99"}), J()])
    o, calls = do(lambda r: next(seq), "GET")
    assert o.ok and len(calls) == 2 and slept == [10.0]


def test_get_retry_only_once(monkeypatch):
    async def fake(d):
        pass

    monkeypatch.setattr(ex.asyncio, "sleep", fake)
    o, calls = do(lambda r: httpx.Response(429, headers={"Retry-After": "2"}), "GET")
    assert o.kind == "not_carried_out" and o.retry_after == 2 and len(calls) == 2
    o, calls = do(lambda r: httpx.Response(503), "GET")
    assert o.kind == "failed" and o.retryable and len(calls) == 2
    o, calls = do(lambda r: httpx.Response(500), "GET")
    assert len(calls) == 1


def test_get_timeout_no_retry():
    o, calls = do(lambda r: httpx.ReadTimeout("t"), "GET")
    assert o.kind == "failed" and len(calls) == 1 and "carried out" not in o.message


def test_get_404_refused():
    o, _ = do(lambda r: httpx.Response(404, json={"error": {"code": "NotFound", "message": "gone"}}), "GET")
    assert o.kind == "refused" and "gone" in o.message


def test_get_size_cap(monkeypatch):
    monkeypatch.setattr(ex, "GET_CAP", 100)
    o, _ = do(lambda r: httpx.Response(200, content=b'{"a":"' + b"x" * 200 + b'"}', headers={"content-type": "application/json"}), "GET")
    assert o.kind == "failed" and "8 MB" in o.message


def test_get_count():
    o, _ = do(lambda r: httpx.Response(200, text="42", headers={"content-type": "text/plain"}), "GET", path="/users/$count")
    assert o.data == {"count": 42}
    o, _ = do(lambda r: httpx.Response(200, text="abc"), "GET", path="/users/$count")
    assert o.kind == "failed"


def test_get_binary_and_truncation():
    blob = bytes(range(256)) * 10
    o, _ = do(lambda r: httpx.Response(200, content=blob, headers={"content-type": "application/pdf"}), "GET", path="/drives/d/items/i/content")
    assert o.data["content_type"] == "application/pdf" and o.data["size"] == len(blob)
    assert base64.b64decode(o.data["base64"]) == blob and "truncated" not in o.data
    big = b"A" * (ex.BINARY_CAP + 10)
    o, _ = do(lambda r: httpx.Response(200, content=big, headers={"content-type": "text/plain"}), "GET", path="/x/$value")
    assert o.data["truncated"] and len(o.data["text"]) == ex.BINARY_CAP and o.data["size"] == len(big)
    assert "larger than the tool returns" in o.data["note"]
    o, _ = do(lambda r: httpx.Response(200, content=big, headers={"content-type": "image/png"}), "GET", path="/x/$value")
    assert len(base64.b64decode(o.data["base64"])) == ex.BINARY_CAP


def test_get_204():
    o, _ = do(lambda r: httpx.Response(204), "GET")
    assert o.ok and o.data is None


# ---- uploads
def test_upload_put():
    raw, ct = ex.decode_upload(base64.b64encode(b"hello").decode(), "text/plain")
    o, calls = do(lambda r: J(201), "PUT", path="/drives/d/items/i/content", raw_body=raw, content_type=ct)
    assert o.ok and calls[0].content == b"hello" and calls[0].headers["content-type"] == "text/plain"


def test_upload_validation():
    with pytest.raises(RequestError):
        ex.decode_upload("!!!notb64", "text/plain")
    for ct in ["text/plain\r\nX: y", "plain", "text/plain; x", "a b/c", ""]:
        with pytest.raises(RequestError):
            ex.decode_upload("aGk=", ct)
    with pytest.raises(RequestError):
        ex.decode_upload(base64.b64encode(b"a" * (ex.UPLOAD_CAP + 1)).decode(), "text/plain")
    ex.decode_upload(base64.b64encode(b"a" * ex.UPLOAD_CAP).decode(), "application/octet-stream")
    o, calls = do(lambda r: J(), "PUT", raw_body=b"x" * (ex.UPLOAD_CAP + 1), content_type="text/plain")
    assert o.kind == "refused" and not calls
    o, calls = do(lambda r: J(), "POST", raw_body=b"x", content_type="text/plain")
    assert o.kind == "refused" and not calls
    o, calls = do(lambda r: J(), "PUT", raw_body=b"x", json_body={}, content_type="text/plain")
    assert not calls


# ---- request validation
@pytest.mark.parametrize("bad", [
    "", " ", "a/b", "a\\b", "a?b", "a#b", "..", "a..b", ".", "a\nb", "a\x00b", "%", "%zz", "%2", "a%2Fb", "%2e%2e",
    "%252e%252e", "a%3Fb", "%23", "userPrincipalName='x@y.com'", "x' or 1 eq 1", "a b", "a(b)", "a;b", "a&b=c", "a" * 600,
    "upn=bob@x.com", None, True, ["a"],
])
def test_path_param_rejects(bad):
    with pytest.raises(RequestError):
        build_path("/users/{user-id}/messages", {"user-id": bad})


@pytest.mark.parametrize("good", [
    "8f6f2a1e-1111-2222-3333-444455556666", "bob@contoso.com", "bob+tag@contoso.com", "AAMkAGI2TG93AAA=",
    "AAMk-_AGI2", "01ABC!123", "b%21c", "2021-01-01T00:00:00Z", 42,
])
def test_path_param_accepts(good):
    p = build_path("/users/{user-id}/messages", {"user-id": good})
    assert p.startswith("/users/") and p.endswith("/messages") and p.count("/") == 3


def test_path_quoting_and_template_checks():
    assert build_path("/users/{u}", {"u": "a+b@x.com"}) == "/users/a%2Bb@x.com"
    assert build_path("/drives/{d}/items/{i}/content", {"d": "b!x", "i": "A=="}) == "/drives/b%21x/items/A%3D%3D/content"
    with pytest.raises(RequestError):
        build_path("/users/{u}", {})
    with pytest.raises(RequestError):
        build_path("/users/{u}", {"u": "a", "v": "b"})
    assert build_path("/me", None) == "/me"


def test_send_refuses_bad_paths_and_urls():
    for p in ["/users/x?$select=id", "/users/../me", "/users/%2e%2e/me", "//evil", "/a\r\nb",
              "https://evil.example/v1.0/users", "http://graph.microsoft.com/v1.0/users",
              "https://graph.microsoft.com/beta/users", "https://graph.microsoft.com/v1.0evil/x",
              "https://user@graph.microsoft.com/v1.0/users"]:
        o, calls = do(lambda r: J(), "GET", path=p)
        assert o.kind == "refused" and not calls, p


def test_next_link_full_url_ok():
    o, calls = do(lambda r: J(), "GET", path=BASE + "/users?$skiptoken=abc")
    assert o.ok and str(calls[0].url) == BASE + "/users?$skiptoken=abc"


def test_header_whitelist():
    o, calls = do(lambda r: J(), "PATCH", json_body={}, headers={"If-Match": 'W/"x"'})
    assert calls[0].headers["if-match"] == 'W/"x"'
    for h in ({"Authorization": "x"}, {"Host": "evil"}, {"If-Match": "a\r\nX: y"}):
        o, calls = do(lambda r: J(), "PATCH", json_body={}, headers=h)
        assert o.kind == "refused" and not calls


def test_method_and_body_rules():
    assert do(lambda r: J(), "TRACE")[0].kind == "refused"
    o, calls = do(lambda r: J(), "GET", json_body={})
    assert o.kind == "refused" and not calls
    o, calls = do(lambda r: J(), "POST", json_body={"d": object()})
    assert o.kind == "refused" and not calls


def test_follow_redirects_false_on_client():
    s = Sender(DELEGATED, BASE)
    assert s._client.follow_redirects is False
    run(s.aclose())


def test_redacted_outcome_hides_submitted_values():
    o = Outcome("refused", 400, message="Refused: bad Hunter-2-Pass here", code="x")
    r = ex.redacted_outcome(o, ex.collect_strings(body={"password": "Hunter-2-Pass", "n": "ab"}))
    assert "Hunter" not in r.message and "[redacted]" in r.message
    assert ex.redacted_outcome(Outcome("success"), [ex.Echo("abcd")]).kind == "success"


def test_redaction_keeps_readable_errors():
    msg = "Property displayName is required; password policy for users failed; Value 'ab1234x' bad; zzabcdefzz"
    vals = ex.collect_strings(
        body={"displayName": "users", "description": "password", "mailNickname": "abcdef", "newPassword": "wxyz"},
        path_params={"user-id": "ab1234x"},
        params={"$select": "displayName,mailNickname", "$filter": "mailNickname eq 'displayName'"},
        protect={"displayName", "password"} | ex.path_words("/users/{user-id}"),
    )
    out = ex.redact(msg, vals)
    assert "displayName is required" in out and "password policy for users" in out
    assert "ab1234x" not in out            # path param, whole word
    assert "zzabcdefzz" in out             # non-secret body value only matches whole words
    assert out.count("[redacted]") == 1
    # secret-like key keeps substring matching with len >= 4
    assert ex.redact("xxwxyzxx", vals) == "xx[redacted]xx"


def test_redaction_sources_and_lengths():
    vals = {e.value for e in ex.collect_strings(
        path_params={"a": "short", "b": "longer-id"},
        params={"$select": "secretValue1", "$orderby": "createdDateTime", "$top": "100000",
                "$filter": "displayName eq 'Contoso Ltd' and id eq 'abc'", "$search": '"displayName:Fabrikam"'})}
    assert vals == {"longer-id", "Contoso Ltd", "Fabrikam"}
